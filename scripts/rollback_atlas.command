#!/bin/bash
# Double-click to go back to the version before the last update. Close Atlas first.
cd "$(dirname "$0")/.." || exit 1
python3 -I core/tools/atlas_update.py rollback --git git --repo "$PWD"
read -r -p "Press Return to close."
