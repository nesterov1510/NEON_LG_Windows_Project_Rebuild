"""Linux desktop launcher for NEON / LG webOS Region Console.

Runs the same WebView UI as the Windows build through pywebview's GTK 3 +
WebKit2GTK backend. VPN/hotspot features are Windows-only and report a friendly
error on other platforms; Samsung Tizen install/launch (SDB over TCP) and Alem TV
generation work everywhere.

The GTK/WebKit stack cannot be bundled reliably for every distribution, so the
launcher never fails with a bare ``ImportError``:

    ./NeonLGControl.AppImage --self-check    # what is present / what is missing
    ./NeonLGControl.AppImage --software-render
                                             # WebKit without DMABUF (blank window
                                             # on some NVIDIA/Wayland setups)
"""
import os
import platform
import sys

APP_TITLE = 'NEON / LG webOS Region Console'
APP_VERSION = '2.0'

# Packages that provide the GTK 3 / WebKit2GTK runtime the web UI needs.
APT_PACKAGES = 'python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 libwebkit2gtk-4.1-0'
APT_ALTERNATIVE = 'gir1.2-webkit2-4.0 libwebkit2gtk-4.0-37'

WEBKIT_NAMESPACES = (('WebKit2', '4.1'), ('WebKit2', '4.0'))
REQUIRED_TYPELIBS = ('Gtk-3.0', 'Gdk-3.0', 'WebKit2-4.1', 'WebKit2-4.0', 'Soup-3.0', 'Soup-2.4')


def _bundle_dir():
    return getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))


def girepository_dirs():
    """Typelib search path: bundled dirs first, then the usual system locations."""
    dirs = [d for d in os.environ.get('GI_TYPELIB_PATH', '').split(os.pathsep) if d]
    bundle = _bundle_dir()
    dirs += [
        os.path.join(bundle, 'girepository-1.0'),
        # AppImage layout: usr/bin/<bundle>/... with typelibs in usr/lib/...
        os.path.join(bundle, '..', '..', '..', 'lib', 'girepository-1.0'),
    ]
    for prefix in ('/usr/lib', '/usr/lib64', '/usr/local/lib'):
        try:
            entries = os.listdir(prefix)
        except OSError:
            continue
        dirs.append(os.path.join(prefix, 'girepository-1.0'))
        for entry in entries:
            if entry.endswith('-linux-gnu') or entry in ('girepository-1.0',):
                dirs.append(os.path.join(prefix, entry, 'girepository-1.0'))
    seen, unique = set(), []
    for path in dirs:
        if not path or path in seen:
            continue
        seen.add(path)
        if os.path.isdir(path):
            unique.append(os.path.abspath(path))
    return unique


def find_typelib(name):
    for directory in girepository_dirs():
        candidate = os.path.join(directory, name + '.typelib')
        if os.path.isfile(candidate):
            return candidate
    return None


def _probe_gi():
    try:
        import gi  # noqa: F401
    except Exception as exc:  # ImportError, OSError (missing libgirepository), ...
        return None, f'{type(exc).__name__}: {exc}'
    return gi, None


def probe_webview():
    """Import pywebview (the GUI layer) and report why it failed, if it did."""
    try:
        import webview  # noqa: F401
    except Exception as exc:
        return None, f'{type(exc).__name__}: {exc}'
    return 'available', None


def find_runtime_library(*names):
    """Return the first SONAME found by the dynamic loader (via ldconfig/gcc)."""
    import ctypes.util

    for name in names:
        try:
            if ctypes.util.find_library(name):
                return name
        except Exception:  # pragma: no cover - defensive
            continue
    return None


def probe_webkit(gi):
    """Return (namespace, version) of the first usable WebKit2 binding."""
    for namespace, version in WEBKIT_NAMESPACES:
        try:
            gi.require_version(namespace, version)
            __import__('gi.repository.' + namespace, fromlist=[namespace])
        except Exception:
            continue
        return namespace, version
    return None


