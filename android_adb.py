"""Minimal ADB (Android Debug Bridge) client used to install APKs on Android TV.

The official ``adb`` binary is a separate download per platform, needs FUSE-free
exec permissions and is missing from AppImage sandboxes, so NEON speaks the ADB
wire protocol itself. Everything here is plain sockets plus ``cryptography``
(already required by paramiko), which means the same code works in the Windows
build and inside the Linux AppImage.

Supported:

* ``connect`` to ``host:5555`` (Developer options -> USB/Network debugging) with
  RSA authentication; the host key is created once and reused, and an existing
  ``~/.android/adbkey`` is reused when present so TVs already authorised for the
  real adb do not ask again;
* ``shell`` (one command, output as text);
* ``install``: streams the APK into ``pm install -S`` (falls back to
  push + ``pm install`` when the device refuses streaming);
* ``uninstall``, ``list_packages``, ``launch`` (via ``monkey``), ``reboot``.

Optional helpers that need the real ``adb`` binary: ``pair`` for Android 11+
"Wireless debugging" (SPAKE2 + TLS, out of scope for a pure-Python client) and
``find_adb_binary``/``system_adb`` lookups.
"""
from __future__ import annotations

import base64
import os
import shutil
import socket
import struct
import subprocess
import sys
import time
import zlib
from concurrent.futures import ThreadPoolExecutor

try:  # cryptography is a hard dependency of the frozen builds (via paramiko)
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
except Exception:  # pragma: no cover - only on a broken/absent cryptography
    hashes = serialization = padding = rsa = None

ADB_PORT = 5555

# Packet commands (little endian ASCII, see adb's protocol.txt).
A_CNXN = 0x4E584E43  # 'CNXN' connect
A_AUTH = 0x48545541  # 'AUTH' authenticate
A_OPEN = 0x4E45504F  # 'OPEN' open a stream
A_OKAY = 0x59414B4F  # 'OKAY' ready / ack
A_CLSE = 0x45534C43  # 'CLSE' close a stream
A_WRTE = 0x45545257  # 'WRTE' write data
A_STLS = 0x534C5453  # 'STLS' switch to TLS (Android 11+ pairing handshake)

A_VERSION = 0x01000000
MAXDATA = 256 * 1024
AUTH_TOKEN = 1
AUTH_SIGNATURE = 2
AUTH_RSAPUBLICKEY = 3

HEADER = struct.Struct('<6I')
_RSA_WORDS = 64  # 2048-bit key split into 32-bit words

# Exit codes / messages that mean "streaming install is not supported here".
_INSTALL_STREAM_UNSUPPORTED = ('unknown option', 'Unknown option', 'not supported',
                               'Error: Unknown', 'cmd: Failure', 'No such file')


class AdbError(Exception):
    """Any ADB failure the user should see as a message, not a traceback."""


class AdbAuthError(AdbError):
    """The TV did not authorise this computer (prompt declined or timed out)."""


class Packet(object):
    __slots__ = ('command', 'arg0', 'arg1', 'data')

    def __init__(self, command, arg0, arg1, data=b''):
        self.command = command
        self.arg0 = arg0
        self.arg1 = arg1
        self.data = data

    def __repr__(self):  # pragma: no cover - debugging aid
        return '<Packet %r arg0=%d arg1=%d len=%d>' % (
            struct.pack('<I', self.command), self.arg0, self.arg1, len(self.data))


def pack(command, arg0=0, arg1=0, data=b''):
    """Serialise one ADB packet (header + optional payload)."""
    return HEADER.pack(command, arg0, arg1, len(data), zlib.crc32(data) & 0xFFFFFFFF,
                       command ^ 0xFFFFFFFF) + data


def _u32(value):
    return value & 0xFFFFFFFF


# --------------------------------------------------------------------------
# Host key (RSA 2048, the same scheme adb itself uses)
# --------------------------------------------------------------------------
def _int_to_words(value, words):
    """Little-endian 32-bit words of ``value`` (adb's RSAPublicKey layout)."""
    raw = value.to_bytes(words * 4, 'little')
    return [struct.unpack_from('<I', raw, offset)[0] for offset in range(0, words * 4, 4)]


