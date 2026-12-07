"""LG webOS clock repair: shell payloads, LAN time source and the Api action."""

import json
import urllib.request
from unittest import mock

import pytest

import lg_time_sync
from core import Api

PC_EPOCH = 1767225600  # 2026-01-01T00:00:00Z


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


def test_set_time_commands_cover_busybox_and_luna():
    commands = lg_time_sync.build_set_time_commands(PC_EPOCH)
    assert commands[0] == 'date -u -s "@1767225600"'
    assert 'date -u -s "2026-01-01 00:00:00"' in commands
    assert any('com.webos.service.systemservice/clock/setTime' in cmd for cmd in commands)
    assert any('1767225600000' in cmd for cmd in commands)


def test_watchdog_script_restores_stamp_and_polls_the_pc():
    script = lg_time_sync.build_watchdog_script('192.168.1.10', 18772)
    assert script.startswith('#!/bin/sh')
    assert "PC_HOST='192.168.1.10'" in script
    assert "PC_PORT='18772'" in script
    assert 'time.txt' in script
    assert 'apply_epoch' in script and 'date -u -s "@$1"' in script
    assert lg_time_sync.STAMP_PATH in script
    assert 'while : ; do' in script
    assert '\r' not in script


def test_init_script_and_launch_command_reference_the_watchdog():
    init = lg_time_sync.build_init_script()
    assert lg_time_sync.WATCHDOG_PATH in init
    assert init.startswith('#!/bin/sh')
    launch = lg_time_sync.build_launch_command()
    assert lg_time_sync.WATCHDOG_PATH in launch
    assert 'NEON_WATCHDOG_RUNNING' in launch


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


def test_sync_lg_time_sets_clock_installs_watchdog_and_reports_hook(tmp_path, monkeypatch):
    api = _api(tmp_path, monkeypatch)
    commands = []
    uploads = []

    tv_clock = [PC_EPOCH - 600]

    def fake_exec(command, lines, timeout=30):
        commands.append(command)
        if 'date -u +%s' in command:
            lines.append(str(tv_clock[0]))
        elif 'webosbrew' in command:
            lines.append('NEON_NO_HOOK')
        elif ' -s ' in command or 'setTime' in command:
            tv_clock[0] = PC_EPOCH  # a successful set makes the TV report the PC time
        if 'NEON_WATCHDOG' in command:
            lines.append('NEON_WATCHDOG_RUNNING')
        return 0

    uploaded = {}

    def fake_put(remote_path, text, mode=0o644):
        uploaded[remote_path] = (text, mode)
        uploads.append(remote_path)

    api._exec = fake_exec
    api._lg_put_text = fake_put
    api._lg_time_source = lambda: mock.Mock(port=18772)
    try:
        with mock.patch('lg_time_sync.pc_time_payload', return_value=lg_time_sync.pc_time_payload(PC_EPOCH)):
            result = api.sync_lg_time()
    finally:
        api.client = None
        api.close()

    assert result['ok'] is True, result
    assert result['tv_before'] == PC_EPOCH - 600
    assert result['tv_after'] == PC_EPOCH
    assert result['method'] == 'date -u -s "@1767225600"'
    assert result['watchdog'] is True
    assert result['persistent'] is False
    assert 'Homebrew' in result['hook']
    assert result['time_source_port'] == 18772
    assert lg_time_sync.WATCHDOG_PATH in uploaded
    assert uploaded[lg_time_sync.WATCHDOG_PATH][1] == 0o755
    script, _mode = uploaded[lg_time_sync.WATCHDOG_PATH]
    assert "PC_HOST='192.168.1.50'" in script and "PC_PORT='18772'" in script
    assert uploaded[lg_time_sync.STAMP_PATH][0].strip() == str(PC_EPOCH)
    assert 'Время ТВ до правки' in result['output']


def test_sync_lg_time_prefers_homebrew_init_hook(tmp_path, monkeypatch):
    api = _api(tmp_path, monkeypatch)
    uploaded = {}

    tv_clock = [PC_EPOCH - 900]

    def fake_exec(command, lines, timeout=30):
        if 'date -u +%s' in command:
            lines.append(str(tv_clock[0]))
        elif 'webosbrew' in command and 'grep -q' not in command:
            lines.append('NEON_HOMEBREW_INIT')
        elif ' -s ' in command or 'setTime' in command:
            tv_clock[0] = PC_EPOCH
        return 0

    api._exec = fake_exec
    api._lg_put_text = lambda path, text, mode=0o644: uploaded.__setitem__(path, (text, mode))
    api._lg_time_source = lambda: mock.Mock(port=18772)
    try:
        with mock.patch('lg_time_sync.pc_time_payload', return_value=lg_time_sync.pc_time_payload(PC_EPOCH)):
            result = api.sync_lg_time()
    finally:
        api.client = None
        api.close()

    assert result['ok'] is True
    assert result['persistent'] is True
    hook_path = lg_time_sync.HOMEBREW_INIT_DIR + '/neon-timesync'
    assert hook_path in uploaded
    assert uploaded[hook_path][1] == 0o755
    assert 'init.d' in result['hook']


def test_time_sync_ui_present_in_both_builds():
    """The LG clock action must be reachable from the WebView and the PyQt build."""
    import ast
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent

    html = (root / 'ui.html').read_text(encoding='utf-8')
    assert 'syncLgTime()' in html
    assert "invoke('sync_lg_time')" in html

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
        assert 'Homebrew' in TR[lang]['lg_timesync_hint']


def test_readme_documents_lg_time_sync():
    import pathlib
    readme = (pathlib.Path(__file__).resolve().parent.parent / 'README.md').read_text(encoding='utf-8')
    assert 'Синхронизировать время ТВ с ПК' in readme
    assert '/tmp/neon_timesync.sh' in readme
    assert '18772' in readme
