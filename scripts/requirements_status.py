"""Counts for docs/REQUIREMENTS.md, the one requirements source of truth.

Reads the requirement rows, checks every cited evidence file exists, and writes the counts block.
`--update` rewrites the block; without it the script only checks it (exit 1 when stale or a cited file is missing).
`--verify` also runs every Built row's evidence files with pytest (slow): a Built row whose tests fail is reported.
"""

from __future__ import annotations

import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "REQUIREMENTS.md"
STATUSES = ["Built", "Partly built", "Not built", "Blocked", "Dropped"]
ROW = re.compile(
    r"^\|\s*([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]*?)\s*\|\s*([^|]*?)\s*\|\s*$",
    re.M,
)
START, END = "<!-- counts:start -->", "<!-- counts:end -->"
EVIDENCE = re.compile(r"`(core/tests/[\w./-]+\.py)`")


def rows(text: str) -> list[dict]:
    found = []
    for m in ROW.finditer(text):
        rid, category, requirement, source, status, evidence, notes = m.groups()
        found.append(
            {
                "id": rid,
                "category": category.strip(),
                "status": status.strip(),
                "source": source.strip(),
                "evidence": EVIDENCE.findall(evidence),
                "notes": notes,
            }
        )
    return found


def counts_block(found: list[dict]) -> str:
    categories = sorted({r["category"] for r in found})
    lines = [
        "| Category | Requirements | " + " | ".join(STATUSES) + " |",
        "|---|---:|" + "---:|" * len(STATUSES),
    ]
    total = Counter()
    for cat in categories:
        mine = [r for r in found if r["category"] == cat]
        by = Counter(r["status"] for r in mine)
        total.update(by)
        lines.append(
            f"| {cat} | {len(mine)} | "
            + " | ".join(str(by.get(s, 0)) for s in STATUSES)
            + " |"
        )
    lines.append(
        f"| **All** | **{len(found)}** | "
        + " | ".join(f"**{total.get(s, 0)}**" for s in STATUSES)
        + " |"
    )
    counted = len(found) - total.get("Dropped", 0)
    lines.append("")
    lines.append(
        f"In scope (excluding Dropped): **{counted}**. Built: **{total.get('Built', 0)}** of {counted}."
    )
    return "\n".join(lines)


def problems(found: list[dict]) -> list[str]:
    out = []
    ids = [r["id"] for r in found]
    out += [f"duplicate id {i}" for i in sorted({i for i in ids if ids.count(i) > 1})]
    for r in found:
        if r["status"] not in STATUSES:
            out.append(f"{r['id']}: unknown status {r['status']!r}")
        if r["status"] in ("Built", "Partly built") and not r["evidence"]:
            out.append(f"{r['id']}: {r['status']} without evidence")
        for path in r["evidence"]:
            if not (ROOT / path).exists():
                out.append(f"{r['id']}: evidence file missing: {path}")
    return out


def main(argv: list[str]) -> int:
    text = DOC.read_text()
    found = rows(text.split("## Appendix A")[0])  # Appendix A is listed, not counted
    bad = problems(found)
    block = f"{START}\n{counts_block(found)}\n{END}"
    current = re.search(re.escape(START) + r".*?" + re.escape(END), text, re.S)
    if "--update" in argv:
        if bad:
            print("\n".join(bad))
            return 1
        new = text.replace(current.group(0), block) if current else text
        DOC.write_text(new)
        print(counts_block(found))
        return 0
    if "--verify" in argv:
        files = sorted(
            {p for r in found if r["status"] == "Built" for p in r["evidence"]}
        )
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                *[f.removeprefix("core/") for f in files],
            ],
            cwd=ROOT / "core",
            check=False,
        )
        if result.returncode:
            print("Built rows with failing evidence")
            return 1
    if bad:
        print("\n".join(bad))
        return 1
    if not current or current.group(0) != block:
        print(
            "docs/REQUIREMENTS.md counts are stale: run python3 scripts/requirements_status.py --update"
        )
        return 1
    print(counts_block(found))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