class AdbKey(object):
    """An RSA host key plus adb's public-key encoding."""

    def __init__(self, private_key, path=None):
        self.private_key = private_key
        self.path = path

    @property
    def public_numbers(self):
        return self.private_key.public_key().public_numbers()

    @classmethod
    def load(cls, path):
        if rsa is None:
            raise AdbError('The "cryptography" package is required for ADB authentication.')
        with open(path, 'rb') as handle:
            key = serialization.load_pem_private_key(handle.read(), password=None)
        if not isinstance(key, rsa.RSAPrivateKey):
            raise AdbError('%s does not contain an RSA key' % path)
        return cls(key, path)

    @classmethod
    def create(cls, path):
        if rsa is None:
            raise AdbError('The "cryptography" package is required for ADB authentication.')
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(path, 'wb') as handle:
            handle.write(pem)
        try:  # adb itself keeps adbkey at 0600; mirror that
            os.chmod(path, 0o600)
        except OSError:  # pragma: no cover - Windows
            pass
        return cls(key, path)

    @classmethod
    def open_or_create(cls, directory):
        """Reuse ``~/.android/adbkey`` when it exists, else create one in ``directory``."""
        shared = os.path.join(os.path.expanduser('~'), '.android', 'adbkey')
        if os.path.isfile(shared):
            try:
                return cls.load(shared)
            except Exception:
                pass
        path = os.path.join(directory, 'adbkey')
        if os.path.isfile(path):
            try:
                return cls.load(path)
            except Exception:
                os.replace(path, path + '.bak')
        return cls.create(path)

    def sign(self, token):
        """RSASSA-PKCS1-v1_5 / SHA-1 signature of the device token (adb scheme)."""
        return self.private_key.sign(token, padding.PKCS1v15(), hashes.SHA1())

    def public_key_blob(self):
        """adb's ``RSAPublicKey`` struct: len, n0inv, modulus[64], rr[64], exponent."""
        numbers = self.public_numbers
        modulus = _int_to_words(numbers.n, _RSA_WORDS)
        rr = _int_to_words(pow(2, 2 * _RSA_WORDS * 32, numbers.n), _RSA_WORDS)
        n0inv = _u32(-pow(numbers.n, -1, 1 << 32))
        blob = struct.pack('<II', _RSA_WORDS, n0inv)
        blob += b''.join(struct.pack('<I', word) for word in modulus)
        blob += b''.join(struct.pack('<I', word) for word in rr)
        blob += struct.pack('<I', numbers.e)
        return blob

    def public_key_b64(self):
        return base64.b64encode(self.public_key_blob())

    def auth_payload(self, user='neon@neon'):
        """What the device receives in AUTH / AUTH_RSAPUBLICKEY (NUL terminated)."""
        return self.public_key_b64() + b' ' + user.encode('utf-8') + b'\x00'


# --------------------------------------------------------------------------
# Transports (a socket by default; tests inject an in-memory pair)
# --------------------------------------------------------------------------
class SocketTransport(object):
    """Blocking socket transport with ``recv_exact`` semantics."""

    def __init__(self, host, port=ADB_PORT, timeout=10.0):
        self.host = host
        self.port = port
        self._sock = socket.create_connection((host, port), timeout=timeout)
        try:
            self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:  # pragma: no cover - best effort
            pass
        self.settimeout(timeout)

    def settimeout(self, timeout):
        self._sock.settimeout(timeout)

    def send(self, data):
        try:
            self._sock.sendall(data)
        except socket.timeout:
            raise AdbError('The TV stopped answering while data was being sent.')
        except OSError as exc:
            raise AdbError('Connection to the TV was lost: %s' % exc)

    def recv_exact(self, size):
        buffer = bytearray()
        while len(buffer) < size:
            try:
                chunk = self._sock.recv(size - len(buffer))
            except socket.timeout:
                raise AdbError('The TV did not answer in time.')
            except OSError as exc:
                raise AdbError('Connection to the TV was lost: %s' % exc)
            if not chunk:
                raise AdbError('The TV closed the connection.')
            buffer += chunk
        return bytes(buffer)

    def close(self):
        try:
            self._sock.close()
        except OSError:  # pragma: no cover
            pass


