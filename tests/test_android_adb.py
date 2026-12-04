"""Tests for the pure-Python ADB client in ``android_adb.py``.

The tests never touch a real TV: ``FakeDevice`` implements the device side of the
ADB wire protocol (CNXN/AUTH/OPEN/WRTE/CLSE and the SYNC service) over an
in-memory duplex transport, so handshakes, streaming installs and error paths are
all exercised for real.
"""
import base64
import os
import socket
import struct
import zlib

import pytest

import android_adb
from android_adb import (A_AUTH, A_CLSE, A_CNXN, A_OKAY, A_OPEN, A_WRTE, A_VERSION, AdbAuthError,
                         AdbClient, AdbError, AdbKey, HEADER, pack)


# --------------------------------------------------------------------------
# Fake device
# --------------------------------------------------------------------------
class FakeDevice(object):
    """Device side of an ADB connection, scripted per test."""

    def __init__(self, key_authorized=False, accept_prompt=True, install_output='Success\n',
                 packages=('com.example.one',), banner=None, refuse_stream=False,
                 reject_streaming=False):
        self.key_authorized = key_authorized
        self.accept_prompt = accept_prompt
        self.install_output = install_output
        self.packages = list(packages)
        self.refuse_stream = refuse_stream
        self.reject_streaming = reject_streaming
        self.banner = banner or ('device::ro.product.model=MiTV-AYFR0;'
                                 'ro.product.manufacturer=Xiaomi;'
                                 'ro.build.version.release=9;'
                                 'ro.build.version.sdk=28;'
                                 'ro.product.cpu.abi=armeabi-v7a;'
                                 'ro.serialno=1234567890;'
                                 'features=cmd,shell_v2')
        self.received = []
        self.public_keys = []
        self.shell_commands = []
        self.closed = False
        self._inbox = b''            # bytes waiting to be read by the host
        self._host_buffer = b''      # bytes the host wrote to us
        self._auth_stage = 0
        self._streams = {}
        self._next_remote = 100
        self._sync = None

    # -- transport interface used by AdbClient ---------------------------
    def send(self, data):
        self._host_buffer += data
        while len(self._host_buffer) >= HEADER.size:
            command, arg0, arg1, length, crc, magic = HEADER.unpack(
                self._host_buffer[:HEADER.size])
            if struct.unpack('<I', self._host_buffer[20:24])[0] != command ^ 0xFFFFFFFF:
                raise AssertionError('bad magic from host')
            if len(self._host_buffer) < HEADER.size + length:
                return
            payload = self._host_buffer[HEADER.size:HEADER.size + length]
            self._host_buffer = self._host_buffer[HEADER.size + length:]
            if zlib.crc32(payload) & 0xFFFFFFFF != crc:
                raise AssertionError('bad crc from host')
            packet = android_adb.Packet(command, arg0, arg1, payload)
            self.received.append(packet)
            self.handle(packet)

    def recv_exact(self, size):
        if len(self._inbox) < size and self.closed:
            raise AdbError('The TV closed the connection.')
        if len(self._inbox) < size:
            raise AdbError('The TV did not answer in time.')
        data, self._inbox = self._inbox[:size], self._inbox[size:]
        return data

    def settimeout(self, timeout):
        pass

    def close(self):
        self.closed = True

    # -- helpers ---------------------------------------------------------
    def emit(self, command, arg0=0, arg1=0, data=b''):
        self._inbox += pack(command, arg0, arg1, data)

    def handle(self, packet):
        if packet.command == A_CNXN:
            if self.key_authorized:
                self.emit(A_CNXN, A_VERSION, 4096, self.banner.encode() + b'\x00')
            else:
                self.emit(A_AUTH, 1, 0, b'token-number-one!!!!')
            return
        if packet.command == A_AUTH:
            self.handle_auth(packet)
            return
        if packet.command == A_OPEN:
            self.handle_open(packet)
            return
        if packet.command == A_WRTE:
            self.handle_write(packet)
            return
        if packet.command == A_CLSE:
            stream = self._streams.pop(packet.arg0, None)
            if stream is not None:
                self.emit(A_CLSE, packet.arg0, 0)
            return

    def handle_auth(self, packet):
        if packet.arg0 == android_adb.AUTH_SIGNATURE:
            if self.key_authorized:
                self.emit(A_CNXN, A_VERSION, 4096, self.banner.encode() + b'\x00')
            else:
                # Signature of an unknown key: ask again so the host sends its key.
                self.emit(A_AUTH, 1, 0, b'token-number-two!!!!')
            return
        if packet.arg0 == android_adb.AUTH_RSAPUBLICKEY:
            self.public_keys.append(packet.data)
            if self.accept_prompt:
                self.key_authorized = True
                self.emit(A_CNXN, A_VERSION, 4096, self.banner.encode() + b'\x00')
            else:
                self.closed = True
            return

    def handle_open(self, packet):
        command = packet.data.rstrip(b'\x00').decode()
        if not command.startswith('shell:'):
            raise AssertionError('unexpected stream %r' % command)
        if self.refuse_stream:
            self.emit(A_CLSE, packet.arg0, 0)
            return
        shell_command = command[len('shell:'):]
        self.shell_commands.append(shell_command)
        remote = self._next_remote
        self._next_remote += 1
        stream = {'remote': remote, 'command': shell_command, 'input': bytearray()}
        self._streams[packet.arg0] = stream
        self.emit(A_OKAY, remote, packet.arg0)
        # Commands that do not read stdin answer immediately.
        if not shell_command.startswith('pm install -S'):
            self.finish_stream(packet.arg0, self.shell_output(shell_command))

    def handle_write(self, packet):
        stream = self._streams.get(packet.arg0)
        if stream is None:
            return
        self.emit(A_OKAY, packet.arg1, packet.arg0)  # acknowledge
        data = packet.data
        if data[:4] in (b'SEND', b'DATA', b'DONE'):
            self.handle_sync(packet, stream)
            return
        stream['input'] += data
        if stream['command'].startswith('pm install -S'):
            expected = int(stream['command'].split()[3])
            if len(stream['input']) >= expected:
                output = self.install_output
                if self.reject_streaming:
                    output = 'Error: Unknown option -S\n'
                self.finish_stream(packet.arg0, output)

    def handle_sync(self, packet, stream):
        data = packet.data
        kind, size = data[:4], struct.unpack('<I', data[4:8])[0]
        if kind == b'SEND':
            self._sync = {'path': data[8:8 + size], 'written': 0}
        elif kind == b'DATA':
            self._sync['written'] += size
        elif kind == b'DONE':
            path = self._sync['path']
            self.emit(A_WRTE, stream['remote'], stream['arg0'] if 'arg0' in stream else 0)
            # answer the upload: OKAY (+ failure text when the path is rejected)
            self._inbox = self._inbox[:-HEADER.size]
            self.emit(A_WRTE, stream['remote'], 0, b'OKAY')
            self._sync['installed'] = path

    def finish_stream(self, local, text):
        stream = self._streams.pop(local, None)
        remote = stream['remote'] if stream else 0
        if text:
            self.emit(A_WRTE, remote, local, text.encode())
        self.emit(A_CLSE, remote, local)

    def shell_output(self, command):
        if command == 'getprop':
            return ('[ro.product.model]: [MiTV-AYFR0]\n'
                    '[ro.build.version.release]: [9]\n'
                    '[ro.serialno]: [1234567890]\n')
        if command.startswith('pm list packages'):
            return ''.join('package:%s\n' % name for name in self.packages)
        if command.startswith('pm uninstall'):
            package = command.split()[-1]
            if package in self.packages:
                self.packages.remove(package)
                return 'Success\n'
            return 'Failure [DELETE_FAILED_INTERNAL_ERROR]\n'
        if command.startswith('pm install'):
            return self.install_output
        if command.startswith('monkey'):
            return 'Events injected: 1\n'
        if command.startswith('reboot'):
            return ''
        return ''


