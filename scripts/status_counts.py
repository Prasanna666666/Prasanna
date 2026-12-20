"""Regenerate core/docs/STATUS.md: the simple count table (requirements, designs, tests, features, latest commit).

Run after every commit:  python3 scripts/status_counts.py
Test pass/fail for the website modules is run here (about 10 s). The full core suite is not run here; its last
recorded result is read from core/docs/FULL_SUITE_LAST.txt, which must be written by running the full suite.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "core"
WEBSITE_TESTS = [
    "tests/test_atlas_photos.py",
    "tests/test_atlas_photos_page.py",
    "tests/test_atlas_query.py",
    "tests/test_atlas_index.py",
    "tests/test_atlas_search.py",
    "tests/test_web.py",
    "tests/test_web_forms.py",
]
# Website features, one line each. Update this list when a feature is added or removed.
FEATURES = [
    "Document search (all words on one line, size and type limits)",
    "Document upload (.txt, .md, .pdf, .docx; 20 MB limit)",
    "Sign-in link and local-only server (127.0.0.1)",
    "Photo search by file name",
    "Photo filter by date",
    "Photo filter by file type",
    "Photo place from GPS (nearest city)",
    "Words written inside pictures (OCR)",
    "Visual guess (ranked, CLIP)",
    "Duplicate photos (same bytes)",
    "Events (same day and place)",
    "Albums by folder",
    "Owner labels and label filter",
    "Photo library: full scan with progress and stop",
    "Library summary (counts, years, types, places)",
    "Proposed albums (proposals only)",
    "Query language (AND, OR, groups, -exclude, phrases, word*)",
    "Mail search on the website: words, sort, date, sender and attachment filters",
    "Mail drafts (encrypted, kept inside Atlas)",
    "Mail review and approved send (each send once, exact message shown)",
]


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False).stdout.strip()


def register() -> tuple[int, int]:
    data = json.loads((CORE / "docs/acceptance_register.json").read_text(encoding="utf-8"))
    criteria = data["criteria"]
    return len(criteria), sum(1 for c in criteria if c.get("scope") == "in")


def design_sections() -> int:
    return sum(1 for line in (ROOT / "docs/genesis/UI_UX_SPECIFICATION.md").read_text(encoding="utf-8").splitlines() if line.startswith("## "))


def test_functions() -> int:
    return sum(len(re.findall(r"^def test_", p.read_text(encoding="utf-8"), re.MULTILINE)) for p in (CORE / "tests").glob("*.py"))


def website_results() -> tuple[int, int, int]:
    out = subprocess.run(
        ["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "addopts=", *WEBSITE_TESTS],
        cwd=CORE, capture_output=True, text=True, check=False,
        env={"PYTHONPATH": str(CORE / "tools"), "PATH": "/usr/local/bin:/usr/bin:/bin"},
    ).stdout
    summary = out.strip().splitlines()[-1] if out.strip() else ""
    passed = int(m.group(1)) if (m := re.search(r"(\d+) passed", summary)) else 0
    failed = int(m.group(1)) if (m := re.search(r"(\d+) failed", summary)) else 0
    skipped = int(m.group(1)) if (m := re.search(r"(\d+) skipped", summary)) else 0
    return passed, failed, skipped


def full_suite_last() -> str:
    path = CORE / "docs/FULL_SUITE_LAST.txt"
    return path.read_text(encoding="utf-8").strip() if path.exists() else "not recorded yet"


def main() -> None:
    criteria_total, criteria_in = register()
    passed, failed, skipped = website_results()
    lines = [
        "# Status counts",
        "",
        "These counts describe the tree this file is committed in (every change up to and including this commit).",
        "Regenerate with `python3 scripts/status_counts.py` before each commit. Commit history: `git log -- core/docs/STATUS.md`.",
        "",
        "| Count | Number | Note |",
        "|---|---:|---|",
        f"| Requirements (register criteria) | {criteria_total} | {criteria_in} in scope |",
        f"| Designs (UI spec sections) | {design_sections()} | `docs/genesis/UI_UX_SPECIFICATION.md` |",
        f"| Tests (test functions, whole core) | {test_functions()} | counted, not run |",
        f"| Tests run: website modules | {passed + failed + skipped} | {passed} pass, {failed} fail, {skipped} skip (run now) |",
        f"| Tests run: full core suite | — | {full_suite_last()} |",
        f"| Features (website) | {len(FEATURES)} | listed below |",
        "",
        "Website features:",
        *[f"{i}. {feature}" for i, feature in enumerate(FEATURES, 1)],
        "",
    ]
    (CORE / "docs/STATUS.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:12]))


if __name__ == "__main__":
    main()
