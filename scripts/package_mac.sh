#!/usr/bin/env bash
# Build Atlas.app with a relocatable CPython runtime, the Core and its native database libraries.
# The hosted macOS app job builds and smoke-tests the relocated bundle.
# Not done here: Developer ID signing with the hardened runtime, notarisation, the update channel, model asset installation (G-O12).
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
[ "$#" -le 2 ] || { echo "usage: package_mac.sh [output.app] [approved-model-public-key]" >&2; exit 64; }
out="${1:-$here/build/Atlas.app}"
model_public_key="${2:-}"
release_version="${ATLAS_RELEASE_VERSION:-0.0.0}"
[[ "$release_version" =~ ^[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,6}$ ]] || {
  echo "ATLAS_RELEASE_VERSION must match the signed release manifest version format." >&2; exit 64;
}

if [ -n "$model_public_key" ]; then
  [ -f "$model_public_key" ] && [ "$(wc -c < "$model_public_key")" -eq 32 ] || {
    echo "Expected the approved model public key as 32 raw Ed25519 bytes." >&2; exit 1;
  }
fi
[ "$(uname -s)" = Darwin ] || { echo "Atlas.app must be built on a Mac." >&2; exit 1; }
export MACOSX_DEPLOYMENT_TARGET=14.0
(cd "$here/app" && swift build -c release)
mkdir -p "$(dirname "$out")"
staging="$(mktemp -d "$(dirname "$out")/.atlas-build.XXXXXX")"
bundle="$staging/Atlas.app"
previous="$staging/previous.app"
native_build=""
cleanup() {
  if [ -n "$native_build" ]; then rm -rf -- "$native_build"; fi
  if { [ -e "$previous" ] || [ -L "$previous" ]; } && [ ! -e "$out" ] && [ ! -L "$out" ]; then
    mv -- "$previous" "$out" || return
  fi
  rm -rf -- "$staging"
}
trap cleanup EXIT
mkdir -p "$bundle/Contents/MacOS" "$bundle/Contents/Resources"
if [ -n "$model_public_key" ]; then
  mkdir -p "$bundle/Contents/Resources/AtlasModel"
  cp -- "$model_public_key" "$bundle/Contents/Resources/AtlasModel/manifest.pub"
