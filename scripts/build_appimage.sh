#!/usr/bin/env bash
# Build NEON / LG webOS Region Console as a Linux AppImage.
#
#   scripts/build_appimage.sh [--skip-deps] [--strict-check] [--no-appimage]
#
#   --skip-deps      reuse the current interpreter instead of creating .build-venv-linux
#   --strict-check   fail the build if the packaged AppImage's --self-check fails
#   --no-appimage    stop after assembling dist/NeonLGControl.AppImage.d/AppDir
#
# The UI is rendered by pywebview through GTK 3 + WebKit2GTK, i.e. through
# PyGObject (`gi`). PyGObject is a C extension that is ABI-locked to the Python
# it was built for, so the bundle MUST be frozen with the same interpreter that
# owns `gi` — otherwise the AppImage starts and immediately dies with
# "No module named 'gi'". This script therefore picks the first interpreter that
# can `import gi`, builds a venv from it (--system-site-packages, so PyGObject
# stays visible) and freezes that. System GTK/WebKit *libraries* still come from
# the target machine: `--self-check` reports exactly which ones are missing.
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
BUILD_VENV="$ROOT/.build-venv-linux"
SKIP_DEPS=0
STRICT=0
MAKE_APPIMAGE=1

for arg in "$@"; do
    case "$arg" in
        --skip-deps) SKIP_DEPS=1 ;;
        --strict-check) STRICT=1 ;;
        --no-appimage) MAKE_APPIMAGE=0 ;;
        -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done

log() { printf '\n==> %s\n' "$*"; }
warn() { printf '    ! %s\n' "$*" >&2; }
info() { printf '    %s\n' "$*"; }

# --- 1/9 choose interpreter + a matching PyGObject ------------------------
log "[1/9] Select the build Python and a matching PyGObject"
BUILD_PY_VERSION="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
info "build interpreter: $PY ($("$PY" -c 'import sys; print(sys.version.split()[0])'), ABI cp${BUILD_PY_VERSION/./})"

# PyGObject is a C extension: it must come from a CPython with the same ABI as
# the one we freeze. It does not have to be *the same* interpreter, so the
# bundle can be frozen with a self-contained CPython while borrowing the
# distribution's gi (whose ABI tag is cp3XX, identical for every 3.XX patch).
GI_PY=""
for candidate in /usr/bin/python3 /usr/local/bin/python3 "$PY" python3; do
    command -v "$candidate" >/dev/null 2>&1 || continue
    "$candidate" -c 'import gi' >/dev/null 2>&1 || continue
    cand_ver="$("$candidate" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    if [ "$cand_ver" = "$BUILD_PY_VERSION" ]; then
        GI_PY="$candidate"
        break
    fi
    warn "PyGObject found for Python $cand_ver, build uses $BUILD_PY_VERSION — ABI would not match"
done
if [ -n "$GI_PY" ]; then
    info "PyGObject: $GI_PY ($("$GI_PY" -c 'import gi; print(gi.__version__)'))"
else
    warn "No PyGObject with a matching ABI — the AppImage will need python3-gi on the target"
    warn "Install one with: sudo apt install python3-gi gir1.2-webkit2-4.1"
fi

# --- 2/9 dependencies ------------------------------------------------------
log "[2/9] Install Python dependencies"
if [ "$SKIP_DEPS" -eq 1 ]; then
    info "Skipping install (--skip-deps), using $PY"
else
    rm -rf "$BUILD_VENV"
    if ! "$PY" -m venv --system-site-packages "$BUILD_VENV"; then
        warn "Could not create a virtualenv with $PY (install python3-venv)"
        exit 1
    fi
    "$BUILD_VENV/bin/python" -m pip install --upgrade pip
    "$BUILD_VENV/bin/python" -m pip install -r requirements.txt pyinstaller
    PY="$BUILD_VENV/bin/python"
fi
BUILD_PY="$PY"
[ -x "$BUILD_VENV/bin/python" ] && BUILD_PY="$BUILD_VENV/bin/python"

# --- 3/8 PyInstaller bundle ------------------------------------------------
log "[3/9] Build the application bundle (PyInstaller)"
GI_SITE_DIR=""
if [ -n "${GI_PY:-}" ]; then
    GI_SITE_DIR="$("$GI_PY" -c 'import gi, os; print(os.path.dirname(os.path.dirname(os.path.abspath(gi.__file__))))')"
    info "PyGObject site dir for analysis: $GI_SITE_DIR"
