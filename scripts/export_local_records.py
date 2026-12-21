"""Export the owner's Finance and Health records from the Core's encrypted stores to plain local JSON files. Run this on the owner's Mac.

From the repository root, with the Atlas environment set up (double-click scripts/start_atlas.command once first):
    .atlas-venv/bin/python3 scripts/export_local_records.py --data-dir "/path/to/your/data"

It writes <data>/plain-records/money.json and <data>/plain-records/health.json (owner-only permissions). It never changes or deletes the
encrypted stores. It refuses to overwrite an existing export unless --replace is given. The store keys come from the Mac Keychain, the same way
the Core reads them. Travel has no stored records: its comparison takes the values you type in and keeps nothing, so nothing is exported for it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core" / "src"))

from atlas_core.finance_calc import MONEY_DOMAIN  # noqa: E402
from atlas_core.health_calc import HEALTH_DOMAIN  # noqa: E402

OUT_NAMES = {MONEY_DOMAIN: "money.json", HEALTH_DOMAIN: "health.json"}


def _rows(source: Any) -> list[dict[str, Any]]:
    return [
        {
            "record_id": r.record_id,
            "domain": r.domain,
            "date": r.date,
            "title": r.title,
            "fields": dict(r.fields),
        }
        for r in sorted(source.records().values(), key=lambda r: (r.date, r.record_id))
    ]


def export(
    data_dir: Path, *, read_keys, open_stores, replace: bool = False
) -> dict[str, int]:
    """Write the plain exports. read_keys(data_dir) -> keys; open_stores(data_dir, keys) -> (records, closers). Both come from the Core on the Mac."""
    out = data_dir / "plain-records"
    targets = {domain: out / name for domain, name in OUT_NAMES.items()}
    if not replace and any(path.exists() for path in targets.values()):
        raise SystemExit(
            "An export already exists in plain-records. Run again with --replace to overwrite it."
        )
    keys = read_keys(data_dir)
    records, closers = open_stores(data_dir, keys)
    counts: dict[str, int] = {}
    try:
        out.mkdir(parents=True, exist_ok=True)
        for domain, path in targets.items():
            rows = _rows(records[domain][0])
            temporary = path.with_suffix(".json.tmp")
            descriptor = os.open(
                temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(rows, handle, ensure_ascii=False, indent=2)
            os.replace(temporary, path)
            counts[domain] = len(rows)
    finally:
        for close in closers:
            close()
    return counts


def _mac_keys(
    data_dir: Path,
) -> dict[str, str]:  # pragma: no cover - needs the owner's Mac and its Keychain
    from atlas_core.host import _read_installed_keys
    from atlas_core.macos import KeychainItems

    keys, _ = _read_installed_keys(KeychainItems(), data_dir, None)
    return keys


def _mac_stores(
    data_dir: Path, keys: dict[str, str]
):  # pragma: no cover - needs the owner's Mac
    from atlas_core.host import _restricted_stores

    return _restricted_stores(data_dir, keys)


def main() -> int:  # pragma: no cover - needs the owner's Mac
    parser = argparse.ArgumentParser(
        description="Export Finance and Health records to plain local files (owner's Mac only)."
    )
    parser.add_argument(
        "--data-dir", required=True, help="the Atlas data folder on this Mac"
    )
    parser.add_argument(
        "--replace", action="store_true", help="overwrite an earlier export"
    )
    options = parser.parse_args()
    counts = export(
        Path(options.data_dir).resolve(),
        read_keys=_mac_keys,
        open_stores=_mac_stores,
        replace=options.replace,
    )
    for domain, count in counts.items():
        print(f"{OUT_NAMES[domain]}: {count} records")
    print(
        "The encrypted stores were not changed. Exports are in plain-records/ (owner-only)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
