#!/bin/sh
# Builds Atlas.app on the Desktop. Run once in Terminal: native/macos/build_app.sh
# The app starts the Core from the Atlas checkout at $HOME/atlas (CoreSupervisor.repoPath), set up by scripts/setup_mac.sh.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
cd "$here"
config=${ATLAS_CONFIGURATION:-Debug}
out=${ATLAS_OUT:-$HOME/Desktop}
set --
[ -z "${ATLAS_ARCHS:-}" ] || set -- "ARCHS=$ATLAS_ARCHS" ONLY_ACTIVE_ARCH=NO
if [ -n "${ATLAS_SWIFT_BUILD:-}" ]; then  # Apple's free command line tools are enough (scripts/setup_mac.sh); this Mac's own chip only
  swift build -c release --product AtlasMacApp --scratch-path "$HOME/atlas-build/swift"
  product="$HOME/atlas-build/swift/release/AtlasMacApp"
else
  xcodebuild -scheme AtlasMacApp -configuration "$config" -destination 'generic/platform=macOS' -derivedDataPath "$HOME/atlas-build" "$@" build
  product="$HOME/atlas-build/Build/Products/$config/AtlasMacApp"
fi
[ -x "$product" ] || { echo "Build failed: no AtlasMacApp executable at $product" >&2; exit 1; }
[ -d "$HOME/atlas/.git" ] || echo "Note: the app needs Atlas set up in $HOME/atlas (scripts/setup_mac.sh)." >&2

app="$out/Atlas.app"
rm -rf "$app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
cp "$product" "$app/Contents/MacOS/AtlasMacApp"
cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>Atlas</string>
<key>CFBundleDisplayName</key><string>Atlas</string>
<key>CFBundleIdentifier</key><string>invalid.atlas.native.app</string>
<key>CFBundleExecutable</key><string>AtlasMacApp</string>
<key>CFBundleIconFile</key><string>AppIcon</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>1.0</string>
<key>CFBundleVersion</key><string>1</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>NSHighResolutionCapable</key><true/>
<key>NSCalendarsFullAccessUsageDescription</key><string>Atlas shows your day and answers from your calendar. It stays on this Mac.</string>
<key>NSRemindersFullAccessUsageDescription</key><string>Atlas shows what is due and answers from your reminders. They stay on this Mac.</string>
<key>NSAppleEventsUsageDescription</key><string>Atlas reads your notes to answer from them. They stay on this Mac.</string>
</dict></plist>
PLIST

# App icon: rebuilt from the 1024 PNG each run (sips for each size, iconutil for the .icns).
icon="$here/Resources/AtlasIcon-1024.png"
iconset="$HOME/atlas-build/AppIcon.iconset"
rm -rf "$iconset"; mkdir -p "$iconset"
for s in 16 32 128 256 512; do
  d=$((s * 2))
  sips -z "$s" "$s" "$icon" --out "$iconset/icon_${s}x${s}.png" >/dev/null
  sips -z "$d" "$d" "$icon" --out "$iconset/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$iconset" -o "$app/Contents/Resources/AppIcon.icns"

codesign --force --sign - "$app"  # a local signature only: not notarised, so a downloaded copy is opened the first time with right-click, Open
echo "Built $app. Double-click Atlas to open it."