fi
# Exposing the distro's gi to the analyser makes PyInstaller follow
# gi -> gi.repository -> helper modules (optparse, ctypes.util, ...) instead of
# shipping a hand-copied package that misses its stdlib imports.
if [ -n "$GI_SITE_DIR" ]; then
    export PYTHONPATH="$GI_SITE_DIR${PYTHONPATH:+:$PYTHONPATH}"
fi
"$BUILD_PY" -m PyInstaller --noconfirm --clean --windowed --name "$APP_NAME" \
    --icon "assets/neon.png" \
    --add-data "ui.html:." \
    --add-data "change_region.sh:." \
    --add-data "assets:assets" \
    --add-data "samsung-belet/BeletSamsungClient-unsigned.wgt:samsung-belet" \
    --add-data "belet_samsung_native:belet_samsung_native" \
    --add-data "belet_vidaa_client:belet_vidaa_client" \
    --hidden-import webview.platforms.gtk \
    --hidden-import gi \
    --hidden-import gi.repository \
    --hidden-import gi.repository.GLib \
    --hidden-import gi.repository.GObject \
    --hidden-import gi.repository.Gtk \
    --hidden-import gi.repository.Gdk \
    --hidden-import gi.repository.WebKit2 \
    --hidden-import gi.repository.Soup \
    --hidden-import optparse \
    --hidden-import _struct \
    --hidden-import _ctypes \
    --hidden-import zlib \
    --collect-submodules webview \
    --collect-data webview \
    --exclude-module PyQt5 \
    --exclude-module PyQt5.QtWebEngineWidgets \
    --exclude-module PyQt5.QtWebEngineCore \
    --exclude-module tkinter \
    app_linux.py

unset PYTHONPATH || true
info "frozen with: $("$BUILD_PY" -c 'import sys; print(sys.executable, sys.version.split()[0])')"
info "stdlib: $("$BUILD_PY" -c 'import sysconfig; print(sysconfig.get_paths()["platstdlib"])')"

