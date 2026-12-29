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
    re.MULTILINE,
)
START, END = "<!-- counts:start -->", "<!-- counts:end -->"
EVIDENCE = re.compile(r"`(core/tests/[\w./-]+\.py)`")
CODE = re.compile(r"`(core/(?:src/atlas_core|tools)/[\w]+\.py)`")
IMPORT = re.compile(r"^\s*(?:from|import)\s+atlas_core\.(\w+)", re.MULTILINE)


def rows(text: str) -> list[dict]:
    found = []
    for m in ROW.finditer(text):
        rid, category, requirement, source, status, evidence, notes = m.groups()
        found.append(
            {
                "id": rid,
                "category": category.strip(),
                "requirement": requirement.strip(),
                "status": status.strip(),
                "source": source.strip(),
                "evidence": EVIDENCE.findall(evidence),
                "code": CODE.findall(evidence),
                "notes": notes,
            }
        )
    return found


ID_ROW = re.compile(r"^\|\s*[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+\s*\|")


def unparsed(text: str) -> list[str]:
    """Requirement rows ROW cannot read (a wrong number of cells); without this they silently drop out of every count."""
    return [
        f"{line.split('|')[1].strip()}: malformed row, not seven cells"
        for line in text.split("\n")
        if ID_ROW.match(line) and not ROW.match(line)
    ]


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
        for path in r["code"]:
            if not (ROOT / path).exists():
                out.append(f"{r['id']}: code file missing: {path}")
    return out


SHARED: set[str] = (
    set()
)  # no exemptions: every core module links to at least one requirement row (CLAUDE.md, absolute traceability)
DROPPED_PLATFORM: set[str] = (
    set()
)  # Mac-only modules were removed (MAC-DROP-01, MAC-DROP-02; 21 Dec 2026)
# Direct implementation links for entrypoint-driven tests which use a shared fixture
# or an HTTP route rather than importing the implementation directly.
EXPLICIT = {
    "LEARN-01": [
        "core/src/atlas_core/learning.py",
        "core/src/atlas_core/api.py",
        "core/src/atlas_core/app.py",
    ],
    "TRV-01": ["core/src/atlas_core/trip_compare.py"],
    "PRD-P02": [
        "core/src/atlas_core/api.py",
        "core/src/atlas_core/app.py",
        "core/src/atlas_core/service.py",
    ],
    "SCR-07": ["core/tools/atlas_core_setup.py"],
    "PRD-Q11": ["core/src/atlas_core/updater.py"],
    "UC-L30": [
        "core/src/atlas_core/updater.py",
        "core/src/atlas_core/api.py",
        "core/src/atlas_core/app.py",
    ],
    "SCR-05": [
        "core/src/atlas_core/packing.py",
        "core/src/atlas_core/records.py",
        "core/src/atlas_core/migration.py",
    ],
    "SKL-01": [
        "core/src/atlas_core/skill_calls.py",
        "core/src/atlas_core/skill_registry.py",
        "core/src/atlas_core/service.py",
    ],
    "UC-L21": [
        "core/src/atlas_core/wall_time.py",
        "core/src/atlas_core/service.py",
        "core/tools/atlas_calendar_web.py",
    ],
    "UC-026": ["core/tools/atlas_web.py", "core/tools/atlas_index.py"],
    "UC-065": [
        "core/src/atlas_core/meal_week.py",
        "core/src/atlas_core/household.py",
        "core/src/atlas_core/api.py",
        "core/src/atlas_core/app.py",
        "core/src/atlas_core/recordstore.py",
        "core/tools/atlas_core_link.py",
        "core/tools/atlas_week_web.py",
        "core/tools/atlas_web.py",
    ],
    "UC-066": [
        "core/src/atlas_core/household.py",
        "core/src/atlas_core/meal_week.py",
        "core/src/atlas_core/recordstore.py",
        "core/src/atlas_core/briefing.py",
        "core/src/atlas_core/api.py",
        "core/src/atlas_core/app.py",
        "core/tools/atlas_household_web.py",
        "core/tools/atlas_core_link.py",
        "core/tools/atlas_web.py",
    ],
    "SCR-03": ["core/src/atlas_core/meal_week.py", "core/tools/atlas_week_web.py"],
}
for _ident in ("UC-017", "SCR-04", "FIN-01", "FIN-04", "UC-L23", "PRD-Q10", "PRD-O02"):
    EXPLICIT[_ident] = ["core/src/atlas_core/finance_review.py"]
for _ident in ("UC-017", "SCR-04", "FIN-04", "UC-L23", "PRD-Q10", "PRD-O02"):
    EXPLICIT[_ident].append("core/tools/atlas_finance_review_web.py")