# --------------------------------------------------------------------------
# The client
# --------------------------------------------------------------------------
class AdbClient(object):
    """One ADB connection to one device (``host:port``)."""

    def __init__(self, host=None, port=ADB_PORT, key=None, timeout=10.0,
                 auth_timeout=60.0, transport_factory=None, key_dir=None):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.auth_timeout = auth_timeout
        self.key = key
        self._key_dir = key_dir
        self._transport_factory = transport_factory or SocketTransport
        self._transport = None
        self._maxdata = MAXDATA
        self._next_id = 0
        self.banner = ''
        self.properties = {}
        self.features = ()
        self.authorized = False

    # -- key handling ------------------------------------------------------
    def _ensure_key(self):
        if self.key is None:
            directory = self._key_dir or os.path.join(
                os.environ.get('APPDATA') or os.path.join(os.path.expanduser('~'), '.config'),
                'NEON', 'adb')
            self.key = AdbKey.open_or_create(directory)
        return self.key

    # -- low level ---------------------------------------------------------
    def _send(self, command, arg0=0, arg1=0, data=b''):
        self._transport.send(pack(command, arg0, arg1, data))

    def _read_packet(self):
        header = self._transport.recv_exact(HEADER.size)
        command, arg0, arg1, length, _crc, magic = HEADER.unpack(header)
        if _u32(command ^ 0xFFFFFFFF) != _u32(magic):
            raise AdbError('Corrupted ADB packet (protocol error).')
        data = self._transport.recv_exact(length) if length else b''
        return Packet(command, arg0, arg1, data)

    @property
    def connected(self):
        return self._transport is not None

    # -- handshake ---------------------------------------------------------
    def connect(self, host=None, port=None, attempts=2):
        """Connect and authenticate. Returns the device banner string."""
        if host is not None:
            self.host = host
        if port is not None:
            self.port = int(port)
        if not self.host:
            raise AdbError('No TV address given.')
        key = self._ensure_key()
        last_error = None
        for attempt in range(max(1, attempts)):
            try:
                self._open_transport()
                return self._handshake(key)
            except AdbAuthError as exc:
                last_error = exc
                self.close()
                if attempt + 1 >= attempts:
                    break
                # The user has to accept the prompt on the TV; give them time,
                # then retry once with the key the device just stored.
                time.sleep(2.0)
            except AdbError:
                self.close()
                raise
        raise AdbAuthError(str(last_error or 'The TV did not authorise this computer.'))

    def _open_transport(self):
        try:
            self._transport = self._transport_factory(self.host, self.port, timeout=self.timeout)
        except socket.timeout:
            raise AdbError('No answer from %s:%s — is "USB/Network debugging" enabled?'
                           % (self.host, self.port))
        except ConnectionRefusedError:
            raise AdbError('%s:%s refused the connection — ADB is off or on another port.'
                           % (self.host, self.port))
        except OSError as exc:
            raise AdbError('Cannot reach %s:%s (%s).' % (self.host, self.port, exc))

    def _handshake(self, key):
        self._send(A_CNXN, A_VERSION, MAXDATA, b'host::\x00')
        sent_signature = False
        sent_public_key = False
        deadline = time.time() + self.auth_timeout
        while True:
            if time.time() > deadline:
                raise AdbAuthError('The TV is waiting for confirmation on screen. '
                                   'Accept "Allow USB debugging" and connect again.')
            try:
                packet = self._read_packet()
            except AdbError as exc:
                if sent_public_key:
                    raise AdbAuthError('The TV did not accept this computer (%s). '
                                       'Accept the prompt on the TV and try again.' % exc)
                raise
            if packet.command == A_CNXN:
                self._parse_banner(packet)
                self.authorized = True
                self._transport.settimeout(self.timeout)
                return self.banner
            if packet.command == A_AUTH and packet.arg0 == AUTH_TOKEN:
                if not sent_signature:
                    self._send(A_AUTH, AUTH_SIGNATURE, 0, key.sign(packet.data))
                    sent_signature = True
                elif not sent_public_key:
                    self._send(A_AUTH, AUTH_RSAPUBLICKEY, 0, key.auth_payload())
                    sent_public_key = True
                else:
                    self._send(A_AUTH, AUTH_RSAPUBLICKEY, 0, key.auth_payload())
                continue
            if packet.command == A_STLS:
                raise AdbError('This TV requires ADB pairing (Android 11+ wireless debugging). '
                               'Use PAIR with the pairing code shown on the TV.')
            raise AdbError('Unexpected reply from the TV (0x%08X) during authentication.'
                           % packet.command)

    def _parse_banner(self, packet):
        payload = packet.data.split(b'\x00')[0].decode('utf-8', 'replace')
        self.banner = payload
        self._maxdata = int(packet.arg1) if packet.arg1 else MAXDATA
        properties = {}
        for chunk in payload.split(';'):
            chunk = chunk.strip()
            if '=' in chunk:
                name, _, value = chunk.partition('=')
                if name == 'features':
                    self.features = tuple(value.split(','))
                elif name and ':' not in name:
                    properties[name] = value
        if '::' in payload:  # device::ro.product.model=...;ro.build.version...
            tail = payload.split('::', 1)[1]
            for chunk in tail.split(';'):
                name, _, value = chunk.partition('=')
                if name and value:
                    properties.setdefault(name.strip(), value.strip())
        self.properties = properties

    def close(self):
        if self._transport is not None:
            self._transport.close()
            self._transport = None
        self.authorized = False

    # -- streams -----------------------------------------------------------
    def _stream(self, command, payload=None, timeout=None, progress=None):
        """Open ``command`` on the device, optionally feed stdin, return stdout text."""
        if self._transport is None:
            raise AdbError('Not connected to an Android TV.')
        if timeout is not None:
            self._transport.settimeout(timeout)
        local = self._next_id
        self._next_id = _u32(self._next_id + 1)
        self._send(A_OPEN, local, 0, command.encode('utf-8') + b'\x00')
        output = bytearray()
        try:
            remote = self._await_okay(local, output)
            if payload is not None:
                self._feed(local, remote, payload, output, progress)
                self._send(A_CLSE, local, remote)
            self._await_close(local, output)
        finally:
            if timeout is not None:
                try:
                    self._transport.settimeout(self.timeout)
                except Exception:  # pragma: no cover - transport already gone
                    pass
        return bytes(output).decode('utf-8', 'replace')

    def _await_okay(self, local, output):
        while True:
            packet = self._read_packet()
            if packet.command == A_OKAY and packet.arg1 == local:
                return packet.arg0
            if packet.command == A_WRTE and packet.arg1 == local:
                output.extend(packet.data)
                self._send(A_OKAY, packet.arg1, packet.arg0)
                continue
            if packet.command == A_CLSE and packet.arg1 == local:
                raise AdbError('The TV refused the command: %s'
                               % bytes(output).decode('utf-8', 'replace').strip())

    def _feed(self, local, remote, payload, output, progress=None):
        chunk_size = max(1024, min(self._maxdata, 256 * 1024))
        reader = getattr(payload, 'read', None)
        offset = 0
        while True:
            if reader is not None:
                piece = reader(chunk_size)
            else:
                piece = payload[offset:offset + chunk_size]
                offset += len(piece)
            if not piece:
                return
            self._send(A_WRTE, local, remote, piece)
            self._await_write_ack(local, output)
            if progress is not None:
                progress(len(piece))

    def _await_write_ack(self, local, output):
        while True:
            packet = self._read_packet()
            if packet.command == A_OKAY and packet.arg1 == local:
                return
            if packet.command == A_WRTE and packet.arg1 == local:
                output.extend(packet.data)
                self._send(A_OKAY, packet.arg1, packet.arg0)
                continue
            if packet.command == A_CLSE and packet.arg1 == local:
                raise AdbError('The TV closed the stream while receiving data.')

    def _await_close(self, local, output):
        while True:
            packet = self._read_packet()
            if packet.command == A_WRTE and packet.arg1 == local:
                output.extend(packet.data)
                self._send(A_OKAY, packet.arg1, packet.arg0)
                continue
            if packet.command == A_CLSE and packet.arg1 == local:
                return
            if packet.command == A_OKAY:
                continue

    # -- public API --------------------------------------------------------
    def shell(self, command, timeout=60.0):
        """Run ``command`` through the device shell and return its output text."""
        return self._stream('shell:' + command, timeout=timeout)

    def device_info(self):
        props = dict(self.properties)
        try:
            raw = self.shell('getprop')
        except AdbError:
            raw = ''
        for line in raw.splitlines():
            if line.startswith('[') and ']: [' in line:
                name, _, value = line[1:].partition(']: [')
                props.setdefault(name, value[:-1] if value.endswith(']') else value)
        return {
            'model': props.get('ro.product.model') or props.get('ro.product.name') or '',
            'manufacturer': props.get('ro.product.manufacturer') or '',
            'android': props.get('ro.build.version.release') or '',
            'sdk': props.get('ro.build.version.sdk') or '',
            'abi': props.get('ro.product.cpu.abi') or '',
            'serial': props.get('ro.serialno') or props.get('ro.boot.serialno') or '',
            'device': props.get('ro.product.device') or '',
            'host': '%s:%s' % (self.host, self.port),
        }

    def list_packages(self, third_party=True, timeout=60.0):
        command = 'pm list packages -3' if third_party else 'pm list packages'
        output = self.shell(command, timeout=timeout)
        packages = []
        for line in output.splitlines():
            line = line.strip()
            if line.startswith('package:'):
                packages.append(line.split(':', 1)[1].strip())
        return sorted(set(packages))

    def uninstall(self, package, keep_data=False, timeout=180.0):
        command = 'pm uninstall %s%s' % ('-k ' if keep_data else '', package)
        output = self.shell(command, timeout=timeout)
        ok = 'Success' in output
        return {'ok': ok, 'output': output.strip(), 'package': package,
                'error': '' if ok else _install_error(output) or 'Uninstall failed.'}

    def launch(self, package, timeout=60.0):
        output = self.shell('monkey -p %s -c android.intent.category.LAUNCHER 1' % package,
                            timeout=timeout)
        ok = 'Events injected' in output or 'Monkey finished' in output
        return {'ok': ok, 'output': output.strip(), 'package': package,
                'error': '' if ok else 'The app did not start (no launcher activity?).'}

    def reboot(self, mode='', timeout=20.0):
        command = 'reboot' + ((' ' + mode) if mode else '')
        self.shell(command, timeout=timeout)
        return {'ok': True, 'message': 'The TV is rebooting.'}

    def install(self, apk_path, reinstall=True, grant_permissions=True, launch=False,
                progress=None, timeout=900.0):
        """Install an APK. ``progress(sent, total)`` is called while it is uploaded."""
        size = os.path.getsize(apk_path)
        if not size:
            raise AdbError('The APK file is empty.')
        before = set(self.list_packages()) if launch else set()
        variants = install_flag_variants(reinstall, grant_permissions)
        output = ''
        for index, flags in enumerate(variants):
            try:
                output = self._install_streaming(apk_path, size, flags, progress, timeout)
            except AdbError:
                output = ''
            if not _install_failed(output):
                break
            rejected_by_device = output and not any(
                marker in output for marker in _INSTALL_STREAM_UNSUPPORTED)
            if rejected_by_device:
                # Genuine rejection (no space, wrong signature, ...): report it.
                break
            if index + 1 == len(variants):
                # Streaming/push of this command form is unsupported: upload the
                # APK and install it from the device filesystem instead.
                output = self._install_pushed(apk_path, flags, timeout)
        if _install_failed(output):
            return {'ok': False, 'output': output.strip(), 'package': '',
                    'error': _install_error(output) or 'The TV rejected the APK.'}
        package = ''
        if launch:
            after = set(self.list_packages())
            new = sorted(after - before)
            package = new[0] if new else ''
            if package:
                self.launch(package)
        return {'ok': True, 'output': output.strip(), 'package': package, 'error': ''}

    def _install_streaming(self, apk_path, size, flags, progress, timeout):
        command = 'shell:pm install -S %d %s' % (size, ' '.join(flags))
        sent = [0]

        def tick(chunk):
            sent[0] += chunk
            if progress is not None:
                progress(sent[0], size)

        with open(apk_path, 'rb') as handle:
            return self._stream(command, payload=handle, timeout=timeout, progress=tick)

    def _install_pushed(self, apk_path, flags, timeout):
        remote = '/data/local/tmp/neon_install.apk'
        self.push(apk_path, remote, timeout=timeout)
        output = self.shell('pm install %s %s' % (' '.join(flags), remote), timeout=timeout)
        self.shell('rm -f ' + remote, timeout=30.0)
        return output

    def push(self, local_path, remote_path, progress=None, timeout=300.0):
        """Upload a file through the SYNC service (fallback path for install)."""
        if self._transport is None:
            raise AdbError('Not connected to an Android TV.')
        local, remote = self._open_sync(timeout)
        try:
            spec = ('%s,0644' % remote_path).encode('utf-8')
            self._send(A_WRTE, local, remote, b'SEND' + struct.pack('<I', len(spec)) + spec)
            sent = 0
            with open(local_path, 'rb') as handle:
                while True:
                    chunk = handle.read(64 * 1024)
                    if not chunk:
                        break
                    self._send(A_WRTE, local, remote,
                               b'DATA' + struct.pack('<I', len(chunk)) + chunk)
                    sent += len(chunk)
                    if progress is not None:
                        progress(sent)
            self._send(A_WRTE, local, remote, b'DONE' + struct.pack('<I', int(time.time())))
            status, message = self._sync_result(local)
        finally:
            self._send(A_CLSE, local, remote)
            self._drain(local)
        if status != 'OKAY':
            raise AdbError('Uploading the APK failed: %s' % (message or status))
        return remote_path

    def _open_sync(self, timeout):
        local = self._next_id
        self._next_id = _u32(self._next_id + 1)
        self._send(A_OPEN, local, 0, b'sync:\x00')
        output = bytearray()
        self._transport.settimeout(timeout)
        remote = self._await_okay(local, output)
        return local, remote

    def _sync_result(self, local):
        buffer = bytearray()

        def need(size):
            while len(buffer) < size:
                packet = self._read_packet()
                if packet.command == A_WRTE and packet.arg1 == local:
                    buffer.extend(packet.data)
                    self._send(A_OKAY, packet.arg1, packet.arg0)
                    continue
                if packet.command == A_CLSE and packet.arg1 == local:
                    raise AdbError('The TV closed the upload stream.')
        need(8)
        status = bytes(buffer[:4]).decode('ascii', 'replace')
        size = struct.unpack_from('<I', buffer, 4)[0]
        del buffer[:8]
        if status == 'OKAY':
            return status, ''
        need(size)
        message = bytes(buffer[:size]).decode('utf-8', 'replace')
        return status, message

    def _drain(self, local):
        try:
            while True:
                packet = self._read_packet()
                if packet.command == A_WRTE and packet.arg1 == local:
                    self._send(A_OKAY, packet.arg1, packet.arg0)
                    continue
                if packet.command == A_CLSE and packet.arg1 == local:
                    return
        except AdbError:  # pragma: no cover - connection already closed
            return