# PyInstaller leaves out C extensions it believes are built into the interpreter.
# On Debian/Ubuntu most of them live in lib-dynload, and a frozen interpreter
# that lacks e.g. _struct dies with "No module named '_struct'" — so make sure
# every stdlib extension module of the frozen interpreter is present.
INTERNAL_DIR="$DIST/$APP_NAME/_internal"
[ -d "$INTERNAL_DIR" ] || INTERNAL_DIR="$DIST/$APP_NAME"
STDLIB_DYNLOAD="$("$BUILD_PY" -c 'import sysconfig, os; print(os.path.join(sysconfig.get_paths()["platstdlib"], "lib-dynload"))')"
COPIED_EXT=0
if [ -d "$STDLIB_DYNLOAD" ]; then
    for so in "$STDLIB_DYNLOAD"/*.so; do
        [ -e "$so" ] || continue
        base="$(basename "$so")"
        if [ ! -e "$INTERNAL_DIR/$base" ]; then
            cp -f "$so" "$INTERNAL_DIR/$base"
            COPIED_EXT=$((COPIED_EXT + 1))
        fi
    done
fi
info "stdlib extension modules added from $STDLIB_DYNLOAD: $COPIED_EXT"

# Facts for CI diagnostics (the job log is not always reachable).
{
    echo "executable: $("$BUILD_PY" -c 'import sys; print(sys.executable)')"
    echo "version: $("$BUILD_PY" -c 'import sys; print(sys.version.split()[0])')"
    echo "buildin _*: $("$BUILD_PY" -c 'import sys; print(" ".join(sorted(m for m in sys.builtin_module_names if m.startswith("_"))))')"
    echo "platstdlib: $("$BUILD_PY" -c 'import sysconfig; print(sysconfig.get_paths()["platstdlib"])')"
    echo "lib-dynload: $STDLIB_DYNLOAD"
    echo "dynload _struct: $(ls "$STDLIB_DYNLOAD"/_struct* 2>/dev/null | tr '\n' ' ')"
    echo "bundle _struct: $(ls "$INTERNAL_DIR"/_struct* 2>/dev/null | tr '\n' ' ')"
} > "$DIST/build-env.txt"
sed -n '1,10p' "$DIST/build-env.txt" | sed 's/^/    /' || true

INTERNAL_DIR="$DIST/$APP_NAME/_internal"
[ -d "$INTERNAL_DIR" ] || INTERNAL_DIR="$DIST/$APP_NAME"
if [ -d "$INTERNAL_DIR/gi" ] && compgen -G "$INTERNAL_DIR/gi/_gi*.so" >/dev/null; then
    info "PyGObject bundled by PyInstaller"
elif [ -z "${GI_PY:-}" ]; then
    warn "PyGObject is not bundled and not available — the target needs python3-gi"
else
    GI_DIR="$("$GI_PY" -c 'import gi, os; print(os.path.dirname(gi.__file__))')"
    rm -rf "$INTERNAL_DIR/gi"
    cp -a "$GI_DIR" "$INTERNAL_DIR/gi"
    if compgen -G "$INTERNAL_DIR/gi/_gi*.so" >/dev/null; then
        info "PyGObject copied from $GI_DIR (ABI cp${BUILD_PY_VERSION/./})"
    else
        warn "gi copied without the _gi extension — target needs python3-gi"
    fi
fi

# Smoke-test the raw bundle before packaging: if this fails, the problem is in
# the freeze (missing extension/stdlib), not in the AppImage layer.
log "[3b/9] Smoke-test the frozen bundle"
set +e
"$BUNDLE/$APP_NAME" --self-check > "$DIST/frozen-selfcheck.log" 2>&1
FROZEN_CHECK=$?
set -e
sed -n '1,40p' "$DIST/frozen-selfcheck.log" || true
if [ "$FROZEN_CHECK" -ne 0 ]; then
    warn "The frozen bundle does not start on the build host (exit $FROZEN_CHECK)"
    warn "Missing extensions: $(find "$BUNDLE" -name '_struct*' -o -name '_ctypes*' | head -3 | tr '\n' ' ')"
    if [ "$STRICT" -eq 1 ]; then
        warn "Failing the build because of --strict-check"
        exit 1
    fi
fi

# --- 4/8 AppDir skeleton ---------------------------------------------------
log "[4/9] Assemble the AppDir"
rm -rf "$APP_DIR"
mkdir -p "$APP_DIR/usr/bin" \
         "$APP_DIR/usr/lib/girepository-1.0" \
         "$APP_DIR/usr/share/applications" \
         "$APP_DIR/usr/share/icons/hicolor/256x256/apps"
cp -a "$BUNDLE" "$APP_DIR/usr/bin/$APP_NAME"
cp "assets/neon.png" "$APP_DIR/${APP_NAME}.png"
cp "assets/neon.png" "$APP_DIR/usr/share/icons/hicolor/256x256/apps/${APP_NAME}.png"

# --- 5/9 typelibs ----------------------------------------------------------
log "[5/9] Add typelibs to the AppDir"
INTERNAL="$APP_DIR/usr/bin/$APP_NAME/_internal"
[ -d "$INTERNAL" ] || INTERNAL="$APP_DIR/usr/bin/$APP_NAME"
if [ -d "$INTERNAL/gi" ]; then
    info "bundled gi: $INTERNAL/gi"
else
    warn "no gi inside the AppDir — the target needs python3-gi"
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
info "Typelibs bundled: $BUNDLED_TYPELIBS"
if [ "$BUNDLED_TYPELIBS" -eq 0 ]; then
    warn "No typelibs found — install gir1.2-gtk-3.0 and gir1.2-webkit2-4.1 on the build host"
fi

# --- 6/8 launcher + desktop entry ----------------------------------------
log "[6/9] Write AppRun and the desktop entry"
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

# Smoke-test through AppRun: this is the exact environment the AppImage uses
# (bundled typelibs, LD_LIBRARY_PATH). A failure here means the launcher
# environment is wrong, not PyInstaller and not appimagetool.
log "[6b/9] Smoke-test the AppDir through AppRun"
set +e
"$APP_DIR/AppRun" --self-check > "$DIST/appdir-selfcheck.log" 2>&1
APPDIR_CHECK=$?
set -e
sed -n '1,40p' "$DIST/appdir-selfcheck.log" || true
if [ "$APPDIR_CHECK" -ne 0 ]; then
    warn "AppRun cannot start the UI stack on the build host (exit $APPDIR_CHECK)"
    if [ "$STRICT" -eq 1 ]; then
        warn "Failing the build because of --strict-check"
        exit 1
    fi
fi

# --- 7/8 AppImage ---------------------------------------------------------
if [ "$MAKE_APPIMAGE" -eq 0 ]; then
    log "[7/9] Skipping AppImage packaging (--no-appimage); AppDir is at $APP_DIR"
    exit 0
fi

log "[7/9] Package the AppImage"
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
    info "downloading $url"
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
            info "packager: appimagetool $flags"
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

# --- 8/8 verify -----------------------------------------------------------
log "[8/9] Verify the packaged AppImage"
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
    info "Self-check OK"
fi

ls -lh "$APPIMAGE"
du -sh "$APP_DIR" | awk '{print "    AppDir size: " $1}'
echo
echo "Run with:  ./$APPIMAGE"
echo "Diagnose:  ./$APPIMAGE --self-check"
