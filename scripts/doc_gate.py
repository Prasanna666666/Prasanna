"""Documentation and traceability gate (owner rules, 21 Dec 2026).

Checks, each a hard failure with --check:

1. Every requirement ID cited in code, tests, tools, kit or docs exists as a row in docs/REQUIREMENTS.md.
2. Every tracked in-scope file is recorded in docs/AUDIT_2026-12-20.md with its current sha256 (first 12 characters).
3. Every relative Markdown link in the repository's Markdown files resolves to an existing file.
4. Mac-app verification caveats (the phrase form the owner rule names) do not appear in in-scope text (owner rule, 20 Dec 2026).
5. No unused code: vulture (min confidence 90) reports nothing in core/src, core/tools, kit/src.
6. Requirement counts quoted in current documents match the generated register counts (owner rule, 22 Dec 2026). A line with a dated
   statement (for example "22 Dec 2026") is a dated record and is not checked; the register's own counts block is checked by
   requirements_status.py.

7. Generated independent acceptance register is current and receipt IDs are valid.
8. Requirement evidence and code paths, scenario IDs, reverse module coverage and the generated code map are current.

Run `python3 scripts/doc_gate.py` for a report; `--check` exits 1 on any failure.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / "docs" / "REQUIREMENTS.md"
AUDIT = ROOT / "docs" / "AUDIT_2026-12-20.md"
CODE_DIRS = ("core/src", "core/tools", "core/tests", "kit/src", "kit/tests", "scripts")
EXCLUDED = (
    "docs/legacy/",
    "HISTORICAL_",
    "__pycache__",
    ".venv/",
)  # .venv: local third-party environment, not repository content
HISTORICAL = "**Historical record"  # banner for register-era records: exempt from checks 1 and 4, and listed in the report
MAC_CAVEAT = re.compile(
    r"not verified on (?:the owner's |the |a )?Mac|unverified on (?:the )?Mac|not verified on the owner",
    re.IGNORECASE,
)
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


def tracked(patterns: tuple[str, ...]) -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", *patterns],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.split()
    return [
        ROOT / p
        for p in out
        if not any(x in p for x in EXCLUDED) and (ROOT / p).is_file()
    ]


def register_ids() -> set[str]:
    ids: set[str] = set()
    for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\| ([A-Z0-9][A-Z0-9-]*[0-9A-Z]) \|", line)
        if m:
            ids.add(m.group(1))
    return ids


def is_historical(path: Path) -> bool:
    return HISTORICAL in "\n".join(
        path.read_text(encoding="utf-8", errors="replace").splitlines()[:8]
    )


def check_ids(valid: set[str]) -> list[str]:
    prefixes = {i.split("-")[0] for i in valid}
    token = re.compile(r"\b([A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+)\b")
    problems = []
    for path in tracked(CODE_DIRS) + [
        p
        for p in tracked(("docs/*.md", "docs/genesis/*.md", "core/docs/*.md"))
        if "legacy" not in str(p)
    ]:
        if path.name in ("REQUIREMENTS.md", "AUDIT_2026-12-20.md") or is_historical(
            path
        ):
            continue
        for lineno, text in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), 1
        ):
            for m in token.finditer(text):
                cited = m.group(1)
                if cited.split("-")[0] not in prefixes:
                    continue
                if cited in valid or any(cited.startswith(v + "-") for v in valid):
                    continue
                if cited.startswith(
                    (
                        "UTF-",
                        "SHA-",
                        "ISO-",
                        "RFC-",
                        "TLS-",
                        "HTTP-",
                        "CVE-",
                        "PEP-",
                        "PY-",
                        "NFR-",
                        "ADR-",
                    )
                ):
                    continue
                problems.append(f"{path.relative_to(ROOT)}:{lineno}: {cited}")
    return problems


def check_hashes() -> list[str]:
    audit = AUDIT.read_text(encoding="utf-8")
    problems = []
    for path in tracked(CODE_DIRS):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
        if digest not in audit:
            problems.append(
                f"{path.relative_to(ROOT)}: hash {digest} not recorded in the audit file"
            )
    return problems


def check_links() -> list[str]:
    problems = []
    for path in [
        p
        for p in ROOT.glob("**/*.md")
        if p.is_file()
        and ".git" not in p.parts
        and not any(x in str(p) for x in EXCLUDED)
    ]:
        for lineno, text in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), 1
        ):
            for target in LINK.findall(text):
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                file_part = target.split("#", 1)[0]
                if not file_part:
                    continue
                if not (path.parent / file_part).resolve().exists():
                    problems.append(
                        f"{path.relative_to(ROOT)}:{lineno}: broken link {target}"
                    )
    return problems


def check_mac_caveats() -> list[str]:
    problems = []
    for path in (
        tracked(CODE_DIRS)
        + [p for p in ROOT.glob("docs/**/*.md") if p.is_file()]
        + [ROOT / "README.md"]
    ):
        if (
            any(x in str(path) for x in EXCLUDED)
            or path.name == "AUDIT_2026-12-20.md"
            or path.name == "doc_gate.py"  # this file defines the pattern
            or is_historical(path)
        ):
            continue
        for lineno, text in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), 1
        ):
            if MAC_CAVEAT.search(text):
                problems.append(f"{path.relative_to(ROOT)}:{lineno}: Mac caveat")
    return problems


def check_dead_code() -> list[str]:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "vulture",
            "--min-confidence",
            "90",
            "scripts/vulture_whitelist.py",
            "core/src",
            "core/tools",
            "kit/src",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    # vulture exits 0 when clean and 3 when it reports unused code; anything else
    # (for example, vulture not installed) is a failure, never a silent pass.
    if result.returncode == 0:
        return []
    if result.returncode == 3:
        return [line for line in result.stdout.splitlines() if line.strip()]
    detail = (result.stderr or result.stdout).strip().splitlines()
    return [
        f"vulture did not run (exit {result.returncode}): {detail[-1] if detail else 'no output'}"
    ]


COUNT_LABELS = {
    "rows": "total",
    "requirements": "total",
    "in scope": "in_scope",
    "Built": "Built",
    "Partly built": "Partly built",
    "Not built": "Not built",
    "Blocked": "Blocked",
    "Dropped": "Dropped",
}
COUNT_NUMBER_FIRST = re.compile(
    r"(?<![Uu]p to )(?<![\w-])(\d+)\s+(rows|requirements|Built|Partly built|Not built|Blocked|Dropped|in scope)\b(?!\s+(?:Dec|Nov|Oct|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep)\b)"
)
COUNT_LABEL_FIRST = re.compile(
    r"(?<![\w-])(rows|Built|Partly built|Not built|Blocked|Dropped|in scope)\b:?\s*\**(?<![Uu]p to )(\d+)\b(?!\s+(?:Dec|Nov|Oct|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep)\b)"
)
DATED = re.compile(
    r"\b\d{1,2} (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* 20\d\d\b|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* 20\d\d\b"
)


def expected_counts() -> dict[str, int]:
    sys.path.insert(0, str(ROOT / "scripts"))
    import requirements_status as rs

    found = rs.rows(REQUIREMENTS.read_text(encoding="utf-8").split("## Appendix A")[0])
    counts = {"total": len(found), "in_scope": 0}
    for status in ("Built", "Partly built", "Not built", "Blocked", "Dropped"):
        counts[status] = sum(1 for r in found if r["status"] == status)
    counts["in_scope"] = counts["total"] - counts["Dropped"]
    return counts


def check_counts(expected: dict[str, int]) -> list[str]:
    problems = []
    for path in tracked(
        ("docs/*.md", "docs/genesis/*.md", "core/docs/*.md", "README.md")
    ):
        if path.name in ("REQUIREMENTS.md", "AUDIT_2026-12-20.md") or is_historical(
            path
        ):
            continue
        dated_section = False
        for lineno, text in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), 1
        ):
            if text.startswith(
                "#"
            ):  # a heading with a date dates the whole section beneath it
                dated_section = bool(DATED.search(text))
            if dated_section or DATED.search(text):
                continue
            claims = [(int(n), label) for n, label in COUNT_NUMBER_FIRST.findall(text)]
            claims += [(int(n), label) for label, n in COUNT_LABEL_FIRST.findall(text)]
            for number, label in claims:
                key = COUNT_LABELS.get(label)
                if key is None or number == expected[key]:
                    continue
                problems.append(
                    f"{path.relative_to(ROOT)}:{lineno}: '{label} {number}' does not match the register ({key} = {expected[key]})"
                )
    return problems


def check_closure() -> list[str]:
    """The generated closure register is current, and every recorded sign-off names a requirement row that exists."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import closure_register as cr

    problems = []
    if not cr.OUT.exists() or cr.OUT.read_text(encoding="utf-8") != cr.build():
        problems.append(
            "docs/genesis/CLOSURE_REGISTER.md is stale: run scripts/closure_register.py"
        )
    rows = {
        r["id"]: r
        for r in cr.rs.rows(
            cr.rs.DOC.read_text(encoding="utf-8").split("## Appendix A")[0]
        )
    }
    for sign_id, sign in cr.load_signoffs().items():
        if sign_id not in rows:
            problems.append(
                f"docs/genesis/CLOSURE_SIGNOFFS.json: {sign_id} is not a requirement row"
            )
            continue
        why = cr.sign_off_problem(rows[sign_id], sign, ROOT)
        if why is not None:
            problems.append(
                f"docs/genesis/CLOSURE_SIGNOFFS.json: {sign_id} sign-off is invalid ({why})"
            )
    return problems


