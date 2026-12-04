"""End-to-end check of the ADB client over a real TCP socket.

``tests/test_android_adb.py`` drives the protocol through an in-memory duplex
transport. This module puts the same fake device behind a listening socket, so
``SocketTransport``, blocking reads, packet framing and the install stream are
exercised the way they run against a real TV.
"""
import socket
import threading
import time

import pytest

from android_adb import AdbClient, AdbError
from test_android_adb import FakeDevice


class FakeDeviceServer(threading.Thread):
    daemon = True

    def __init__(self, device):
        super().__init__(daemon=True)
        self.device = device
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.connections = []
        self.error = None

    def run(self):
        while True:
            try:
                connection, _ = self.sock.accept()
            except OSError:
                return
            self.connections.append(connection)
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _serve(self, connection):
        try:
            while True:
                data = connection.recv(65536)
                if not data:
                    return
                self.device.send(data)
                while self.device._inbox:
                    chunk, self.device._inbox = self.device._inbox, b''
                    connection.sendall(chunk)
        except OSError:
            return
        except Exception as exc:  # pragma: no cover - surfaced through the test
            self.error = exc

    def stop(self):
        try:
            self.sock.close()
        except OSError:
            pass
        for connection in self.connections:
            try:
                connection.close()
            except OSError:
                pass


@pytest.fixture
def server():
    device = FakeDevice()
    device.key_authorized = True  # single connection: skip the prompt dance
    instance = FakeDeviceServer(device)
    instance.start()
    yield instance
    instance.stop()


def _client(server, tmp_path, attempts=1):
    return AdbClient(host='127.0.0.1', port=server.port, key_dir=str(tmp_path / 'adb'),
                     timeout=10.0, auth_timeout=10.0)


def test_connect_over_tcp_and_read_device_info(server, tmp_path):
    client = _client(server, tmp_path)
    try:
        assert 'MiTV-AYFR0' in client.connect(attempts=1)
        info = client.device_info()
        assert info['model'] == 'MiTV-AYFR0'
        assert info['host'] == '127.0.0.1:%d' % server.port
    finally:
        client.close()


def test_install_and_package_commands_over_tcp(server, tmp_path):
    apk = tmp_path / 'app.apk'
    apk.write_bytes(b'PK\x03\x04' + b'payload' * 5000)
    client = _client(server, tmp_path)
    try:
        client.connect(attempts=1)
        seen = []
        result = client.install(str(apk), progress=lambda sent, total: seen.append(sent))
        assert result['ok'] is True
        assert seen and seen[-1] == apk.stat().st_size
        assert client.list_packages() == ['com.example.one']
        assert client.uninstall('com.example.one')['ok'] is True
        assert client.launch('com.example.one')['ok'] is True
        assert client.shell('getprop') != ''
    finally:
        client.close()
    assert server.error is None


def test_install_failure_over_tcp(server, tmp_path):
    server.device.install_output = 'Failure [INSTALL_FAILED_INSUFFICIENT_STORAGE]\n'
    apk = tmp_path / 'big.apk'
    apk.write_bytes(b'PK\x03\x04' + b'x' * 1024)
    client = _client(server, tmp_path)
    try:
        client.connect(attempts=1)
        result = client.install(str(apk))
        assert result['ok'] is False
        assert 'INSUFFICIENT_STORAGE' in result['error']
    finally:
        client.close()


def test_refused_port_is_reported(server, tmp_path):
    # A closed port on localhost: the error must name the address and port.
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(('127.0.0.1', 0))
    port = probe.getsockname()[1]
    probe.close()
    client = AdbClient(host='127.0.0.1', port=port, key_dir=str(tmp_path / 'adb'), timeout=2.0)
    with pytest.raises(AdbError) as excinfo:
        client.connect(attempts=1)
    assert str(port) in str(excinfo.value)


def test_progress_callback_runs_while_uploading(server, tmp_path):
    apk = tmp_path / 'app.apk'
    apk.write_bytes(b'PK\x03\x04' + b'y' * 3000)
    client = _client(server, tmp_path)
    try:
        client.connect(attempts=1)
        stamps = []
        client.install(str(apk), progress=lambda sent, total: stamps.append((time.time(), sent)))
        assert len(stamps) >= 1
        assert stamps[-1][1] == 3000 + 4
    finally:
        client.close()
