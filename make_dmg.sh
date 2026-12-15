#!/bin/zsh
# Build "Blink Desktop.app" and package it as a drag-to-install disk image in dist/.
set -e
cd "$(dirname "$0")"
./build_app.sh
VERSION=$(/usr/libexec/PlistBuddy -c "Print CFBundleShortVersionString" "dist/Blink Desktop.app/Contents/Info.plist")
DMG="dist/Blink-Desktop-$VERSION-$(uname -m).dmg"
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
ditto "dist/Blink Desktop.app" "$STAGE/Blink Desktop.app"
ln -s /Applications "$STAGE/Applications"
rm -f "$DMG"
hdiutil create -quiet -volname "Blink Desktop" -srcfolder "$STAGE" -fs HFS+ -format UDZO -ov "$DMG"
hdiutil verify -quiet "$DMG"
echo "Disk image: $DMG"
