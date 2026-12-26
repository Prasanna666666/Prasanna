#!/usr/bin/env python3
"""Convert a local Cricsheet JSON ZIP to Atlas's bounded no-network Test result snapshot."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument(
        "output",
        type=Path,
        help="Local output, normally the Atlas data directory's cricket-results.json",
    )
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core/src"))
    from atlas_core.cricket_import import export_snapshot
    from atlas_core.errors import CoreError

    try:
        summary = export_snapshot(args.archive, args.output)
    except CoreError:
        print(
            "No usable snapshot was created. Choose a valid Cricsheet JSON archive and a new output file.",
            file=sys.stderr,
        )
        return 2
    print(
        f"Converted {summary['matches']} Test match records. Coverage is limited to this archive."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
