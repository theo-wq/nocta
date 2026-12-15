#!/bin/sh
# Nocta : Open Stage Control lance par l'agent com.pixelfx.osc, AVEC le module MIDI.
# Une seule instance. Journal : ~/pixelfx/osc.log
DIR="$HOME/pixelfx"
PLIST="$HOME/Library/LaunchAgents/com.pixelfx.osc.plist"
APP="$(mdfind "kMDItemCFBundleIdentifier == 'com.electron.open-stage-control'" | head -1)"
[ -z "$APP" ] && APP="/Applications/open-stage-control.app"
[ -f "$PLIST" ] && [ ! -f "$DIR/com.pixelfx.osc.plist.backup" ] && cp "$PLIST" "$DIR/com.pixelfx.osc.plist.backup"
launchctl bootout "gui/$(id -u)/com.pixelfx.osc" 2>/dev/null
pkill -f "open-stage-control.app/Contents" 2>/dev/null
sleep 3
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>com.pixelfx.osc</string>
<key>ProgramArguments</key><array>
<string>$APP/Contents/MacOS/open-stage-control</string>
<string>--midi</string><string>serato:virtual</string>
<string>--load</string><string>$DIR/session.json</string>
<string>--custom-module</string><string>$DIR/nocta-module.js</string>
<string>--port</string><string>8080</string>
<string>--no-gui</string>
</array>
<key>RunAtLoad</key><true/>
<key>KeepAlive</key><true/>
<key>StandardOutPath</key><string>$DIR/osc.log</string>
<key>StandardErrorPath</key><string>$DIR/osc.log</string>
</dict></plist>
PL
: > "$DIR/osc.log"
launchctl bootstrap "gui/$(id -u)" "$PLIST"
sleep 6
echo "=== Instances Open Stage Control (il doit y en avoir UNE, avec --custom-module) ==="
ps -axo pid,command | grep "MacOS/open-stage-control " | grep -v grep | cut -c1-200
echo "=== Journal ==="
head -5 "$DIR/osc.log"
echo "OK, tu peux fermer cette fenetre : Open Stage Control tourne en arriere-plan."
