#!/bin/bash
# Makes "Atlas Website" in the Applications folder: one click starts Atlas if it is not running and opens the website, without a Terminal window.
# scripts/setup_mac.sh runs this. A second click closes the old website and opens a fresh one.
set -eu
APP="${ATLAS_OUT:-$HOME/Applications}/Atlas Website.app"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cat > "$APP/Contents/MacOS/AtlasWebsite" <<'RUN'
#!/bin/bash
STATE="$HOME/Library/Application Support/Atlas/website"
START="$HOME/atlas/scripts/start_atlas.command"
umask 077
mkdir -p "$STATE"
say() { if command -v osascript >/dev/null 2>&1; then osascript -e "display dialog \"$1\" with title \"Atlas\" buttons {\"OK\"} default button 1" >/dev/null 2>&1; else echo "$1"; fi; }
[ -f "$START" ] || { say "Atlas is not set up on this Mac yet. Follow the first page of the guide."; exit 1; }
OLD="$(cat "$STATE/pid" 2>/dev/null || true)"  # only a website that this app started is closed
if [ -n "$OLD" ] && ps -p "$OLD" -o command= 2>/dev/null | grep -q "start_atlas.command"; then
  kill -TERM -- "-$OLD" 2>/dev/null
  for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 -- "-$OLD" 2>/dev/null || break; sleep 0.5; done
fi
set -m  # its own process group, so that it keeps running after this app has done its work
nohup /bin/bash "$START" </dev/null >"$STATE/website.log" 2>&1 &
NEW=$!
echo "$NEW" > "$STATE/pid"
for _ in $(seq 1 "${ATLAS_WEBSITE_WAIT:-120}"); do
  if curl -s -o /dev/null --max-time 2 http://127.0.0.1:8765/healthz; then exit 0; fi
  kill -0 "$NEW" 2>/dev/null || break
  sleep 1
done
say "The website did not start. Click it once more. If it still does not start, quit Atlas and paste the install line again; your data stays."
exit 1
RUN
chmod 755 "$APP/Contents/MacOS/AtlasWebsite"
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>Atlas Website</string>
<key>CFBundleIdentifier</key><string>invalid.atlas.website</string>
<key>CFBundleExecutable</key><string>AtlasWebsite</string>
<key>CFBundleIconFile</key><string>AppIcon</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>1.0</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
</dict></plist>
PLIST
ICON="${ATLAS_OUT:-$HOME/Applications}/Atlas.app/Contents/Resources/AppIcon.icns"
if [ -f "$ICON" ]; then cp "$ICON" "$APP/Contents/Resources/AppIcon.icns"; fi
if command -v codesign >/dev/null 2>&1; then codesign --force --sign - "$APP" >/dev/null 2>&1 || true; fi
echo "Atlas Website is in your Applications folder."