@pytest.fixture
def fake_device():
    return FakeDevice()


@pytest.fixture
def client(tmp_path, fake_device):
    transport = lambda host, port, timeout=None: fake_device
    adb = AdbClient(host='192.168.1.50', port=5555, key_dir=str(tmp_path / 'adb'),
                    transport_factory=transport, auth_timeout=5)
    yield adb
    adb.close()


# --------------------------------------------------------------------------
# Host key / public key encoding
# --------------------------------------------------------------------------
def test_public_key_blob_uses_adb_rsa_layout(tmp_path):
    key = AdbKey.create(str(tmp_path / 'adbkey'))
    blob = key.public_key_blob()
    words = 64
    assert len(blob) == 8 + words * 4 * 2 + 4

    length, n0inv = struct.unpack_from('<II', blob, 0)
    assert length == words
    numbers = key.public_numbers
    modulus = [struct.unpack_from('<I', blob, 8 + index * 4)[0] for index in range(words)]
    rr = [struct.unpack_from('<I', blob, 8 + words * 4 + index * 4)[0] for index in range(words)]
    exponent = struct.unpack_from('<I', blob, 8 + words * 8)[0]
    assert int.from_bytes(b''.join(word.to_bytes(4, 'little') for word in modulus),
                          'little') == numbers.n
    assert int.from_bytes(b''.join(word.to_bytes(4, 'little') for word in rr), 'little') == \
        pow(2, words * 32 * 2, numbers.n)
    assert (n0inv * numbers.n) % (1 << 32) == (1 << 32) - 1
    assert exponent == 65537


