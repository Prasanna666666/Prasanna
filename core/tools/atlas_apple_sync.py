"""Copy the owner's Apple Reminders and Notes into the documents folder (Apple/), read-only, so the documents index can find them.

Usage: python tools/atlas_apple_sync.py /path/to/documents
Run it on the Mac, as the owner, and approve the Reminders and Notes prompts when macOS asks. Elsewhere each source reports why it is
unavailable and nothing is written."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from atlas_core import apple_sources


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("documents", type=Path, help="the documents folder the Core indexes")
    args = parser.parse_args(argv)
    if not args.documents.is_dir():
        print(json.dumps({"error": "documents_folder_missing"}))
        return 2
    report = apple_sources.export(args.documents, apple_sources.EventKitReminders(), apple_sources.AppleScriptNotes())
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
