#!/bin/bash
# Sets up Atlas on a Mac from nothing. Paste this one line in Terminal (it is also the way to update Atlas later):
#   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Prasanna666666/Prasanna/genesis-stage2-foundation/scripts/setup_mac.sh)"
# A step that fails stops the set-up there and says what to do. Run the line again to go on: a finished step is skipped, and no answer or file of yours is removed.
# ATLAS_SETUP_QUIET=1 asks nothing (the hosted test uses it).
set -u
REPO="https://github.com/Prasanna666666/Prasanna.git"
BRANCH="${ATLAS_BRANCH:-genesis-stage2-foundation}"
HOME_DIR="$HOME/atlas"
DATA="$HOME/Library/Application Support/Atlas/Core"
PYTHON_PKG="https://www.python.org/ftp/python/3.13.9/python-3.13.9-macos11.pkg"
QUIET="${ATLAS_SETUP_QUIET:-}"
STEP=""
step() { STEP="$1"; echo; echo "== $1"; }
stop() { echo; echo "STOPPED at step $STEP"; echo "$1"; echo "Atlas is not set up yet. After that, run the same line again: it goes on from this step."; exit 1; }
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
"$ENV/bin/python3" -m pip install --quiet --disable-pip-version-check -e "./kit[secure]" -e "./core[dev,pdf,macos,heic,mlx]" || stop "the parts could not be installed. Check the internet and try again."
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
# This installer is run only for installation/updates: stop the old Core so it cannot keep using old code.
# The app starts it again on its next launch. Never stop/re-enrol as part of ordinary app startup.
launchctl bootout "gui/$(id -u)/com.atlas.core" 2>/dev/null || true
sleep 2
# An Atlas opened earlier keeps running old code: close the app, its website and its Core. A Mac shows their Python under another path than
# ours, so they are found by what they run, and by who holds the Core's socket. Only when a Core has been here: a first install has none.
if [ -S "$DATA/core.sock" ]; then
  pkill -x Atlas 2>/dev/null
  pkill -f "start_atlas|atlas_core_setup\.py|atlas_web\.py|run_core\.py|atlas_core\.serve" 2>/dev/null
  for pid in $(lsof -t "$DATA/core.sock" 2>/dev/null); do kill "$pid" 2>/dev/null; done
  sleep 3
  for pid in $(lsof -t "$DATA/core.sock" 2>/dev/null); do kill -9 "$pid" 2>/dev/null; done
fi
if core_up; then stop "Atlas Core is still running. Quit Atlas and close any separate Core process, then run this update again."; fi
# Re-running setup must never replace or re-enrol an existing owner. The Core registry contains PUBLIC keys only.
if [ -s "$DATA/clients.json" ] && "$ENV/bin/python3" - "$DATA/clients.json" <<'PY'
import json, sys
from pathlib import Path
try:
    clients = json.loads(Path(sys.argv[1]).read_text())
    raise SystemExit(0 if any(row.get("owner") and not row.get("revoked") for row in clients.values()) else 1)
except (OSError, ValueError, AttributeError):
    raise SystemExit(1)
PY
then
  echo "An active owner is already enrolled. Preserving its identity; no key rotation or re-enrolment."
else
  launchctl bootout "gui/$(id -u)/com.atlas.core" 2>/dev/null || true
  sleep 2
  if core_up; then stop "Atlas is still open. Quit it, then run this again."; fi
  echo "If the Mac asks about the keychain, type your Mac password and click Always Allow."
  "$ENV/bin/python3" core/tools/atlas_core_setup.py --core-data "$DATA" --enrol-only || stop "Atlas could not start."
fi
echo "Ready."

step "7 of 10: the AI model"
WANTED="${ATLAS_MODELS:-${ATLAS_MODEL_REPO:-}}"  # models asked for by name (26b 26b-4bit 14b e4b e2b), one or several; they replace the installed ones
MISSING=""
for ONE in $WANTED; do
  case "$ONE" in
    26b) NAME=gemma-4-26b-a4b-it-6bit ;;
    26b-4bit) NAME=gemma-4-26b-a4b-it-4bit ;;
    14b) NAME=Ministral-3-14B-Instruct-2512-4bit ;;
    e4b|e2b) NAME="gemma-4-$ONE-it-4bit" ;;
    *) NAME="${ONE##*/}" ;;
  esac
  grep -qF "\"$NAME\"" "$DATA/models/manifest.json" 2>/dev/null || MISSING=yes
