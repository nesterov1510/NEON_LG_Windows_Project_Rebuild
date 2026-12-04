"""Api-level tests for the Android TV / ADB integration in ``core.py``."""
import os

import pytest

import android_adb
import core
from core import Api


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv('APPDATA', str(tmp_path))
    monkeypatch.setenv('HOME', str(tmp_path))
    instance = Api()
    yield instance
    instance.close()


class FakeClient(object):
    """Stand-in for ``android_adb.AdbClient`` that records what Api asks for."""

    instances = []

    def __init__(self, host=None, port=5555, key=None, key_dir=None, **kwargs):
        self.host = host
        self.port = port
        self.key_dir = key_dir
        self.connected = False
        self.last_info = {}
        self.calls = []
        self.closed = False
        FakeClient.instances.append(self)

    def connect(self, host=None, port=None, attempts=2):
        self.connected = True
        return 'device::ro.product.model=TestTV'

    def close(self):
        self.closed = True
        self.connected = False

    def device_info(self):
        return {'model': 'TestTV', 'manufacturer': 'UnitTest', 'android': '11',
                'sdk': '30', 'abi': 'armeabi-v7a', 'serial': 'abc', 'device': 'test',
                'host': '%s:%s' % (self.host, self.port)}

    def install(self, path, reinstall=True, grant_permissions=True, launch=False, progress=None,
                timeout=900.0):
        self.calls.append(('install', path, launch))
        if progress:
            size = os.path.getsize(path)
            progress(size // 2, size)
            progress(size, size)
        return {'ok': True, 'output': 'Success', 'package': '', 'error': ''}

    def list_packages(self, third_party=True):
        self.calls.append(('list_packages',))
        return ['com.example.one']

    def uninstall(self, package, keep_data=False, timeout=180.0):
        self.calls.append(('uninstall', package))
        return {'ok': True, 'output': 'Success', 'package': package, 'error': ''}

    def launch(self, package, timeout=60.0):
        self.calls.append(('launch', package))
        return {'ok': True, 'output': 'Events injected: 1', 'package': package, 'error': ''}

    def shell(self, command, timeout=60.0):
        self.calls.append(('shell', command))
        return 'ok\n'

    def reboot(self, mode='', timeout=20.0):
        self.calls.append(('reboot', mode))
        return {'ok': True, 'message': 'rebooting'}


@pytest.fixture
def fake_client(monkeypatch):
    FakeClient.instances = []
    monkeypatch.setattr(core.android_adb, 'AdbClient', FakeClient)
    return FakeClient


def _apk(tmp_path, name='app.apk'):
    path = tmp_path / name
    path.write_bytes(b'PK\x03\x04fake apk')
    return str(path)


def test_connect_returns_device_info_and_keeps_the_session(api, fake_client):
    result = api.adb_connect('192.168.1.50')
    assert result['ok'] is True
    assert result['model'] == 'TestTV'
    assert result['connected'] is True
    client = FakeClient.instances[-1]
    assert client.host == '192.168.1.50'
    assert client.port == 5555
    assert client.key_dir.endswith(os.path.join('NEON', 'adb'))
    status = api.adb_status()
    assert status['connected'] is True and status['model'] == 'TestTV'
    assert any('ADB подключён' in line for line in api.read_adb_logs())


def test_connect_strips_url_and_accepts_custom_port(api, fake_client):
    api.adb_connect('http://192.168.1.60:5555/', 5556)
    client = FakeClient.instances[-1]
    assert client.host == '192.168.1.60'
    assert client.port == 5556


def test_connect_reports_authorization_prompt(api, fake_client, monkeypatch):
    def refuse(self, host=None, port=None, attempts=2):
        raise android_adb.AdbAuthError('Accept the prompt on the TV')

    monkeypatch.setattr(FakeClient, 'connect', refuse)
    result = api.adb_connect('192.168.1.51')
    assert result['ok'] is False
    assert result['needs_authorization'] is True
    assert 'prompt' in result['error']


def test_connect_reports_network_errors(api, fake_client, monkeypatch):
    def boom(self, host=None, port=None, attempts=2):
        raise android_adb.AdbError('%s:5555 refused the connection' % host)

    monkeypatch.setattr(FakeClient, 'connect', boom)
    result = api.adb_connect('192.168.1.52')
    assert result['ok'] is False
    assert '5555' in result['error']


def test_connect_requires_an_address(api, fake_client):
    assert api.adb_connect('')['ok'] is False
    assert api.adb_connect('192.168.1.5', 'not-a-port')['ok'] is False


def test_install_requires_a_connection(api, fake_client):
    result = api.adb_install_apk('/tmp/whatever.apk')
    assert result['ok'] is False
    assert 'подключитесь' in result['error']


def test_install_apk_reports_progress_and_logs(api, fake_client, tmp_path):
    api.adb_connect('192.168.1.50')
    path = _apk(tmp_path)
    result = api.adb_install_apk(path)
    assert result['ok'] is True
    assert result['file'] == 'app.apk'
    client = FakeClient.instances[-1]
    assert ('install', path, False) in client.calls
    progress = api.adb_progress()
    assert progress['percent'] == 100
    assert progress['phase'] == 'done'
    assert any('APK установлен' in line for line in api.read_adb_logs())


def test_install_apk_can_request_launch(api, fake_client, tmp_path):
    api.adb_connect('192.168.1.50')
    api.adb_install_apk(_apk(tmp_path), launch=True)
    assert ('install', _apk(tmp_path), True) in FakeClient.instances[-1].calls


def test_install_apk_rejects_wrong_extension(api, fake_client, tmp_path):
    api.adb_connect('192.168.1.50')
    bogus = tmp_path / 'movie.mkv'
    bogus.write_bytes(b'x')
    result = api.adb_install_apk(str(bogus))
    assert result['ok'] is False
    assert '.apk' in result['error']


def test_install_apk_opens_the_file_dialog_when_no_path_is_given(api, fake_client, tmp_path):
    api.adb_connect('192.168.1.50')
    path = _apk(tmp_path)
    api.browse_apk = lambda: {'path': path}
    assert api.adb_install_apk()['ok'] is True


def test_install_apk_handles_cancelled_dialog(api, fake_client):
    api.adb_connect('192.168.1.50')
    api.browse_apk = lambda: {'cancelled': True}
    result = api.adb_install_apk()
    assert result['ok'] is False and result.get('cancelled') is True


def test_install_apk_converts_protocol_errors_into_messages(api, fake_client, tmp_path,
                                                            monkeypatch):
    api.adb_connect('192.168.1.50')

    def fail(self, path, **kwargs):
        raise android_adb.AdbError('The TV closed the connection.')

    monkeypatch.setattr(FakeClient, 'install', fail)
    result = api.adb_install_apk(_apk(tmp_path))
    assert result['ok'] is False
    assert 'closed the connection' in result['error']
    assert api.adb_progress()['phase'] == 'error'


def test_package_listing_uninstall_launch_shell_and_reboot(api, fake_client):
    api.adb_connect('192.168.1.50')
    assert api.adb_list_packages()['packages'] == ['com.example.one']
    assert api.adb_uninstall('com.example.one')['ok'] is True
    assert api.adb_launch('com.example.one')['ok'] is True
    assert api.adb_shell('id')['output'] == 'ok'
    assert api.adb_reboot('recovery')['ok'] is True
    assert api.adb_status()['connected'] is False  # reboot drops the session
    assert api.adb_uninstall('')['ok'] is False
    assert api.adb_launch('')['ok'] is False
    assert api.adb_shell('')['ok'] is False


def test_package_arguments_are_validated(api, fake_client):
    api.adb_connect('192.168.1.50')
    client = FakeClient.instances[-1]
    for bogus in ('com.example.one; reboot', '$(reboot)', '../etc/passwd', 'com..example'):
        assert api.adb_uninstall(bogus)['ok'] is False
        assert api.adb_launch(bogus)['ok'] is False
    assert not [call for call in client.calls if call[0] in ('uninstall', 'launch')]
    assert api.adb_uninstall('com.example.one')['ok'] is True


def test_disconnect_closes_the_transport(api, fake_client):
    api.adb_connect('192.168.1.50')
    client = FakeClient.instances[-1]
    assert api.adb_disconnect()['ok'] is True
    assert client.closed is True
    assert api.adb_status()['connected'] is False


def test_reconnect_replaces_the_previous_client(api, fake_client):
    api.adb_connect('192.168.1.50')
    first = FakeClient.instances[-1]
    api.adb_connect('192.168.1.51')
    assert first.closed is True
    assert FakeClient.instances[-1].host == '192.168.1.51'


def test_scan_returns_hosts_and_logs(api, fake_client, monkeypatch):
    monkeypatch.setattr(core.android_adb, 'scan_adb_hosts',
                        lambda networks=None: ['192.168.1.31', '192.168.1.44'])
    result = api.adb_scan()
    assert result['ok'] is True
    assert result['hosts'] == ['192.168.1.31', '192.168.1.44']
    assert any('найдено устройств — 2' in line for line in api.read_adb_logs())


def test_scan_accepts_comma_separated_networks(api, fake_client, monkeypatch):
    seen = {}

    def fake_scan(networks=None):
        seen['networks'] = networks
        return []

    monkeypatch.setattr(core.android_adb, 'scan_adb_hosts', fake_scan)
    api.adb_scan('10.0.0, 10.0.1')
    assert seen['networks'] == ['10.0.0', '10.0.1']


def test_scan_failure_is_reported(api, fake_client, monkeypatch):
    def boom(networks=None):
        raise OSError('network unreachable')

    monkeypatch.setattr(core.android_adb, 'scan_adb_hosts', boom)
    result = api.adb_scan()
    assert result['ok'] is False
    assert 'unreachable' in result['error']


def test_pair_requires_code_and_delegates(api, fake_client, monkeypatch):
    calls = {}
    monkeypatch.setattr(core.android_adb, 'pair',
                        lambda host, port, code: calls.update(host=host, port=port, code=code)
                        or {'ok': True, 'output': 'Successfully paired'})
    assert api.adb_pair('192.168.1.50', 37711, '')['ok'] is False
    assert api.adb_pair('192.168.1.50', 37711, '123456')['ok'] is True
    assert calls == {'host': '192.168.1.50', 'port': 37711, 'code': '123456'}
