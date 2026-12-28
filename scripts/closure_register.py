"""Generate docs/genesis/CLOSURE_REGISTER.md from docs/REQUIREMENTS.md.

Every requirement row appears once with its register status, its evidence and code links, and an acceptance column.
Acceptance is never set by this script. A sign-off is recorded by a reviewer or the owner in SIGNOFFS (docs/genesis/CLOSURE_SIGNOFFS.json),
keyed by requirement ID, with a fingerprint of the row and of every file it cites. Regeneration keeps a sign-off only while its
fingerprint still matches; a changed row or file makes the sign-off STALE, shown as not accepted until it is re-reviewed.
Run with --check to fail if the generated file is stale.
"""

from __future__ import annotations

import ast
import datetime
import functools
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "genesis" / "CLOSURE_REGISTER.md"
SIGNOFFS = ROOT / "docs" / "genesis" / "CLOSURE_SIGNOFFS.json"
sys.path.insert(0, str(ROOT / "scripts"))
import requirements_status as rs  # noqa: E402  (sys.path set above)

LOCAL_DIRS = ("core/src/atlas_core", "core/tools")


def _local_module(base: Path, parts: list[str], root: Path) -> str | None:
    """The repository path of a module given as dotted parts under base, if that file exists."""
    candidate = base.joinpath(*parts).with_suffix(".py")
    try:
        rel = candidate.resolve().relative_to(root.resolve())
    except ValueError:
        return None
    return rel.as_posix() if (root / rel).is_file() else None


def _relative_targets(
    node: ast.ImportFrom, package: Path
) -> list[tuple[Path, list[str]]]:
    base = package
    for _ in range(node.level - 1):  # level 1 is the importing file's own package
        base = base.parent
    if node.module:
        return [(base, node.module.split("."))]
    return [(base, [alias.name]) for alias in node.names]


def _import_targets(
    node: ast.AST, package: Path, root: Path
) -> list[tuple[Path, list[str]]]:
    """(directory, dotted parts) for each module one import statement names, before checking that the files exist."""
    package_dir = root / "core/src/atlas_core"
    if isinstance(node, ast.ImportFrom):
        if node.level:
            return _relative_targets(node, package)
        module = (node.module or "").split(".")
        if module[0] == "atlas_core":
            return (
                [(package_dir, module[1:])]
                if len(module) > 1
                else [(package_dir, [alias.name]) for alias in node.names]
            )
        return (
            [(root / folder, module) for folder in LOCAL_DIRS] if module != [""] else []
        )
    if isinstance(node, ast.Import):
        targets: list[tuple[Path, list[str]]] = []
        for alias in node.names:
            parts = alias.name.split(".")
            if parts[0] == "atlas_core" and len(parts) > 1:
                targets.append((package_dir, parts[1:]))
            else:
                targets.extend((root / folder, parts) for folder in LOCAL_DIRS)
        return targets
    return []


def _imports(path: Path, root: Path) -> set[str]:
    """Local files a Python file imports, absolute or relative (`from .x import y`, `from . import x`), as repository paths."""
    found: set[str] = set()
    for node in _import_nodes(path.read_text(encoding="utf-8", errors="replace")):
        for directory, parts in _import_targets(node, path.parent, root):
            hit = _local_module(directory, parts, root) if parts else None
            if hit:
                found.add(hit)
    return found


