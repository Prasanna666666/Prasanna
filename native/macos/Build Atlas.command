#!/bin/sh
# Double-click this file in Finder to build Atlas.app on the Desktop. It runs build_app.sh next to it.
# Finder opens it in Terminal; the first build needs Xcode installed on this Mac.
cd "$(dirname "$0")" || exit 1
sh ./build_app.sh
status=$?
echo ""
if [ "$status" -eq 0 ]; then
  echo "Atlas.app is on the Desktop. You can open it by double-clicking."
else
  echo "The build did not finish. Read the messages above."
fi
printf "Press Return to close this window. "
read -r _
exit "$status"
