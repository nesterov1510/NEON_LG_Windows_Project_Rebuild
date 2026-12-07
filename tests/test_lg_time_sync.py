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
    # The fake TV accepts the package, so the boot service comes out installed.
    assert result['boot_service'] is True
    assert result['persistent'] is True
    assert 'Автозапуск часов установлен' in result['output']
    # The conf the boot service reads is written next to the other helpers.
    conf_path = '/media/developer/temp/neon_clock.conf'
    assert conf_path in uploaded
    assert '192.168.1.50' in uploaded[conf_path][0]
    assert result['hook'] == 'встроенный сервис часов поднимается при каждом включении ТВ'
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
        assert 'Homebrew' in TR[lang]['lg_timesync_hint']


def test_readme_documents_lg_time_sync():
    import pathlib
    readme = (pathlib.Path(__file__).resolve().parent.parent / 'README.md').read_text(encoding='utf-8')
    assert 'Синхронизировать время ТВ с ПК' in readme
    assert 'neon_timesync.sh' in readme
    assert '18772' in readme


def test_boot_service_failure_keeps_the_clock_result_usable(tmp_path, monkeypatch):
    """A refused package must not turn a repaired clock into a failed action."""
    api = _api(tmp_path, monkeypatch)
    tv_clock = [PC_EPOCH - 600]

    def fake_exec(command, lines, timeout=30):
        if 'date -u +%s' in command:
            lines.append(str(tv_clock[0]))
        elif 'neon_settime.js' in command:
            lines.append('NEON_TIME_OK luna://com.webos.service.systemservice/clock/setTime')
            tv_clock[0] = PC_EPOCH
        return 0

    api._exec = fake_exec
    api._lg_put_text = lambda path, text, mode=0o644: None
    api._lg_time_source = lambda: mock.Mock(port=18772)
    api.remote_script = '/media/developer/temp/change_region.sh'
    api.install_lg_clock_service = lambda host=None: {'ok': False, 'error': 'luna-send-pub not found on TV'}
    try:
        with mock.patch('lg_time_sync.pc_time_payload', return_value=lg_time_sync.pc_time_payload(PC_EPOCH)):
            result = api.sync_lg_time()
    finally:
        api.client = None
        api.close()

    assert result['ok'] is True
    assert result['boot_service'] is False
    assert result['persistent'] is False
    assert 'Автозапуск часов не установлен' in result['output']
    assert 'luna-send-pub not found on TV' in result['output']


def test_launching_belet_does_not_install_the_boot_service(tmp_path, monkeypatch):
    api = _api(tmp_path, monkeypatch)
    seen = {}
    api.sync_lg_time = lambda **kw: seen.update(kw) or {'ok': True, 'output': ''}
    api._launch_webos_app = lambda app_id: {'ok': True, 'output': ''}
    try:
        api.launch_belet_lg_client()
    finally:
        api.client = None
        api.close()
    assert seen.get('persist') is False


def test_clock_conf_lists_only_valid_hosts():
    assert lg_time_sync.build_clock_conf('192.168.5.50') == '192.168.5.50\n'
    assert lg_time_sync.build_clock_conf('') == ''
    assert lg_time_sync.build_clock_conf('192.168.5.1; rm -rf /') == ''


def test_clock_service_js_reads_lan_date_and_sets_the_clock():
    js = lg_time_sync.build_clock_service_js('192.168.5.50')
    assert lg_time_sync.CLOCK_CONF_PATH in js
    assert '"/proc/net/route"' in js
    assert 'headers.date' in js or 'headers && res.headers.date' in js
    assert 'require("palmbus")' in js
    assert 'luna://com.webos.service.systemservice/clock/setTime' in js
    assert '"sdp"' in js and '"manual"' in js
    assert lg_time_sync.CLOCK_LOG_TMP in js and lg_time_sync.CLOCK_LOG_MEDIA in js
    assert '/var/lib/webosbrew' not in js
    assert 'date -s' not in js
    with pytest.raises(ValueError):
        lg_time_sync.build_clock_service_js('192.168.5.1 && reboot')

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


