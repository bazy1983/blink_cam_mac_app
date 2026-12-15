#!/bin/zsh
# Build "Blink Desktop.app" and install it into ~/Applications.
set -e
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || { python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt; }
.venv/bin/pip install -q -r requirements-build.txt
[ -f packaging/AppIcon.icns ] || .venv/bin/python packaging/make_icon.py
.venv/bin/pyinstaller --noconfirm --clean --distpath dist --workpath build packaging/BlinkDesktop.spec
DEST="$HOME/Applications"
mkdir -p "$DEST"
rm -rf "$DEST/Blink Desktop.app"
ditto "dist/Blink Desktop.app" "$DEST/Blink Desktop.app"
echo "Installed: $DEST/Blink Desktop.app"