done
if [ -s "$DATA/models/manifest.json" ] && [ -z "$MISSING" ] && [ -z "${ATLAS_CHOOSE_MODELS:-}" ]; then
  echo "The model is already installed. Nothing to download."
else
  ASK=()
  for ONE in $WANTED; do ASK+=(--repo "$ONE"); done
  if [ -z "$WANTED" ] && [ -z "$QUIET" ]; then ASK=(--choose); fi
  "$ENV/bin/python3" scripts/get_model.py ${ASK[@]+"${ASK[@]}"} || stop "The AI model was not installed, and without it chat cannot answer. The reason is in the lines above: paste them to your developer if they name no fix. A model that was already here is kept."
fi

step "8 of 10: backup"
UNTESTED="$HOME/Library/Application Support/Atlas/first-backup-not-tested"  # there from the phrase until the first backup is proven, so a stop in between is not taken for done
WANT=""
if [ -z "$QUIET" ] && { [ ! -e "$DATA/backup-settings.json" ] || [ -e "$UNTESTED" ]; }; then
  # Optional: it holds only what is typed into Atlas itself. Money and Health stay off until one is made and tested.
  WANT="$(osascript -e 'button returned of (display dialog "Back up what you type into Atlas (chats, notes, Money and Health entries)? Your documents and photos are not part of it. Money and Health stay off until a backup is made." buttons {"Set up now", "Later"} default button "Later")' 2>/dev/null)"
  [ "$WANT" != "Later" ] || echo "No backup for now. Run this line again whenever you want one."
  [ "$WANT" != "Later" ] || WANT=""
fi
if [ -n "$WANT" ]; then
  : > "$UNTESTED"
  echo "Money and Health open only after a backup has been made and tested."
  if security find-generic-password -a "$USER" -s atlas-backup-recovery >/dev/null 2>&1; then
    echo "Your recovery phrase is already saved."
  else
    echo "Make up a recovery phrase of 12 characters or more and write it on paper: nobody can recover it for you. Nothing shows while you type."
    PHRASE=""
    for _ in 1 2 3 4 5; do
      "$ENV/bin/python3" -m atlas_core.maintenance configure-backup-phrase "$DATA" && { PHRASE=1; break; }
      echo "That was not saved. It must be 12 characters or more, and typed the same both times. Try again."
    done
    [ -n "$PHRASE" ] || stop "The recovery phrase was not saved."
  fi
  F="$(pick_folder 'Choose where backups go (best: another drive)')"
  [ -n "$F" ] || stop "No folder for the backups was chosen."
  "$ENV/bin/python3" apps/host/run_core.py --data-dir "$DATA" --wait-seconds 0 </dev/null >/dev/null 2>&1 &
  CORE=$!
  for _ in $(seq 60); do core_up && break; sleep 1; done
  "$ENV/bin/python3" scripts/owner_setup.py backup "$F"; MADE=$?
  kill "$CORE" 2>/dev/null; wait "$CORE" 2>/dev/null
  [ "$MADE" -eq 0 ] || stop "The first backup was not made or not proven. Choose another folder next time, with enough free space."
  rm -f "$UNTESTED"
fi
echo "Ready."

