#!/usr/bin/env bash
# Build NEON / LG webOS Region Console as a Linux AppImage.
#
#   scripts/build_appimage.sh [--skip-deps] [--strict-check] [--no-appimage]
#
#   --skip-deps      don't run pip install (deps already present)
#   --strict-check   fail the build if the packaged AppImage's --self-check fails
#                    (needs a GTK 3 / WebKit2GTK runtime on the build host)
#   --no-appimage    stop after assembling dist/NeonLGControl.AppDir
#
# The GTK/WebKit stack is a *system* runtime: PyGObject cannot be frozen for an
# arbitrary distribution, so the script copies the build host's `gi` package and
# the matching typelibs into the bundle (same-path ABI) and reports clearly what
# the target machine still needs. `--self-check` inside the AppImage tells the
# user exactly what is missing.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

APP_NAME="NeonLGControl"
DIST="$ROOT/dist"
BUNDLE="$DIST/$APP_NAME"
APP_DIR="$DIST/${APP_NAME}.AppDir"
APPIMAGE="$DIST/${APP_NAME}.AppImage"
ARCH="$(uname -m)"
PY="${PYTHON:-python3}"
SKIP_DEPS=0
STRICT=0
MAKE_APPIMAGE=1

for arg in "$@"; do
    case "$arg" in
        --skip-deps) SKIP_DEPS=1 ;;
        --strict-check) STRICT=1 ;;
        --no-appimage) MAKE_APPIMAGE=0 ;;
        -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done

log() { printf '\n==> %s\n' "$*"; }
warn() { printf '    ! %s\n' "$*" >&2; }

# --- 1/7 dependencies ------------------------------------------------------
if [ "$SKIP_DEPS" -eq 0 ]; then
    log "[1/7] Install Python dependencies ($PY)"
    "$PY" -m pip install --upgrade pip
    "$PY" -m pip install -r requirements.txt pyinstaller
else
    log "[1/7] Skipping dependency install (--skip-deps)"
fi

# --- 2/7 PyInstaller bundle ------------------------------------------------
log "[2/7] Build the application bundle (PyInstaller)"
"$PY" -m PyInstaller --noconfirm --clean --windowed --name "$APP_NAME" \
    --icon "assets/neon.png" \
    --add-data "ui.html:." \
    --add-data "change_region.sh:." \
    --add-data "assets:assets" \
    --add-data "samsung-belet/BeletSamsungClient-unsigned.wgt:samsung-belet" \
    --add-data "belet_samsung_native:belet_samsung_native" \
    --add-data "belet_vidaa_client:belet_vidaa_client" \
    --hidden-import webview.platforms.gtk \
    --collect-submodules webview \
    --collect-data webview \
    --exclude-module PyQt5 \
    --exclude-module PyQt5.QtWebEngineWidgets \
    --exclude-module PyQt5.QtWebEngineCore \
    --exclude-module tkinter \
    app_linux.py

# --- 3/7 AppDir skeleton ---------------------------------------------------
log "[3/7] Assemble the AppDir"
rm -rf "$APP_DIR"
mkdir -p "$APP_DIR/usr/bin" \
         "$APP_DIR/usr/lib/girepository-1.0" \
         "$APP_DIR/usr/share/applications" \
         "$APP_DIR/usr/share/icons/hicolor/256x256/apps"
cp -a "$BUNDLE" "$APP_DIR/usr/bin/$APP_NAME"
cp "assets/neon.png" "$APP_DIR/${APP_NAME}.png"
cp "assets/neon.png" "$APP_DIR/usr/share/icons/hicolor/256x256/apps/${APP_NAME}.png"