for _ident in ("UC-017", "SCR-04"):
    EXPLICIT[_ident] += [
        "core/src/atlas_core/api.py",
        "core/src/atlas_core/app.py",
        "core/src/atlas_core/documents.py",
        "core/src/atlas_core/recordstore.py",
        "core/tools/atlas_finance_web.py",
        "core/tools/atlas_core_link.py",
        "core/tools/atlas_web.py",
    ]
EXPLICIT["SCR-04"].append("core/src/atlas_core/finance_calc.py")
EXPLICIT.setdefault("DOC-04", []).extend(
    [
        "core/tools/atlas_source_web.py",
        "core/tools/atlas_chat_web.py",
    ]
)
EXPLICIT.setdefault("MAIL-03", []).extend(
    [
        "core/tools/atlas_mail_gmail_web.py",
        "core/tools/atlas_mail_web.py",
        "core/tools/atlas_web.py",
    ]
)
EXPLICIT.setdefault("MAIL-04", []).extend(
    [
        "core/tools/atlas_mail_gmail_web.py",
        "core/src/atlas_core/provider_mail_session.py",
    ]
)
EXPLICIT.setdefault("MAIL-06", []).extend(
    [
        "core/tools/atlas_mail_gmail_web.py",
    ]
)
EXPLICIT.setdefault("CON-01", []).extend(
    [
        "core/tools/atlas_connections_web.py",
        "core/src/atlas_core/connector_custody.py",
        "core/tools/atlas_core_link.py",
    ]
)
EXPLICIT.setdefault("UC-018", []).extend(
    [
        "core/src/atlas_core/health_history.py",
        "core/tools/atlas_health_history_web.py",
        "core/tools/atlas_health_dossier_web.py",
        "core/tools/atlas_health_web.py",
        "core/src/atlas_core/api.py",
    ]
)
EXPLICIT.setdefault("UC-051", []).extend(
    [
        "core/src/atlas_core/goals.py",
        "core/tools/atlas_goals_web.py",
        "core/src/atlas_core/memory.py",
        "core/tools/atlas_memory_web.py",
    ]
)
EXPLICIT.setdefault("CHAT-01", []).extend(
    [
        "core/src/atlas_core/app.py",
        "core/src/atlas_core/service.py",
        "core/tools/atlas_web.py",
        "core/tools/atlas_chat_web.py",
        "core/tools/atlas_source_web.py",
    ]
)
EXPLICIT.setdefault("UC-027", []).extend(
    [
        "core/tools/atlas_connections_web.py",
        "core/src/atlas_core/connector_custody.py",
    ]
)
EXPLICIT.setdefault("PRD-P05", []).extend(
    [
        "core/src/atlas_core/fact_proposals.py",
        "core/tools/atlas_memory_web.py",
        "core/tools/atlas_goals_web.py",
    ]
)
EXPLICIT.setdefault("SCR-03", []).extend(
    [
        "core/src/atlas_core/health_history.py",
        "core/tools/atlas_health_history_web.py",
        "core/tools/atlas_health_dossier_web.py",
    ]
)
EXPLICIT.setdefault("UC-059", []).extend(
    [
        "core/src/atlas_core/fact_proposals.py",
        "core/src/atlas_core/goals.py",
        "core/src/atlas_core/api.py",
        "core/src/atlas_core/memory.py",
        "core/tools/atlas_goals_web.py",
        "core/tools/atlas_chat_web.py",
        "core/tools/atlas_memory_web.py",
    ]
)
EXPLICIT.setdefault("DOC-02", []).extend(
    [
        "core/tools/atlas_attach_web.py",
        "core/tools/atlas_library_web.py",
        "core/tools/atlas_web.py",
        "core/tools/atlas_home_web.py",
        "core/tools/atlas_photos.py",
    ]
)
EXPLICIT.setdefault("DOC-04", []).extend(
    [
        "core/tools/atlas_attach_web.py",
        "core/tools/atlas_library_web.py",
        "core/src/atlas_core/documents.py",
    ]
)
EXPLICIT.setdefault("UC-048", []).extend(
    [
        "core/tools/atlas_attach_web.py",
        "core/tools/atlas_web.py",
        "core/tools/atlas_library_web.py",
    ]
)
EXPLICIT.setdefault("UC-007", []).extend(
    [
        "core/src/atlas_core/documents.py",
        "core/tools/atlas_attach_web.py",
        "core/tools/atlas_briefing_web.py",
    ]
)
EXPLICIT.setdefault("SCR-01", []).extend(
    [
        "core/tools/atlas_attach_web.py",
        "core/tools/atlas_home_web.py",
        "core/tools/atlas_web.py",
    ]
)
EXPLICIT.setdefault("UC-014", []).extend(
    [
        "core/src/atlas_core/briefing_inputs.py",
        "core/src/atlas_core/documents.py",
        "core/tools/atlas_attach_web.py",
        "core/tools/atlas_briefing_web.py",
    ]
)
EXPLICIT.setdefault("UC-029", []).extend(
    [
        "core/src/atlas_core/briefing_inputs.py",
        "core/src/atlas_core/documents.py",
        "core/tools/atlas_attach_web.py",
        "core/tools/atlas_briefing_web.py",
    ]
)

