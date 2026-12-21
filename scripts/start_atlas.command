#!/bin/bash
# Double-click this file in Finder to start the Atlas website.
# First time: it sets itself up (takes a few minutes; needs internet once).
# The first time it also asks for your documents folder: drag the folder into the window and press Return.
# The folder is remembered in ~/.atlas_docs_folder; delete that file to choose another one.
cd "$(dirname "$0")/.." || exit 1
echo "Atlas"
echo "-----"
# Update to the latest code first; if there is no network, start with the copy already here.
# ATLAS_NO_UPDATE=1 skips the update (the tests set it, so running them never changes the checkout).
if [ -z "$ATLAS_NO_UPDATE" ] && git -C . rev-parse >/dev/null 2>&1; then git pull --ff-only --quiet 2>/dev/null || echo "Could not update (no network or no branch); starting with the copy on this computer."; fi
# One-time set-up: a private Python environment in .venv with Atlas's packages.
# ATLAS_NO_SETUP=1 skips the set-up (the tests set it, so running them never installs anything).
if [ -z "$ATLAS_NO_SETUP" ] && { [ ! -x ".venv/bin/python3" ] || ! .venv/bin/python3 -c "import atlas_core, kit" >/dev/null 2>&1; }; then
  echo "Setting up Atlas for the first time. This takes a few minutes..."
  rm -rf .venv
  if ! python3 -m venv .venv; then echo "Python 3 is needed. Install it from python.org, then double-click this file again."; read -r -p "Press Return to close."; exit 1; fi
  if ! .venv/bin/pip install --quiet -e ./kit[secure] -e "./core[dev]"; then echo "Set-up did not finish (check your internet connection)."; read -r -p "Press Return to close."; exit 1; fi
  echo "Set-up finished."
fi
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
echo "Starting Atlas. Open the link it prints once. Close this window to stop."
.venv/bin/python3 core/tools/atlas_web.py --docs "$DOCS"