def test_auth_payload_is_base64_key_plus_user_and_nul(tmp_path):
    key = AdbKey.create(str(tmp_path / 'adbkey'))
    payload = key.auth_payload()
    assert payload.endswith(b'\x00')
    encoded, _, user = payload[:-1].partition(b' ')
    assert base64.b64decode(encoded) == key.public_key_blob()
    assert b'@' in user


def test_key_is_reused_and_corrupt_key_is_backed_up(tmp_path):
    first = AdbKey.open_or_create(str(tmp_path / 'adb'))
    second = AdbKey.open_or_create(str(tmp_path / 'adb'))
    assert first.path == second.path
    assert first.public_numbers.n == second.public_numbers.n

    path = tmp_path / 'adb' / 'adbkey'
    path.write_text('not a key', encoding='utf-8')
    third = AdbKey.open_or_create(str(tmp_path / 'adb'))
    # A corrupt key cannot be recovered, but it must not block the app: it is
    # moved aside and a fresh key is generated (the TV will ask once more).
    assert (tmp_path / 'adb' / 'adbkey.bak').read_text(encoding='utf-8') == 'not a key'
    assert third.public_numbers.n != first.public_numbers.n
    assert AdbKey.open_or_create(str(tmp_path / 'adb')).public_numbers.n == third.public_numbers.n


# --------------------------------------------------------------------------
# Handshake
# --------------------------------------------------------------------------
def test_connect_requires_signature_then_public_key(client, fake_device):
    banner = client.connect()
    assert 'MiTV-AYFR0' in banner
    assert client.authorized is True
    assert client.properties['ro.build.version.release'] == '9'
    assert 'shell_v2' in client.features
    assert fake_device.public_keys and fake_device.public_keys[0].endswith(b'\x00')
    assert client._maxdata == 4096


def test_connect_with_already_authorized_key_returns_immediately(fake_device, tmp_path):
    fake_device.key_authorized = True
    adb = AdbClient(host='10.0.0.2', key_dir=str(tmp_path / 'adb'),
                    transport_factory=lambda host, port, timeout=None: fake_device)
    assert 'MiTV-AYFR0' in adb.connect()
    assert fake_device.public_keys == []


