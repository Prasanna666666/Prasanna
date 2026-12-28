#!/bin/bash
# Sets up Atlas on a Mac from nothing. Paste this one line in Terminal (it is also the way to update Atlas later):
#   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Prasanna666666/Prasanna/ui4-website-app/scripts/setup_mac.sh)"
# It can be run again at any time: a finished step is skipped, and no answer or file of yours is removed.
# ATLAS_SETUP_QUIET=1 asks nothing (the hosted test uses it).
set -u
REPO="https://github.com/Prasanna666666/Prasanna.git"
BRANCH="${ATLAS_BRANCH:-ui4-website-app}"
HOME_DIR="$HOME/atlas"
DATA="$HOME/Library/Application Support/Atlas/Core"
PYTHON_PKG="https://www.python.org/ftp/python/3.13.9/python-3.13.9-macos11.pkg"
QUIET="${ATLAS_SETUP_QUIET:-}"
step() { echo; echo "== $1"; }
stop() { echo; echo "Stopped: $1"; exit 1; }
good_python() { for P in python3.13 python3.12 python3.11 python3.14 /usr/local/bin/python3.13; do command -v "$P" >/dev/null 2>&1 && "$P" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null && { command -v "$P"; return 0; }; done; return 1; }
pick_folder() { osascript -e "POSIX path of (choose folder with prompt \"$1\")" 2>/dev/null | sed 's:/*$::'; }
core_up() { "$ENV/bin/python3" -c 'import socket,sys; s=socket.socket(socket.AF_UNIX); s.settimeout(1); s.connect(sys.argv[1])' "$DATA/core.sock" 2>/dev/null; }

step "1 of 10: checking this Mac"
[ "$(uname -s)" = "Darwin" ] || stop "this is not a Mac."
[ "$(uname -m)" = "arm64" ] || stop "Atlas needs a Mac with an Apple chip (M1 or newer)."
[ "$(sw_vers -productVersion | cut -d. -f1)" -ge 14 ] || stop "update macOS to version 14 or newer first."
echo "This Mac is fine."

step "2 of 10: Apple's command line tools"
if ! xcode-select -p >/dev/null 2>&1; then
  xcode-select --install 2>/dev/null
  echo "Click Install in the window that opened. This waits until it is done."
  until xcode-select -p >/dev/null 2>&1; do sleep 5; done
fi
echo "Ready."

step "3 of 10: Python"
if ! good_python >/dev/null; then
  PKG="$(mktemp -d)/python.pkg"
  curl -fL --progress-bar "$PYTHON_PKG" -o "$PKG" || stop "Python could not be downloaded. Check the internet and try again."
  pkgutil --check-signature "$PKG" 2>/dev/null | grep -q "Python Software Foundation" || stop "the Python download is not signed by its makers."
  open "$PKG"
  echo "Click through the Python installer. This waits until it is done."
  until good_python >/dev/null; do sleep 5; done
  sleep 5
fi
CERTS="$(ls -d /Applications/Python\ 3.1*/Install\ Certificates.command 2>/dev/null | tail -1)"
if [ -n "$CERTS" ]; then /bin/bash "$CERTS" >/dev/null 2>&1 || true; fi  # without it this Python cannot open secure websites
echo "Ready."

step "4 of 10: Atlas"
if [ -d "$HOME_DIR/.git" ]; then
  git -C "$HOME_DIR" fetch --quiet origin "$BRANCH" || stop "Atlas could not be updated. Check the internet and try again."
  git -C "$HOME_DIR" checkout --quiet "$BRANCH" 2>/dev/null || git -C "$HOME_DIR" checkout --quiet -b "$BRANCH" FETCH_HEAD || stop "files in $HOME_DIR were changed by hand. Rename that folder and run this again."
  git -C "$HOME_DIR" merge --quiet --ff-only FETCH_HEAD || stop "files in $HOME_DIR were changed by hand. Rename that folder and run this again."
elif [ -e "$HOME_DIR" ]; then
  stop "$HOME_DIR already exists and is something else. Rename it and run this again."
else
  git clone --quiet --branch "$BRANCH" "$REPO" "$HOME_DIR" || stop "Atlas could not be downloaded. Check the internet and try again."
fi
cd "$HOME_DIR" || stop "cannot open $HOME_DIR."
ENV=".atlas-venv"
if [ -e "$ENV" ] && [ ! -f "$ENV/.atlas-owned" ]; then stop "$HOME_DIR/$ENV is not Atlas's. Rename it and run this again."; fi
if [ ! -x "$ENV/bin/python3" ]; then "$(good_python)" -m venv "$ENV" && touch "$ENV/.atlas-owned" || stop "the Python set-up did not finish."; fi
echo "Installing its parts. This takes some minutes."
"$ENV/bin/pip" install --quiet --disable-pip-version-check -e "./kit[secure]" -e "./core[dev,pdf,macos,heic,mlx]" || stop "the parts could not be installed. Check the internet and try again."
echo "Atlas is in $HOME_DIR."

