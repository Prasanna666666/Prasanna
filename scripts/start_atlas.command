#!/bin/bash
# Double-click this file in Finder to start the Atlas website.
# First time: it sets itself up in .atlas-venv (takes a few minutes; needs internet once).
# The first time it opens the website's Settings page, where you choose your documents folder (no typing in this window).
# The folder is remembered in ~/.atlas_docs_folder.
cd "$(dirname "$0")/.." || exit 1
echo "Atlas"
echo "-----"
# Update to the latest signed release first; otherwise start with the copy already here.
# core/tools/atlas_update.py checks the signature (~/.atlas_release_signers), compatibility and backup before the pull,
# and goes back to the previous version if the new one fails its check. Undo by hand: scripts/rollback_atlas.command.
# ATLAS_NO_UPDATE=1 skips the update (the tests set it, so running them never changes the checkout).
if [ -z "$ATLAS_NO_UPDATE" ] && git -C . rev-parse >/dev/null 2>&1 && [ -f core/tools/atlas_update.py ]; then
  UPDATER="$(mktemp -d)" && cp core/tools/atlas_update.py "$UPDATER/atlas_update.py" || UPDATER=""
  if [ -n "$UPDATER" ] && python3 -I "$UPDATER/atlas_update.py" prepare --git git --repo "$PWD" --core-data "$HOME/Library/Application Support/Atlas/Core"; then
    (eval "$(python3 -I "$UPDATER/atlas_update.py" git-env)"; git pull --ff-only --quiet 2>/dev/null || echo "Could not update (no network or no branch); starting with the copy on this computer.")
    python3 -I "$UPDATER/atlas_update.py" confirm --git git --repo "$PWD"
  fi
  if [ -n "$UPDATER" ]; then rm -rf "$UPDATER"; fi
fi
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
    # Apple's own python3 is too old for Atlas: the newest installed Python from 3.11 is used.
    PY=""
    for P in python3.13 python3.12 python3.11 python3.14 python3; do
      if command -v "$P" >/dev/null 2>&1 && "$P" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then PY="$P"; break; fi
    done
    PARTS="dev"  # on a Mac also: PDF, Calendar, Reminders and photo recognition, iPhone photos, and the local model runtime
    if [ "$(uname -s)" = "Darwin" ]; then PARTS="dev,pdf,macos,heic"; if [ "$(uname -m)" = "arm64" ]; then PARTS="$PARTS,mlx"; fi; fi
    if [ -z "$PY" ] || ! "$PY" -m venv "$STAGE"; then echo "Python 3.11 or newer is needed. Install it from python.org, then double-click this file again."; read -r -p "Press Return to close."; exit 1; fi
    if ! "$STAGE/bin/python3" -m pip install --quiet -e "./kit[secure]" -e "./core[$PARTS]"; then
      echo "Set-up did not finish (check your internet connection). Nothing was switched over."; read -r -p "Press Return to close."; exit 1
    fi
    touch "$STAGE/.atlas-owned" && mv "$STAGE" "$ENV"
    echo "Set-up finished."
  fi
fi
# The folders are set on the website's Folders page (no typing in Terminal). Until they are set, the
# documents folder is "~/Atlas Documents" (never ~/Atlas: a Mac takes that for ~/atlas, the program itself; created, empty) and the site opens the Folders page first.
SAVED="$HOME/.atlas_docs_folder"
FIRST_RUN=""
if [ -f "$SAVED" ]; then
  DOCS="$(cat "$SAVED")"
else
  DOCS="$HOME/Atlas Documents"
  mkdir -p "$DOCS"
  FIRST_RUN="--setup"
fi
PHOTOS_SAVED="$HOME/.atlas_photos_folder"
PHOTOS=""
if [ -f "$PHOTOS_SAVED" ]; then PHOTOS="$(cat "$PHOTOS_SAVED")"; fi
PHOTO_ARGS=()
if [ -n "$PHOTOS" ]; then PHOTO_ARGS=(--photos "$PHOTOS"); echo "Using photo folder: $PHOTOS"; fi
echo "Using folder: $DOCS"
echo "Starting Atlas. Open the link it prints once. Close this window to stop."
RECORDS_ARGS=()
if [ -n "$ATLAS_RECORDS_DIR" ]; then RECORDS_ARGS=(--records "$ATLAS_RECORDS_DIR"); fi
CORE_DATA="$HOME/Library/Application Support/Atlas/Core"
# The Core starts in the background before the website, and the website links to it without a second command.
# Idempotent: nothing starts when a Core socket is already here. The first run has no enrolled owner yet, so the website's own
# set-up (core/tools/atlas_core_setup.py) starts and enrols the Core; later runs start it here and wait until its socket is up.
CORE_SOCKET="$CORE_DATA/core.sock"
CORE_PID=""
trap '[ -n "$CORE_PID" ] && kill "$CORE_PID" 2>/dev/null' EXIT
if [ ! -S "$CORE_SOCKET" ] && [ -f "$CORE_DATA/website.enrolled" ]; then
  GMAIL_ARGS=()
  if [ -n "$ATLAS_GMAIL_DESKTOP_CLIENT" ]; then GMAIL_ARGS=(--gmail-desktop-client "$ATLAS_GMAIL_DESKTOP_CLIENT"); fi
  mkdir -p "$CORE_DATA"
  "$ENV/bin/python3" apps/host/run_core.py --data-dir "$CORE_DATA" --wait-seconds 0 -- \
    --documents-source "documents=$DOCS" --photos-source "photos=${PHOTOS:-$DOCS}" "${GMAIL_ARGS[@]}" \
    >"$CORE_DATA/core.log" 2>&1 </dev/null &
  CORE_PID=$!
  for _ in $(seq 1 60); do
    if [ -S "$CORE_SOCKET" ]; then echo "Core is running."; break; fi
    if ! kill -0 "$CORE_PID" 2>/dev/null; then echo "The Core did not start; the website runs without it."; CORE_PID=""; break; fi
    sleep 1
  done
fi
"$ENV/bin/python3" core/tools/atlas_core_setup.py --core-data "$CORE_DATA" -- --docs "$DOCS" "${PHOTO_ARGS[@]}" "${RECORDS_ARGS[@]}" $([ -n "$ATLAS_NO_BROWSER" ] || echo --open) $FIRST_RUN