@functools.cache
def _import_nodes(source: str) -> tuple[ast.stmt, ...]:
    """The import statements of one source text. Keyed by the text itself, so a changed file is always parsed again."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return ()
    return tuple(
        n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
    )


class Seen:
    """What one run has already read. A new run starts empty, so a changed file is always read again."""

    def __init__(self) -> None:
        self.imports: dict[str, set[str]] = {}
        self.digests: dict[str, bytes] = {}


def dependencies(rel: str, root: Path = ROOT, read: Seen | None = None) -> set[str]:
    """The cited file and every local module it imports, transitively (repository paths). A sign-off depends on all of them."""
    known = (read or Seen()).imports
    seen: set[str] = set()
    todo = [rel]
    while todo:
        current = todo.pop()
        if current in seen:
            continue
        seen.add(current)
        if current not in known:
            target = root / current
            python = target.suffix == ".py" and target.is_file()
            known[current] = _imports(target, root) if python else set()
        todo.extend(hit for hit in known[current] if hit not in seen)
    return seen


def fingerprint(row: dict, root: Path = ROOT, read: Seen | None = None) -> str:
    """A digest of the row's wording, category, source, status, evidence, code and notes, and of the content of every file it cites
    and every local module those files import, transitively."""
    read = read or Seen()
    h = hashlib.sha256()
    for part in (
        row["id"],
        row["category"],
        row["requirement"],
        row["source"],
        row["status"],
        row["notes"],
        *row["evidence"],
        *row["code"],
    ):
        h.update(part.encode("utf-8") + b"\0")
    files = set()
    for rel in (*row["evidence"], *row["code"]):
        files |= dependencies(rel, root, read)
    for rel in sorted(files):
        if rel not in read.digests:
            target = root / rel
            read.digests[rel] = (
                hashlib.sha256(target.read_bytes()).digest()
                if target.is_file()
                else b"missing"
            )
        h.update(rel.encode("utf-8") + b"\0" + read.digests[rel])
    return h.hexdigest()


def load_signoffs(path: Path = SIGNOFFS) -> dict[str, dict]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8")).get("accepted", {})


SHA = re.compile(
    r"[0-9a-f]{40}"
)  # the full commit id; an abbreviated id is not enough to name the reviewed content
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
PLACEHOLDERS = {
    "",
    "null",
    "none",
    "tbd",
    "todo",
    "placeholder",
    "unknown",
    "n/a",
    "na",
    "-",
}
PR_COMMENT_URL = re.compile(
    r"https://github\.com/Prasanna666666/Prasanna/(pull|issues)/\d+#issuecomment-\d+"
)


def _typed_name(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value.strip()) >= 3
        and value.strip().lower() not in PLACEHOLDERS
    )


def _commit_exists(sha: str) -> bool:
    """The reviewed commit must exist in the repository of record (ROOT), not in a fixture."""
    if sha == "0" * 40 or not SHA.fullmatch(sha):
        return False
    done = subprocess.run(
        ["git", "cat-file", "-e", f"{sha}^{{commit}}"],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    return done.returncode == 0


def _receipt_exists(receipt: object, root: Path = ROOT) -> bool:
    """A receipt is a file in the repository that exists, or a link to a PR comment (the reviewer's own record)."""
    if not isinstance(receipt, str) or receipt.strip().lower() in PLACEHOLDERS:
        return False
    if PR_COMMENT_URL.fullmatch(receipt.strip()):
        return True
    target = (root / receipt.strip()).resolve()
    return root.resolve() in target.parents and target.is_file()


def sign_off_problem(row: dict, sign: dict, root: Path = ROOT) -> str | None:
    """Why a recorded sign-off cannot count, or None when it names a real reviewer, a real reviewed commit, a real receipt, and an eligible row."""
    if not _typed_name(sign.get("reviewer")):
        return "no reviewer"
    date = sign.get("date")
    if not isinstance(date, str) or not ISO_DATE.fullmatch(date):
        return "no valid date"
    try:
        datetime.date.fromisoformat(date)
    except ValueError:
        return "no valid date"
    if not _commit_exists(sign.get("reviewed_sha", "")):
        return "reviewed commit does not exist"
    if not _receipt_exists(sign.get("test_receipt"), root):
        return "receipt is not a file in the repository or a PR comment link"
    if row["status"] != "Built" or not row["evidence"]:
        return "row is not Built with evidence"
    return None


def acceptance(
    row: dict, signoffs: dict[str, dict], root: Path = ROOT, read: Seen | None = None
) -> str:
    """`accepted by <reviewer> on <date>` only when the sign-off is well formed, eligible, and its fingerprint matches now.
    `STALE` when the fingerprint does not match; `INVALID` when the sign-off cannot count; else `not accepted`."""
    sign = signoffs.get(row["id"])
    if sign is None:
        return "not accepted"
    problem = sign_off_problem(row, sign, root)
    if problem:
        return f"INVALID sign-off ({problem})"
    if sign.get("fingerprint") != fingerprint(row, root, read):
        return "STALE (row or cited file changed since sign-off; re-review)"
    return f"accepted by {sign['reviewer']} on {sign['date']}"


def build(
    signoffs: dict[str, dict] | None = None, root: Path = ROOT, doc: Path | None = None
) -> str:
    signoffs = load_signoffs() if signoffs is None else signoffs
    rows = rs.rows(
        (doc or rs.DOC).read_text(encoding="utf-8").split("## Appendix A")[0]
    )
    # Retired requirements remain traceable in REQUIREMENTS.md, not in the live acceptance view.
    rows = [r for r in rows if r["status"] != "Dropped"]
    read = Seen()
    accept = {r["id"]: acceptance(r, signoffs, root, read) for r in rows}
    accepted = {
        ident for ident, value in accept.items() if value.startswith("accepted by")
    }
    scenarios = root / "docs/genesis/USE_CASE_REGISTER.md"
    feature_ids = set()
    if scenarios.is_file():
        feature_ids = set(
            re.findall(
                r"^\|\s*(UC-[A-Z0-9]+)\s*\|",
                scenarios.read_text(encoding="utf-8"),
                re.MULTILINE,
            )
        ) & set(accept)
    lines = [
        "# Atlas — current acceptance register (PR #8)",
        "",
        "Generated by `scripts/closure_register.py` from `docs/REQUIREMENTS.md`. This is the single live approval count; retired rows and historical receipts are not counted.",
        "",
        f"**Requirements:** {len(accepted)} of {len(rows)} accepted; {len(rows) - len(accepted)} pending.",
    ]
    if scenarios.is_file():
        feature_accepted = len(accepted & feature_ids)
        lines.append(
            f"**Features:** {feature_accepted} of {len(feature_ids)} accepted within their recorded scope; {len(feature_ids) - feature_accepted} pending."
        )
    lines += [
        "",
        "Acceptance requires an independent current fingerprint receipt in `docs/genesis/CLOSURE_SIGNOFFS.json`. Built is a developer implementation assessment, not approval; a stale or invalid receipt does not count. Historical evidence is available in Git history, not a second active register.",
        "",
        "| ID | Category | Register status | Acceptance | Evidence tests | Code | Gap or blocker (from the register notes) |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        ev = ", ".join(f"`{e}`" for e in r["evidence"]) or "none"
        code = ", ".join(f"`{c}`" for c in r["code"]) or "none"
        note = " ".join(r["notes"].split()).replace("|", "/")
        lines.append(
            f"| {r['id']} | {r['category']} | {r['status']} | {accept[r['id']]} | {ev} | {code} | {note} |"
        )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    text = build()
    if "--check" in sys.argv:
        ok = OUT.exists() and OUT.read_text(encoding="utf-8") == text
        print(
            "closure register current"
            if ok
            else "closure register stale: run scripts/closure_register.py"
        )
        sys.exit(0 if ok else 1)
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")
