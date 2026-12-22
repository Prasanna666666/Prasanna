#!/bin/bash
# Double-click this file in Finder to start the Atlas website.
# First time: it sets itself up in .atlas-venv (takes a few minutes; needs internet once).
# The first time it also asks for your documents folder: drag the folder into the window and press Return.
# The folder is remembered in ~/.atlas_docs_folder; delete that file to choose another one.
cd "$(dirname "$0")/.." || exit 1
echo "Atlas"
echo "-----"
# Update to the latest code first; if there is no network, start with the copy already here.
# ATLAS_NO_UPDATE=1 skips the update (the tests set it, so running them never changes the checkout).
if [ -z "$ATLAS_NO_UPDATE" ] && git -C . rev-parse >/dev/null 2>&1; then git pull --ff-only --quiet 2>/dev/null || echo "Could not update (no network or no branch); starting with the copy on this computer."; fi
# One-time set-up: a private Python environment with Atlas's packages (see below).
# ATLAS_NO_SETUP=1 skips the set-up (the tests set it, so running them never installs anything).
# The set-up lives in .atlas-venv, a folder this launcher creates and marks with .atlas-owned.
# It never deletes anything: an unmarked folder stops the launcher, and a broken one is moved aside.
ENV=".atlas-venv"
MARK="$ENV/.atlas-owned"
if [ -z "$ATLAS_NO_SETUP" ]; then
  if [ -e "$ENV" ] && [ ! -f "$MARK" ]; then
    echo "The folder $ENV is not Atlas's, so it was left alone. Rename or move it, then double-click this file again."
    read -r -p "Press Return to close."; exit 1
  fi
  if [ ! -x "$ENV/bin/python3" ] || ! "$ENV/bin/python3" -c "import atlas_core, kit" >/dev/null 2>&1; then
    if [ -e "$ENV" ]; then
      BROKEN="$ENV.broken-$(date +%Y%m%d%H%M%S)"
      mv "$ENV" "$BROKEN" && echo "The earlier set-up was incomplete; it was moved to $BROKEN and kept."
    fi
    echo "Setting up Atlas for the first time. This takes a few minutes..."
    STAGE="$ENV.new-$$"
    if [ -e "$STAGE" ]; then echo "Could not set up: $STAGE already exists."; read -r -p "Press Return to close."; exit 1; fi
    if ! python3 -m venv "$STAGE"; then echo "Python 3 is needed. Install it from python.org, then double-click this file again."; read -r -p "Press Return to close."; exit 1; fi
    if ! "$STAGE/bin/pip" install --quiet -e ./kit[secure] -e "./core[dev]"; then
      echo "Set-up did not finish (check your internet connection). Nothing was switched over."; read -r -p "Press Return to close."; exit 1
    fi
    touch "$STAGE/.atlas-owned" && mv "$STAGE" "$ENV"
    echo "Set-up finished."
  fi
fi
# Pick a folder with the normal Mac window (no typing or pasting). Prints the path; empty when cancelled.
pick_folder() {
  osascript -e "POSIX path of (choose folder with prompt \"$1\")" 2>/dev/null | sed 's:/$::'
}
SAVED="$HOME/.atlas_docs_folder"
if [ -f "$SAVED" ]; then
  DOCS="$(cat "$SAVED")"
else
  DOCS="$(pick_folder "Choose the folder with your statements, reports and documents for Atlas")"
  if [ -z "$DOCS" ]; then echo "No documents folder chosen. Double-click this file again to choose one."; read -r -p "Press Return to close."; exit 1; fi
  printf '%s' "$DOCS" > "$SAVED"
fi
PHOTOS_SAVED="$HOME/.atlas_photos_folder"
if [ -f "$PHOTOS_SAVED" ]; then
  PHOTOS="$(cat "$PHOTOS_SAVED")"
else
  PHOTOS="$(pick_folder "Choose the folder with your photos (it can be on an external drive). Cancel to use the documents folder.")"
  printf '%s' "$PHOTOS" > "$PHOTOS_SAVED"  # an empty file means: use the documents folder for photos
fi
PHOTO_ARGS=()
if [ -n "$PHOTOS" ]; then PHOTO_ARGS=(--photos "$PHOTOS"); echo "Using photo folder: $PHOTOS"; fi
echo "Using folder: $DOCS"
echo "Starting Atlas. Open the link it prints once. Close this window to stop."
RECORDS_ARG=""
if [ -n "$ATLAS_RECORDS_DIR" ]; then RECORDS_ARG="--records $ATLAS_RECORDS_DIR"; fi
CORE_DATA="$HOME/Library/Application Support/Atlas/Core"
"$ENV/bin/python3" core/tools/atlas_core_setup.py --core-data "$CORE_DATA" -- --docs "$DOCS" "${PHOTO_ARGS[@]}" $RECORDS_ARG --open
