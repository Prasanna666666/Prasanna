#!/bin/sh
# Build the no-Terminal Atlas Website launcher as a separate macOS app.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
out=${ATLAS_OUT:-$HOME/Applications}
app="$out/Atlas Website.app"
tmp="$HOME/atlas-build/website-launcher"
mkdir -p "$out" "$tmp" "$app/Contents/MacOS" "$app/Contents/Resources"
swiftc -O -framework SwiftUI -framework AppKit "$here/Sources/AtlasWebsiteLauncher/WebsiteLauncher.swift" -o "$tmp/AtlasWebsite"
cp "$tmp/AtlasWebsite" "$app/Contents/MacOS/AtlasWebsite"
cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>Atlas Website</string>
<key>CFBundleDisplayName</key><string>Atlas Website</string>
<key>CFBundleIdentifier</key><string>com.atlas.website</string>
<key>CFBundleExecutable</key><string>AtlasWebsite</string>
<key>CFBundleIconFile</key><string>AppIcon</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>1.0</string>
<key>CFBundleVersion</key><string>1</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST

icon="$here/Resources/AtlasIcon-1024.png"
iconset="$tmp/AppIcon.iconset"
rm -rf "$iconset"; mkdir -p "$iconset"
for s in 16 32 128 256 512; do
  d=$((s * 2))
  sips -z "$s" "$s" "$icon" --out "$iconset/icon_${s}x${s}.png" >/dev/null
  sips -z "$d" "$d" "$icon" --out "$iconset/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$iconset" -o "$app/Contents/Resources/AppIcon.icns"
codesign --force --sign - "$app"
echo "Built $app. Double-click Atlas Website; no Terminal window is opened."
