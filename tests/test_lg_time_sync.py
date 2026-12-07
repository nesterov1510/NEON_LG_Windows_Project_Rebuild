"""LG webOS clock repair: unprivileged luna payloads, LAN time source and the Api action."""

import json
import os
import shutil
import subprocess
import urllib.request
from unittest import mock

import pytest

import lg_time_sync
from core import Api

PC_EPOCH = 1767225600  # 2026-01-01T00:00:00Z

# The generated watchdogs are POSIX shell scripts; Windows CI has no `sh`.
SH_BIN = shutil.which('sh')
# These two run the generated script against a fake luna bus and assert that a
# non-root session cannot silently "set" the clock; Git Bash on Windows reports
# success for `date -s`, so the check only makes sense on Linux/macOS.
posix_sh = pytest.mark.skipif(
    os.name == 'nt' or SH_BIN is None,
    reason='needs a POSIX shell where date -s is refused for non-root users',
)


def test_pc_time_payload_and_epoch_parsing():
    payload = lg_time_sync.pc_time_payload(PC_EPOCH)
    assert payload == {'epoch': PC_EPOCH, 'iso': '2026-01-01T00:00:00Z', 'local': '2026-01-01 00:00:00'}
    assert lg_time_sync.parse_epoch('1767225600\n') == PC_EPOCH
    assert lg_time_sync.parse_epoch('bash: date: not found') is None
    assert lg_time_sync.parse_epoch('12') is None


def test_host_validation_blocks_shell_injection():
    assert lg_time_sync.valid_host('192.168.1.10')
    assert lg_time_sync.valid_host('tv.lan')
    assert not lg_time_sync.valid_host('192.168.1.1; rm -rf /')
    assert not lg_time_sync.valid_host('$(reboot)')
    assert not lg_time_sync.valid_host('')
    with pytest.raises(ValueError):
        lg_time_sync.build_watchdog_script('192.168.1.10 && reboot')


def test_set_time_commands_are_unprivileged_first():
    """luna (no root) must be tried before ``date -s`` (root-only, errno 13)."""
    commands = lg_time_sync.build_set_time_commands(PC_EPOCH, '/media/developer/temp')
    joined = '\n'.join(commands)
    assert 'neon_settime.js' in commands[0]
    assert 'luna://com.webos.service.systemservice/clock/setTime' in joined
    assert 'luna://com.palm.systemservice/time/setSystemTime' in joined
    assert 'luna-send-pub' in joined
    first_date = next(i for i, c in enumerate(commands) if c.startswith('date '))
    last_luna = max(i for i, c in enumerate(commands) if 'luna' in c)
    assert last_luna < first_date, 'date -s must stay a last resort'
    assert all('NODE_PATH=/usr/lib/node_modules' in c for c in commands if 'neon_settime.js' in c)
    # seconds, not milliseconds: clock/setTime takes {"utc": <seconds since epoch>}
    assert str(PC_EPOCH) in commands[0]
    assert str(PC_EPOCH * 1000) not in joined


def test_settime_js_speaks_palmbus_and_reports_a_verdict():
    js = lg_time_sync.build_settime_js()
    assert 'require("palmbus")' in js
    assert 'pmloglib' in js  # the prisoner shell lacks the native logger
    assert 'NEON_TIME_OK' in js and 'NEON_TIME_DENIED' in js
    assert 'params.source' in js
    node_bin = shutil.which('node')
    if node_bin:
        import tempfile
        fd, path = tempfile.mkstemp(suffix='.js')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as fh:
                fh.write(js)
            check = subprocess.run([node_bin, '--check', path], capture_output=True, text=True)
            assert check.returncode == 0, check.stderr
        finally:
            os.unlink(path)


