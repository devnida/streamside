#!/bin/sh
# Build dist/streamside.app. Needs Homebrew's mpv and a Python 3.10+.
set -e
cd "$(dirname "$0")/../.."
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -e . pyinstaller
mkdir -p build
.venv/bin/python packaging/macos/make_icon.py build/streamside.icns
.venv/bin/pyinstaller --noconfirm packaging/macos/streamside.spec
echo "Done: drag dist/streamside.app to Applications"
