"""Tests for the Linux launcher diagnostics (app_linux.py).

The GTK/WebKit runtime is a system dependency, so the launcher's value on a
user machine is the `--self-check` report: it must never raise, and it must name
the exact apt packages when something is missing.
"""
import pytest

import app_linux


def test_self_check_flags_missing_runtime(monkeypatch, capsys):
    monkeypatch.setattr(app_linux, 'probe_webview', lambda: ('available', None))
    monkeypatch.setattr(app_linux, '_probe_gi',
                        lambda: (None, 'ModuleNotFoundError: No module named gi'))
    monkeypatch.setattr(app_linux, 'find_typelib', lambda name: None)
    monkeypatch.setattr(app_linux, 'find_runtime_library', lambda *names: None)

    assert app_linux.main(['--self-check']) == 1
    out = capsys.readouterr().out
    assert 'FAIL  PyGObject (gi)' in out
    assert 'libwebkit2gtk runtime' in out
    assert 'Result: NOT ready' in out
    assert 'sudo apt install' in out
    assert 'gir1.2-webkit2-4.1' in out


def test_self_check_ok_when_runtime_present(monkeypatch, capsys, tmp_path):
    # pywebview is a Windows/HTML dependency of the launcher only: on hosts that
    # do not install it (e.g. the Windows 8.1 test job), patch the probe instead.
    monkeypatch.setattr(app_linux, 'probe_webview', lambda: ('available', None))
    monkeypatch.setattr(app_linux, '_probe_gi', lambda: (object(), None))
    monkeypatch.setattr(app_linux, 'probe_gtk', lambda gi: ('3.0', None))
    monkeypatch.setattr(app_linux, 'probe_webkit', lambda gi: ('WebKit2', '4.1'))
    monkeypatch.setattr(app_linux, 'find_typelib', lambda name: f'/usr/lib/{name}.typelib')
    monkeypatch.setattr(app_linux, 'find_runtime_library', lambda *names: names[0])
    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path))

    assert app_linux.main(['--check']) == 0
    out = capsys.readouterr().out
    assert 'WebKit2 4.1' in out
    assert 'Result: OK' in out


def test_self_check_reports_gtk4_only_system(monkeypatch, capsys, tmp_path):
    """A GTK4-only distro has no Gtk-3.0 namespace: must be reported, not crash."""
    monkeypatch.setattr(app_linux, 'probe_webview', lambda: ('available', None))
    monkeypatch.setattr(app_linux, '_probe_gi', lambda: (object(), None))
    monkeypatch.setattr(app_linux, 'probe_gtk',
                        lambda gi: (None, "ValueError: Namespace Gtk not available for version 3.0"))
    monkeypatch.setattr(app_linux, 'probe_webkit', lambda gi: None)
    monkeypatch.setattr(app_linux, 'find_typelib', lambda name: None)
    monkeypatch.setattr(app_linux, 'find_runtime_library', lambda *names: None)
    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path))

    assert app_linux.main(['--self-check']) == 1
    out = capsys.readouterr().out
    assert 'Namespace Gtk not available' in out
    assert 'WebKit2' in out


def test_version_and_help(capsys):
    assert app_linux.main(['--version']) == 0
    assert 'NEON' in capsys.readouterr().out
    assert app_linux.main(['--help']) == 0
    assert '--self-check' in capsys.readouterr().out


def test_missing_backend_prints_install_hint(monkeypatch, capsys):
    def boom():
        raise ImportError('cannot import name WebKit2')

    monkeypatch.setattr(app_linux, 'run_gui', boom)
    assert app_linux.main([]) == 2
    err = capsys.readouterr().err
    assert 'cannot import name WebKit2' in err
    assert 'sudo apt install' in err
    assert '--software-render' in err


def test_software_render_sets_webkit_env(monkeypatch):
    seen = {}

    def fake_gui():
        import os
        seen['dmabuf'] = os.environ.get('WEBKIT_DISABLE_DMABUF_RENDERER')
        seen['compositing'] = os.environ.get('WEBKIT_DISABLE_COMPOSITING_MODE')

    monkeypatch.delenv('WEBKIT_DISABLE_DMABUF_RENDERER', raising=False)
    monkeypatch.delenv('WEBKIT_DISABLE_COMPOSITING_MODE', raising=False)
    monkeypatch.setattr(app_linux, 'run_gui', fake_gui)

    assert app_linux.main(['--software-render']) == 0
    assert seen == {'dmabuf': '1', 'compositing': '1'}


def test_girepository_dirs_prefers_bundle(monkeypatch, tmp_path):
    bundle = tmp_path / 'bundle'
    (bundle / 'girepository-1.0').mkdir(parents=True)
    (tmp_path / 'extra').mkdir()
    monkeypatch.setattr(app_linux, '_bundle_dir', lambda: str(bundle))
    monkeypatch.setenv('GI_TYPELIB_PATH', str(tmp_path / 'extra'))

    dirs = app_linux.girepository_dirs()
    assert dirs[0] == str(tmp_path / 'extra')
    assert str(bundle / 'girepository-1.0') in dirs


def test_find_typelib_in_bundle(monkeypatch, tmp_path):
    bundle = tmp_path / 'bundle'
    typelibs = bundle / 'girepository-1.0'
    typelibs.mkdir(parents=True)
    (typelibs / 'WebKit2-4.1.typelib').write_bytes(b'fake')
    monkeypatch.setattr(app_linux, '_bundle_dir', lambda: str(bundle))
    monkeypatch.delenv('GI_TYPELIB_PATH', raising=False)

    assert app_linux.find_typelib('WebKit2-4.1') == str(typelibs / 'WebKit2-4.1.typelib')
    assert app_linux.find_typelib('WebKit2-4.0') is None


@pytest.mark.parametrize('argv', [['--self-check'], [], ['--version']])
def test_main_never_raises_without_gi(monkeypatch, argv, capsys):
    """On a machine without PyGObject `main()` returns a code instead of crashing."""
    monkeypatch.setattr(app_linux, '_probe_gi', lambda: (None, 'ModuleNotFoundError'))
    monkeypatch.setattr(app_linux, 'find_typelib', lambda name: None)
    monkeypatch.setattr(app_linux, 'find_runtime_library', lambda *names: None)
    if not argv:
        def boom():
            raise ImportError('no gi')
        monkeypatch.setattr(app_linux, 'run_gui', boom)
    assert app_linux.main(argv) in (0, 1, 2)