@pytest.fixture()
def fake_palmbus(tmp_path):
    """A palmbus stand-in that accepts clock writes and rejects the legacy names."""
    mod = tmp_path / 'palmbus.js'
    mod.write_text(
        "var Emitter = require('events').EventEmitter;\n"
        "function Handle(n, f) { if (!(this instanceof Handle)) return new Handle(n, f); Emitter.call(this); }\n"
        "Handle.prototype = Object.create(Emitter.prototype);\n"
        "Handle.prototype.call = function (uri, payload) {\n"
        "  var ev = new Emitter();\n"
        "  setTimeout(function () {\n"
        "    var params = JSON.parse(payload);\n"
        "    var ok = !!params.utc && uri.indexOf('/clock/setTime') !== -1;\n"
        "    var reply = ok ? { returnValue: true, utc: params.utc }\n"
        "                   : { returnValue: false, errorText: 'Denied method call' };\n"
        "    ev.emit('response', { payload: function () { return JSON.stringify(reply); } });\n"
        "  }, 5);\n"
        "  return ev;\n"
        "};\n"
        "module.exports = { Handle: Handle };\n",
        encoding='utf-8',
    )
    return str(tmp_path)


@posix_sh
def test_watchdog_script_survives_luna_and_restores_stamp(tmp_path, fake_palmbus):
    """The on-TV script sets the clock through palmbus and keeps the stamp locally."""
    script = lg_time_sync.build_watchdog_script('127.0.0.1', 18772, str(tmp_path), interval=30)
    assert '\r' not in script
    assert 'no root, no Homebrew' in script
    assert lg_time_sync.SETTIME_JS_NAME in script
    assert "$SELF_DIR/%s" % lg_time_sync.STAMP_NAME in script
    assert '/var/lib/webosbrew' not in script
    assert 'luna-send-pub' in script

    script_path = tmp_path / lg_time_sync.WATCHDOG_NAME
    script_path.write_text(script, encoding='utf-8')
    (tmp_path / lg_time_sync.SETTIME_JS_NAME).write_text(lg_time_sync.build_settime_js(), encoding='utf-8')
    env = dict(os.environ, NODE_PATH=fake_palmbus)

    check = subprocess.run([SH_BIN, '-n', str(script_path)], capture_output=True, text=True)
    assert check.returncode == 0, check.stderr

    set_run = subprocess.run([SH_BIN, str(script_path), 'set', str(PC_EPOCH)],
                             capture_output=True, text=True, env=env, timeout=60)
    assert set_run.returncode == 0, set_run.stdout + set_run.stderr
    assert 'NEON_TIME_OK' in set_run.stdout
    assert 'NEON_TIME_SET' in set_run.stdout
    assert (tmp_path / lg_time_sync.STAMP_NAME).read_text().strip() == str(PC_EPOCH)

    server = lg_time_sync.TimeSourceServer(host='127.0.0.1', port=18772, clock=lambda: PC_EPOCH + 600)
    server.start()
    try:
        once_run = subprocess.run([SH_BIN, str(script_path), 'once'], capture_output=True, text=True,
                                  env=env, timeout=60)
    finally:
        server.stop()
    assert once_run.returncode == 0, once_run.stdout + once_run.stderr
    assert (tmp_path / lg_time_sync.STAMP_NAME).read_text().strip() == str(PC_EPOCH + 600)


@posix_sh
def test_watchdog_script_falls_back_when_palmbus_is_missing(tmp_path):
    """Without the palmbus module the script must not abort before the date fallback."""
    script = lg_time_sync.build_watchdog_script('127.0.0.1', 18772, str(tmp_path))
    script_path = tmp_path / lg_time_sync.WATCHDOG_NAME
    script_path.write_text(script, encoding='utf-8')
    (tmp_path / lg_time_sync.SETTIME_JS_NAME).write_text(lg_time_sync.build_settime_js(), encoding='utf-8')
    env = dict(os.environ, NODE_PATH=str(tmp_path / 'empty'))
    run = subprocess.run([SH_BIN, str(script_path), 'set', str(PC_EPOCH)],
                         capture_output=True, text=True, env=env, timeout=60)
    # Non-root here, so the date fallback fails too — but the script reports the luna
    # refusal instead of dying, and never claims success.
    assert 'NEON_TIME_OK' not in run.stdout
    assert 'NEON_TIME_NO_PALMBUS' in run.stdout or '[!] luna:' in run.stdout


def test_init_script_and_launch_command_reference_the_watchdog(tmp_path):
    script_path = str(tmp_path / lg_time_sync.WATCHDOG_NAME)
    launch = lg_time_sync.build_launch_command(script_path)
    assert script_path in launch
    assert 'loop' in launch
    assert 'NEON_WATCHDOG_RUNNING' in launch
    assert 'nohup' in launch
    assert not hasattr(lg_time_sync, 'build_init_script'), 'no boot hook: it needs root/Homebrew'