# --- 4/7 PyGObject (gi) + typelibs ----------------------------------------
log "[4/7] Bundle PyGObject and typelibs (best effort)"
BUNDLE_PY_VER="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
GI_PY=""
for candidate in "$PY" /usr/bin/python3 python3; do
    command -v "$candidate" >/dev/null 2>&1 || continue
    if ! "$candidate" -c 'import gi' >/dev/null 2>&1; then continue; fi
    cand_ver="$("$candidate" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    if [ "$cand_ver" = "$BUNDLE_PY_VER" ]; then
        GI_PY="$candidate"
        break
    fi
    warn "PyGObject found for Python $cand_ver, but the bundle uses $BUNDLE_PY_VER — cannot reuse it"
done

INTERNAL="$APP_DIR/usr/bin/$APP_NAME/_internal"
[ -d "$INTERNAL" ] || INTERNAL="$APP_DIR/usr/bin/$APP_NAME"
if [ -n "$GI_PY" ]; then
    GI_DIR="$("$GI_PY" -c 'import gi, os; print(os.path.dirname(gi.__file__))')"
    rm -rf "$INTERNAL/gi"
    cp -a "$GI_DIR" "$INTERNAL/gi"
    if ! compgen -G "$INTERNAL/gi/_gi*.so" >/dev/null; then
        warn "gi package copied without the _gi extension; the bundle will fall back to system python3-gi"
    fi
    echo "    PyGObject: $GI_DIR (Python $BUNDLE_PY_VER)"
else
    warn "No matching PyGObject found — the AppImage will use the target's python3-gi"
    warn "Install it on the build host with: sudo apt install python3-gi gir1.2-webkit2-4.1"
fi