def test_clock_ipk_is_a_real_package_with_launch_on_boot():
    import gzip
    import io
    import tarfile

    data = lg_time_sync.build_clock_fix_ipk('192.168.5.50')
    assert data[:8] == b'!<arch>\n'
    assert b'debian-binary' in data and b'control.tar.gz' in data and b'data.tar.gz' in data

    members = {}
    offset = 8
    while offset < len(data):
        header = data[offset:offset + 60]
        name = header[:16].decode('ascii').strip()
        size = int(header[48:58].decode('ascii').strip())
        members[name] = data[offset + 60:offset + 60 + size]
        offset += 60 + size + (size % 2)
    assert set(members) == {'debian-binary', 'control.tar.gz', 'data.tar.gz'}
    assert members['debian-binary'] == b'2.0\n'

    files = {}
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(members['data.tar.gz']))) as tar:
        for member in tar.getmembers():
            files[member.name] = tar.extractfile(member).read()
    base = 'usr/palm/applications/' + lg_time_sync.CLOCK_APP_ID
    service = 'usr/palm/services/' + lg_time_sync.CLOCK_SERVICE_ID
    assert set(files) == {
        base + '/appinfo.json', base + '/index.html', base + '/icon.png',
        service + '/package.json', service + '/services.json', service + '/clockfix.js',
        'usr/palm/packages/' + lg_time_sync.CLOCK_APP_ID + '/packageinfo.json',
    }
    app_info = json.loads(files[base + '/appinfo.json'])
    assert app_info['id'] == lg_time_sync.CLOCK_APP_ID
    assert app_info['version'] == lg_time_sync.CLOCK_APP_VERSION
    services = json.loads(files[service + '/services.json'])
    assert services['id'] == lg_time_sync.CLOCK_SERVICE_ID
    assert services['id'].startswith(lg_time_sync.CLOCK_APP_ID + '.')
    assert services['id'] != lg_time_sync.CLOCK_APP_ID
    assert services['services'][0]['launchOnBoot'] is True
    assert '192.168.5.50' in files[service + '/clockfix.js'].decode('utf-8')
    assert files[service + '/icon.png' if False else base + '/icon.png'][:8] == b'\x89PNG\r\n\x1a\n'


def test_install_and_remove_boot_service_go_through_the_package_installer(tmp_path, monkeypatch):
    api = _api(tmp_path, monkeypatch)
    calls = []

    def fake_install(builder, app_id, remote_name, label, **kwargs):
        calls.append((app_id, remote_name, len(builder())))
        return {'ok': True, 'output': '[+] installed'}

    api._install_webos_package = fake_install
    uploaded = {}
    api._lg_put_text = lambda path, text, mode=0o644: uploaded.__setitem__(path, (text, mode))
    try:
        result = api.install_lg_clock_service()
        assert result['ok'] is True
        assert 'Автозапуск часов установлен' in result['output']
        assert calls == [(lg_time_sync.CLOCK_APP_ID, lg_time_sync.CLOCK_IPK_NAME, len(lg_time_sync.build_clock_fix_ipk('192.168.1.50')))]
        assert uploaded[lg_time_sync.CLOCK_CONF_PATH][0] == '192.168.1.50\n'
        assert uploaded[lg_time_sync.CLOCK_CONF_PATH][1] == 0o644
        assert api._lg_clock_service_installed is True

        calls.clear()
        api._remove_webos_app = lambda app_id, label: calls.append(app_id) or {'ok': True, 'output': ''}
        removed = api.remove_lg_clock_service()
        assert removed['ok'] is True
        assert calls == [lg_time_sync.CLOCK_APP_ID]
        assert api._lg_clock_service_installed is False
    finally:
        api.client = None
        api.close()


def test_clock_service_state_reads_the_developer_mode_path(tmp_path, monkeypatch):
    api = _api(tmp_path, monkeypatch)
    commands = []

    def fake_exec(command, lines, timeout=30):
        commands.append(command)
        lines.extend(['NEON_CLOCK_INSTALLED',
                      'MON, 07 DEC 2026 09:09:35 GMT setTime[sdp] -> {"returnValue":true}'])
        return 0

    api._exec = fake_exec
    try:
        state = api.lg_clock_service_state()
    finally:
        api.client = None
        api.close()
    assert state['installed'] is True
    assert 'setTime[sdp]' in state['log']
    assert '/media/developer/apps/usr/palm/services/com.neon.clockfix.boot' in commands[0]


