#!/bin/bash
# Start the local document/photo reader and service. The database key lives in the macOS Keychain (created on first run); you never type it.
#   ./scripts/up.sh            start / rebuild
#   ./scripts/up.sh --show-key print the key once so you can back it up (lose the key = lose the documents' index; your original files are untouched)
set -euo pipefail
cd "$(dirname "$0")/.."
source ../scripts/folders.sh   # first: the old folder names are renamed before anything creates the new ones
SERVICE=library-db-key
read_key() { security find-generic-password -a "$USER" -s "$SERVICE" -w 2>/dev/null; }
if [ "${1:-}" = "--show-key" ]; then read_key; exit 0; fi
[ "$(uname)" = "Darwin" ] || { echo "This script uses the macOS Keychain. On Linux export ATLAS_DB_KEY yourself."; exit 2; }
if ! KEY="$(read_key)"; then
  KEY="$(openssl rand -base64 32)"
  security add-generic-password -a "$USER" -s "$SERVICE" -w "$KEY" -T /usr/bin/security -U
  echo "Created a new database key in your Keychain ('$SERVICE'). Back it up: ./scripts/up.sh --show-key"
fi
mkdir -p "$HOME/AtlasInbox"
export ATLAS_FINANCE_DIR="${ATLAS_FINANCE_DIR:-$HOME/AtlasFinance}"   # keep your finance folder where it is: ATLAS_FINANCE_DIR=/path ./scripts/up.sh
mkdir -p "$ATLAS_FINANCE_DIR"
export ATLAS_DB_KEY="$KEY"
source ../scripts/platform-key.sh
# The refresh token remains in macOS Keychain. Docker Compose mounts it only as
# a read-only secret into the isolated Gmail connector, never into Documents.
read_gmail_token() { security find-generic-password -a refresh-token -s "com.atlas.gmail" -w 2>/dev/null; }
export ATLAS_GMAIL_REFRESH_TOKEN="$(read_gmail_token || true)"
if [ -z "${ATLAS_GMAIL_CLIENT_ID:-}" ]; then
  export ATLAS_GMAIL_CLIENT_ID="$(launchctl getenv ATLAS_GMAIL_CLIENT_ID 2>/dev/null || true)"
fi
source ../scripts/handover-keys.sh || exit 2   # the hand-over between the reader and the store is sealed when the Keychain holds its keys (made once, here); says so, never starts half configured
../scripts/folders-compose.sh docker-compose.folders.yml   # your category folders and any extra folders listed in ~/AtlasFolders.txt, read-only
FILES=(-f docker-compose.yml -f docker-compose.folders.yml)
export ATLAS_OCR_DIR="$HOME/.atlas/ocr"
if scripts/apple-ocr.sh start; then
  # only used when Docker can really mount it: Atlas always starts, with or without Apple's text recognition
  if docker run --rm --entrypoint ls -v "$ATLAS_OCR_DIR:/ocr" alpine/socat:1.8.0.0 /ocr >/dev/null 2>&1; then FILES+=(-f docker-compose.ocr.yml)
  else echo "Apple text recognition: Docker cannot use its memory disk, so scanned pages are read with the usual reader."; scripts/apple-ocr.sh stop; fi
fi   # scanned pages are read on the Mac's own chip when it can (sandboxed, memory only); otherwise as before
DRIVE="${APERTURE_HOST_DRIVE:-}"   # the drive that holds the photos: named by you, or the first connected drive that has a Photos folder and the picture models (Aperture/models)
if [ -z "$DRIVE" ]; then
  for volume in /Volumes/*/; do
    [ -d "${volume}Photos" ] && [ -d "${volume}Aperture/models" ] && DRIVE="${volume%/}" && break
  done
fi
if [ -n "$DRIVE" ] && [ -d "$DRIVE/Photos" ]; then
  export APERTURE_HOST_DRIVE="$DRIVE"
  FILES+=(-f docker-compose.pictures.yml)   # pictures too, when the photo drive is connected
else
  echo "Photos: no connected drive with a Photos folder and Aperture/models was found. Plug it in and run ./up.sh again (or set APERTURE_HOST_DRIVE=/Volumes/<name>)."
fi
if [ ! -f "$HOME/.atlas-migrated-documents" ]; then   # containers of the earlier name hold the same port; the volumes stay (once)
  docker compose -p library down --remove-orphans >/dev/null 2>&1 || true
  touch "$HOME/.atlas-migrated-documents"
fi
docker compose "${FILES[@]}" up -d $([ "${ATLAS_NO_BUILD:-}" = 1 ] || echo --build)   # ATLAS_NO_BUILD=1: start what is already built
echo "Local folders read (read-only): ~/AtlasInbox, $ATLAS_FINANCE_DIR, ~/AtlasHealth, ~/AtlasTravel and the ones listed in ~/AtlasFolders.txt. Mail is handled separately by the authorised Gmail connector."