def test_connect_raises_when_prompt_is_declined(tmp_path):
    device = FakeDevice(accept_prompt=False)
    adb = AdbClient(host='10.0.0.3', key_dir=str(tmp_path / 'adb'), auth_timeout=5,
                    transport_factory=lambda host, port, timeout=None: device)
    with pytest.raises(AdbAuthError):
        adb.connect(attempts=1)


def test_connection_refused_is_reported_as_a_hint(tmp_path):
    def refuse(host, port, timeout=None):
        raise ConnectionRefusedError('nope')

    adb = AdbClient(host='10.0.0.4', key_dir=str(tmp_path / 'adb'), transport_factory=refuse)
    with pytest.raises(AdbError) as excinfo:
        adb.connect(attempts=1)
    assert '5555' in str(excinfo.value)


# --------------------------------------------------------------------------
# Shell / packages / launch
# --------------------------------------------------------------------------
def test_device_info_merges_banner_and_getprop(client):
    client.connect()
    info = client.device_info()
    assert info['model'] == 'MiTV-AYFR0'
    assert info['manufacturer'] == 'Xiaomi'
    assert info['android'] == '9'
    assert info['sdk'] == '28'
    assert info['serial'] == '1234567890'
    assert info['host'] == '192.168.1.50:5555'


def test_list_packages_parses_pm_output(client, fake_device):
    client.connect()
    fake_device.packages = ['com.example.two', 'com.example.one']
    assert client.list_packages() == ['com.example.one', 'com.example.two']


def test_uninstall_reports_success_and_failure(client, fake_device):
    client.connect()
    fake_device.packages = ['com.example.one']
    assert client.uninstall('com.example.one')['ok'] is True
    failed = client.uninstall('com.example.missing')
    assert failed['ok'] is False
    assert 'DELETE_FAILED_INTERNAL_ERROR' in failed['error']


def test_launch_uses_monkey(client):
    client.connect()
    assert client.launch('com.example.one')['ok'] is True


def test_shell_refusal_is_an_error(tmp_path, fake_device):
    fake_device.key_authorized = True
    fake_device.refuse_stream = True
    adb = AdbClient(host='10.0.0.5', key_dir=str(tmp_path / 'adb'),
                    transport_factory=lambda host, port, timeout=None: fake_device)
    adb.connect()
    with pytest.raises(AdbError):
        adb.shell('id')


def test_shell_requires_connection(tmp_path):
    adb = AdbClient(host='10.0.0.6', key_dir=str(tmp_path / 'adb'))
    with pytest.raises(AdbError):
        adb.shell('id')


# --------------------------------------------------------------------------
# Install
# --------------------------------------------------------------------------
def _apk(tmp_path, size=4096):
    path = tmp_path / 'app.apk'
    path.write_bytes(os.urandom(size))
    return str(path)


def test_install_streams_apk_and_reports_progress(client, fake_device, tmp_path):
    client.connect()
    progress = []
    result = client.install(_apk(tmp_path), progress=lambda sent, total: progress.append((sent, total)))
    assert result['ok'] is True
    assert result['error'] == ''
    assert fake_device.shell_commands == ['pm install -S 4096 -r -g']
    assert progress and progress[-1] == (4096, 4096)
    sent = len(fake_device.received)
    assert sent > 3


def test_install_can_launch_the_new_package(client, fake_device, tmp_path):
    client.connect()
    fake_device.packages = ['com.example.one']
    apk = _apk(tmp_path)

    original = fake_device.handle_write

    def handle_write(packet):
        before = list(fake_device.packages)
        original(packet)
        if packet.data[:4] not in (b'SEND', b'DATA', b'DONE'):
            if 'pm install' in fake_device.shell_commands[-1] and fake_device.packages == before:
                fake_device.packages.append('com.example.newapp')

    fake_device.handle_write = handle_write
    result = client.install(apk, launch=True)
    assert result['ok'] is True
    assert result['package'] == 'com.example.newapp'
    assert any(command.startswith('monkey -p com.example.newapp')
               for command in fake_device.shell_commands)