def test_autostart_ui_present_in_both_builds():
    import ast
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent
    html = (root / 'ui.html').read_text(encoding='utf-8')
    assert 'installLgClock()' in html and 'removeLgClock()' in html
    assert "invoke('install_lg_clock_service')" in html
    assert "invoke('remove_lg_clock_service')" in html
    assert 'АВТОЗАПУСК ЧАСОВ' in html
    assert 'обесточили' in html

    legacy = (root / 'app_legacy.py').read_text(encoding='utf-8')
    tree = ast.parse(legacy)
    methods = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    for name, api_call in (('install_lg_clock_service', 'install_lg_clock_service'),
                           ('remove_lg_clock_service', 'remove_lg_clock_service')):
        assert name in methods
        called = {n.attr for n in ast.walk(methods[name]) if isinstance(n, ast.Attribute)}
        assert api_call in called
        assert 'self.btn_lg_clock' in legacy
    for widget in ('btn_lg_clock_on', 'btn_lg_clock_off'):
        assert legacy.count('self.%s' % widget) >= 2, '%s must be created and translated' % widget

    qt_tree = ast.parse((root / 'ui_qt.py').read_text(encoding='utf-8'))
    tr_node = next(n.value for n in qt_tree.body
                   if isinstance(n, ast.Assign) and any(getattr(t, 'id', None) == 'TR' for t in n.targets))
    TR = ast.literal_eval(tr_node)
    for lang in ('en', 'ru'):
        for key in ('btn_lg_clock_on', 'btn_lg_clock_off', 'lg_clock_on_done', 'lg_clock_off_done'):
            assert key in TR[lang], 'TR[%s][%s] is missing' % (lang, key)
    assert 'обесточивания' in TR['ru']['btn_lg_clock_on']


def test_readme_documents_the_boot_service():
    import pathlib
    readme = (pathlib.Path(__file__).resolve().parent.parent / 'README.md').read_text(encoding='utf-8')
    assert 'АВТОЗАПУСК ЧАСОВ' in readme
    assert 'com.neon.clockfix' in readme
    assert 'launchOnBoot' in readme
    assert 'обесточивания' in readme
    assert 'Автозапуск после выключения питания без root невозможен' not in readme


