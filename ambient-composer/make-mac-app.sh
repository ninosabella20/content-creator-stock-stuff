#!/bin/bash
# Run once on a Mac:  ./make-mac-app.sh
# Creates "Ambient Composer.app" in ~/Applications with a shortcut on the Desktop.
# Double-click it to start the composer; it opens in your browser when ready.
set -e
cd "$(dirname "$0")"
DIR="$PWD"
[ "$(uname)" = "Darwin" ] || { echo "This script is for macOS."; exit 1; }
chmod +x run.sh "Start Ambient Composer.command" make-mac-app.sh
xattr -dr com.apple.quarantine "$DIR" 2>/dev/null || true
APP="$HOME/Applications/Ambient Composer.app"
mkdir -p "$HOME/Applications"
rm -rf "$APP"
osacompile -o "$APP" \
  -e "set appDir to \"$DIR\"" \
  -e 'tell application "Terminal"' \
  -e '  activate' \
  -e '  do script "cd " & quoted form of appDir & " && ./run.sh"' \
  -e 'end tell'
ln -sfn "$APP" "$HOME/Desktop/Ambient Composer"
echo
echo "Done. Double-click 'Ambient Composer' on your Desktop (or in Applications) to start."
echo "Tip: drag it from Applications onto your Dock for one-click access."
echo "The first time, macOS may ask to let it control Terminal: click OK."