def check_traceability() -> list[str]:
    """Keep the canonical requirement, scenario and reverse code-map links aligned."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import code_map as cm
    import requirements_status as rs

    text = rs.DOC.read_text(encoding="utf-8").split("## Appendix A")[0]
    rows = rs.rows(text)
    problems = rs.problems(rows) + rs.unparsed(text)
    case_text = (ROOT / "docs/genesis/USE_CASE_REGISTER.md").read_text(encoding="utf-8")
    cases = re.findall(r"^\|\s*(UC-[A-Z0-9]+)\s*\|", case_text, re.MULTILINE)
    required = {r["id"] for r in rows if r["id"].startswith("UC-")}
    for ident in sorted(required ^ set(cases)):
        problems.append(f"{ident}: requirement/scenario link missing on one side")
    for ident in sorted({i for i in cases if cases.count(i) > 1}):
        problems.append(f"{ident}: duplicate scenario")
    for row in rows:
        if row["status"] in ("Built", "Partly built") and not row["code"]:
            problems.append(f"{row['id']}: implementation row lacks a code link")
    # Explicitly retired implementations may remain for historical compatibility.
    # They are not active feature coverage; any new retired-only module needs review.
    retired = {
        "core/src/atlas_core/apple_actions.py": "APL-01",
        "core/src/atlas_core/apple_sources.py": "APL-01",
    }
    by_path = cm.requirements_by_path()
    active = {r["id"] for r in rows if r["status"] != "Dropped"}
    for module in cm.modules():
        rel = module.relative_to(ROOT).as_posix()
        linked = set(by_path.get(rel, []))
        if not linked:
            problems.append(f"{rel}: no requirement traces to module")
        elif not (linked & active) and retired.get(rel) not in linked:
            problems.append(f"{rel}: linked only to retired requirements; review scope")
    for row in rows:
        names = set(re.findall(r"`(test_\w+)`", row["notes"]))
        if not names:
            continue
        paths = set(row["evidence"]) | set(rs.EVIDENCE.findall(row["notes"]))
        # A quoted test module stem is also a valid reference, not a function.
        found = {Path(path).stem for path in paths if (ROOT / path).is_file()}
        for path in paths:
            source = ROOT / path
            if source.is_file():
                found.update(
                    node.name
                    for node in ast.walk(ast.parse(source.read_text(encoding="utf-8")))
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                )
        for name in sorted(names - found):
            problems.append(f"{row['id']}: named test reference not found: {name}")
    if not cm.OUT.exists() or cm.OUT.read_text(encoding="utf-8") != cm.build():
        problems.append(
            "docs/CODE_MAP.md is stale: run scripts/code_map.py after correcting requirement links"
        )
    return problems


def historical_files() -> list[str]:
    files = [
        p
        for p in ROOT.glob("**/*.md")
        if p.is_file() and ".git" not in p.parts and is_historical(p)
    ]
    return sorted(str(p.relative_to(ROOT)) for p in files)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="exit 1 on any failure")
    args = parser.parse_args()
    valid = register_ids()
    sections = {
        "1. requirement IDs not in REQUIREMENTS.md": check_ids(valid),
        "2. in-scope files with no current hash in the audit file": check_hashes(),
        "3. broken relative Markdown links": check_links(),
        "4. Mac-app caveats in in-scope text": check_mac_caveats(),
        "5. dead code (vulture, confidence 90)": check_dead_code(),
        "6. undated requirement counts that differ from the register": check_counts(
            expected_counts()
        ),
        "7. closure register stale or sign-offs not matched to a row": check_closure(),
        "8. requirement/scenario/code/test traceability": check_traceability(),
    }
    print(
        f"exempt historical records (banner, listed for review): {len(historical_files())}"
    )
    for name in historical_files():
        print("   ", name)
    failed = False
    for title, problems in sections.items():
        print(f"{title}: {len(problems)}")
        for line in problems[:40]:
            print("   ", line)
        if len(problems) > 40:
            print(f"    ... {len(problems) - 40} more")
        failed = failed or bool(problems)
    return 1 if (args.check and failed) else 0


if __name__ == "__main__":
    raise SystemExit(main())