@pytest.mark.skipif(shutil.which('node') is None, reason='needs node to run the generated service')
def test_clock_service_sets_the_clock_from_a_lan_date_header(tmp_path):
    """End-to-end: the generated service talks HTTP, then palmbus, and logs both."""
    import http.server
    import socketserver
    import sys
    import threading
    import time as _time

    skew = 3600
    stamps = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            stamps['date'] = _time.strftime('%a, %d %b %Y %H:%M:%S GMT',
                                            _time.gmtime(_time.time() + skew))
            self.send_response_only(200)
            # Two Date headers on purpose: the service must take the first parseable one.
            self.send_header('Date', stamps['date'])
            self.send_header('Date', stamps['date'])
            self.send_header('Content-Length', '2')
            self.end_headers()
            self.wfile.write(b'ok')

        def log_message(self, *args):
            pass

    httpd = socketserver.TCPServer(('127.0.0.1', 0), Handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        js_path = tmp_path / 'clockfix.js'
        js_path.write_text(lg_time_sync.build_clock_service_js('127.0.0.1', port), encoding='utf-8')
        palmbus_dir = tmp_path / 'node_modules'
        palmbus_dir.mkdir()
        (palmbus_dir / 'palmbus.js').write_text(
            "var Emitter = require('events').EventEmitter;\n"
            "function Handle(n, f) { if (!(this instanceof Handle)) return new Handle(n, f); Emitter.call(this); }\n"
            "Handle.prototype = Object.create(Emitter.prototype);\n"
            "Handle.prototype.call = function (uri, payload) {\n"
            "  var ev = new Emitter();\n"
            "  var params = JSON.parse(payload);\n"
            "  setTimeout(function () {\n"
            "    ev.emit('response', { payload: function () {\n"
            "      return JSON.stringify({ returnValue: !!params.utc, source: params.source, utc: params.utc });\n"
            "    } });\n"
            "  }, 5);\n"
            "  return ev;\n"
            "};\n"
            "module.exports = { Handle: Handle };\n",
            encoding='utf-8')
        log_path = tmp_path / 'boot.log'
        env = dict(os.environ,
                   NEON_CLOCK_CONF=str(tmp_path / 'missing.conf'),
                   NEON_CLOCK_LOG=str(log_path),
                   NODE_PATH=str(tmp_path))
        # The service stays resident on the TV (periodic re-check), so stop it here.
        proc = subprocess.Popen([shutil.which('node'), str(js_path)], env=env,
                                cwd=str(tmp_path), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            _time.sleep(3)
        finally:
            proc.terminate()
            out, err = proc.communicate(timeout=20)
        text = log_path.read_text(encoding='utf-8')
        assert proc.returncode is not None, err
    finally:
        httpd.shutdown()
        httpd.server_close()

    assert 'service started' in text
    assert '127.0.0.1 -> ' in text
    assert 'setTime[sdp] -> ' in text and '"returnValue":true' in text
    assert 'setTime[manual] -> ' in text


def test_cli_builder_matches_the_in_app_ipk(tmp_path):
    """The standalone script must produce the same package the app installs."""
    import pathlib
    import sys

    root = pathlib.Path(__file__).resolve().parent.parent
    script = root / 'tools' / 'clockfix' / 'build_clockfix_ipk.py'
    out = tmp_path / 'clock.ipk'
    run = subprocess.run([sys.executable, str(script), str(out), '--host', '192.168.5.1'],
                         capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stderr
    assert 'time source http://192.168.5.1:80/' in run.stdout
    assert out.read_bytes() == lg_time_sync.build_clock_fix_ipk('192.168.5.1')

    bad = subprocess.run([sys.executable, str(script), str(out), '--host', '192.168.5.1; rm -rf /'],
                         capture_output=True, text=True, timeout=120)
    assert bad.returncode != 0


def test_install_skips_the_upload_when_the_service_is_already_on_the_tv(tmp_path, monkeypatch):
    api = _api(tmp_path, monkeypatch)
    uploads = []
    api._install_webos_package = lambda *a, **k: uploads.append(a) or {'ok': True, 'output': ''}
    uploaded = {}
    api._lg_put_text = lambda path, text, mode=0o644: uploaded.__setitem__(path, text)
    seen_version = {'value': lg_time_sync.CLOCK_APP_VERSION}

    def fake_exec(command, lines, timeout=30):
        lines.append('NEON_CLOCK_INSTALLED')
        lines.append('{"id": "com.neon.clockfix", "version": "%s"}' % seen_version['value'])
        return 0

    api._exec = fake_exec
    try:
        result = api.install_lg_clock_service(pc_host='192.168.5.77')
        assert result['ok'] is True and result['already'] is True
        assert uploads == []
        assert uploaded[lg_time_sync.CLOCK_CONF_PATH] == '192.168.5.77\n'
        assert api._lg_clock_service_installed is True

        forced = api.install_lg_clock_service(pc_host='192.168.5.77', force=True)
        assert forced['ok'] is True and 'already' not in forced
        assert len(uploads) == 1

        # an older package on the TV is replaced, not trusted
        uploads.clear()
        seen_version['value'] = '1.0.1'
        upgraded = api.install_lg_clock_service(pc_host='192.168.5.77')
        assert upgraded['ok'] is True and 'already' not in upgraded
        assert len(uploads) == 1
    finally:
        api.client = None
        api.close()


def test_clock_package_install_asks_webos_to_update_an_older_copy(tmp_path, monkeypatch):
    api = _api(tmp_path, monkeypatch)
    commands = []
    api._exec = lambda command, lines, timeout=30: (commands.append(command), 0)[1]
    api.remote_script = '/media/developer/temp/change_region.sh'
    try:
        api._install_webos_package(lambda: b'!<arch>\n', lg_time_sync.CLOCK_APP_ID,
                                   lg_time_sync.CLOCK_IPK_NAME, 'clock', update=True)
        plain = list(commands)
        commands.clear()
        api._install_webos_package(lambda: b'!<arch>\n', lg_time_sync.CLOCK_APP_ID,
                                   lg_time_sync.CLOCK_IPK_NAME, 'clock')
    finally:
        api.client = None
        api.close()
    assert any('"update": true' in command for command in plain)
    assert not any('"update": true' in command for command in commands)
    assert all(lg_time_sync.CLOCK_IPK_NAME in command for command in plain if 'ipkUrl' in command)


def test_service_js_ships_the_media_proxy():
    js = lg_time_sync.build_clock_service_js('192.168.5.50')
    assert '/__proxy/' in js and '/__ping' in js
    assert '127.0.0.1' in js
    assert 'rejectUnauthorized: false' in js, 'posters must survive a rejected image-host certificate'
    assert 'Access-Control-Allow-Origin' in js, 'hls.js/segment fetches need CORS'
    assert 'belet\\.me|belet\\.tm|beletapis\\.com' in js, 'only Belet hosts may be proxied'
    assert 'NEON_CLOCK_PROXY_UPSTREAM' in js
    assert '"Referer"' not in js, 'the proxy never forwards the Referer of a hotlink rule'


def test_media_proxy_port_matches_the_lg_client_shim():
    import pathlib
    import re
    shim = (pathlib.Path(__file__).resolve().parent.parent
            / 'belet_lg_client' / 'webos-shim.js').read_text(encoding='utf-8')
    match = re.search(r"var MEDIA_PROXY = 'http://127\.0\.0\.1:(\d+)'", shim)
    assert match, 'the LG client must know where the proxy listens'
    assert int(match.group(1)) == lg_time_sync.CLOCK_PROXY_PORT


@pytest.mark.skipif(shutil.which('node') is None, reason='needs node to run the generated service')
def test_service_media_proxy_serves_posters_and_refuses_foreign_hosts(tmp_path):
    """The on-TV proxy: ping, image passthrough, redirects, CORS and host allowlist."""
    import http.server
    import socketserver
    import threading
    import time as _time
    import urllib.error
    import urllib.request

    png = bytes.fromhex(
        '89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489'
        '0000000a49444154789c6360000002000154a24f5f0000000049454e44ae426082')

    hits = {'count': 0}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits['count'] += 1
            if self.path.startswith('/__redirect'):
                self.send_response(302)
                self.send_header('Location', '/poster.png')
                self.end_headers()
                return
            self.send_response(200)
            self.send_header('Content-Type', 'image/png')
            self.send_header('Content-Length', str(len(png)))
            self.end_headers()
            self.wfile.write(png)

        def log_message(self, *args):
            pass

    upstream = socketserver.TCPServer(('127.0.0.1', 0), Handler)
    upstream_port = upstream.server_address[1]
    threading.Thread(target=upstream.serve_forever, daemon=True).start()

    script = tmp_path / 'service.js'
    script.write_text(lg_time_sync.build_clock_service_js('127.0.0.1', 1), encoding='utf-8')
    proxy_port = _free_port()
    env = dict(os.environ,
               NEON_CLOCK_CONF=str(tmp_path / 'none.conf'),
               NEON_CLOCK_LOG=str(tmp_path / 'service.log'),
               NEON_CLOCK_PROXY_PORT=str(proxy_port),
               NEON_CLOCK_PROXY_UPSTREAM='http://127.0.0.1:%d' % upstream_port)
    proc = subprocess.Popen([shutil.which('node'), str(script)], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    base = 'http://127.0.0.1:%d' % proxy_port
    try:
        deadline = _time.time() + 20
        ping = None
        while _time.time() < deadline:
            try:
                with urllib.request.urlopen(base + '/__ping', timeout=2) as resp:
                    ping = json.loads(resp.read().decode())
                break
            except Exception:
                _time.sleep(0.2)
        assert ping and ping['ok'] is True and ping['version'] == lg_time_sync.CLOCK_APP_VERSION

        with urllib.request.urlopen(base + '/__proxy/img.belet.me/posters/film.jpg', timeout=10) as resp:
            assert resp.read() == png
            assert resp.headers.get('Content-Type') == 'image/png'
            assert resp.headers.get('Access-Control-Allow-Origin') == '*'

        with urllib.request.urlopen(base + '/__proxy/img.belet.me/__redirect', timeout=10) as resp:
            assert resp.read() == png, 'a CDN redirect is followed inside the proxy'

        # a catalogue asks for the same poster again on every re-render
        first = hits['count']
        with urllib.request.urlopen(base + '/__proxy/img.belet.me/posters/film.jpg', timeout=10) as resp:
            assert resp.read() == png
        assert hits['count'] == first, 'a cached poster is served without another upstream request'

        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(base + '/__proxy/evil.example.com/x', timeout=10)
        assert refused.value.code == 403
    finally:
        proc.terminate()
        proc.communicate(timeout=20)
        upstream.shutdown()
        upstream.server_close()


def test_lg_client_media_proxy_mock():
    if shutil.which('node') is None:
        pytest.skip('Node.js is not available')
    import pathlib
    script = pathlib.Path(__file__).resolve().parent / 'belet_lg_media_proxy_mock.js'
    run = subprocess.run([shutil.which('node'), str(script)], capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stdout + run.stderr
    assert 'belet_lg_media_proxy_mock: ok' in run.stdout


def _free_port():
    import socket
    sock = socket.socket()
    try:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


def test_connect_installs_or_refreshes_the_tv_helper(tmp_path, monkeypatch):
    """A healthy clock still gets the helper when it is missing or outdated."""
    import time as _time

    api = _api(tmp_path, monkeypatch)
    api._lg_tv_epoch = lambda: int(_time.time())
    installs = []
    api.install_lg_clock_service = lambda: installs.append(1) or {'ok': True, 'output': ''}
    try:
        api.lg_clock_service_state = lambda: {'installed': False, 'version': '', 'outdated': False}
        out = []
        assert api._lg_auto_time_sync(out) == ''
        assert installs == [1], 'a TV without the helper gets it on connect'
        assert any('сервис NEON' in line for line in out)

        api.lg_clock_service_state = lambda: {'installed': True, 'outdated': True, 'version': '1.0.1'}
        api._lg_auto_time_sync([])
        assert len(installs) == 2, 'an outdated helper is replaced'

        api.lg_clock_service_state = lambda: {
            'installed': True, 'outdated': False, 'version': lg_time_sync.CLOCK_APP_VERSION}
        api._lg_auto_time_sync([])
        assert len(installs) == 2, 'an up-to-date helper is left alone'
        assert api._lg_clock_service_installed is True
    finally:
        api.client = None
        api.close()


def test_readme_documents_the_poster_proxy():
    import pathlib
    readme = (pathlib.Path(__file__).resolve().parent.parent / 'README.md').read_text(encoding='utf-8')
    assert 'Постеры Belet на LG' in readme
    assert '127.0.0.1:8899' in readme
    assert '/__proxy/' in readme
    assert 'webos-shim.js' in readme


@pytest.mark.skipif(shutil.which('node') is None, reason='needs node to run the generated service')
def test_service_accepts_the_client_poster_report(tmp_path):
    """POST /__diag lands in neon_diag.log, so a failing TV can be read from the PC."""
    import time as _time
    import urllib.request

    script = tmp_path / 'service.js'
    script.write_text(lg_time_sync.build_clock_service_js('127.0.0.1', 1), encoding='utf-8')
    diag_path = tmp_path / 'neon_diag.log'
    proxy_port = _free_port()
    env = dict(os.environ,
               NEON_CLOCK_CONF=str(tmp_path / 'none.conf'),
               NEON_CLOCK_LOG=str(tmp_path / 'service.log'),
               NEON_CLOCK_DIAG=str(diag_path),
               NEON_CLOCK_PROXY_PORT=str(proxy_port),
               NEON_CLOCK_PROXY_UPSTREAM='http://127.0.0.1:9')
    proc = subprocess.Popen([shutil.which('node'), str(script)], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    base = 'http://127.0.0.1:%d' % proxy_port
    try:
        deadline = _time.time() + 20
        ready = False
        while _time.time() < deadline:
            try:
                with urllib.request.urlopen(base + '/__ping', timeout=2) as resp:
                    ready = json.loads(resp.read().decode())['ok']
                break
            except Exception:
                _time.sleep(0.2)
        assert ready
        report = 'NEON diag · client 0.6.11\nimgs=24 withRaw=24 brandFallback=24'
        request = urllib.request.Request(base + '/__diag', data=report.encode('utf-8'), method='POST')
        with urllib.request.urlopen(request, timeout=10) as resp:
            assert json.loads(resp.read().decode())['ok'] is True
        for _ in range(50):
            if diag_path.exists() and 'brandFallback=24' in diag_path.read_text(encoding='utf-8'):
                break
            _time.sleep(0.1)
        text = diag_path.read_text(encoding='utf-8')
        assert 'NEON diag · client 0.6.11' in text
        assert 'brandFallback=24' in text
    finally:
        proc.terminate()
        proc.communicate(timeout=20)