def install_flag_variants(reinstall=True, grant_permissions=True):
    """``pm install`` flag sets to try in order (``-g`` is Android 6+ only)."""
    base = ['-r'] if reinstall else []
    variants = [base + (['-g'] if grant_permissions else [])]
    if grant_permissions:
        variants.append(base)
    return variants


def _install_failed(output):
    lowered = output.lower()
    if 'success' in lowered and 'failure' not in lowered:
        return False
    return 'failure' in lowered or 'error' in lowered or not output.strip()


def _install_error(output):
    for line in output.splitlines():
        line = line.strip()
        if line.startswith('Failure') or line.lower().startswith('error'):
            reason = line.partition('[')[2].rstrip(']')
            return 'The TV rejected the APK: %s' % (reason or line)
    return ''


# --------------------------------------------------------------------------
# LAN discovery / pairing helpers
# --------------------------------------------------------------------------
def local_networks(limit=3):
    """``/24`` networks this computer is on, most likely first."""
    addresses = []
    try:
        hostname_ip = socket.gethostbyname(socket.gethostname())
        if not hostname_ip.startswith('127.'):
            addresses.append(hostname_ip)
    except OSError:
        pass
    for target in ('8.8.8.8', '1.1.1.1'):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect((target, 53))  # UDP connect sends no packets
            address = sock.getsockname()[0]
        except OSError:
            address = ''
        finally:
            sock.close()
        if address and not address.startswith('127.') and address not in addresses:
            addresses.append(address)
    networks = []
    for address in addresses:
        octets = address.split('.')
        if len(octets) == 4:
            network = '.'.join(octets[:3])
            if network not in networks:
                networks.append(network)
    return networks[:limit]


