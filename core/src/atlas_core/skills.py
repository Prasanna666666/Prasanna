"""The Atlas rules and skills, as markdown files the Core loads (skills/). Each file is listed with its SHA-256 in skills/manifest.json; a file
that does not match, or that is not listed, is refused. A rule may be listed as enforced only if the Core has a named check for it
(ENFORCEMENT); anything else is guidance for the model and is labelled as such."""

from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parent / "skill_files"  # inside the package, so an installed build carries it
MANIFEST = "manifest.json"

# Each enforced rule and the Core check that enforces it. A rule without an entry here cannot be claimed as enforced.
ENFORCEMENT = {
    "no-invented-figures": "answer.py: figures and dates in a draft are checked against the cited passages (test_evidence_answer)",
    "state-unsearched": "service.py: sources that failed or were not permitted are written into not_searched (test_workforce_partial)",
    "no-withdrawn-source": "gate.py and service.py: a withdrawn permission refuses the answer (test_ask_workforce)",
    "cite-every-claim": "answer.py build_envelope: an uncited answer is unverified and figures without a passage are named (test_answering_rules)",
    "not-found-is-an-answer": "answer.py build_envelope: a not-found draft is shown as written, with no citation (test_answering_rules)",
    "say-what-was-not-checked": "answer.py build_envelope: a denied source is named in limitations and not_searched (test_answering_rules)",
}


class SkillError(ValueError):
    """A rules or skills file that cannot be used. `code` names the reason; it never contains file content."""

    def __init__(self, code: str, name: str = "") -> None:
        super().__init__(f"{code}: {name}" if name else code)
        self.code = code


@dataclass(frozen=True)
class Document:
    """A skill document: its name, its path relative to the skills folder and its header fields."""

    name: str
    path: str  # relative to the skills folder
    header: dict[str, str]
    body: str
    sha256: str


@dataclass(frozen=True)
class Bundle:
    """A loaded bundle of skills: the rules document, the skill documents and the enforced names."""

    rules: Document
    skills: tuple[Document, ...]
    enforced: tuple[str, ...] = field(default=())
    guidance: tuple[str, ...] = field(default=())


def _header(text: str, path: str) -> tuple[dict[str, str], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---" or "---" not in [line.strip() for line in lines[1:]]:
        raise SkillError("missing_header", path)
    end = [line.strip() for line in lines[1:]].index("---") + 1
    header: dict[str, str] = {}
    for line in lines[1:end]:
        key, sep, value = line.partition(":")
        if not sep or not key.strip():
            raise SkillError("bad_header", path)
        header[key.strip()] = value.strip()
    return header, "\n".join(lines[end + 1 :]).strip()


def _read(root: Path, rel: str) -> Document:
    raw = (root / rel).read_bytes()
    header, body = _header(raw.decode("utf-8"), rel)
    if "name" not in header or "version" not in header:
        raise SkillError("missing_field", rel)
    return Document(header["name"], rel, header, body, hashlib.sha256(raw).hexdigest())


def _manifest(root: Path) -> dict[str, str]:
    try:
        data = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SkillError("missing_manifest") from None
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict):
        raise SkillError("bad_manifest")
    return {str(k): str(v) for k, v in files.items()}


def _check_hashes(documents: dict[str, Document], listed: dict[str, str]) -> None:
    for rel, doc in documents.items():
        if doc.sha256 != listed[rel]:
            raise SkillError("hash_mismatch", rel)


def _header_ids(rule: Document, key: str) -> tuple[str, ...]:
    return tuple(x.strip() for x in rule.header.get(key, "").split(",") if x.strip())


def _check_enforced(enforced: tuple[str, ...]) -> None:
    for rule_id in enforced:
        if rule_id not in ENFORCEMENT:
            raise SkillError("unenforceable_rule", rule_id)


def _skill_documents(documents: dict[str, Document]) -> tuple[Document, ...]:
    skills = tuple(d for d in documents.values() if d.path.startswith("skills/"))
    for skill in skills:
        if "tool" not in skill.header:
            raise SkillError("skill_without_tool", skill.path)
    return skills


def load(root: Path | None = None) -> Bundle:
    """Load the skill bundle from a folder, defaulting to the bundled skills folder."""
    root = SKILLS_DIR if root is None else root
    listed = _manifest(root)
    on_disk = sorted(p.relative_to(root).as_posix() for p in root.rglob("*.md"))
    if sorted(listed) != on_disk:
        raise SkillError("manifest_mismatch")
    documents = {rel: _read(root, rel) for rel in on_disk}
    _check_hashes(documents, listed)
    rules = [d for d in documents.values() if d.path.startswith("rules/")]
    if len(rules) != 1:
        raise SkillError("one_rules_file_expected")
    rule = rules[0]
    enforced = _header_ids(rule, "enforced")
    guidance = _header_ids(rule, "guidance")
    _check_enforced(enforced)
    skills = _skill_documents(documents)
    return Bundle(rule, skills, enforced, guidance)


def rules_text(root: Path | None = None) -> str:
    """The answering rules as the model reads them: the rules file's body, verified against the manifest by load()."""
    return load(root).rules.body  # the folder is read at call time, so a replaced folder is the one checked


def write_manifest(root: Path | None = None) -> dict[str, str]:
    """Write the manifest of the skill files and return the file digests."""
    root = SKILLS_DIR if root is None else root
    files = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*.md"))}
    (root / MANIFEST).write_text(json.dumps({"files": files}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return files


if __name__ == "__main__":
    if "--write" in sys.argv:
        write_manifest()
    bundle = load()
    print(f"rules v{bundle.rules.header['version']}: enforced {len(bundle.enforced)}, guidance {len(bundle.guidance)}; skills {len(bundle.skills)}")
