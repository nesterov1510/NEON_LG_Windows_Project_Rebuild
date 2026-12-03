#!/usr/bin/env bash
# Run NEON from source on Linux without building an AppImage.
#
# Uses the *system* Python + PyGObject (so `gi` always matches the interpreter)
# inside a local virtualenv with --system-site-packages, and installs the Python
# dependencies there once.
#
#   ./run_linux.sh              # first run creates .venv-linux
#   ./run_linux.sh --self-check # report the GTK/WebKit runtime status
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

VENV=".venv-linux"
PY="${PYTHON:-python3}"

if ! command -v "$PY" >/dev/null 2>&1; then
    echo "ERROR: $PY not found. Install Python 3.9+ first." >&2
    exit 1
fi

if ! "$PY" -c 'import gi' >/dev/null 2>&1; then
    cat >&2 <<'EOF'
ERROR: this Python cannot import PyGObject (`gi`), which the WebView UI needs.

Ubuntu / Debian:   sudo apt install python3 python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 libwebkit2gtk-4.1-0
Fedora:            sudo dnf install python3-gobject gtk3 webkit2gtk4.1
Arch:              sudo pacman -S python-gobject gtk3 webkit2gtk-4.1

Then re-run ./run_linux.sh
EOF
    exit 1
fi

if [ ! -x "$VENV/bin/python" ]; then
    echo "==> Creating $VENV (system site packages, so system PyGObject is visible)"
    "$PY" -m venv --system-site-packages "$VENV"
    "$VENV/bin/python" -m pip install --upgrade pip
    "$VENV/bin/python" -m pip install -r requirements.txt
fi

exec "$VENV/bin/python" app_linux.py "$@"