TYPELIB_DIRS="/usr/lib/girepository-1.0 /usr/lib64/girepository-1.0 /usr/local/lib/girepository-1.0"
for extra in /usr/lib/*-linux-gnu /usr/lib64; do
    [ -d "$extra/girepository-1.0" ] && TYPELIB_DIRS="$TYPELIB_DIRS $extra/girepository-1.0"
done
TYPELIB_NAMES="GLib-2.0 GObject-2.0 Gio-2.0 GModule-2.0 Atk-1.0 cairo-1.0 GdkPixbuf-2.0 Pango-1.0
PangoCairo-1.0 Gdk-3.0 Gtk-3.0 Soup-2.4 Soup-3.0 WebKit2-4.0 WebKit2-4.1 JavaScriptCore-4.0
JavaScriptCore-4.1"
BUNDLED_TYPELIBS=0
for name in $TYPELIB_NAMES; do
    for dir in $TYPELIB_DIRS; do
        if [ -f "$dir/$name.typelib" ]; then
            cp -f "$dir/$name.typelib" "$APP_DIR/usr/lib/girepository-1.0/"
            BUNDLED_TYPELIBS=$((BUNDLED_TYPELIBS + 1))
            break
        fi
    done
done
echo "    Typelibs: $BUNDLED_TYPELIBS"
if [ "$BUNDLED_TYPELIBS" -eq 0 ]; then
    warn "No typelibs bundled — install gir1.2-webkit2-4.1 / gir1.2-gtk-3.0 on the build host"
fi

# --- 5/7 launcher + desktop entry ----------------------------------------
log "[5/7] Write AppRun and the desktop entry"
cat > "$APP_DIR/${APP_NAME}.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=NEON / LG webOS Region Console
GenericName=LG webOS & Samsung Tizen console
Comment=LG webOS region console, Samsung Tizen installer, Alem TV generator
Exec=${APP_NAME}
Icon=${APP_NAME}
Terminal=false
Categories=Utility;Network;
Keywords=LG;webOS;Samsung;Tizen;Region;VPN;
StartupWMClass=${APP_NAME}
EOF
cp "$APP_DIR/${APP_NAME}.desktop" "$APP_DIR/usr/share/applications/${APP_NAME}.desktop"

cat > "$APP_DIR/AppRun" <<'EOF'
#!/usr/bin/env bash
# AppImage entry point: point the GI stack at the bundled typelibs and the
# frozen Python at the bundled libpython, then start the app.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUNDLE="$HERE/usr/bin/NeonLGControl"

export GI_TYPELIB_PATH="$HERE/usr/lib/girepository-1.0${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"
export LD_LIBRARY_PATH="$BUNDLE/_internal:$HERE/usr/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export PATH="$BUNDLE:$PATH"
# WebKit on some NVIDIA/Wayland setups renders a blank window with DMABUF.
if [ -n "${NEON_SOFTWARE_RENDER:-}" ]; then
    export WEBKIT_DISABLE_DMABUF_RENDERER=1
    export WEBKIT_DISABLE_COMPOSITING_MODE=1
fi

exec "$BUNDLE/NeonLGControl" "$@"
EOF
chmod +x "$APP_DIR/AppRun"

# --- 6/7 AppImage ---------------------------------------------------------
if [ "$MAKE_APPIMAGE" -eq 0 ]; then
    log "[6/7] Skipping AppImage packaging (--no-appimage); AppDir is at $APP_DIR"
    exit 0
fi

log "[6/7] Package the AppImage"
TOOL_DIR="$(mktemp -d)"
AI_TOOL="$TOOL_DIR/appimagetool.AppImage"
case "$ARCH" in
    x86_64|aarch64) ;;
    *) warn "Unsupported architecture: $ARCH"; exit 1 ;;
esac
AI_URLS=(
    "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-${ARCH}.AppImage"
    "https://github.com/AppImage/AppImageKit/releases/download/13/obsolete-appimagetool-${ARCH}.AppImage"
)
downloaded=0
for url in "${AI_URLS[@]}"; do
    echo "    downloading $url"
    if curl -fsSL -o "$AI_TOOL" "$url"; then downloaded=1; break; fi
done
if [ "$downloaded" -eq 0 ]; then
    warn "Could not download appimagetool; the AppDir is ready at $APP_DIR"
    exit 1
fi
chmod +x "$AI_TOOL"

rm -f "$APPIMAGE"
# FUSE is often unavailable in containers/CI: --appimage-extract-and-run works
# everywhere and produces the same artifact. Flags differ between the maintained
# appimagetool and the legacy AppImageKit one, so try the known forms in order.
package_with_tool() {
    local -a variants=(
        "--appimage-extract-and-run --no-appstream"
        "--appimage-extract-and-run"
        "--no-appstream"
        ""
    )
    local flags
    for flags in "${variants[@]}"; do
        # shellcheck disable=SC2086
        if ARCH="$ARCH" "$AI_TOOL" $flags "$APP_DIR" "$APPIMAGE" >"$DIST/appimagetool.log" 2>&1 \
                && [ -s "$APPIMAGE" ]; then
            echo "    packager: appimagetool $flags"
            return 0
        fi
    done
    return 1
}

if ! package_with_tool; then
    warn "appimagetool failed; last output:"
    sed -n '1,40p' "$DIST/appimagetool.log" >&2 || true
    warn "The AppDir is still usable: $APP_DIR"
    exit 1
fi
chmod +x "$APPIMAGE"

# --- 7/7 verify -----------------------------------------------------------
log "[7/7] Verify the packaged AppImage"
set +e
"$APPIMAGE" --appimage-extract-and-run --self-check > "$DIST/selfcheck.log" 2>&1
SELFCHECK=$?
set -e
cat "$DIST/selfcheck.log" || true
if [ "$SELFCHECK" -ne 0 ]; then
    warn "Self-check reported problems (see dist/selfcheck.log)"
    if [ "$STRICT" -eq 1 ]; then
        warn "Failing the build because of --strict-check"
        exit 1
    fi
else
    echo "    Self-check OK"
fi

ls -lh "$APPIMAGE"
du -sh "$APP_DIR" | awk '{print "    AppDir size: " $1}'
echo
echo "Run with: ./$APPIMAGE"
echo "Diagnose: ./$APPIMAGE --self-check"