fi
cp "$here/app/.build/release/AtlasApp" "$bundle/Contents/MacOS/Atlas"
cp "$here/app/.build/release/AtlasDocumentOCR" "$bundle/Contents/MacOS/AtlasDocumentOCR"
# SwiftPM resources (the UX catalogue) live in a bundle next to the executable; `Bundle.module` finds it in Contents/Resources of the app. Without it the app traps on its first lookup.
for resources in "$here"/app/.build/release/*.bundle; do cp -R "$resources" "$bundle/Contents/Resources/"; done
# SwiftPM names the bundle <package>_<target>.bundle; the package is "Atlas", so this is Atlas_AtlasKit.bundle
compgen -G "$bundle/Contents/Resources/*_AtlasKit.bundle" >/dev/null || { echo "the AtlasKit resource bundle is missing from the app" >&2; exit 1; }
runtime="$bundle/Contents/Resources/python"
bash "$here/scripts/install_mac_python.sh" "$runtime"
py="$runtime/bin/python3"
# Build SQLCipher for the app's deployment target, then move it inside the app.
native_build="$(mktemp -d /tmp/atlas-sqlcipher.XXXXXX)"
bash "$here/scripts/build_mac_sqlcipher.sh" "$native_build"
prefix="$native_build/install"
mkdir -p "$bundle/Contents/Resources/Licenses"
cp "$native_build/source/LICENSE.md" "$bundle/Contents/Resources/Licenses/SQLCipher.txt"
# The binding's macOS build replaces CFLAGS. Set the header path separately.
CPPFLAGS="-I$prefix/include -mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET" \
  LDFLAGS="-L$prefix/lib -mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET -Wl,-headerpad_max_install_names" \
  "$py" -I -m pip install --quiet --no-deps "$native_build/sqlcipher3.tar.gz"
"$py" -I -m pip install --quiet "$here/kit" "$here/core[macos,browser,pdf]"
if [ "$(uname -m)" = "arm64" ]; then
  mlx_wheels="$native_build/mlx-wheels"
  mlx_requirements=("mlx==0.32.5" "mlx-lm==0.32.2")
  # Resolve wheels against the app's macOS minimum even when the build Mac is newer.
  "$py" -I -m pip download --quiet --only-binary=:all: --platform "macosx_${MACOSX_DEPLOYMENT_TARGET//./_}_arm64" \
    --dest "$mlx_wheels" "${mlx_requirements[@]}"
  "$py" -I -m pip install --quiet --no-index --find-links "$mlx_wheels" "${mlx_requirements[@]}"
fi
extension="$("$py" -I -c 'import sqlcipher3._sqlite3 as binding; print(binding.__file__)')"
if [ "${ATLAS_BUNDLE_BROWSER:-0}" = "1" ]; then  # the browser travels inside the app so nothing is downloaded when the owner uses it
  PLAYWRIGHT_BROWSERS_PATH="$bundle/Contents/Resources/browsers" "$py" -I -m playwright install chromium
fi
cat > "$bundle/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Atlas</string>
  <key>CFBundleIdentifier</key><string>invalid.atlas.app</string>
  <key>CFBundleExecutable</key><string>Atlas</string>
  <key>CFBundleShortVersionString</key><string>$release_version</string>
  <key>CFBundleVersion</key><string>$release_version</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>AtlasRequiresBundledCore</key><true/>
  <key>LSMinimumSystemVersion</key><string>$MACOSX_DEPLOYMENT_TARGET</string>
  <key>NSCalendarsFullAccessUsageDescription</key><string>Atlas reads your calendar on this Mac, only while you have it turned on, so it can answer questions about your events. It never leaves your Mac.</string>
  <key>NSContactsUsageDescription</key><string>Atlas reads your contacts on this Mac, only while you have them turned on, so it can answer questions about people. It never leaves your Mac.</string>
  <key>NSPhotoLibraryUsageDescription</key><string>Atlas reads photo details on this Mac while you allow access. If you choose a result to preview, Atlas shows only that item and never downloads it from iCloud.</string>
  <key>NSMicrophoneUsageDescription</key><string>Atlas listens only while you press the microphone button, so you can dictate a question or label. Speech is turned into text on this Mac and never leaves it.</string>
  <key>NSSpeechRecognitionUsageDescription</key><string>Atlas turns your speech into text on this Mac, never on a server, only while you dictate.</string>
  <key>NSAppleEventsUsageDescription</key><string>Atlas reads your Notes on this Mac, only while you have them turned on, so it can answer questions about them. They never leave your Mac.</string>
</dict></plist>
PLIST
# These are public identifiers, not credentials. The app offers connection only for explicitly registered clients.
if [ -n "${ATLAS_GMAIL_DESKTOP_CLIENT_ID:-}" ]; then
  [[ "$ATLAS_GMAIL_DESKTOP_CLIENT_ID" =~ ^[A-Za-z0-9_-]{1,140}[.]apps[.]googleusercontent[.]com$ ]] ||
    { echo "Invalid public Gmail desktop client ID" >&2; exit 1; }
  /usr/libexec/PlistBuddy -c "Add :AtlasGmailDesktopClientID string $ATLAS_GMAIL_DESKTOP_CLIENT_ID" "$bundle/Contents/Info.plist"
fi
if [ -n "${ATLAS_OUTLOOK_DESKTOP_CLIENT_ID:-}" ]; then
  [[ "$ATLAS_OUTLOOK_DESKTOP_CLIENT_ID" =~ ^[[:xdigit:]]{8}(-[[:xdigit:]]{4}){3}-[[:xdigit:]]{12}$ ]] ||
    { echo "Invalid public Outlook desktop client ID" >&2; exit 1; }
  /usr/libexec/PlistBuddy -c "Add :AtlasOutlookDesktopClientID string $ATLAS_OUTLOOK_DESKTOP_CLIENT_ID" "$bundle/Contents/Info.plist"
fi
python3 -I "$here/scripts/bundle_mac_libraries.py" "$bundle" "$extension" "$prefix" "$(xcode-select -p)"
# Only advertise automatic OCR after the bundled helper succeeds under the
# exact read-only, network-denied native worker policy on this builder.
if ocr_phase="$("$py" -I -B -c '
import sys
from pathlib import Path
from atlas_core.document_worker import NativeDocumentOCR, OCRQualificationError

try:
    NativeDocumentOCR(Path(sys.argv[1]).absolute()).qualify()
except OCRQualificationError as failure:
    print(failure.stage)
    sys.exit(1)
' "$bundle/Contents/MacOS/AtlasDocumentOCR" 2>/dev/null)"; then
  /usr/libexec/PlistBuddy -c 'Add :AtlasDocumentOCRQualified bool true' "$bundle/Contents/Info.plist"
else
  case "$ocr_phase" in
    helper-preflight|fixture-invocation|fixture-shape|vision-or-reply|recognition-threshold) ;;
    *) ocr_phase=phase-unavailable ;;
  esac
  printf 'Native OCR qualification phase: %s\n' "$ocr_phase" >&2
  if [[ "$ocr_phase" == fixture-invocation ]]; then
    ocr_helper="$bundle/Contents/MacOS/AtlasDocumentOCR"
    if /usr/bin/codesign --verify --strict "$ocr_helper" >/dev/null 2>&1; then
      printf '%s\n' 'Native OCR signature: verified' >&2
      if "$py" -I -B -c '
import sys
from atlas_core.document_worker import _exchange
from atlas_core.sandbox import document_launch_prefix

executable = sys.argv[1]
prefix = document_launch_prefix([], [], executable)
reply = _exchange([*prefix, executable, "--qualification-ready"], b"", timeout=15, import_paths=[])
sys.exit(0 if reply == b"atlas-native-ocr-ready\n" else 1)
' "$ocr_helper" >/dev/null 2>&1; then
        printf '%s\n' 'Native OCR startup marker: reached' >&2
      else
        printf '%s\n' 'Native OCR startup marker: unavailable' >&2
      fi
    else
      printf '%s\n' 'Native OCR signature: not verified' >&2
    fi
  fi
  printf '%s\n' 'Native OCR qualification did not pass; automatic scan preparation stays off.' >&2
fi
codesign --force --deep --sign - "$bundle"  # ad-hoc only: NOT a release signature
python3 -I "$here/scripts/check_packaged_mac.py" --runtime-only "$bundle"
if [ -e "$out" ] || [ -L "$out" ]; then
  mv -- "$out" "$previous"
fi
mv -- "$bundle" "$out"
echo "built $out (ad-hoc signed, not notarised)"