EXPLICIT.setdefault("CHAT-01", []).extend(
    [
        "core/tools/atlas_web.py",
        "core/src/atlas_core/chat_plan.py",
    ]
)
EXPLICIT.setdefault("SEC-06", []).extend(
    [
        "core/tools/atlas_photos.py",
        "core/tools/atlas_cache_box.py",
    ]
)
EXPLICIT.setdefault("PRD-4-06", []).extend(
    [
        "core/tools/atlas_home_web.py",
        "core/client/atlas_client.py",
        "core/src/atlas_core/app.py",
        "core/src/atlas_core/gate.py",
        "core/src/atlas_core/service.py",
        "core/src/atlas_core/intelligence.py",
    ]
)
EXPLICIT.setdefault("UC-L09", []).extend(
    [
        "core/tools/atlas_home_web.py",
        "core/client/atlas_client.py",
        "core/src/atlas_core/app.py",
        "core/src/atlas_core/gate.py",
        "core/src/atlas_core/service.py",
        "core/src/atlas_core/intelligence.py",
    ]
)
EXPLICIT.setdefault("UC-058", []).extend(
    [
        "core/src/atlas_core/goals.py",
        "core/tools/atlas_goals_web.py",
    ]
)


def code_for(test: str, include_shared: bool = False) -> set[str]:
    """Modules a test file imports from atlas_core (not SHARED unless include_shared) or from core/tools."""
    src = (ROOT / test).read_text()
    out: set[str] = set()
    skip = (set() if include_shared else SHARED) | DROPPED_PLATFORM
    for stmt in re.findall(
        r"^\s*from\s+atlas_core\s+import\s+\(?([^)\n]+(?:\n[^)\n]+)*?)\)?\s*$",
        src,
        re.MULTILINE,
    ):
        for name in re.split(r"[,\s]+", stmt.replace("\\\n", " ")):
            if (
                name.isidentifier()
                and name not in skip
                and (ROOT / "core/src/atlas_core" / f"{name}.py").exists()
            ):
                out.add(f"core/src/atlas_core/{name}.py")
    for name in re.findall(
        r"^\s*(?:from|import)\s+atlas_core\.(\w+)", src, re.MULTILINE
    ):
        if name not in skip and (ROOT / "core/src/atlas_core" / f"{name}.py").exists():
            out.add(f"core/src/atlas_core/{name}.py")
    for name in re.findall(r"^\s*(?:from|import)\s+(\w+)\b", src, re.MULTILINE):
        if (ROOT / "core/tools" / f"{name}.py").exists():
            out.add(f"core/tools/{name}.py")
    return out


def link(text: str) -> str:
    """Rewrite each row's Evidence cell so its code links are exactly what its tests import (idempotent)."""
    lines = text.split("\n")
    found = {r["id"]: r for r in rows(text.split("## Appendix A")[0])}
    for i, line in enumerate(lines):
        m = re.match(r"^\|\s*([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+)\s*\|", line)
        if not m or m.group(1) not in found or not found[m.group(1)]["evidence"]:
            continue
        r = found[m.group(1)]
        code = set(EXPLICIT.get(r["id"], []))
        for t in r["evidence"]:
            code |= code_for(t)
        if (
            not code
        ):  # nothing but shared plumbing: the shared module is the only real link
            for t in r["evidence"]:
                code |= code_for(t, include_shared=True)
        cells = line.split("|")
        base = re.sub(r"\s*;?\s*code:.*$", "", cells[6]).strip()
        cells[6] = (
            " "
            + base
            + (" code: " + ", ".join(f"`{c}`" for c in sorted(code)) if code else "")
            + " "
        )
        lines[i] = "|".join(cells)
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    if "--link" in argv:
        DOC.write_text(link(DOC.read_text()))
    text = DOC.read_text()
    found = rows(text.split("## Appendix A")[0])  # Appendix A is listed, not counted
    bad = problems(found) + unparsed(text.split("## Appendix A")[0])
    block = f"{START}\n{counts_block(found)}\n{END}"
    current = re.search(re.escape(START) + r".*?" + re.escape(END), text, re.DOTALL)
    if "--update" in argv:
        if bad:
            print("\n".join(bad))
            return 1
        if not current:  # never report success for a counts block that was not written
            print(
                "docs/REQUIREMENTS.md has no counts block: the counts:start and counts:end markers are missing."
            )
            return 1
        new = text.replace(current.group(0), block)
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
