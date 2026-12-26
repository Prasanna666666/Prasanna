"""Export the owner's Finance and Health records from the Core's encrypted stores to sealed local files for the website. Run this on the owner's Mac.

From the repository root, with the Atlas environment set up (double-click scripts/start_atlas.command once first):
    .atlas-venv/bin/python3 scripts/export_local_records.py --data-dir "/path/to/your/data"

It writes <data>/plain-records/money.json and <data>/plain-records/health.json (owner-only permissions; the folder keeps its earlier name).
Each file is sealed with AES-256-GCM under the website's Keychain key (the one that seals the website cache), so no record text is written in
clear. Without that key nothing is written. On every run, an earlier plain copy in plain-records is sealed in place first (also when the run is refused for an existing export), and each one is named in the output. It never changes or deletes the encrypted stores. It refuses to overwrite an existing export unless --replace is given. The store keys come from the Mac Keychain, the same way
the Core reads them. Travel has no stored records: its comparison takes the values you type in and keeps nothing, so nothing is exported for it.
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core" / "src"))
sys.path.insert(0, str(ROOT / "core" / "tools"))

import atlas_cache_box  # noqa: E402  (sys.path set above)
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


def _private_folder(out: Path) -> None:
    """Create the export folder, or refuse one that is a link or is not ours (a symlink must never redirect the records)."""
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    status = os.lstat(out)
    if not stat.S_ISDIR(status.st_mode) or status.st_uid != os.getuid():
        raise SystemExit(
            "plain-records must be a folder you own, not a link or someone else's folder."
        )
    os.chmod(out, 0o700)


def _write_private(
    out: Path, path: Path, rows: list[dict[str, Any]], *, replace: bool
) -> int:
    """Write one sealed export through a new, exclusively created, owner-only temporary file, then move it into place. Nothing existing is written through."""
    descriptor, temporary = tempfile.mkstemp(
        dir=out, prefix=path.stem + ".", suffix=".tmp"
    )
    try:
        os.fchmod(descriptor, 0o600)
        sealed = atlas_cache_box.seal(path.name, json.dumps(rows).encode())
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(sealed)
            handle.flush()
            os.fsync(handle.fileno())
        if replace:
            os.replace(temporary, path)
        else:
            # Atomic publish that never overwrites: link fails with FileExistsError if the destination appeared after the check.
            os.link(temporary, path)
            os.unlink(temporary)
    except FileExistsError:
        with suppress(OSError):
            os.unlink(temporary)
        raise SystemExit(
            "An export appeared in plain-records while this ran. Nothing was overwritten; run again with --replace to overwrite it."
        ) from None
    except BaseException:
        with suppress(OSError):
            os.unlink(temporary)
        raise
    return len(rows)


def _sealed_envelope(value: Any) -> bool:
    return isinstance(value, dict) and set(value) == {"v", "nonce", "ct"}


def _seal_earlier_copies(
    out: Path, targets: dict[str, Path], report: list[str]
) -> None:
    """PRD-O02: a plain copy left by an earlier export is sealed in place on every run, with or without --replace, so it never stays in clear
    in a folder the website is not started with. Only the owner's own regular files are touched; a link, or a file that is not JSON, is left as it is and named in the report."""
    for path in targets.values():
        if not path.exists() and not path.is_symlink():
            continue
        if path.is_symlink():
            report.append(f"{path.name}: a link, left as it is")
            continue
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            report.append(f"{path.name}: not a readable export, left as it is")
            continue
        if _sealed_envelope(value):
            continue
        atlas_cache_box.save_json(path, path.name, value)
        report.append(f"{path.name}: earlier plain copy sealed in place")


def export(
    data_dir: Path,
    *,
    read_keys,
    open_stores,
    replace: bool = False,
    report: list[str] | None = None,
) -> dict[str, int]:
    """Write the sealed exports. The website key must be active first (atlas_cache_box.activate). read_keys(data_dir) -> keys; open_stores(data_dir, keys) -> (records, closers). Both come from the Core on the Mac.
    report, when given, collects one line per earlier plain copy that was sealed in place (also when the run is then refused)."""
    if (
        atlas_cache_box.locked()
    ):  # refused before any store is opened: records are never written in clear
        raise SystemExit(
            "The website's Keychain key is not available, so nothing was exported."
        )
    out = data_dir / "plain-records"
    targets = {domain: out / name for domain, name in OUT_NAMES.items()}
    lines: list[str] = report if report is not None else []
    if out.is_dir() and not out.is_symlink():
        _private_folder(out)
        _seal_earlier_copies(out, targets, lines)
    if not replace and any(path.exists() for path in targets.values()):
        raise SystemExit(
            "An export already exists in plain-records. Run again with --replace to overwrite it."
        )
    keys = read_keys(data_dir)
    records, closers = open_stores(data_dir, keys)
    counts: dict[str, int] = {}
    try:
        _private_folder(out)
        for domain, path in targets.items():
            counts[domain] = _write_private(
                out, path, _rows(records[domain][0]), replace=replace
            )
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
        description="Export Finance and Health records to sealed local files (owner's Mac only)."
    )
    parser.add_argument(
        "--data-dir", required=True, help="the Atlas data folder on this Mac"
    )
    parser.add_argument(
        "--replace", action="store_true", help="overwrite an earlier export"
    )
    options = parser.parse_args()
    atlas_cache_box.activate(atlas_cache_box.key_from_keychain())
    report: list[str] = []
    try:
        counts = export(
            Path(options.data_dir).resolve(),
            read_keys=_mac_keys,
            open_stores=_mac_stores,
            replace=options.replace,
            report=report,
        )
    except SystemExit:
        for (
            line
        ) in report:  # earlier plain copies are sealed even when this run is refused
            print(line)
        raise
    for line in report:
        print(line)
    for domain, count in counts.items():
        print(f"{OUT_NAMES[domain]}: {count} records")
    print(
        "The encrypted stores were not changed. Sealed exports are in plain-records/ (owner-only)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