def test_install_failure_is_reported_with_reason(client, fake_device, tmp_path):
    client.connect()
    fake_device.install_output = 'Failure [INSTALL_FAILED_INSUFFICIENT_STORAGE]\n'
    result = client.install(_apk(tmp_path))
    assert result['ok'] is False
    assert 'INSUFFICIENT_STORAGE' in result['error']


def test_install_falls_back_to_push_when_streaming_is_rejected(client, fake_device, tmp_path):
    client.connect()
    fake_device.reject_streaming = True
    calls = {}

    def fake_push(local_path, remote_path, progress=None, timeout=300.0):
        calls['push'] = (local_path, remote_path)
        return remote_path

    client.push = fake_push
    result = client.install(_apk(tmp_path))
    assert result['ok'] is True
    assert calls['push'][1] == '/data/local/tmp/neon_install.apk'
    # The device rejected ``-S`` for both flag sets, so the fallback installs the
    # uploaded APK; ``-g`` is dropped because the device may be Android 5 too.
    assert any(command.startswith('pm install -r /data/local/tmp/neon_install.apk')
               for command in fake_device.shell_commands)
    assert any(command == 'rm -f /data/local/tmp/neon_install.apk'
               for command in fake_device.shell_commands)


def test_install_flag_variants_drop_grant_flag_last():
    assert android_adb.install_flag_variants(True, True) == [['-r', '-g'], ['-r']]
    assert android_adb.install_flag_variants(False, True) == [['-g'], []]
    assert android_adb.install_flag_variants(True, False) == [['-r']]


def test_empty_apk_is_rejected(tmp_path, client):
    client.connect()
    path = tmp_path / 'empty.apk'
    path.write_bytes(b'')
    with pytest.raises(AdbError):
        client.install(str(path))


# --------------------------------------------------------------------------
# Discovery, adb binary lookup, pairing
# --------------------------------------------------------------------------
def test_scan_finds_a_listening_port():
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(('127.0.0.1', 0))
    server.listen(1)
    port = server.getsockname()[1]
    try:
        found = android_adb.scan_adb_hosts(networks=['127.0.0'], port=port, timeout=1.0)
    finally:
        server.close()
    assert '127.0.0.1' in found


def test_local_networks_returns_dotted_triples(monkeypatch):
    monkeypatch.setattr(android_adb.socket, 'gethostbyname', lambda name: '192.168.7.9')
    networks = android_adb.local_networks()
    assert networks and all(len(item.split('.')) == 3 for item in networks)


def test_find_adb_binary_returns_empty_without_adb(monkeypatch, tmp_path):
    monkeypatch.setattr(android_adb.shutil, 'which', lambda name: None)
    monkeypatch.setattr(android_adb.os.path, 'expanduser', lambda path: str(tmp_path))
    monkeypatch.delenv('ANDROID_HOME', raising=False)
    monkeypatch.delenv('ANDROID_SDK_ROOT', raising=False)
    monkeypatch.delenv('LOCALAPPDATA', raising=False)
    assert android_adb.find_adb_binary() == ''


def test_pair_without_adb_binary_explains_what_to_install(monkeypatch):
    monkeypatch.setattr(android_adb, 'find_adb_binary', lambda: '')
    result = android_adb.pair('192.168.1.50', 37711, '123456')
    assert result['ok'] is False
    assert 'adb' in result['error']


def test_pair_parses_success(monkeypatch):
    monkeypatch.setattr(android_adb, 'find_adb_binary', lambda: '/usr/bin/adb')
    monkeypatch.setattr(android_adb, '_run_adb',
                        lambda binary, arguments, timeout=60: 'Successfully paired to 192.168.1.5:37711')
    result = android_adb.pair('192.168.1.5', 37711, '123456')
    assert result['ok'] is True
    assert result['binary'] == '/usr/bin/adb'