step "5 of 10: your folders and your city"
if [ -z "$QUIET" ]; then
  if [ ! -s "$HOME/.atlas_docs_folder" ]; then F="$(pick_folder 'Choose your documents folder')"; [ -n "$F" ] && printf '%s\n' "$F" > "$HOME/.atlas_docs_folder"; fi
  if [ ! -s "$HOME/.atlas_photos_folder" ]; then F="$(pick_folder 'Choose your photos folder (it can be on a drive)')"; [ -n "$F" ] && printf '%s\n' "$F" > "$HOME/.atlas_photos_folder"; fi
fi
# A Mac does not tell ~/Atlas from ~/atlas, so the program's own folder is never taken for the owner's documents.
if [ ! -s "$HOME/.atlas_docs_folder" ] || [ "$(cat "$HOME/.atlas_docs_folder")" -ef "$HOME_DIR" ]; then mkdir -p "$HOME/Atlas Documents"; printf '%s\n' "$HOME/Atlas Documents" > "$HOME/.atlas_docs_folder"; fi
mkdir -p "$DATA" && chmod 700 "$DATA"
if [ -z "$QUIET" ] && [ ! -e "$DATA/weather.json" ]; then
  CITY="$(osascript -e 'text returned of (display dialog "Your city, for the weather:" default answer "" buttons {"Skip", "Save"} default button "Save" cancel button "Skip")' 2>/dev/null)"
  if [ -n "$CITY" ]; then (umask 077; "$ENV/bin/python3" -c 'import json,sys; print(json.dumps({"location": sys.argv[1]}))' "$CITY" > "$DATA/weather.json"); fi
fi
if [ ! -e "$DATA/search-service" ]; then (umask 077; printf '%s\n' 'https://en.wikipedia.org/w/index.php?search={query}' > "$DATA/search-service"); fi  # used only after you switch Internet on
echo "Saved."

step "6 of 10: this Mac's owner key"
launchctl bootout "gui/$(id -u)/com.atlas.core" 2>/dev/null  # an Atlas that is already running is closed for the next steps and started again below
sleep 2
if core_up; then stop "Atlas is still open. Quit it, then run this again."; fi
echo "If the Mac asks about the keychain, type your Mac password and click Always Allow."
"$ENV/bin/python3" core/tools/atlas_core_setup.py --core-data "$DATA" --enrol-only || stop "Atlas could not start."
echo "Ready."

step "7 of 10: the AI model"
if [ -f "$DATA/model-signing.pub" ]; then
  echo "Already installed."
else
  "$ENV/bin/python3" scripts/get_model.py ${ATLAS_MODEL_REPO:+--repo "$ATLAS_MODEL_REPO"} || echo "Atlas works without the model, but chat cannot answer yet. Run this line again later to get it."
fi

step "8 of 10: backup"
if [ -z "$QUIET" ] && [ ! -e "$DATA/backup-settings.json" ]; then
  echo "Money and Health open only after a backup has been made and tested."
  echo "Choose a recovery phrase of at least 12 characters and write it on paper: nobody can recover it for you. Nothing shows while you type."
  if "$ENV/bin/python3" -m atlas_core.maintenance configure-backup-phrase "$DATA"; then
    F="$(pick_folder 'Choose where backups go (best: another drive)')"
    if [ -n "$F" ]; then
      "$ENV/bin/python3" apps/host/run_core.py --data-dir "$DATA" --wait-seconds 0 </dev/null >/dev/null 2>&1 &
      CORE=$!
      for _ in $(seq 60); do core_up && break; sleep 1; done
      "$ENV/bin/python3" scripts/owner_setup.py backup "$F"
      kill "$CORE" 2>/dev/null; wait "$CORE" 2>/dev/null
    fi
  fi
fi

step "9 of 10: the Mac app"
mkdir -p "$HOME/Applications"
LOG="$(mktemp)"
if DEVELOPER_DIR="${ATLAS_DEVELOPER_DIR:-$(xcode-select -p)}" ATLAS_SWIFT_BUILD=1 ATLAS_OUT="$HOME/Applications" /bin/sh native/macos/build_app.sh >"$LOG" 2>&1; then
  echo "Atlas is in your Applications folder."
  [ -n "$QUIET" ] || open "$HOME/Applications/Atlas.app"
else
  grep -E "error" "$LOG" | sort -u | head -20
  echo "The Mac app was not built. The website works: double-click start_atlas.command in the folder that opens."
  [ -n "$QUIET" ] || open "$HOME_DIR/scripts"
fi

echo
step "10 of 10: the separate website app"
if ATLAS_OUT="$HOME/Applications" /bin/sh native/macos/build_website_app.sh; then
  echo "Atlas Website.app is in your Applications folder. It starts without Terminal."
else
  echo "The website app could not be built. You can still open the website with scripts/start_atlas.command."
fi

echo
echo "Atlas is set up. Open Atlas for the native app, or Atlas Website for the browser experience."
