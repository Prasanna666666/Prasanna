#!/usr/bin/env bash
# Build Atlas.app with a relocatable CPython runtime, the Core and its native database libraries.
# The hosted macOS app job builds and smoke-tests the relocated bundle.
# Not done here: Developer ID signing with the hardened runtime, notarisation, the update channel, the model manifest/key installation (G-O12).
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:-$here/build/Atlas.app}"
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
cp "$here/app/.build/release/AtlasApp" "$bundle/Contents/MacOS/Atlas"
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
"$py" -I -m pip install --quiet "$here/kit" "$here/core[macos,browser]"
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
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSMinimumSystemVersion</key><string>$MACOSX_DEPLOYMENT_TARGET</string>
  <key>NSCalendarsFullAccessUsageDescription</key><string>Atlas reads your calendar on this Mac, only while you have it turned on, so it can answer questions about your events. It never leaves your Mac.</string>
  <key>NSContactsUsageDescription</key><string>Atlas reads your contacts on this Mac, only while you have them turned on, so it can answer questions about people. It never leaves your Mac.</string>
  <key>NSPhotoLibraryUsageDescription</key><string>Atlas reads the dates and kinds of your photos on this Mac, never the pictures themselves, only while you have them turned on.</string>
  <key>NSMicrophoneUsageDescription</key><string>Atlas listens only while you press the microphone button, so you can dictate a question. Speech is turned into text on this Mac and never leaves it.</string>
  <key>NSSpeechRecognitionUsageDescription</key><string>Atlas turns your speech into text on this Mac, never on a server, only while you dictate.</string>
  <key>NSAppleEventsUsageDescription</key><string>Atlas reads your Notes on this Mac, only while you have them turned on, so it can answer questions about them. They never leave your Mac.</string>
</dict></plist>
PLIST
python3 -I "$here/scripts/bundle_mac_libraries.py" "$bundle" "$extension" "$prefix" "$(xcode-select -p)"
codesign --force --deep --sign - "$bundle"  # ad-hoc only: NOT a release signature
python3 -I "$here/scripts/check_packaged_mac.py" --runtime-only "$bundle"
if [ -e "$out" ] || [ -L "$out" ]; then
  mv -- "$out" "$previous"
fi
mv -- "$bundle" "$out"
echo "built $out (ad-hoc signed, not notarised)"