step "9 of 10: the malware scanner for mail (ClamAV)"
# Atlas opens no mail it could not check: without this scanner every mail shows as "Not checked yet".
BREW="$(command -v brew || ls /opt/homebrew/bin/brew /usr/local/bin/brew 2>/dev/null | head -1)"
scanner() {
  "$BREW" list clamav >/dev/null 2>&1 || "$BREW" install --quiet clamav || return 1
  P="$("$BREW" --prefix)"; C="$P/etc/clamav"; AGENTS="$HOME/Library/LaunchAgents"
  mkdir -p "$C" "$P/var/run/clamav" "$P/var/lib/clamav" "$AGENTS" || return 1
  [ -s "$C/freshclam.conf" ] || sed '/^Example/d' "$C/freshclam.conf.sample" > "$C/freshclam.conf" || return 1
  if [ ! -s "$C/clamd.conf" ]; then
    { sed '/^Example/d' "$C/clamd.conf.sample"; echo "LocalSocket $P/var/run/clamav/clamd.sock"; echo "LocalSocketMode 600"; echo "StreamMaxLength 30M"; } > "$C/clamd.conf" || return 1
  fi
  "$P/bin/freshclam" --quiet || return 1  # the definitions must be there before the scanner can start
  agent() {  # name, program, argument, extra launchd keys
    printf '%s\n' '<?xml version="1.0" encoding="UTF-8"?>' '<plist version="1.0"><dict>' "<key>Label</key><string>$1</string>" \
      "<key>ProgramArguments</key><array><string>$2</string><string>$3</string></array>" '<key>RunAtLoad</key><true/>' "$4" '</dict></plist>' > "$AGENTS/$1.plist"
    launchctl bootout "gui/$(id -u)/$1" 2>/dev/null
    launchctl bootstrap "gui/$(id -u)" "$AGENTS/$1.plist"
  }
  agent com.atlas.freshclam "$P/bin/freshclam" --quiet '<key>StartInterval</key><integer>21600</integer>' || return 1
  agent com.atlas.clamd "$P/sbin/clamd" --foreground '<key>KeepAlive</key><true/>'
}
if [ -z "$BREW" ] && [ -z "$QUIET" ]; then
  echo "Installing Homebrew, which the scanner needs. It asks for your Mac password and for Return."
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" && BREW="$(ls /opt/homebrew/bin/brew /usr/local/bin/brew 2>/dev/null | head -1)"
fi
[ -n "$BREW" ] || stop "Homebrew was not installed, so the malware scanner could not be either."
PREFIX="$("$BREW" --prefix)"
for PLACE in "$PREFIX" "$PREFIX/var/homebrew" "$PREFIX/var/homebrew/locks"; do
  if [ -e "$PLACE" ] && [ ! -w "$PLACE" ]; then
    stop "Homebrew's folder belongs to another user of this Mac. If only you use Homebrew here, paste this and type your Mac password:
  sudo chown -R \"\$(whoami)\" $PREFIX"
  fi
done
scanner || stop "The malware scanner was not installed, and without it Atlas holds every mail back. The reason is in the lines above."
echo "Mail is checked by ClamAV on this Mac. Its definitions are updated every six hours."

step "10 of 10: the Mac app"
mkdir -p "$HOME/Applications"
WEBSITE_APP=scripts/website_app.sh  # made after the Mac app, whose icon it shares
LOG="$(mktemp)"
if DEVELOPER_DIR="${ATLAS_DEVELOPER_DIR:-$(xcode-select -p)}" ATLAS_SWIFT_BUILD=1 ATLAS_OUT="$HOME/Applications" /bin/sh native/macos/build_app.sh >"$LOG" 2>&1; then
  echo "Atlas is in your Applications folder."
else
  grep -E "error" "$LOG" | sort -u | head -20
  stop "The Mac app was not built. The reason is in the lines above: paste them to your developer."
fi
/bin/bash "$WEBSITE_APP" || stop "Atlas Website was not made. The reason is in the lines above."

# iPhone and iPad open the same pages over the owner's private Tailscale network.
if [ -z "$QUIET" ]; then
  if ! command -v tailscale >/dev/null 2>&1 && [ ! -d /Applications/Tailscale.app ]; then "$BREW" install --quiet --cask tailscale-app || stop "Tailscale, which your iPhone and iPad need, was not installed."; fi
  "$ENV/bin/python3" scripts/phone_access.py || stop "Everything on this Mac is ready; only your iPhone and iPad cannot reach it yet. Do what the lines above say."
fi
echo
echo "Atlas is set up. From now on click Atlas, or Atlas Website for your browser. Both are in your Applications folder and start everything."
# Start it: the Mac app, whose window shows the website's pages.
[ -n "$QUIET" ] || open "$HOME/Applications/Atlas.app"
