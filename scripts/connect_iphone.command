#!/bin/bash
# Double-click with Atlas open: lets your iPhone reach this Mac on your own network, and copies a pairing code.
cd "$(dirname "$0")/.." || exit 1
DATA="$HOME/Library/Application Support/Atlas/Core"
PORT=8766
IP=""
if [ -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ]; then IP="$(/Applications/Tailscale.app/Contents/MacOS/Tailscale ip -4 2>/dev/null | head -1)"; fi  # works away from home too
if [ -z "$IP" ]; then IP="$(ipconfig getifaddr "$(route -n get default 2>/dev/null | awk '/interface:/{print $2}')" 2>/dev/null)"; fi
if [ -z "$IP" ]; then echo "This Mac is on no network."; read -r -p "Press Return to close."; exit 1; fi
ADDRESS="$IP:$PORT"
if [ "$(cat "$DATA/phone-address" 2>/dev/null)" != "$ADDRESS" ]; then
  (umask 077; printf '%s\n' "$ADDRESS" > "$DATA/phone-address")
  launchctl kickstart -k "gui/$(id -u)/com.atlas.core" 2>/dev/null || echo "Close Atlas and open it again, then double-click this file once more."
  sleep 15
fi
echo "Address: $ADDRESS"
.atlas-venv/bin/python3 scripts/owner_setup.py iphone "$ADDRESS" && echo "On the iPhone, open Atlas and press Paste pairing code."
read -r -p "Press Return to close."