def probe_gtk(gi):
    try:
        gi.require_version('Gtk', '3.0')
        __import__('gi.repository.Gtk', fromlist=['Gtk'])
    except Exception as exc:
        return None, f'{type(exc).__name__}: {exc}'
    return '3.0', None


def collect_diagnostics():
    """Everything `--self-check` reports, as a list of (label, value, ok) rows."""
    rows = []
    frozen = bool(getattr(sys, 'frozen', False))
    rows.append(('Python', f'{platform.python_version()} '
                           f'({"bundled" if frozen else "system"})', True))
    try:
        os_release = platform.freedesktop_os_release()
    except (AttributeError, OSError):
        os_release = {}
    distro = os_release.get('PRETTY_NAME') or platform.platform()
    rows.append(('System', f'{distro} / {platform.machine()}', True))
    rows.append(('Bundle', _bundle_dir(), True))

    gi, gi_error = _probe_gi()
    rows.append(('PyGObject (gi)', 'available' if gi else f'missing ({gi_error})', bool(gi)))

    if gi is not None:
        gtk_version, gtk_error = probe_gtk(gi)
        rows.append(('GTK 3', f'{gtk_version}' if gtk_version else f'missing ({gtk_error})',
                     bool(gtk_version)))
        webkit = probe_webkit(gi)
        rows.append(('WebKit2', f'{webkit[0]} {webkit[1]}' if webkit else 'missing', bool(webkit)))
    else:
        rows.append(('GTK 3', 'not checked (no gi)', False))
        rows.append(('WebKit2', 'not checked (no gi)', False))

    for name in REQUIRED_TYPELIBS:
        path = find_typelib(name)
        rows.append((f'typelib {name}', path or 'not found', bool(path)))

    # Typelibs only describe the API: the shared library is loaded on first use,
    # so check the SONAMEs explicitly. A missing libwebkit2gtk is the classic
    # reason a freshly built AppImage opens nothing on a minimal desktop.
    gtk_lib = find_runtime_library('gtk-3')
    rows.append(('libgtk-3 runtime', gtk_lib or 'not found', bool(gtk_lib)))
    webkit_lib = find_runtime_library('webkit2gtk-4.1', 'webkit2gtk-4.0')
    rows.append(('libwebkit2gtk runtime', webkit_lib or 'not found', bool(webkit_lib)))

    # Android TV / ADB works without the adb binary (the protocol is built in),
    # it only needs "cryptography" for the RSA handshake.
    try:
        import android_adb
        engine_ok = android_adb.rsa is not None
        rows.append(('ADB (Android TV)', 'ready (RSA auth built in)' if engine_ok
                     else 'needs the "cryptography" package', engine_ok))
    except Exception as exc:  # pragma: no cover - defensive
        rows.append(('ADB (Android TV)', f'missing ({exc})', False))
    try:
        import android_adb as _adb
        adb_binary = _adb.find_adb_binary()
    except Exception:  # pragma: no cover - defensive
        adb_binary = ''
    rows.append(('adb binary (pairing)', adb_binary or
                 'not installed — optional, only for Android 11+ pairing', True))

    webview_status, webview_error = probe_webview()
    rows.append(('pywebview', webview_status or f'missing ({webview_error})', bool(webview_status)))

    from core import resource
    try:
        ui_path = resource('ui.html')
        ui_ok = os.path.isfile(ui_path)
    except Exception:  # pragma: no cover - defensive
        ui_path, ui_ok = 'ui.html', os.path.isfile('ui.html')
    rows.append(('ui.html', ui_path if ui_ok else f'{ui_path} (missing)', ui_ok))

    storage = webview_storage_path()
    try:
        os.makedirs(storage, exist_ok=True)
        writable = os.access(storage, os.W_OK)
    except OSError:
        writable = False
    rows.append(('Profile dir', storage, writable))
    return rows