def test_time_source_server_serves_epoch_and_json():
    server = lg_time_sync.TimeSourceServer(host='127.0.0.1', port=0, clock=lambda: PC_EPOCH)
    port = server.start()
    try:
        assert server.running
        with urllib.request.urlopen('http://127.0.0.1:%d/time.txt' % port, timeout=5) as resp:
            assert resp.read().decode() == str(PC_EPOCH)
        with urllib.request.urlopen('http://127.0.0.1:%d/time' % port, timeout=5) as resp:
            assert json.loads(resp.read().decode())['epoch'] == PC_EPOCH
        assert server.start() == port, 'second start reuses the running server'
    finally:
        server.stop()
    assert not server.running


def _api(tmp_path, monkeypatch):
    monkeypatch.setenv('APPDATA', str(tmp_path))
    api = Api()
    api.client = mock.MagicMock()
    api.client.get_transport.return_value.is_active.return_value = True
    api.client.get_transport.return_value.sock.getsockname.return_value = ('192.168.1.50', 40000)
    return api


def test_sync_lg_time_requires_connection(tmp_path, monkeypatch):
    monkeypatch.setenv('APPDATA', str(tmp_path))
    api = Api()
    try:
        result = api.sync_lg_time()
    finally:
        api.client = None
        api.close()
    assert result['ok'] is False
    assert result['disconnected'] is True


def test_sync_lg_time_uses_luna_and_writes_only_to_the_temp_dir(tmp_path, monkeypatch):
    api = _api(tmp_path, monkeypatch)
    commands = []
    tv_clock = [PC_EPOCH - 600]
    uploaded = {}

    def fake_exec(command, lines, timeout=30):
        commands.append(command)
        if 'date -u +%s' in command:
            lines.append(str(tv_clock[0]))
        elif 'neon_settime.js' in command:
            lines.append('NEON_TIME_OK luna://com.webos.service.systemservice/clock/setTime')
            tv_clock[0] = PC_EPOCH
        elif 'NEON_WATCHDOG_RUNNING' in command:
            lines.append('NEON_WATCHDOG_RUNNING')
        return 0

    api._exec = fake_exec
    api._lg_put_text = lambda path, text, mode=0o644: uploaded.__setitem__(path, (text, mode))
    api._lg_time_source = lambda: mock.Mock(port=18772)
    api.remote_script = '/media/developer/temp/change_region.sh'
    try:
        with mock.patch('lg_time_sync.pc_time_payload', return_value=lg_time_sync.pc_time_payload(PC_EPOCH)):
            result = api.sync_lg_time()
    finally:
        api.client = None
        api.close()

    assert result['ok'] is True, result
    assert result['tv_before'] == PC_EPOCH - 600
    assert result['tv_after'] == PC_EPOCH
    assert 'NEON_TIME_OK' in result['method']
    assert result['watchdog'] is True
    assert result['persistent'] is False
    assert result['script'] == '/media/developer/temp/neon_timesync.sh'
    assert result['time_source_port'] == 18772

    js_path = '/media/developer/temp/neon_settime.js'
    assert js_path in uploaded and uploaded[js_path][1] == 0o644
    assert 'require("palmbus")' in uploaded[js_path][0]
    script, mode = uploaded[result['script']]
    assert mode == 0o755
    assert "PC_HOST='192.168.1.50'" in script
    assert "PC_PORT='18772'" in script

    # Nothing may be written outside the Developer Mode temp folder.
    assert not any('/var/lib/webosbrew' in path for path in uploaded)
    assert not any('/media/developer/neon_time_epoch' in path for path in uploaded)
    assert not any('hwclock' in command for command in commands)
    assert any('date -u +%s' in command for command in commands)
    assert 'Время ТВ до правки' in result['output']


