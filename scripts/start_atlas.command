#!/bin/bash
# Double-click this file in Finder to start the Atlas website.
# The first time, drag your documents or photo folder into the window and press Return.
# The folder is remembered in ~/.atlas_docs_folder; delete that file to choose another one.
cd "$(dirname "$0")/.." || exit 1
SAVED="$HOME/.atlas_docs_folder"
if [ -f "$SAVED" ]; then
  DOCS="$(cat "$SAVED")"
else
  read -r -p "Drag your documents or photo folder here, then press Return: " DOCS
  DOCS="${DOCS%\"}"; DOCS="${DOCS#\"}"; DOCS="${DOCS%"${DOCS##*[! ]}"}"; DOCS="${DOCS#"${DOCS%%[! ]*}"}"
  if [ -z "$DOCS" ]; then echo "No folder given."; read -r -p "Press Return to close."; exit 1; fi
  printf '%s' "$DOCS" > "$SAVED"
fi
echo "Using folder: $DOCS"
python3 core/tools/atlas_web.py --docs "$DOCS"