def run_self_check():
    rows = collect_diagnostics()
    width = max(len(label) for label, _value, _ok in rows)
    print(f'{APP_TITLE} {APP_VERSION} — Linux self-check')
    for label, value, ok in rows:
        print(f'  {"OK  " if ok else "FAIL"}  {label.ljust(width)}  {value}')
    # Typelib rows are informational: only one WebKit2 branch (4.1 or 4.0) and
    # one Soup branch can exist on a given system, so "missing" is expected there.
    blocking = [label for label, _value, ok in rows if not ok and not label.startswith('typelib ')]
    print()
    if blocking:
        print(f'Result: NOT ready — {", ".join(blocking)}')
        print(f'Install the runtime:  sudo apt install {APT_PACKAGES}')
        print(f'Older Tizen-era distros:  sudo apt install {APT_ALTERNATIVE}')
        return 1
    print('Result: OK — NEON can start the WebView UI')
    return 0


def print_backend_help(error):
    print(f'NEON cannot start the WebView UI on this system.\n\n  {type(error).__name__}: {error}\n',
          file=sys.stderr)
    print('The GTK 3 / WebKit2GTK runtime is missing or incomplete. Install it with:\n'
          f'  sudo apt install {APT_PACKAGES}\n'
          f'  # Debian 11 / Ubuntu 20.04: sudo apt install {APT_ALTERNATIVE}\n', file=sys.stderr)
    print('Then verify with:\n  NeonLGControl.AppImage --self-check\n', file=sys.stderr)
    print('If the window opens but stays blank, retry with:\n'
          '  NeonLGControl.AppImage --software-render\n', file=sys.stderr)


def webview_storage_path():
    """Persistent WebView profile dir (XDG data home).

    pywebview runs in private mode by default, which wipes cookies and
    localStorage on every exit. The Alem TV client stores the terminal MAC
    (alem_mac) and session id (alem_sid) in localStorage, so without a
    persistent profile every relaunch would ask for login/password again.
    """
    base = os.environ.get('XDG_DATA_HOME') or os.path.join(
        os.path.expanduser('~'), '.local', 'share')
    return os.path.join(base, 'NEON_LG_Windows_Project')


def run_gui():
    import webview

    from core import Api, resource

    with open(resource('ui.html'), 'r', encoding='utf-8') as f:
        html = f.read()
    api = Api()
    file_dialog_enum = getattr(webview, 'FileDialog', None)
    api.open_dialog_type = getattr(file_dialog_enum, 'OPEN', None) or getattr(webview, 'OPEN_DIALOG', 10)
    window = webview.create_window(
        APP_TITLE,
        html=html,
        js_api=api,
        width=1440,
        height=920,
        min_size=(940, 680),
        background_color='#060a08',
    )
    api.window = window
    storage_path = webview_storage_path()
    os.makedirs(storage_path, exist_ok=True)
    try:
        webview.start(debug=False, private_mode=False, storage_path=storage_path)
    finally:
        api.close()


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if '--version' in args or '-V' in args:
        print(f'{APP_TITLE} {APP_VERSION}')
        return 0
    if '--self-check' in args or '--check' in args:
        return run_self_check()
    if '--help' in args or '-h' in args:
        print(f'{APP_TITLE} {APP_VERSION}\n\n'
              'Usage: NeonLGControl [--self-check] [--software-render] [--version]\n'
              '  --self-check       report the GTK/WebKit runtime status and exit\n'
              '  --software-render  disable WebKit DMABUF rendering (fixes blank windows)\n')
        return 0
    if '--software-render' in args or os.environ.get('NEON_SOFTWARE_RENDER'):
        os.environ.setdefault('WEBKIT_DISABLE_DMABUF_RENDERER', '1')
        os.environ.setdefault('WEBKIT_DISABLE_COMPOSITING_MODE', '1')

    try:
        run_gui()
    except Exception as exc:  # missing gi/webkit, no display, WebKit crash, ...
        print_backend_help(exc)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