def test_sync_lg_time_skips_the_write_when_the_clock_matches(tmp_path, monkeypatch):
    api = _api(tmp_path, monkeypatch)
    commands = []

    def fake_exec(command, lines, timeout=30):
        commands.append(command)
        if 'date -u +%s' in command:
            lines.append(str(PC_EPOCH))
        return 0

    api._exec = fake_exec
    api._lg_put_text = lambda *a, **k: None
    api._lg_time_source = lambda: mock.Mock(port=18772)
    try:
        with mock.patch('lg_time_sync.pc_time_payload', return_value=lg_time_sync.pc_time_payload(PC_EPOCH)):
            result = api.sync_lg_time(keep_synced=False)
    finally:
        api.client = None
        api.close()

    assert result['ok'] is True
    assert not any('neon_settime.js' in command for command in commands)
    assert 'уже совпадают' in result['output']


def test_connect_repairs_a_1970_clock_and_leaves_a_healthy_one_alone(tmp_path, monkeypatch):
    """A TV back from a power cycle is fixed right after connecting; a good clock is not touched."""
    import time as _time

    api = _api(tmp_path, monkeypatch)
    calls = []
    api.sync_lg_time = lambda **kw: calls.append(kw) or {'ok': True, 'output': '[+] Часы ТВ выставлены',
                                                         'persistent': False}
    try:
        api._lg_tv_epoch = lambda: 0  # a set that booted at 1970
        note = api._lg_auto_time_sync([])
        assert calls, 'an epoch-0 clock must trigger the sync'
        assert 'Часы ТВ поправлены' in note

        calls.clear()
        api._lg_tv_epoch = lambda: int(_time.time()) + 2  # inside the ±5 s tolerance
        assert api._lg_auto_time_sync([]) == ''
        assert calls == []
    finally:
        api.client = None
        api.close()


def test_launching_belet_lg_client_repairs_the_clock_first(tmp_path, monkeypatch):
    api = _api(tmp_path, monkeypatch)
    order = []
    api.sync_lg_time = lambda **kw: order.append('time')
    api._launch_webos_app = lambda app_id: order.append('launch') or {'ok': True, 'output': ''}
    try:
        result = api.launch_belet_lg_client()
    finally:
        api.client = None
        api.close()
    assert result['ok'] is True
    assert order == ['time', 'launch']


def test_time_sync_ui_present_in_both_builds():
    """The LG clock action must be reachable from the WebView and the PyQt build."""
    import ast
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent

    html = (root / 'ui.html').read_text(encoding='utf-8')
    assert 'syncLgTime()' in html
    assert "invoke('sync_lg_time')" in html
    hint = html.split('async function syncLgTime')[0].split('ЧАСЫ ТВ (LG)')[-1]
    assert 'Developer Mode' in hint and 'luna' in hint
    assert 'автозапуск после выключения питания требует' not in hint

    legacy = (root / 'app_legacy.py').read_text(encoding='utf-8')
    tree = ast.parse(legacy)
    methods = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    assert 'sync_lg_time' in methods
    called = {n.attr for n in ast.walk(methods['sync_lg_time']) if isinstance(n, ast.Attribute)}
    assert 'sync_lg_time' in called
    assert 'self.btn_lg_timesync.clicked.connect(self.sync_lg_time)' in legacy
    for widget in ('btn_lg_timesync', 'lg_timesync_hint'):
        assert legacy.count('self.%s' % widget) >= 2, '%s must be created and translated' % widget

    qt_tree = ast.parse((root / 'ui_qt.py').read_text(encoding='utf-8'))
    tr_node = next(n.value for n in qt_tree.body
                   if isinstance(n, ast.Assign) and any(getattr(t, 'id', None) == 'TR' for t in n.targets))
    TR = ast.literal_eval(tr_node)
    for lang in ('en', 'ru'):
        for key in ('btn_lg_timesync', 'lg_timesync_hint'):
            assert key in TR[lang], 'TR[%s][%s] is missing' % (lang, key)
        assert 'Developer Mode' in TR[lang]['lg_timesync_hint']
        assert 'Homebrew не нужны' in TR[lang]['lg_timesync_hint'] or 'no Homebrew' in TR[lang]['lg_timesync_hint']


def test_readme_documents_lg_time_sync():
    import pathlib
    readme = (pathlib.Path(__file__).resolve().parent.parent / 'README.md').read_text(encoding='utf-8')
    assert 'Синхронизировать время ТВ с ПК' in readme
    assert 'neon_timesync.sh' in readme
    assert '18772' in readme