def scan_adb_hosts(networks=None, port=ADB_PORT, timeout=0.4, workers=64):
    """Return the addresses on the LAN that accept TCP connections on ``port``."""
    networks = networks or local_networks()
    hosts = ['%s.%d' % (network, host) for network in networks for host in range(1, 255)]
    found = []

    def probe(host):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect((host, port))
        except OSError:
            return None
        finally:
            sock.close()
        return host

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for result in pool.map(probe, hosts):
            if result:
                found.append(result)
    return sorted(found, key=lambda item: [int(part) for part in item.split('.')])


def find_adb_binary():
    """Locate the official ``adb`` executable (only needed for pairing)."""
    candidates = []
    for name in ('adb', 'adb.exe'):
        path = shutil.which(name)
        if path:
            candidates.append(path)
    home = os.path.expanduser('~')
    extra = [
        os.path.join(home, 'Android', 'Sdk', 'platform-tools', 'adb'),
        os.path.join(home, 'Android', 'Sdk', 'platform-tools', 'adb.exe'),
        os.path.join(home, 'Android/Sdk/platform-tools/adb'),
        '/usr/lib/android-sdk/platform-tools/adb',
        '/usr/local/android-sdk/platform-tools/adb',
        '/opt/android-sdk/platform-tools/adb',
    ]
    for variable in ('ANDROID_HOME', 'ANDROID_SDK_ROOT'):
        root = os.environ.get(variable)
        if root:
            extra.insert(0, os.path.join(root, 'platform-tools', 'adb'))
            extra.insert(0, os.path.join(root, 'platform-tools', 'adb.exe'))
    local = os.environ.get('LOCALAPPDATA')
    if local:
        extra.append(os.path.join(local, 'Android', 'Sdk', 'platform-tools', 'adb.exe'))
    candidates.extend(path for path in extra if path and os.path.isfile(path))
    return candidates[0] if candidates else ''


def _run_adb(binary, arguments, timeout=60):
    flags = 0
    if sys.platform == 'win32':  # pragma: no cover - Windows only
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        result = subprocess.run([binary] + list(arguments), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=timeout, creationflags=flags)
    except (OSError, subprocess.SubprocessError) as exc:
        raise AdbError('Running adb failed: %s' % exc)
    return result.stdout.decode('utf-8', 'replace')


def pair(host, port, code, binary=None, timeout=60):
    """Pair with Android 11+ wireless debugging using the official adb binary."""
    binary = binary or find_adb_binary()
    if not binary:
        return {'ok': False,
                'error': 'Pairing needs the official adb binary: '
                         'sudo apt install adb (Linux) or Android platform-tools (Windows).'}
    output = _run_adb(binary, ['pair', '%s:%s' % (host, port), str(code)], timeout=timeout)
    ok = 'Successfully paired' in output or 'already paired' in output.lower()
    return {'ok': ok, 'output': output.strip(), 'binary': binary,
            'error': '' if ok else (output.strip() or 'Pairing failed.')}
