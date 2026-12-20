"""Platform services shared by both NEON user interfaces."""
import base64
import ctypes
import glob
import io
import ipaddress
import json
import locale
import logging
from logging.handlers import RotatingFileHandler
import os
import platform
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import paramiko

from lg_remote import LGRemote, ALLOWED_KEYS as LG_REMOTE_KEYS
import android_adb
import vless
import happ_client
import msb_callback
import belet_lg_client
import lg_time_sync
import lg_devmode_renewal
from local_tv_packages import read_package, validate_ipk, validate_tizen_package, validate_wgt
from samsung_catalog import (
    CATALOG_REPO_URL,
    CatalogError,
    SamsungCatalogManager,
    UserSettingsError,
    apply_user_settings_to_package,
    build_catalog_groups,
    is_version_below,
    parse_vd_applist,
    safe_asset_filename,
    validate_user_values,
)

from samsung_tv import (
    SAMSUNG_LOCAL_SETS,
    SamsungLegacyClient,
    SamsungWsClient,
    discover_samsung_tvs,
    fetch_samsung_device_info,
)
from samsung_tizen import (
    BELET_APP_ID,
    BELET_PKG_ID,
    BELET_URL,
    SamsungCertManager,
    SamsungPartnerPrivilegeError,
    SdbClient,
    SdbError,
    _format_chain_summary,
    build_belet_wgt,
    diagnose_install_output,
    get_local_ip_for_tv as _tizen_local_ip,
    sign_wgt_bytes,
    verify_wgt_signatures,
)
from samsung_time_override import (
    DEFAULT_SOURCE_DOMAINS as SAMSUNG_TIME_DEFAULT_SOURCES,
    SamsungTimeOverrideServer,
    deploy_samsung_time_remote as deploy_samsung_time_ssh,
    diagnose_samsung_time_reachability as probe_samsung_time_reachability,
    generate_router_snippets as make_samsung_router_snippets,
    generate_standalone_gateway_script as build_samsung_standalone_gateway,
    normalize_time_target as normalize_samsung_time_target,
    parse_source_domains as parse_samsung_source_domains,
    parse_upstream_dns as parse_samsung_upstream_dns,
    sync_clock_from_target as sync_samsung_clock_from_target,
)
from alemtv_app import (
    ALEMTV_APP_ID,
    ALEMTV_DEFAULT_PORTAL,
    ALEMTV_PKG_ID,
    ALEMTV_SAMSUNG_APP_ID,
    ALEMTV_SAMSUNG_APP_NAME,
    ALEMTV_SAMSUNG_DISPLAY_NAME,
    ALEMTV_SAMSUNG_PKG_ID,
    ALEMTV_SAMSUNG_VERSION,
    ALEMTV_VIDAA_ID,
    ALEMTV_WEBOS_ID,
    build_alemtv_ipk,
    build_alemtv_vidaa_data_url,
    build_alemtv_wgt,
)
import belet_vidaa_client
import hisense_vidaa

REGION_CODES = {'22282', '3642', '19461', '13741', '13869', '19345', '18362', '18789', '4837'}

DNS_PRESETS = {
    'auto': {'label_en': 'Auto (from Conf / DHCP)', 'label_ru': 'Авто (от Conf / DHCP)', 'servers': []},
    'cloudflare': {'label_en': 'Cloudflare · 1.1.1.1 / 1.0.0.1', 'label_ru': 'Cloudflare · 1.1.1.1 / 1.0.0.1', 'servers': ['1.1.1.1', '1.0.0.1']},
    'google': {'label_en': 'Google · 8.8.8.8 / 8.8.4.4', 'label_ru': 'Google · 8.8.8.8 / 8.8.4.4', 'servers': ['8.8.8.8', '8.8.4.4']},
    'quad9': {'label_en': 'Quad9 · 9.9.9.9 / 149.112.112.112', 'label_ru': 'Quad9 · 9.9.9.9 / 149.112.112.112', 'servers': ['9.9.9.9', '149.112.112.112']},
    'adguard': {'label_en': 'AdGuard · 94.140.14.14 / 94.140.15.15', 'label_ru': 'AdGuard · 94.140.14.14 / 94.140.15.15', 'servers': ['94.140.14.14', '94.140.15.15']},
    'opendns': {'label_en': 'OpenDNS · 208.67.222.222 / 208.67.220.220', 'label_ru': 'OpenDNS · 208.67.222.222 / 208.67.220.220', 'servers': ['208.67.222.222', '208.67.220.220']},
    'yandex': {'label_en': 'Yandex · 77.88.8.8 / 77.88.8.1', 'label_ru': 'Яндекс · 77.88.8.8 / 77.88.8.1', 'servers': ['77.88.8.8', '77.88.8.1']},
    'custom': {'label_en': 'Custom DNS (manual IPv4)', 'label_ru': 'Свой DNS (вручную IPv4)', 'servers': []},
}


def resource(name):
    root = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, name)


class Api:
    def __init__(self):
        self.client = None
        self.window = None
        self.app_shared_pair = None
        self.remote_script = '/tmp/change_region.sh'
        self.openvpn_process = None
        self._vpn_aux_process = None
        self.vpn_logs = []
        self.vpn_state = 'DISCONNECTED'
        self.vpn_profile = None
        self.vpn_lock = threading.Lock()
        self._vpn_control = threading.RLock()
        self.hotspot_active = False
        self.hotspot_mode = None
        self.ethernet_active = False
        self.ethernet_adapter = None
        self._combined_sharing = None
        self.vpn_adapter_name = None
        self.vpn_adapter_guid = None
        self.vpn_ifindex = None
        self._uplink_dns_backups = {}
        self._skip_set_sharing_dns = False
        self.profile_map = {}
        self._vpn_stop_requested = False
        self._auth_temp_file = None
        self._askpass_temp_file = None
        self._sys_proxy_backup = None
        self._happ_store_obj = None
        self._happ_store_path_cached = None
        self._mgmt_port = None
        self.lg_remote = None
        self._lg_remote_lock = threading.RLock()
        self.samsung_client = None
        self.samsung_ip = None
        self.samsung_port = None
        self.samsung_info = None
        self.samsung_protocol = None
        self._samsung_lock = threading.Lock()
        self._sam_logs = []
        self._sam_log_lock = threading.Lock()
        self._samsung_auth_stop = threading.Event()
        self._samsung_time_server = SamsungTimeOverrideServer(log_cb=self._sam_log)
        self._lg_time_source_server = None
        self._lg_clock_service_installed = False
        self._logger = self._setup_logger()
        self._hisense_logs = []
        self._hisense_log_lock = threading.Lock()
        self._hisense_store = hisense_vidaa.HisenseSessionStore(
            os.path.join(self._data_dir(), 'hisense_sessions.json')
        )
        self._hisense_ctrl = hisense_vidaa.HisenseController(
            store=self._hisense_store,
            log_fn=self._hisense_log,
        )
        self._hisense_portal = hisense_vidaa.HisensePortalServer(log_fn=self._hisense_log)
        self.adb_client = None
        self._adb_lock = threading.RLock()
        self._adb_progress = {}
        self._adb_logs = []
        self._adb_log_lock = threading.Lock()

    def _data_dir(self):
        base = os.environ.get('APPDATA') or os.path.join(os.path.expanduser('~'), '.config')
        return os.path.join(base, 'NEON')

    def _profile_store_path(self):
        return os.path.join(self._data_dir(), 'profiles.json')

    def _settings_path(self):
        return os.path.join(self._data_dir(), 'settings.json')

    def _log_path(self):
        return os.path.join(self._data_dir(), 'neon.log')

    def _runtime_pids_path(self):
        return os.path.join(self._data_dir(), 'runtime_pids.json')

    def _record_runtime_pids(self, entries):
        if platform.system() != 'Windows':
            return
        try:
            path = self._runtime_pids_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            payload = {
                'parent_pid': int(os.getpid()),
                'pids': [
                    {'exe': str(exe), 'pid': int(pid)}
                    for exe, pid in (entries or [])
                    if exe and pid
                ],
            }
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(payload, f, indent=2)
        except Exception:
            pass

    def _clear_runtime_pids(self, target_exe=None):
        try:
            path = self._runtime_pids_path()
            if not os.path.isfile(path):
                return
            if target_exe is None:
                os.remove(path)
                return
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if not isinstance(data, dict):
                os.remove(path)
                return
            kept = [
                row for row in (data.get('pids') or [])
                if str(row.get('exe') or '').lower() != str(target_exe).lower()
            ]
            if not kept:
                os.remove(path)
            else:
                data['pids'] = kept
                with open(path, 'w', encoding='utf-8') as f:
                    json.dump(data, f, indent=2)
        except Exception:
            pass

    def _windows_process_image(self, pid):
        if platform.system() != 'Windows':
            return None
        try:
            proc = subprocess.run(
                ['tasklist', '/FI', f'PID eq {int(pid)}', '/NH', '/FO', 'CSV'],
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=4,
                creationflags=self._creation_flags(),
            )
            for line in (proc.stdout or '').splitlines():
                line = line.strip()
                if not line or line.upper().startswith('INFO:'):
                    continue
                if line.startswith('"'):
                    first = line[1:].split('"', 1)[0].strip()
                    if first:
                        return first
        except Exception:
            pass
        return None

    def _cleanup_orphaned_neon_tunnels(self, target_exe=None):
        if platform.system() != 'Windows':
            return []
        path = self._runtime_pids_path()
        if not os.path.isfile(path):
            return []
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except Exception:
            return []
        if not isinstance(data, dict):
            return []
        parent_pid = data.get('parent_pid')
        if parent_pid == os.getpid():
            return []
        if parent_pid:
            parent_img = (self._windows_process_image(parent_pid) or '').lower()
            if parent_img.startswith('neon') or parent_img.startswith('python'):
                return []
        cleaned = []
        remaining = []
        for row in (data.get('pids') or []):
            if not isinstance(row, dict):
                continue
            exe = str(row.get('exe') or '')
            pid = row.get('pid')
            if not exe or not pid:
                continue
            if target_exe and exe.lower() != str(target_exe).lower():
                remaining.append(row)
                continue
            img = (self._windows_process_image(pid) or '').lower()
            if img and img == exe.lower():
                try:
                    subprocess.run(
                        ['taskkill', '/F', '/PID', str(int(pid))],
                        capture_output=True,
                        text=True,
                        timeout=5,
                        creationflags=self._creation_flags(),
                    )
                    cleaned.append((exe, int(pid)))
                except Exception:
                    remaining.append(row)
        try:
            if remaining:
                data['pids'] = remaining
                with open(path, 'w', encoding='utf-8') as f:
                    json.dump(data, f, indent=2)
            else:
                os.remove(path)
        except Exception:
            pass
        return cleaned

    def _setup_logger(self):
        logger = logging.getLogger('neon')
        if logger.handlers:
            return logger
        logger.setLevel(logging.INFO)
        try:
            log_path = self._log_path()
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            handler = RotatingFileHandler(log_path, maxBytes=1024 * 1024, backupCount=3, encoding='utf-8')
            handler.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(message)s'))
            logger.addHandler(handler)
        except Exception:
            logger.addHandler(logging.NullHandler())
        return logger

    def load_settings(self):
        defaults = {
            'tv_ip': '192.168.1.100',
            'webos26': False,
            'region_code': '22282',
            'last_profile': '',
            'hotspot_ssid': 'NEON-NET',
            'ethernet_adapter': '',
            'dns_mode': 'auto',
            'dns_primary': '',
            'dns_secondary': '',
            'dns_apply_uplink': False,
            'language': 'ru',
            'last_tv_area_backup': '',
            'minimize_to_tray': True,
            'samsung_ip': '192.168.1.101',
            'samsung_port': 'auto',
            'samsung_tokens': {},
            'samsung_catalog_show_adult': False,
            'samsung_catalog_settings': {},
            'samsung_time_mode': 'gateway',
            'samsung_time_target': 'time.cloudflare.com',
            'samsung_time_sources': ', '.join(SAMSUNG_TIME_DEFAULT_SOURCES),
            'samsung_time_intercept_check': True,
            'samsung_time_upstream_dns': '',
            'samsung_time_autostop': False,
            'samsung_time_remote_host': '',
            'samsung_time_remote_user': 'root',
            'samsung_time_remote_port': 22,
            'hisense_ip': '192.168.1.102',
            'hisense_auth_profile': 'auto',
            'hisense_alem_portal': ALEMTV_DEFAULT_PORTAL,
            'hisense_alem_mode': 'lan_server',
            'hisense_callback_mode': 'data_url',
            'hisense_callback_custom_url': '',
            'hisense_belet_mode': 'lan_server',
            'hisense_belet_url': 'https://belet.tm/',
            'hisense_custom_id': 'neon.customapp',
            'hisense_custom_title': 'My TV App',
            'hisense_custom_url': '',
            'hisense_custom_icon': '',
        }
        try:
            with open(self._settings_path(), 'r', encoding='utf-8') as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                defaults.update(loaded)
        except Exception:
            pass
        return defaults

    def save_settings(self, updates):
        if not isinstance(updates, dict):
            return self.load_settings()
        current = self.load_settings()
        # Never persist secrets in settings.json.
        forbidden = {
            'passphrase',
            'password',
            'tv_pass',
            'vpn_pass',
            'hotspot_pass',
            'samsung_time_remote_pass',
            'ssh_pass',
            'remote_pass',
        }
        for k, v in updates.items():
            if k not in forbidden:
                current[k] = v
        try:
            path = self._settings_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(current, f, indent=2, ensure_ascii=False)
        except Exception as exc:
            self._logger.warning('Failed to save settings: %s', exc)
        return current

    def windows_info(self):
        is_win = platform.system() == 'Windows'
        if not is_win:
            return {
                'is_windows': False,
                'major': 0,
                'minor': 0,
                'build': 0,
                'label': platform.system(),
                'supports_winrt_hotspot': False,
            }
        try:
            v = sys.getwindowsversion()
            major, minor, build = int(v.major), int(v.minor), int(v.build)
        except Exception:
            major, minor, build = 6, 3, 0
        if major == 6 and minor == 3:
            label = 'Windows 8.1'
        elif major == 6 and minor == 2:
            label = 'Windows 8'
        elif major == 6 and minor == 1:
            label = 'Windows 7'
        elif major >= 10 and build >= 22000:
            label = 'Windows 11'
        elif major >= 10:
            label = 'Windows 10'
        else:
            label = f'Windows {major}.{minor}'
        return {
            'is_windows': True,
            'major': major,
            'minor': minor,
            'build': build,
            'label': label,
            'supports_winrt_hotspot': major >= 10 and build >= 14393,
        }

    def is_admin(self):
        if platform.system() != 'Windows':
            return False
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False

    def _creation_flags(self):
        return getattr(subprocess, 'CREATE_NO_WINDOW', 0)

    def _decode_oem(self, data):
        if isinstance(data, str):
            return data
        if not data:
            return ''
        encodings = []
        if platform.system() == 'Windows':
            try:
                cp = ctypes.windll.kernel32.GetOEMCP()
                if cp:
                    encodings.append(f'cp{cp}')
            except Exception:
                pass
            encodings.extend(['oem', 'utf-8', 'cp866', 'cp1251'])
        else:
            encodings.extend(['utf-8', 'latin-1'])
        for enc in encodings:
            try:
                return data.decode(enc)
            except Exception:
                continue
        return data.decode('utf-8', errors='replace')

    def _run_netsh(self, *args, timeout=15):
        proc = subprocess.run(
            ['netsh.exe'] + list(args),
            capture_output=True,
            timeout=timeout,
            creationflags=self._creation_flags(),
        )
        return (
            proc.returncode,
            self._decode_oem(proc.stdout).strip(),
            self._decode_oem(proc.stderr).strip(),
        )

    def _normalize_ip(self, raw_ip):
        ip = str(raw_ip or '').strip()
        ip = re.sub(r'^https?://', '', ip, flags=re.IGNORECASE)
        ip = ip.split('/')[0].strip()
        if ':' in ip and ip.count(':') == 1:
            host, port = ip.split(':', 1)
            if port.isdigit():
                ip = host.strip()
        if not ip or any(ch.isspace() for ch in ip):
            return ''
        if not re.fullmatch(r'[A-Za-z0-9._-]+', ip):
            return ''
        return ip

    def _load_tv_private_key(self, keydata, passphrase):
        clean_key = (keydata or '').replace('\r\n', '\n').strip() + '\n'
        try:
            return paramiko.RSAKey.from_private_key(io.StringIO(clean_key), password=passphrase)
        except paramiko.PasswordRequiredException:
            raise
        except paramiko.SSHException as rsa_exc:
            # Only probe alternate key types when the PEM/OpenSSH header isn't strictly legacy RSA
            # and the error wasn't an incorrect passphrase.
            msg = str(rsa_exc).lower()
            if 'BEGIN OPENSSH PRIVATE KEY' in clean_key and 'password' not in msg and 'decrypt' not in msg:
                for key_cls in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.DSSKey):
                    try:
                        return key_cls.from_private_key(io.StringIO(clean_key), password=passphrase)
                    except paramiko.PasswordRequiredException:
                        raise
                    except paramiko.SSHException:
                        continue
            raise rsa_exc

    def _connect_tv_ssh(self, clean_ip, key, output):
        profiles = [
            ('default', None),
            ('rsa-sha2-256', {'pubkeys': ['rsa-sha2-512']}),
            ('legacy ssh-rsa', {'pubkeys': ['rsa-sha2-512', 'rsa-sha2-256']}),
        ]
        last_auth_exc = None
        remote_ver = ''
        for idx, (label, disabled) in enumerate(profiles):
            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            kwargs = {
                'port': 9922,
                'username': 'prisoner',
                'pkey': key,
                'look_for_keys': False,
                'allow_agent': False,
                'timeout': 10,
                'banner_timeout': 10,
                'auth_timeout': 10,
            }
            if disabled is not None:
                kwargs['disabled_algorithms'] = disabled
            try:
                client.connect(clean_ip, **kwargs)
                tr = client.get_transport() if hasattr(client, 'get_transport') else None
                ver = getattr(tr, 'remote_version', '') or ''
                if idx > 0:
                    output.append(f'[+] Authenticated using {label} compatibility mode.')
                return client, ver
            except (paramiko.AuthenticationException, paramiko.SSHException, EOFError) as exc:
                tr = client.get_transport() if hasattr(client, 'get_transport') else None
                ver_now = getattr(tr, 'remote_version', '') if tr is not None else ''
                if ver_now:
                    remote_ver = ver_now
                is_auth_err = isinstance(exc, paramiko.AuthenticationException)
                if not is_auth_err and not ver_now:
                    try:
                        client.close()
                    except Exception:
                        pass
                    raise
                last_auth_exc = exc
                try:
                    client.close()
                except Exception:
                    pass
                if idx == 0:
                    output.append(
                        f'[i] TV rejected default RSA signature ({remote_ver or "SSH"}); '
                        'retrying rsa-sha2-256 / legacy ssh-rsa…'
                    )
                continue
            except Exception:
                try:
                    client.close()
                except Exception:
                    pass
                raise

        ver_note = f' ({remote_ver})' if remote_ver else ''
        raise RuntimeError(
            f'SSH authentication failed on {clean_ip}:9922{ver_note} [{last_auth_exc}]. '
            'Tried rsa-sha2 and legacy ssh-rsa for prisoner. '
            'On the TV: verify Developer Mode is ON, toggle Key Server OFF -> ON (or reboot TV), '
            'and confirm no VPN/subnet conflict is routing to another host.'
        )

    def connect(self, ip, passphrase, webos26=False):
        clean_ip = self._normalize_ip(ip)
        if not clean_ip or not passphrase:
            return {'ok': False, 'error': 'Valid TV IP address and Developer Mode passphrase are required.'}
        if self.client:
            try:
                self.client.close()
            except Exception:
                pass
            self.client = None
        try:
            output = [f'[+] Requesting Developer Mode key from {clean_ip}:9991 …']
            try:
                with urllib.request.urlopen(f'http://{clean_ip}:9991/webos_rsa', timeout=8) as resp:
                    keydata = resp.read().decode('utf-8', errors='replace')
            except (urllib.error.HTTPError, urllib.error.URLError):
                try:
                    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                    with direct.open(f'http://{clean_ip}:9991/webos_rsa', timeout=8) as resp:
                        keydata = resp.read().decode('utf-8', errors='replace')
                except urllib.error.HTTPError as exc:
                    raise RuntimeError(f'TV returned HTTP {exc.code}. Ensure Key Server is turned ON in the Developer Mode app.')
                except urllib.error.URLError as exc:
                    raise RuntimeError(f'Cannot reach {clean_ip}:9991 ({exc.reason}). Verify TV IP, same LAN, and Key Server ON.')

            if not keydata.strip() or '<html' in keydata.lower():
                raise RuntimeError('TV :9991/webos_rsa did not return a private key. Toggle Key Server OFF -> ON on the TV.')

            try:
                key = self._load_tv_private_key(keydata, passphrase)
            except paramiko.PasswordRequiredException:
                raise RuntimeError('Developer Mode key requires a passphrase.')
            except paramiko.SSHException as exc:
                raise RuntimeError(f'Invalid Developer Mode passphrase or key ({exc}). Passphrase is case-sensitive.')

            client, remote_ver = self._connect_tv_ssh(clean_ip, key, output)
            self.client = client
            self.remote_script = '/media/developer/temp/change_region.sh' if webos26 else '/tmp/change_region.sh'
            ver_tag = f' ({remote_ver})' if remote_ver else ''
            output.append(f'[+] SSH session established on port 9922{ver_tag}.')

            # Always strip CRLF before SFTP upload so BusyBox /bin/sh on webOS never sees \r
            with open(resource('change_region.sh'), 'rb') as sf:
                lf_script = sf.read().replace(b'\r\n', b'\n').replace(b'\r', b'\n')
            fd, tmp_script = tempfile.mkstemp(prefix='neon_region_', suffix='.sh')
            try:
                os.write(fd, lf_script)
                os.close(fd)
                fd = None
                sftp = client.open_sftp()
                try:
                    sftp.put(tmp_script, self.remote_script)
                finally:
                    sftp.close()
            finally:
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                try:
                    os.unlink(tmp_script)
                except OSError:
                    pass
            chmod_status = self._exec('chmod 755 ' + shlex.quote(self.remote_script), output)
            if chmod_status != 0:
                raise RuntimeError('Uploaded script, but chmod 755 failed. Try enabling webOS 26 developer temp path.')
            output.append('[+] Upstream script uploaded to ' + self.remote_script)
            time_note = self._lg_auto_time_sync(output)
            if time_note:
                output.append(time_note)
            output.append('[+] Connected. Use Read Current before making changes.')
            self.save_settings({'tv_ip': clean_ip, 'webos26': bool(webos26)})
            self._logger.info('Connected to TV %s (webos26=%s)', clean_ip, bool(webos26))
            return {
                'ok': True,
                'ip': clean_ip,
                'remote_script': self.remote_script,
                'output': '\n'.join(output),
            }
        except Exception as exc:
            if self.client:
                try:
                    self.client.close()
                except Exception:
                    pass
                self.client = None
            self._logger.warning('TV connect failed for %s: %s', clean_ip, exc)
            return {'ok': False, 'error': str(exc), 'output': '[!] Connection failed: ' + str(exc)}

    def disconnect_tv(self):
        if self.client:
            try:
                self.client.close()
            except Exception:
                pass
            self.client = None
        return {'ok': True, 'disconnected': True, 'output': '[+] Disconnected from TV SSH session.'}

    def _exec(self, command, lines, timeout=30):
        _stdin, stdout, stderr = self.client.exec_command(command, timeout=timeout)
        out = stdout.read().decode(errors='replace').strip()
        err = stderr.read().decode(errors='replace').strip()
        if out:
            lines.extend(out.splitlines())
        if err:
            lines.extend('[!] ' + line for line in err.splitlines())
        return stdout.channel.recv_exit_status()

    def _parse_area_from_lines(self, lines):
        for line in lines:
            m = re.search(r'Current area option:\s*(\d+)', line)
            if m:
                return m.group(1)
        return None

    def action(self, action):
        if not self.client:
            return {'ok': False, 'disconnected': True, 'error': 'Not connected to a TV.', 'output': '[!] Not connected.'}
        transport = self.client.get_transport() if hasattr(self.client, 'get_transport') else None
        if transport is not None and not transport.is_active():
            self.disconnect_tv()
            return {'ok': False, 'disconnected': True, 'error': 'TV SSH session expired or dropped. Reconnect first.', 'output': '[!] SSH session closed.'}

        raw_action = str(action or '').strip()
        is_area_code = bool(re.fullmatch(r'[0-9]{1,10}', raw_action)) and (1 <= int(raw_action) <= 0xFFFFFFFF)
        if is_area_code:
            action = str(int(raw_action))
        elif raw_action in {'read', 'verify', 'reboot'}:
            action = raw_action
        else:
            return {
                'ok': False,
                'error': 'Unsupported operation or invalid Area Option code (expected 1-4294967295).',
                'output': '[!] Unsupported operation.',
            }

        lines = []
        try:
            exit_code = self._exec('sh ' + shlex.quote(self.remote_script) + ' ' + shlex.quote(action), lines)
            out_text = '\n'.join(lines) if lines else '[+] Command finished (no output).'
            if exit_code != 0:
                self._logger.warning('TV action %s exited with %s', action, exit_code)
                return {
                    'ok': False,
                    'error': f'TV script exited with status {exit_code}.',
                    'output': out_text,
                }
            res = {'ok': True, 'output': out_text}
            if action == 'read':
                area = self._parse_area_from_lines(lines)
                if area:
                    res['current_area'] = area
                    self.save_settings({'last_tv_area_backup': area})
            elif is_area_code:
                self.save_settings({'region_code': action})
            elif action == 'reboot':
                self.disconnect_tv()
                res['disconnected'] = True
            self._logger.info('TV action %s succeeded', action)
            return res
        except (paramiko.SSHException, EOFError, OSError, socket.error) as exc:
            self.disconnect_tv()
            self._logger.warning('TV action %s lost SSH connection: %s', action, exc)
            return {
                'ok': False,
                'disconnected': True,
                'error': f'SSH connection lost: {exc}',
                'output': '[!] SSH connection lost: ' + str(exc),
            }
        except Exception as exc:
            self._logger.warning('TV action %s failed: %s', action, exc)
            return {'ok': False, 'error': str(exc), 'output': '[!] ' + str(exc)}

    def _ar_member(self, name, data, mtime):
        hdr = (
            f'{name:<16}'
            f'{int(mtime):<12}'
            f'{"0":<6}'
            f'{"0":<6}'
            f'{"100644":<8}'
            f'{len(data):<10}'
            '`\n'
        ).encode('ascii')
        out = hdr + data
        if len(data) % 2:
            out += b'\n'
        return out

    def build_belet_ipk(self, target_url='https://belet.tm/'):
        app_id = 'tm.belet.webos'
        version = '1.0.3'
        mtime = int(time.time())

        appinfo = json.dumps({
            'id': app_id,
            'version': version,
            'vendor': 'Belet',
            'type': 'web',
            'main': 'index.html',
            'title': 'Belet',
            'icon': 'icon.png',
            'largeIcon': 'largeIcon.png',
            'splashBackground': 'splash.png',
            'bgColor': '#0d1112',
            'iconColor': '#0d1112',
            'resolution': '1920x1080',
            'disableBackHistoryAPI': False,
            # External redirects cannot call PalmSystem.activate() on webOSRelaunch;
            # keeping handlesRelaunch False lets webOS bring the app back to foreground after Home.
            'handlesRelaunch': False,
            # webOS WAM defaults disallowScrollingInMainFrame to true and useNativeScroll to false,
            # which disables main-frame scrolling and Magic Remote wheel scrolling on hosted sites.
            'disallowScrollingInMainFrame': False,
            'useNativeScroll': True,
            'transparent': False,
            'uiRevision': 2,
        }, indent=2).encode('utf-8') + b'\n'

        safe_url = json.dumps(str(target_url or 'https://belet.tm/'))
        index_html = (
            '<!DOCTYPE html>\n'
            '<html lang="ru">\n'
            '<head>\n'
            '<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">\n'
            '<title>Belet</title>\n'
            '<style>\n'
            'html,body{margin:0;padding:0;width:100%;height:100%;overflow:hidden;'
            'background:radial-gradient(circle at 50% 42%,#0e233b 0%,#070b12 72%);'
            'color:#eaf4ff;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;'
            'display:flex;align-items:center;justify-content:center;flex-direction:column;}\n'
            '.card{text-align:center;padding:36px 48px;border-radius:24px;'
            'background:rgba(13,17,22,0.72);border:1px solid rgba(44,232,255,0.22);}\n'
            '.logo{width:112px;height:112px;border-radius:22px;margin-bottom:18px;}\n'
            '.spin{width:38px;height:38px;border-radius:50%;margin:16px auto 0;'
            'border:3px solid rgba(44,232,255,0.22);border-top-color:#2ce8ff;'
            'animation:sp 0.9s linear infinite;}\n'
            '@keyframes sp{to{transform:rotate(360deg);}}\n'
            '#retryBox{display:none;margin-top:24px;}\n'
            'button{background:linear-gradient(135deg,#2ce8ff,#1484ff);color:#04101c;border:0;'
            'border-radius:12px;padding:14px 32px;font-size:20px;font-weight:700;cursor:pointer;}\n'
            'button:focus{outline:3px solid #ffffff;}\n'
            '.hint{margin-top:12px;font-size:16px;color:#93aec9;}\n'
            '</style>\n'
            '</head>\n'
            '<body>\n'
            '<div class="card">\n'
            '<img class="logo" src="largeIcon.png" alt="Belet">\n'
            '<div style="font-size:28px;font-weight:700;letter-spacing:0.5px;">Belet</div>\n'
            '<div class="spin"></div>\n'
            '<div id="retryBox">\n'
            '<div class="hint">Unable to reach belet.tm. Check TV network / Conf and press OK.</div><br>\n'
            '<button id="retryBtn" type="button">Retry / Повторить</button>\n'
            '</div>\n'
            '</div>\n'
            '<script>\n'
            '(function(){\n'
            f'var TARGET={safe_url};\n'
            'var retryBox=document.getElementById("retryBox");\n'
            'var retryBtn=document.getElementById("retryBtn");\n'
            'function go(){\n'
            '  if(retryBox)retryBox.style.display="none";\n'
            '  try{window.location.replace(TARGET);}catch(e){window.location.href=TARGET;}\n'
            '}\n'
            'setTimeout(function(){\n'
            '  if(retryBox)retryBox.style.display="block";\n'
            '  if(retryBtn&&retryBtn.focus)retryBtn.focus();\n'
            '},8000);\n'
            'document.addEventListener("keydown",function(ev){\n'
            '  if(ev.keyCode===13||ev.key==="Enter"){go();}\n'
            '});\n'
            'if(retryBtn)retryBtn.onclick=go;\n'
            'setTimeout(go,120);\n'
            '})();\n'
            '</script>\n'
            '</body>\n'
            '</html>\n'
        ).encode('utf-8')

        with open(resource('assets/belet_icon.png'), 'rb') as f:
            icon_bytes = f.read()
        with open(resource('assets/belet_large_icon.png'), 'rb') as f:
            large_icon_bytes = f.read()
        with open(resource('assets/belet_splash.png'), 'rb') as f:
            splash_bytes = f.read()

        app_files = [
            ('appinfo.json', appinfo),
            ('index.html', index_html),
            ('icon.png', icon_bytes),
            ('largeIcon.png', large_icon_bytes),
            ('splash.png', splash_bytes),
        ]

        data_buf = io.BytesIO()
        base_rel = f'usr/palm/applications/{app_id}'
        with tarfile.open(fileobj=data_buf, mode='w:gz', format=tarfile.USTAR_FORMAT) as tf:
            for d in ('usr', 'usr/palm', 'usr/palm/applications', base_rel):
                di = tarfile.TarInfo(d)
                di.type = tarfile.DIRTYPE
                di.mode = 0o755
                di.uid = 0
                di.gid = 0
                di.uname = 'root'
                di.gname = 'root'
                di.mtime = mtime
                tf.addfile(di)
            for fname, payload in app_files:
                fi = tarfile.TarInfo(f'{base_rel}/{fname}')
                fi.type = tarfile.REGTYPE
                fi.mode = 0o644
                fi.size = len(payload)
                fi.uid = 0
                fi.gid = 0
                fi.uname = 'root'
                fi.gname = 'root'
                fi.mtime = mtime
                tf.addfile(fi, io.BytesIO(payload))
        data_targz = data_buf.getvalue()

        installed_kb = max(1, (sum(len(p) for _, p in app_files) + 1023) // 1024)
        control_txt = (
            f'Package: {app_id}\n'
            f'Version: {version}\n'
            'Section: misc\n'
            'Priority: optional\n'
            'Architecture: all\n'
            f'Installed-Size: {installed_kb}\n'
            'Maintainer: Belet WebOS <help@belet.tm>\n'
            'Description: Belet Film Fullscreen Web App\n'
            'webOS-Package-Format-Version: 2\n'
            'webOS-Packager-Version: 2.0.0\n'
        ).encode('utf-8')

        ctrl_buf = io.BytesIO()
        with tarfile.open(fileobj=ctrl_buf, mode='w:gz', format=tarfile.USTAR_FORMAT) as tf:
            ci = tarfile.TarInfo('control')
            ci.type = tarfile.REGTYPE
            ci.mode = 0o644
            ci.size = len(control_txt)
            ci.uid = 0
            ci.gid = 0
            ci.uname = 'root'
            ci.gname = 'root'
            ci.mtime = mtime
            tf.addfile(ci, io.BytesIO(control_txt))
        ctrl_targz = ctrl_buf.getvalue()

        ipk_buf = io.BytesIO()
        ipk_buf.write(b'!<arch>\n')
        ipk_buf.write(self._ar_member('debian-binary', b'2.0\n', mtime))
        ipk_buf.write(self._ar_member('control.tar.gz', ctrl_targz, mtime))
        ipk_buf.write(self._ar_member('data.tar.gz', data_targz, mtime))
        return ipk_buf.getvalue()

    def _tv_temp_dir(self):
        return '/media/developer/temp' if '/media/developer/temp/' in str(self.remote_script) else '/tmp'

    def _install_webos_package(self, ipk_builder, app_id, remote_name, label, update=False):
        """Upload an IPK to `_tv_temp_dir()` and install it through appInstallService."""
        if not self.client:
            return {'ok': False, 'disconnected': True, 'error': 'Not connected to a TV.', 'output': '[!] Not connected.'}
        transport = self.client.get_transport() if hasattr(self.client, 'get_transport') else None
        if transport is not None and not transport.is_active():
            self.disconnect_tv()
            return {'ok': False, 'disconnected': True, 'error': 'TV SSH session closed. Reconnect first.', 'output': '[!] SSH session closed.'}

        lines = [f'[+] Packaging {label}…']
        try:
            ipk_bytes = ipk_builder()
            remote_dir = self._tv_temp_dir()
            remote_ipk = f'{remote_dir}/{remote_name}'
            remote_fifo = f'{remote_dir}/belet_luna_fifo'

            fd, local_ipk = tempfile.mkstemp(prefix='belet_', suffix='.ipk')
            try:
                with os.fdopen(fd, 'wb') as tmp_file:
                    fd = None
                    tmp_file.write(ipk_bytes)
                sftp = self.client.open_sftp()
                try:
                    sftp.put(local_ipk, remote_ipk)
                finally:
                    sftp.close()
            finally:
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                try:
                    os.unlink(local_ipk)
                except OSError:
                    pass

            lines.append(f'[+] Uploaded IPK ({len(ipk_bytes) // 1024} KB) to {remote_ipk}')
            request = {'id': 'com.ares.defaultName', 'ipkUrl': remote_ipk, 'subscribe': True}
            if update:
                # Replace an older copy of the same app instead of failing on a name clash.
                request['update'] = True
            payload = json.dumps(request)
            install_cmd = (
                'LUNA=$(command -v luna-send-pub || command -v luna-send); '
                '[ -n "$LUNA" ] || { echo "[!] luna-send-pub not found on TV"; exit 1; }; '
                f'FIFO={shlex.quote(remote_fifo)}; IPK={shlex.quote(remote_ipk)}; '
                'rm -f "$FIFO"; mkfifo "$FIFO" || exit 1; '
                f'"$LUNA" -w 35000 -i \'luna://com.webos.appInstallService/dev/install\' {shlex.quote(payload)} >"$FIFO" 2>&1 & '
                'LPID=$!; STATUS=1; '
                'while IFS= read -r line; do '
                '  echo "$line"; '
                '  case "$line" in '
                '    *\'"state":"installed"\'*|*\'"state": "installed"\'*) STATUS=0; break;; '
                '    *\'"returnValue":false\'*|*\'"returnValue": false\'*|*\'"errorText"\'*|*\'install failed\'*|*\'FAILED\'*) STATUS=1; break;; '
                '  esac; '
                'done < "$FIFO"; '
                'kill "$LPID" 2>/dev/null || true; '
                'rm -f "$FIFO" "$IPK"; '
                'exit $STATUS'
            )
            exit_code = self._exec(install_cmd, lines, timeout=45)
            if exit_code != 0:
                return {
                    'ok': False,
                    'error': f'webOS app install failed (status {exit_code}). Check console output.',
                    'output': '\n'.join(lines),
                }
            lines.append(f'[+] {app_id} installed cleanly! Find it on the TV Home launcher or click Launch.')
            self._logger.info('Installed %s on TV', app_id)
            return {'ok': True, 'output': '\n'.join(lines)}
        except (paramiko.SSHException, EOFError, OSError, socket.error) as exc:
            self.disconnect_tv()
            return {'ok': False, 'disconnected': True, 'error': f'SSH connection lost: {exc}', 'output': '\n'.join(lines + ['[!] ' + str(exc)])}
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': '\n'.join(lines + ['[!] ' + str(exc)])}

    def install_belet_app(self):
        return self._install_webos_package(
            self.build_belet_ipk,
            'tm.belet.webos',
            'tm.belet.webos.ipk',
            'Belet webOS fullscreen app (tm.belet.webos)',
        )

    def belet_lg_client_ipk(self):
        """IPK bytes of the LG webOS build of the new Belet client (same app as the Samsung WGT)."""
        bundled = resource(os.path.join('lg-belet', belet_lg_client.PACKAGE_NAME))
        with open(bundled, 'rb') as handle:
            return handle.read()

    def install_belet_lg_client(self):
        """Install the new Belet client (tm.belet.neonclient) on an LG webOS TV."""
        try:
            builder = self.belet_lg_client_ipk
        except Exception as exc:  # pragma: no cover - defensive
            return {'ok': False, 'error': str(exc), 'output': '[!] ' + str(exc)}
        return self._install_webos_package(
            builder,
            belet_lg_client.APP_ID,
            f'{belet_lg_client.APP_ID}.ipk',
            f'Belet LG client ({belet_lg_client.APP_ID})',
        )

    def _launch_webos_app(self, app_id):
        if not self.client:
            return {'ok': False, 'disconnected': True, 'error': 'Not connected to a TV.', 'output': '[!] Not connected.'}
        lines = []
        try:
            cmd = (
                'LUNA=$(command -v luna-send-pub || command -v luna-send); '
                '[ -n "$LUNA" ] || { echo "[!] luna-send-pub not found on TV"; exit 1; }; '
                f'"$LUNA" -n 1 -f \'luna://com.webos.applicationManager/launch\' \'{{"id":"{app_id}"}}\''
            )
            rc = self._exec(cmd, lines)
            out = '\n'.join(lines) if lines else '[+] Launch command sent.'
            if rc != 0:
                return {'ok': False, 'error': f'Launch failed (status {rc}).', 'output': out}
            try:
                response = json.loads('\n'.join(lines))
            except (ValueError, TypeError):
                response = None
            if isinstance(response, dict) and response.get('returnValue') is False:
                reason = response.get('errorText') or response.get('errorMessage') or 'webOS rejected the launch request.'
                return {'ok': False, 'error': str(reason), 'output': out}
            return {'ok': True, 'output': out}
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': '[!] ' + str(exc)}

    def launch_belet_app(self):
        return self._launch_webos_app('tm.belet.webos')

    def launch_belet_lg_client(self, ensure_time=True):
        """Launch the webOS Belet client, repairing the TV clock first when asked.

        A TV that booted at 1970 cannot validate Belet's HTTPS, so the app opens on the
        brand logo. A quick luna clock write before the launch makes the first screen
        work; its own failure never blocks the launch.
        """
        if ensure_time:
            try:
                self.sync_lg_time(persist=False, keep_synced=False, quiet=True)
            except Exception:
                pass
        return self._launch_webos_app(belet_lg_client.APP_ID)

    def _remove_webos_app(self, app_id, label):
        if not self.client:
            return {'ok': False, 'disconnected': True, 'error': 'Not connected to a TV.', 'output': '[!] Not connected.'}
        lines = [f'[+] Removing {label}…']
        try:
            remote_fifo = f'{self._tv_temp_dir()}/belet_rm_fifo'
            cmd = (
                'LUNA=$(command -v luna-send-pub || command -v luna-send); '
                '[ -n "$LUNA" ] || { echo "[!] luna-send-pub not found on TV"; exit 1; }; '
                f'FIFO={shlex.quote(remote_fifo)}; rm -f "$FIFO"; mkfifo "$FIFO" || exit 1; '
                f'"$LUNA" -w 15000 -i \'luna://com.webos.appInstallService/dev/remove\' \'{{"id":"{app_id}","subscribe":true}}\' >"$FIFO" 2>&1 & '
                'LPID=$!; STATUS=1; '
                'while IFS= read -r line; do '
                '  echo "$line"; '
                '  case "$line" in '
                '    *\'removed\'*|*\'uninstalled\'*) STATUS=0; break;; '
                '    *\'"returnValue":false\'*|*\'"returnValue": false\'*|*\'"errorText"\'*) STATUS=1; break;; '
                '  esac; '
                'done < "$FIFO"; '
                'kill "$LPID" 2>/dev/null || true; rm -f "$FIFO"; exit $STATUS'
            )
            rc = self._exec(cmd, lines)
            if rc != 0:
                return {'ok': False, 'error': f'Remove failed (status {rc}).', 'output': '\n'.join(lines)}
            lines.append('[+] Belet removed from TV.')
            return {'ok': True, 'output': '\n'.join(lines)}
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': '\n'.join(lines + ['[!] ' + str(exc)])}

    def remove_belet_app(self):
        return self._remove_webos_app('tm.belet.webos', 'Belet app (tm.belet.webos)')

    def remove_belet_lg_client(self):
        return self._remove_webos_app(belet_lg_client.APP_ID, f'Belet LG client ({belet_lg_client.APP_ID})')

    def _lg_tv_epoch(self):
        """Current Unix time of the connected webOS TV, or ``None``."""
        lines = []
        try:
            self._exec("date -u +%s 2>/dev/null || date +%s", lines, timeout=12)
        except Exception:
            return None
        for line in lines:
            stamp = lg_time_sync.parse_epoch(line)
            if stamp is not None:
                return stamp
        return None

    def _lg_put_text(self, remote_path, text, mode=0o644):
        """Upload an LF-only text file (and set its mode) through the open SSH session."""
        payload = lg_time_sync.build_upload_script(text).encode('utf-8')
        handle, local_path = tempfile.mkstemp(prefix='neon_lg_file_')
        try:
            os.write(handle, payload)
            os.close(handle)
            handle = None
            sftp = self.client.open_sftp()
            try:
                sftp.put(local_path, remote_path)
                try:
                    sftp.chmod(remote_path, mode)
                except Exception:
                    pass
            finally:
                sftp.close()
        finally:
            if handle is not None:
                try:
                    os.close(handle)
                except OSError:
                    pass
            try:
                os.unlink(local_path)
            except OSError:
                pass

    def _lg_pc_lan_ip(self):
        """LAN address of this PC as seen by the TV (the watchdog polls it)."""
        try:
            transport = self.client.get_transport()
            sock = getattr(transport, 'sock', None)
            address = sock.getsockname()[0] if sock is not None else ''
        except Exception:
            address = ''
        if lg_time_sync.valid_host(address):
            return address
        return ''

    def _lg_time_source(self):
        """Shared LAN time endpoint used by the on-TV watchdog (started on demand)."""
        source = self._lg_time_source_server
        if source is None:
            source = lg_time_sync.TimeSourceServer()
            self._lg_time_source_server = source
        if not source.running:
            source.start()
        return source

    def _lg_auto_time_sync(self, output):
        """Repair a TV clock that came back at 1970 — right after connecting.

        A single ``date`` probe decides; only a TV that is off by more than the ±5 s
        tolerance is touched, so a healthy set connects as fast as before.
        """
        if not self.client:
            return ''
        try:
            tv_epoch = self._lg_tv_epoch()
        except Exception:
            return ''
        if tv_epoch is None:
            return ''
        drift = tv_epoch - int(time.time())
        if abs(drift) <= lg_time_sync.DRIFT_OK_SECONDS:
            if self._lg_ensure_clock_service() == 'installed':
                output.append('[+] На ТВ установлен сервис NEON: часы после включения и постеры Belet '
                              'через локальный прокси.')
            return ''
        try:
            result = self.sync_lg_time(keep_synced=True, quiet=True)
        except Exception:
            return ''
        for line in str(result.get('output') or '').splitlines():
            if line.strip():
                output.append(line)
        if result.get('ok'):
            return '[+] Часы ТВ поправлены по ПК (%s).' % lg_time_sync.describe_drift(tv_epoch, int(time.time()))
        return '[!] Часы ТВ не удалось поправить: %s' % (result.get('error') or 'luna отказал')

    def _lg_ensure_clock_service(self):
        """Keep the on-TV helper current: clock at boot + poster proxy.

        Returns ``'current'``, ``'installed'`` or ``''``. One cheap probe when the
        helper is already up to date, so a healthy TV connects as fast as before.
        """
        if not self.client:
            return ''
        try:
            state = self.lg_clock_service_state()
        except Exception:
            return ''
        if state.get('installed') and not state.get('outdated'):
            self._lg_clock_service_installed = True
            return 'current'
        try:
            result = self.install_lg_clock_service()
        except Exception:
            return ''
        return 'installed' if result.get('ok') else ''

    def _lg_clock_service_dir(self):
        return '/media/developer/apps/usr/palm/services/' + lg_time_sync.CLOCK_SERVICE_ID

    def lg_clock_service_state(self):
        """Is the boot clock service installed, and what did it say last time?"""
        if not self.client:
            return {'ok': False, 'disconnected': True, 'installed': False, 'output': ''}
        lines = []
        service_dir = shlex.quote(self._lg_clock_service_dir())
        try:
            app_dir = shlex.quote('/media/developer/apps/usr/palm/applications/' + lg_time_sync.CLOCK_APP_ID)
            self._exec(
                'if [ -d %s ]; then echo NEON_CLOCK_INSTALLED; else echo NEON_CLOCK_MISSING; fi; '
                'cat %s/appinfo.json 2>/dev/null; '
                'tail -n 15 %s 2>/dev/null; tail -n 15 %s 2>/dev/null' % (
                    service_dir,
                    app_dir,
                    shlex.quote(lg_time_sync.CLOCK_LOG_MEDIA),
                    shlex.quote(lg_time_sync.CLOCK_LOG_TMP),
                ),
                lines, timeout=15)
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'installed': False, 'output': str(exc)}
        text = '\n'.join(lines)
        installed = 'NEON_CLOCK_INSTALLED' in text
        self._lg_clock_service_installed = installed
        log_lines = [line for line in lines if 'NEON_CLOCK_' not in line and line.strip()]
        version = ''
        match = re.search(r'"version"\s*:\s*"([^"]+)"', text)
        if match:
            version = match.group(1)
        return {
            'ok': True,
            'installed': installed,
            'version': version,
            'outdated': bool(installed) and version != lg_time_sync.CLOCK_APP_VERSION,
            'log': '\n'.join(log_lines[-10:]),
            'output': text,
        }

    def install_lg_clock_service(self, pc_host=None, force=False):
        """Install the tiny package whose service fixes the clock at every boot.

        This is the only way the time survives a power cut on a Developer Mode set:
        webOS itself starts the service (``launchOnBoot``), it reads the current
        gateway or NTP and writes the clock over palmbus. No fixed PC IP is stored, so
        it follows the TV when Wi-Fi changes. No root, no Homebrew, or PC is required.
        """
        if not self.client:
            return {'ok': False, 'disconnected': True, 'error': 'Not connected to a TV.',
                    'output': '[!] Not connected.'}
        try:
            self._lg_put_text(lg_time_sync.CLOCK_CONF_PATH,
                              '', 0o644)
        except Exception:
            pass

        if not force:
            # Same version already on the TV? Avoid a package upload on reconnect.
            state = self.lg_clock_service_state()
            if state.get('installed') and not state.get('outdated'):
                return {
                    'ok': True,
                    'already': True,
                    'output': '[+] Сервис NEON уже установлен на ТВ (версия %s); он использует сеть самого ТВ.'
                              % (state.get('version') or lg_time_sync.CLOCK_APP_VERSION),
                }

        result = self._install_webos_package(
            lambda: lg_time_sync.build_clock_fix_ipk(),
            lg_time_sync.CLOCK_APP_ID,
            lg_time_sync.CLOCK_IPK_NAME,
            'NEON clock boot service (LG)',
            update=True,
        )
        if result.get('ok'):
            result['output'] = (result.get('output') or '') + (
                '\n[+] Автозапуск часов установлен: после включения ТВ время берётся из текущей сети ТВ.')
            self._lg_clock_service_installed = True
        return result

    def remove_lg_clock_service(self):
        """Uninstall the boot clock service (the TV stops fixing its clock by itself)."""
        result = self._remove_webos_app(lg_time_sync.CLOCK_APP_ID, 'NEON clock boot service (LG)')
        if result.get('ok'):
            self._lg_clock_service_installed = False
        return result

    def lg_devmode_renewal_state(self):
        """Read the on-TV DevMode renewal service state and recent log."""
        if not self.client:
            return {'ok': False, 'disconnected': True, 'installed': False, 'output': '[!] Not connected.'}
        app_dir = '/media/developer/apps/usr/palm/applications/' + lg_devmode_renewal.APP_ID
        service_dir = '/media/developer/apps/usr/palm/services/' + lg_devmode_renewal.SERVICE_ID
        state_path = lg_devmode_renewal.STATE_PATH
        log_path = lg_devmode_renewal.LOG_PATH
        pid_path = lg_devmode_renewal.PID_PATH
        lines = []
        command = (
            'if [ -d %s ] && [ -d %s ]; then echo NEON_DEVMODE_RENEWAL_INSTALLED; '
            'else echo NEON_DEVMODE_RENEWAL_MISSING; fi; '
            'cat %s/appinfo.json 2>/dev/null; '
            'echo NEON_DEVMODE_STATE_BEGIN; cat %s 2>/dev/null; echo NEON_DEVMODE_STATE_END; '
            'echo NEON_DEVMODE_LOG_BEGIN; tail -n 30 %s 2>/dev/null; echo NEON_DEVMODE_LOG_END; '
            'echo NEON_DEVMODE_PROCESS_BEGIN; '
            'if [ -s %s ]; then PID=$(cat %s); if kill -0 "$PID" 2>/dev/null; '
            'then echo "active pid=$PID"; else echo "stale pid=$PID"; fi; else echo "pid file missing"; fi; '
            'echo NEON_DEVMODE_PROCESS_END'
        ) % tuple(shlex.quote(path) for path in
                   (app_dir, service_dir, app_dir, state_path, log_path, pid_path, pid_path))
        try:
            self._exec(command, lines, timeout=15)
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'installed': False, 'output': str(exc)}
        text = '\n'.join(lines)
        state = None
        state_match = re.search(r'NEON_DEVMODE_STATE_BEGIN\s*(.*?)\s*NEON_DEVMODE_STATE_END', text, re.S)
        if state_match and state_match.group(1).strip():
            try:
                state = json.loads(state_match.group(1))
            except (ValueError, TypeError):
                state = {'raw': state_match.group(1).strip()}
        log_match = re.search(r'NEON_DEVMODE_LOG_BEGIN\s*(.*?)\s*NEON_DEVMODE_LOG_END', text, re.S)
        process_match = re.search(r'NEON_DEVMODE_PROCESS_BEGIN\s*(.*?)\s*NEON_DEVMODE_PROCESS_END', text, re.S)
        version_match = re.search(r'"version"\s*:\s*"([^"]+)"', text)
        return {
            'ok': True,
            'installed': 'NEON_DEVMODE_RENEWAL_INSTALLED' in text,
            'version': version_match.group(1) if version_match else '',
            'state': state,
            'log': log_match.group(1).strip() if log_match else '',
            'process_active': bool(process_match and process_match.group(1).strip()),
            'output': text,
        }

    def install_lg_devmode_renewal(self):
        """Install the weekly rootless DevMode renewal service and run its first check."""
        if not self.client:
            return {'ok': False, 'disconnected': True, 'error': 'Not connected to a TV.',
                    'output': '[!] Not connected.'}
        pid_path = shlex.quote(lg_devmode_renewal.PID_PATH)
        state_path = shlex.quote(lg_devmode_renewal.STATE_PATH)
        stop_lines = []
        self._exec(
            'if [ -s %s ]; then PID=$(cat %s); case "$PID" in \'\'|*[!0-9]*) ;; *) '
            'kill "$PID" 2>/dev/null || true; sleep 1; echo "Stopped previous renewal process pid=$PID";; esac; fi' %
            (pid_path, pid_path), stop_lines, timeout=10)
        result = self._install_webos_package(
            lg_devmode_renewal.build_ipk,
            lg_devmode_renewal.APP_ID,
            lg_devmode_renewal.IPK_NAME,
            'NEON Developer Mode renewal service (LG)',
            update=True,
        )
        if not result.get('ok'):
            return result
        lines = [result.get('output') or '[+] Renewal package installed.']
        service_path = '/media/developer/apps/usr/palm/services/%s/renew.js' % lg_devmode_renewal.SERVICE_ID
        command = (
            'NODE=$(command -v node); [ -n "$NODE" ] || { echo "[!] node not found on TV"; exit 1; }; '
            'SCRIPT=%s; PIDFILE=%s; STATEFILE=%s; PID=""; '
            'if [ -s "$PIDFILE" ]; then PID=$(cat "$PIDFILE"); fi; '
            'case "$PID" in \'\'|*[!0-9]*) PID="";; esac; '
            'if [ -s "$STATEFILE" ]; then cp "$STATEFILE" "$STATEFILE.previous" 2>/dev/null || true; '
            'unlink "$STATEFILE" 2>/dev/null || true; fi; '
            'if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then '
            'echo "NEON_DEVMODE_ALREADY_RUNNING pid=$PID"; '
            'else nohup "$NODE" "$SCRIPT" </dev/null >/tmp/neon_devmode_renew_start.log 2>&1 & '
            'echo "NEON_DEVMODE_START_REQUESTED pid=$!"; fi; '
            'sleep 9; '
            'echo NEON_DEVMODE_STATE_BEGIN; cat %s 2>/dev/null; echo NEON_DEVMODE_STATE_END; '
            'echo NEON_DEVMODE_LOG_BEGIN; tail -n 30 %s 2>/dev/null; echo NEON_DEVMODE_LOG_END; '
            'echo NEON_DEVMODE_PROCESS_BEGIN; ps | grep -E "[c]om.neon.devmode.renewal|[r]enew.js" || true; '
            'echo NEON_DEVMODE_PROCESS_END'
        ) % tuple(shlex.quote(value) for value in (service_path, pid_path, state_path,
                                                    lg_devmode_renewal.STATE_PATH,
                                                    lg_devmode_renewal.LOG_PATH))
        try:
            status = self._exec(command, lines, timeout=20)
            if status != 0:
                return {'ok': False, 'installed': True,
                        'error': 'Package installed, but the service start request failed.',
                        'output': '\n'.join(lines)}
            text = '\n'.join(lines)
            state_match = re.search(r'NEON_DEVMODE_STATE_BEGIN\s*(.*?)\s*NEON_DEVMODE_STATE_END', text, re.S)
            state = None
            if state_match and state_match.group(1).strip():
                try:
                    state = json.loads(state_match.group(1))
                except (ValueError, TypeError):
                    pass
            log_match = re.search(r'NEON_DEVMODE_LOG_BEGIN\s*(.*?)\s*NEON_DEVMODE_LOG_END', text, re.S)
            result['state'] = state
            result['log'] = log_match.group(1).strip() if log_match else ''
            result['output'] = text
            if not state:
                result.update(ok=False, installed=True,
                              error='Package installed, but no renewal state was written; check the service log.')
            return result
        except Exception as exc:
            return {'ok': False, 'installed': True, 'error': str(exc),
                    'output': '\n'.join(lines + ['[!] ' + str(exc)])}

    def remove_lg_devmode_renewal(self):
        """Remove the weekly Developer Mode renewal service from the LG TV."""
        if self.client:
            pid_path = shlex.quote(lg_devmode_renewal.PID_PATH)
            lines = []
            self._exec(
                'if [ -s %s ]; then PID=$(cat %s); case "$PID" in \'\'|*[!0-9]*) ;; *) '
                'kill "$PID" 2>/dev/null || true; echo "Stopped renewal service pid=$PID";; esac; fi' %
                (pid_path, pid_path), lines, timeout=10)
        return self._remove_webos_app(lg_devmode_renewal.APP_ID,
                                      'NEON Developer Mode renewal service (LG)')

    def sync_lg_time(self, persist=True, keep_synced=True, quiet=False):
        """Set the webOS clock from this PC through Developer Mode (no root needed).

        ``date -s`` and the Homebrew boot hook both need root, so on a Developer Mode
        set they fail with EACCES ("errno 13"). webOS still exposes the luna method
        ``clock/setTime`` to ordinary sessions — the same bus ``change_region.sh``
        already drives from the ``prisoner`` shell — so the clock is written through
        palmbus/luna and every helper file goes into the writable Developer Mode temp
        folder next to ``change_region.sh``. The watchdog keeps following this PC while
        the TV is on; NEON re-applies the saved time on the next connect and before it
        launches Belet on the TV.
        """
        if not self.client:
            return {'ok': False, 'disconnected': True, 'error': 'Not connected to a TV.',
                    'output': '[!] Not connected.'}
        transport = self.client.get_transport() if hasattr(self.client, 'get_transport') else None
        if transport is not None and not transport.is_active():
            self.disconnect_tv()
            return {'ok': False, 'disconnected': True, 'error': 'TV SSH session closed. Reconnect first.',
                    'output': '[!] SSH session closed.'}

        payload = lg_time_sync.pc_time_payload()
        pc_epoch = payload['epoch']
        lines = ['[+] Время ПК: %s (%d)' % (payload['local'] + ' UTC', pc_epoch)]
        before = self._lg_tv_epoch()
        lines.append('[i] Время ТВ до правки: %s' % (
            lg_time_sync.format_utc_stamp(before) + ' UTC' if before else 'не удалось прочитать'))
        lines.append('[i] Расхождение: %s' % lg_time_sync.describe_drift(before, pc_epoch))

        tdir = self._tv_temp_dir()
        script_path = tdir + '/' + lg_time_sync.WATCHDOG_NAME
        js_path = tdir + '/' + lg_time_sync.SETTIME_JS_NAME
        after = before
        method = ''
        try:
            self._lg_put_text(js_path, lg_time_sync.build_settime_js(), 0o644)

            # Direct ladder: each candidate is tried until the TV clock matches the PC.
            already_ok = before is not None and abs(before - pc_epoch) <= lg_time_sync.DRIFT_OK_SECONDS
            for command in ([] if already_ok else lg_time_sync.build_set_time_commands(pc_epoch, tdir)):
                probe = []
                self._exec(command, probe, timeout=25)
                after = self._lg_tv_epoch()
                if after is not None and abs(after - pc_epoch) <= lg_time_sync.DRIFT_OK_SECONDS:
                    method = command
                    if any('NEON_TIME_OK' in line for line in probe):
                        method = next(line for line in probe if 'NEON_TIME_OK' in line)
                    break
            if after is None:
                after = before

            clock_ok = after is not None and abs(after - pc_epoch) <= lg_time_sync.DRIFT_OK_SECONDS
            if clock_ok and already_ok:
                lines.append('[+] Часы ТВ уже совпадают с ПК: %s UTC' % lg_time_sync.format_utc_stamp(after))
            elif clock_ok:
                lines.append('[+] Часы ТВ выставлены: %s UTC' % lg_time_sync.format_utc_stamp(after))
                if method:
                    lines.append('[i] Способ: %s' % method)
            else:
                lines.append('[!] Не удалось записать время ТВ через luna.')
                lines.append('[i] Проверьте, что Developer Mode включён и SSH-сессия открыта '
                             'под пользователем prisoner; права root не нужны.')

            watchdog_running = False
            pc_host = self._lg_pc_lan_ip()
            source_port = 0
            if keep_synced and pc_host:
                try:
                    source_port = self._lg_time_source().port
                    script = lg_time_sync.build_watchdog_script(pc_host, source_port, tdir)
                    self._lg_put_text(script_path, script, 0o755)
                    launch = []
                    self._exec(lg_time_sync.build_launch_command(script_path), launch, timeout=25)
                    watchdog_running = any('NEON_WATCHDOG_RUNNING' in line for line in launch)
                    if watchdog_running:
                        lines.append('[+] Сторож времени запущен на ТВ; источник: http://%s:%d/time.txt'
                                     % (pc_host, source_port))
                    else:
                        lines.append('[i] Сторож запущен, но подтверждение из pgrep не пришло.')
                    lines.append('[i] Файлы на ТВ: %s, %s' % (script_path, js_path))
                except Exception as exc:
                    lines.append('[!] Сторож времени не установлен: %s' % exc)
            elif keep_synced:
                lines.append('[!] LAN-адрес ПК не определён — сторож времени пропущен.')

            boot_service = False
            if persist and clock_ok:
                if self._lg_clock_service_installed:
                    boot_service = True
                    lines.append('[i] Автозапуск часов уже установлен на ТВ.')
                else:
                    try:
                        install = self.install_lg_clock_service(pc_host)
                        boot_service = bool(install.get('ok'))
                        if boot_service and install.get('already'):
                            lines.append('[+] Автозапуск часов уже стоял на ТВ; адрес источника '
                                         'времени обновлён.')
                        elif boot_service:
                            lines.append('[+] Автозапуск часов установлен: время исправится '
                                         'само после включения ТВ (root не нужен).')
                        else:
                            lines.append('[i] Автозапуск часов не установлен: %s'
                                         % (install.get('error') or 'установка отклонена ТВ'))
                    except Exception as exc:
                        lines.append('[i] Автозапуск часов не установлен: %s' % exc)
            if boot_service:
                hook_note = 'встроенный сервис часов поднимается при каждом включении ТВ'
            elif clock_ok:
                hook_note = ('автозапуск не установлен: время восстановится при следующем подключении NEON '
                             'и перед запуском Belet; нажмите кнопку автозапуска, чтобы ТВ держал часы сам')
            else:
                hook_note = ('время не выставлено; автозапуск после выключения питания появится, '
                             'когда часы удастся синхронизировать')
            lines.append('[i] ' + hook_note)

            result = {
                'ok': bool(clock_ok),
                'error': '' if clock_ok else 'Не удалось выставить время телевизора.',
                'output': '\n'.join(lines),
                'pc_epoch': pc_epoch,
                'tv_before': before,
                'tv_after': after,
                'drift': None if (before is None) else (before - pc_epoch),
                'method': method,
                'watchdog': watchdog_running,
                'time_source_port': source_port,
                'boot_service': boot_service,
                'persistent': boot_service,
                'hook': hook_note,
                'script': script_path,
                'quiet': bool(quiet),
            }
            if quiet:
                result['output'] = '\n'.join(line for line in lines if line.startswith('[!]'))
            return result
        except Exception as exc:
            lines.append('[!] ' + str(exc))
            return {'ok': False, 'error': str(exc), 'output': '\n'.join(lines)}

    def _normalize_portal_url(self, url):
        u = (url or ALEMTV_DEFAULT_PORTAL).strip()
        if not re.match(r'^https?://', u, re.I):
            u = 'http://' + u
        return u.rstrip('/')

    def build_alemtv_ipk(self, target_url=ALEMTV_DEFAULT_PORTAL):
        clean_url = self._normalize_portal_url(target_url)
        icon_bytes = None
        large_icon_bytes = None
        splash_bytes = None
        for path_key, var_name in (
            ('assets/alemtv_icon.png', 'icon'),
            ('assets/alemtv_large_icon.png', 'large'),
            ('assets/alemtv_splash.png', 'splash'),
        ):
            p = resource(path_key)
            if os.path.isfile(p):
                with open(p, 'rb') as f:
                    data = f.read()
                    if var_name == 'icon':
                        icon_bytes = data
                    elif var_name == 'large':
                        large_icon_bytes = data
                    elif var_name == 'splash':
                        splash_bytes = data
        return build_alemtv_ipk(
            target_url=clean_url,
            icon_bytes=icon_bytes,
            large_icon_bytes=large_icon_bytes,
            splash_bytes=splash_bytes,
        )

    def install_alemtv_app(self, target_url=ALEMTV_DEFAULT_PORTAL, _callback=False):
        clean_url = self._normalize_portal_url(target_url)
        app_id = msb_callback.LG_ID if _callback else ALEMTV_WEBOS_ID
        app_name = "MSB Callback" if _callback else "Alem TV"
        if not self.client:
            return {'ok': False, 'disconnected': True, 'error': 'Not connected to a TV.', 'output': '[!] Not connected.'}
        transport = self.client.get_transport() if hasattr(self.client, 'get_transport') else None
        if transport is not None and not transport.is_active():
            self.disconnect_tv()
            return {'ok': False, 'disconnected': True, 'error': 'TV SSH session closed. Reconnect first.', 'output': '[!] SSH session closed.'}

        lines = [f'[+] Packaging {app_name} webOS app ({app_id})…']
        try:
            ipk_bytes = msb_callback.build_ipk() if _callback else self.build_alemtv_ipk(target_url=clean_url)
            remote_dir = self._tv_temp_dir()
            remote_ipk = f'{remote_dir}/{app_id}.ipk'
            remote_fifo = f'{remote_dir}/alemtv_luna_fifo'

            fd, local_ipk = tempfile.mkstemp(prefix='alemtv_', suffix='.ipk')
            try:
                with os.fdopen(fd, 'wb') as tmp_file:
                    fd = None
                    tmp_file.write(ipk_bytes)
                sftp = self.client.open_sftp()
                try:
                    sftp.put(local_ipk, remote_ipk)
                finally:
                    sftp.close()
            finally:
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                try:
                    os.unlink(local_ipk)
                except OSError:
                    pass

            lines.append(f'[+] Uploaded IPK ({len(ipk_bytes) // 1024} KB) to {remote_ipk}')
            payload = json.dumps({'id': 'com.ares.defaultName', 'ipkUrl': remote_ipk, 'subscribe': True})
            install_cmd = (
                'LUNA=$(command -v luna-send-pub || command -v luna-send); '
                '[ -n "$LUNA" ] || { echo "[!] luna-send-pub not found on TV"; exit 1; }; '
                f'FIFO={shlex.quote(remote_fifo)}; IPK={shlex.quote(remote_ipk)}; '
                'rm -f "$FIFO"; mkfifo "$FIFO" || exit 1; '
                f'"$LUNA" -w 35000 -i \'luna://com.webos.appInstallService/dev/install\' {shlex.quote(payload)} >"$FIFO" 2>&1 & '
                'LPID=$!; STATUS=1; '
                'while IFS= read -r line; do '
                '  echo "$line"; '
                '  case "$line" in '
                '    *\'"state":"installed"\'*|*\'"state": "installed"\'*) STATUS=0; break;; '
                '    *\'"returnValue":false\'*|*\'"returnValue": false\'*|*\'"errorText"\'*|*\'install failed\'*|*\'FAILED\'*) STATUS=1; break;; '
                '  esac; '
                'done < "$FIFO"; '
                'kill "$LPID" 2>/dev/null || true; '
                'rm -f "$FIFO" "$IPK"; '
                'exit $STATUS'
            )
            exit_code = self._exec(install_cmd, lines, timeout=45)
            if exit_code != 0:
                return {
                    'ok': False,
                    'error': f'webOS app install failed (status {exit_code}). Check console output.',
                    'output': '\n'.join(lines),
                }
            lines.append(f'[+] {app_name} installed. Open it from the TV Home launcher.')
            self._logger.info('Installed Alem TV IPK on TV')
            return {'ok': True, 'output': '\n'.join(lines)}
        except (paramiko.SSHException, EOFError, OSError, socket.error) as exc:
            self.disconnect_tv()
            return {'ok': False, 'disconnected': True, 'error': f'SSH connection lost: {exc}', 'output': '\n'.join(lines + ['[!] ' + str(exc)])}
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': '\n'.join(lines + ['[!] ' + str(exc)])}

    def install_lg_callback(self):
        return self.install_alemtv_app(_callback=True)

    def launch_alemtv_app(self):
        if not self.client:
            return {'ok': False, 'disconnected': True, 'error': 'Not connected to a TV.', 'output': '[!] Not connected.'}
        lines = []
        try:
            cmd = (
                'LUNA=$(command -v luna-send-pub || command -v luna-send); '
                '[ -n "$LUNA" ] || { echo "[!] luna-send-pub not found on TV"; exit 1; }; '
                f'"$LUNA" -n 1 -f \'luna://com.webos.applicationManager/launch\' \'{{"id":"{ALEMTV_WEBOS_ID}"}}\''
            )
            rc = self._exec(cmd, lines)
            out = '\n'.join(lines) if lines else '[+] Launch command sent.'
            if rc != 0:
                return {'ok': False, 'error': f'Launch failed (status {rc}).', 'output': out}
            return {'ok': True, 'output': out}
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': '[!] ' + str(exc)}

    def remove_alemtv_app(self):
        if not self.client:
            return {'ok': False, 'disconnected': True, 'error': 'Not connected to a TV.', 'output': '[!] Not connected.'}
        lines = [f'[+] Removing Alem TV app ({ALEMTV_WEBOS_ID})…']
        try:
            remote_fifo = f'{self._tv_temp_dir()}/alemtv_rm_fifo'
            cmd = (
                'LUNA=$(command -v luna-send-pub || command -v luna-send); '
                '[ -n "$LUNA" ] || { echo "[!] luna-send-pub not found on TV"; exit 1; }; '
                f'FIFO={shlex.quote(remote_fifo)}; rm -f "$FIFO"; mkfifo "$FIFO" || exit 1; '
                f'"$LUNA" -w 15000 -i \'luna://com.webos.appInstallService/dev/remove\' \'{{"id":"{ALEMTV_WEBOS_ID}","subscribe":true}}\' >"$FIFO" 2>&1 & '
                'LPID=$!; STATUS=1; '
                'while IFS= read -r line; do '
                '  echo "$line"; '
                '  case "$line" in '
                '    *\'removed\'*|*\'uninstalled\'*) STATUS=0; break;; '
                '    *\'"returnValue":false\'*|*\'"returnValue": false\'*|*\'"errorText"\'*) STATUS=1; break;; '
                '  esac; '
                'done < "$FIFO"; '
                'kill "$LPID" 2>/dev/null || true; rm -f "$FIFO"; exit $STATUS'
            )
            rc = self._exec(cmd, lines)
            if rc != 0:
                return {'ok': False, 'error': f'Remove failed (status {rc}).', 'output': '\n'.join(lines)}
            lines.append('[+] Alem TV removed from TV.')
            return {'ok': True, 'output': '\n'.join(lines)}
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': '\n'.join(lines + ['[!] ' + str(exc)])}

    def _powershell(self, script, timeout=25):
        script = (
            "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false); "
            "$OutputEncoding = [Console]::OutputEncoding; "
            + script
        )
        encoded = base64.b64encode(script.encode('utf-16le')).decode('ascii')
        proc = subprocess.run(
            ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', encoded],
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=timeout,
            creationflags=self._creation_flags(),
        )
        if proc.returncode:
            output = proc.stdout.strip()
            if output.startswith('NEON_ERROR:'):
                raise RuntimeError(output.split(':', 1)[1].strip())
            raise RuntimeError((output or proc.stderr or 'PowerShell operation failed').strip())
        return proc.stdout.strip()

    def _load_saved_profile_map(self):
        try:
            with open(self._profile_store_path(), 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items() if isinstance(v, str)}
        except Exception:
            pass
        return {}

    def _save_profile_map(self, mapping):
        try:
            store = self._profile_store_path()
            os.makedirs(os.path.dirname(store), exist_ok=True)
            with open(store, 'w', encoding='utf-8') as f:
                json.dump(mapping, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

    def remember_profile(self, path):
        path = os.path.abspath(str(path or ''))
        if not os.path.isfile(path) or not path.lower().endswith('.ovpn'):
            return {'error': 'Choose an existing .ovpn profile.'}
        if not self.profile_map:
            self.profile_map = {
                k: v for k, v in self._load_saved_profile_map().items() if os.path.isfile(v)
            }
        name = os.path.splitext(os.path.basename(path))[0]
        existing = self.profile_map.get(name)
        if existing and os.path.normcase(os.path.abspath(existing)) != os.path.normcase(path):
            parent = os.path.basename(os.path.dirname(path)) or 'custom'
            candidate = f'{name} ({parent})'
            idx = 2
            while candidate in self.profile_map and os.path.normcase(os.path.abspath(self.profile_map[candidate])) != os.path.normcase(path):
                candidate = f'{name} ({parent} #{idx})'
                idx += 1
            name = candidate
        self.profile_map[name] = path
        self._save_profile_map(self.profile_map)
        self.save_settings({'last_profile': name})
        return {'profile': name, 'path': path}

    def list_profiles(self):
        if platform.system() != 'Windows':
            return {'profiles': [], 'error': 'Conf & network bridge tools are available in the Windows build.'}
        roots = [
            os.path.join(os.environ.get('ProgramFiles', r'C:\Program Files'), 'OpenVPN', 'config'),
            os.path.join(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)'), 'OpenVPN', 'config'),
            os.path.join(os.environ.get('USERPROFILE', ''), 'OpenVPN', 'config'),
            os.path.join(os.environ.get('USERPROFILE', ''), 'Documents', 'OpenVPN', 'config'),
        ]
        paths = []
        for root in roots:
            if root:
                paths.extend(glob.glob(os.path.join(root, '*.ovpn')))
                paths.extend(glob.glob(os.path.join(root, '*', '*.ovpn')))
        unique = {os.path.normcase(os.path.abspath(p)): os.path.abspath(p) for p in paths}

        saved = self._load_saved_profile_map()
        valid_map = {}
        seen_paths = set()
        for name, p in saved.items():
            if os.path.isfile(p):
                norm = os.path.normcase(os.path.abspath(p))
                valid_map[name] = os.path.abspath(p)
                seen_paths.add(norm)

        for norm, p in unique.items():
            if norm in seen_paths:
                continue
            name = os.path.splitext(os.path.basename(p))[0]
            if name in valid_map:
                parent = os.path.basename(os.path.dirname(p)) or 'OpenVPN'
                name = f'{name} ({parent})'
            valid_map[name] = p
            seen_paths.add(norm)

        self.profile_map = valid_map
        self._save_profile_map(self.profile_map)
        return {'profiles': sorted(self.profile_map.keys(), key=str.casefold)}

    def browse_tv_package(self, platform_name):
        filters = {'lg': 'webOS application (*.ipk)', 'samsung': 'Tizen application (*.wgt)'}
        if platform_name not in filters:
            return {'error': 'Unsupported TV platform.'}
        if not self.window:
            return {'error': 'File picker is not ready.'}
        try:
            selected = self.window.create_file_dialog(self.open_dialog_type, allow_multiple=False,
                                                      file_types=[filters[platform_name]])
            if not selected:
                return {'cancelled': True}
            return {'path': selected[0] if isinstance(selected, (list, tuple)) else selected}
        except Exception as exc:
            return {'error': str(exc)}

    def install_local_lg_ipk(self, path):
        if not self.client:
            return {'ok': False, 'error': 'Connect to LG Developer Mode over SSH first.'}
        try:
            data = read_package(path, '.ipk')
            validate_ipk(data)
        except (ValueError, OSError) as exc:
            return {'ok': False, 'error': str(exc)}
        transport = self.client.get_transport() if hasattr(self.client, 'get_transport') else None
        if transport is not None and not transport.is_active():
            return {'ok': False, 'error': 'LG SSH session closed. Reconnect first.'}
        token = uuid.uuid4().hex
        remote_ipk = self._tv_temp_dir() + '/neon_custom_' + token + '.ipk'
        fifo = self._tv_temp_dir() + '/neon_custom_' + token + '.fifo'
        lines = ['[+] Installing selected IPK without modifying or signing it.']
        try:
            sftp = self.client.open_sftp()
            try:
                with sftp.open(remote_ipk, 'wb') as remote:
                    remote.write(data)
            finally:
                sftp.close()
            payload = json.dumps({'id': 'com.ares.defaultName', 'ipkUrl': remote_ipk, 'subscribe': True})
            cmd = (
                'LUNA=$(command -v luna-send-pub || command -v luna-send); '
                '[ -n "$LUNA" ] || { echo "luna-send not found"; exit 1; }; '
                f'FIFO={shlex.quote(fifo)}; IPK={shlex.quote(remote_ipk)}; '
                'rm -f "$FIFO"; mkfifo "$FIFO" || exit 1; '
                f'"$LUNA" -w 35000 -i \'luna://com.webos.appInstallService/dev/install\' {shlex.quote(payload)} >"$FIFO" 2>&1 & '
                'LPID=$!; STATUS=1; '
                'while IFS= read -r line; do echo "$line"; case "$line" in '
                '*\'"state":"installed"\'*|*\'"state": "installed"\'*) STATUS=0; break;; '
                '*\'"returnValue":false\'*|*\'"returnValue": false\'*|*\'"errorText"\'*|*\'install failed\'*|*\'FAILED\'*) STATUS=1; break;; '
                'esac; done < "$FIFO"; kill "$LPID" 2>/dev/null || true; '
                'rm -f "$FIFO" "$IPK"; exit $STATUS'
            )
            code = self._exec(cmd, lines, timeout=45)
            if code != 0:
                return {'ok': False, 'error': 'LG rejected IPK installation; see log.', 'output': '\n'.join(lines)}
            lines.append('[+] LG reported installation complete. Open the app on the TV.')
            return {'ok': True, 'output': '\n'.join(lines)}
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': '\n'.join(lines)}
        finally:
            try:
                cleanup = self.client.open_sftp()
                try:
                    cleanup.remove(remote_ipk)
                finally:
                    cleanup.close()
            except Exception:
                pass

    @staticmethod
    def _customize_belet_client_wgt(data, bypass_mode='bypass', strip_service=False):
        import zipfile
        out_buf = io.BytesIO()
        mode_val = 'off' if bypass_mode == 'direct' else 'always'
        with zipfile.ZipFile(io.BytesIO(data), 'r') as zin, zipfile.ZipFile(out_buf, 'w', zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                if strip_service and item.filename in ('service/clock-proxy.js', 'wrt-service.js'):
                    continue
                payload = zin.read(item.filename)
                if strip_service and item.filename == 'config.xml':
                    cfg = payload.decode('utf-8')
                    cfg = re.sub(r'\s*<feature\s+name="http://tizen\.org/feature/web\.service"[^>]*/?>', '', cfg)
                    cfg = re.sub(r'\s*<tizen:service\b[^>]*>.*?</tizen:service>', '', cfg, flags=re.S)
                    cfg = cfg.replace('background-support="enable"', 'background-support="disable"')
                    payload = cfg.encode('utf-8')
                elif item.filename == 'index.html':
                    html_txt = payload.decode('utf-8')
                    html_txt = re.sub(r'\s*<meta\s+name="neon-bypass-mode"[^>]*>', '', html_txt)
                    html_txt = re.sub(r'\s*<meta\s+name="neon-pc-bridge"[^>]*>', '', html_txt)
                    meta_tag = f'<meta name="neon-bypass-mode" content="{mode_val}">'
                    if '</head>' in html_txt:
                        html_txt = html_txt.replace('</head>', f'\n{meta_tag}\n</head>', 1)
                        payload = html_txt.encode('utf-8')
                zout.writestr(item.filename, payload)
        return out_buf.getvalue()

    def install_local_samsung_wgt(self, ip, path, _expected_pkg=None, _launch=False, _bypass_mode='auto'):
        try:
            clean_ip = self._resolve_samsung_ip(ip)
            data = read_package(path, '.wgt')
            pkg_id, app_id = validate_wgt(data)
            if _expected_pkg and pkg_id != _expected_pkg:
                raise ValueError('Bundled application has an unexpected package ID.')
        except (ValueError, OSError) as exc:
            return {'ok': False, 'error': str(exc)}
        if _expected_pkg == 'BeletFilm1' and _bypass_mode == 'direct':
            lines = ['[+] Installing Belet TV (BeletFilm1) WITHOUT bypass (direct new client)...']
        elif _expected_pkg == 'BeletFilm1':
            lines = ['[+] Installing Belet TV (BeletFilm1) WITH bypass (ClockProxy)...']
        else:
            lines = ['[+] Installing selected WGT: ' + pkg_id + '. Existing signatures will be replaced.']
        self._samsung_auth_stop.clear()
        try:
            with SdbClient(clean_ip, timeout=10.0) as sdb:
                caps = sdb.capability()
                duid = sdb.get_duid(caps=caps)
                sdk_path = sdb.resolve_sdk_toolpath(caps)
                if not re.fullmatch(r'/[A-Za-z0-9_./-]+', sdk_path) or '..' in sdk_path.split('/'):
                    raise ValueError('Invalid SDK upload path returned by TV.')
                cert_mgr = self._samsung_cert_manager()
                bundle = cert_mgr.find_saved_samsung_certs(duid)
                if bundle is None:
                    self._sam_log('[CERT] Samsung Account sign-in may be required...')
                    bundle = cert_mgr.sign_in_and_provision(duid, open_browser=True, timeout=240.0,
                                stop_event=self._samsung_auth_stop,
                                url_cb=lambda u: self._sam_log('[CERT] Sign-in URL: ' + u))
                wgt_payload = data
                if _expected_pkg == 'BeletFilm1':
                    wgt_payload = self._customize_belet_client_wgt(
                        data,
                        bypass_mode=_bypass_mode,
                        strip_service=(_bypass_mode == 'direct'),
                    )
                signed = sign_wgt_bytes(wgt_payload, bundle['author_key'], bundle['author_certs'], bundle['dist_key'], bundle['dist_certs'])
                verify_wgt_signatures(signed)
                remote = sdk_path + '/' + pkg_id + '.wgt'
                sdb.push_bytes(signed, remote)
                result = sdb.install_wgt(pkg_id, remote, timeout=120.0)
                if result.strip():
                    lines.extend(result.strip().splitlines())
                diag = diagnose_install_output(result, pkg_id)
                if diag.get('status') == 'cert_mismatch':
                    lines.append(f'[i] Removing previous {pkg_id} (certificate mismatch) and retrying...')
                    try:
                        sdb.uninstall_app(pkg_id)
                    except Exception:
                        pass
                    result = sdb.install_wgt(pkg_id, remote, timeout=120.0)
                    if result.strip():
                        lines.extend(result.strip().splitlines())
                    diag = diagnose_install_output(result, pkg_id)
                if _expected_pkg == 'BeletFilm1' and _bypass_mode != 'direct' and diag.get('status') in ('manifest_error', 'api_mismatch'):
                    lines.append('[!] ТВ отклонил манифест фонового сервиса ClockProxy; ставим облегчённый пакет без встроенного сервиса.')
                    stripped_payload = self._customize_belet_client_wgt(
                        wgt_payload,
                        bypass_mode=_bypass_mode,
                        strip_service=True,
                    )
                    signed = sign_wgt_bytes(stripped_payload, bundle['author_key'], bundle['author_certs'], bundle['dist_key'], bundle['dist_certs'])
                    verify_wgt_signatures(signed)
                    sdb.push_bytes(signed, remote)
                    result = sdb.install_wgt(pkg_id, remote, timeout=120.0)
                    if result.strip():
                        lines.extend(result.strip().splitlines())
                    diag = diagnose_install_output(result, pkg_id)
                if diag.get('status') == 'cert_mismatch':
                    lines.append(f'[i] Removing previous {pkg_id} (certificate mismatch) and retrying...')
                    try:
                        sdb.uninstall_app(pkg_id)
                    except Exception:
                        pass
                    result = sdb.install_wgt(pkg_id, remote, timeout=120.0)
                    if result.strip():
                        lines.extend(result.strip().splitlines())
                    diag = diagnose_install_output(result, pkg_id)
                if diag.get('status') != 'ok':
                    return {'ok': False, 'error': diag.get('reason') or 'TV did not confirm WGT installation; see log.', 'output': '\n'.join(lines)}
                lines.append('[+] Samsung reported installation complete. Open the app on the TV.')
                if _launch:
                    try:
                        launch = sdb.launch_app(app_id)
                        lines.append('[+] Launch command sent: ' + str(launch))
                    except Exception as exc:
                        lines.append('[i] Installed, but automatic launch failed: ' + str(exc))
                return {'ok': True, 'pkg_id': pkg_id, 'app_id': app_id, 'output': '\n'.join(lines)}
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': '\n'.join(lines)}

    def install_samsung_belet_client(self, ip=None):
        """Sign and install Belet Samsung (BeletFilm1) WITH bypass enabled from startup."""
        return self.install_local_samsung_wgt(
            ip, resource('samsung-belet/BeletSamsungClient-unsigned.wgt'),
            _expected_pkg='BeletFilm1', _launch=True)

    def install_samsung_belet_direct_client(self, ip=None):
        """Sign and install Belet Samsung (BeletFilm1) WITHOUT bypass (direct new client)."""
        return self.install_local_samsung_wgt(
            ip, resource('samsung-belet/BeletSamsungClient-unsigned.wgt'),
            _expected_pkg='BeletFilm1', _launch=True, _bypass_mode='direct')

    def launch_samsung_belet_client(self, ip=None):
        try:
            clean_ip = self._resolve_samsung_ip(ip)
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}
        app_id = 'BeletFilm1.BeletClient'
        try:
            with SdbClient(clean_ip, timeout=10.0) as sdb:
                reply = sdb.launch_app(app_id)
            return {
                'ok': True,
                'app_id': app_id,
                'output': f'[+] Launched Belet ({app_id}): {reply}',
            }
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': f'[!] Launch failed: {exc}'}

    def remove_samsung_belet_client(self, ip=None):
        try:
            clean_ip = self._resolve_samsung_ip(ip)
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}
        pkg_id = 'BeletFilm1'
        try:
            with SdbClient(clean_ip, timeout=10.0) as sdb:
                reply = sdb.uninstall_app(pkg_id)
            return {
                'ok': True,
                'pkg_id': pkg_id,
                'output': f'[+] Removed Belet ({pkg_id}): {reply.strip() or "done"}',
            }
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': f'[!] Uninstall failed: {exc}'}

    def browse_profile(self):
        if not self.window:
            return {'error': 'File picker is not ready.'}
        try:
            selected = self.window.create_file_dialog(
                self.open_dialog_type,
                allow_multiple=False,
                file_types=['Conf profile (*.ovpn)'],
            )
            if not selected:
                return {'cancelled': True}
            path = selected[0] if isinstance(selected, (list, tuple)) else selected
            return self.remember_profile(path)
        except Exception as exc:
            return {'error': str(exc)}

    def _openvpn_exe(self):
        roots = [
            os.path.join(os.environ.get('ProgramFiles', r'C:\Program Files'), 'OpenVPN', 'bin', 'openvpn.exe'),
            os.path.join(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)'), 'OpenVPN', 'bin', 'openvpn.exe'),
        ]
        return next((p for p in roots if os.path.isfile(p)), None) or shutil.which('openvpn.exe') or shutil.which('openvpn')

    def _resolve_profile_path(self, profile):
        if not profile:
            return None
        p = self.profile_map.get(profile)
        if not p or not os.path.isfile(p):
            self.list_profiles()
            p = self.profile_map.get(profile)
        if not p and os.path.isfile(str(profile)):
            p = os.path.abspath(str(profile))
        return p if p and os.path.isfile(p) else None

    @staticmethod
    def _unquote_ovpn_arg(line):
        try:
            parts = shlex.split(line, posix=(os.name != 'nt'))
        except ValueError:
            parts = line.split()
        return [p.strip('"\'') for p in parts]

    @staticmethod
    def _ovpn_resolve_ref(base_dir, ref_path):
        if not ref_path:
            return ''
        cand = ref_path
        if not os.path.isabs(cand):
            cand = os.path.join(base_dir, cand)
        return cand

    @staticmethod
    def _strip_ovpn_inline_comment(line):
        in_quote = None
        escaped = False
        for i, ch in enumerate(line):
            if escaped:
                escaped = False
                continue
            if ch == '\\' and os.name != 'nt' and in_quote == '"':
                escaped = True
                continue
            if ch in ('"', "'"):
                if in_quote is None:
                    in_quote = ch
                elif in_quote == ch:
                    in_quote = None
                continue
            if in_quote is None and ch in ('#', ';') and (i == 0 or line[i - 1].isspace()):
                return line[:i].strip()
        return line.strip()

    @staticmethod
    def _read_text_with_fallback(path, max_bytes=2 * 1024 * 1024):
        with open(path, 'rb') as f:
            raw = f.read(max_bytes) if max_bytes else f.read()
        encodings = ['utf-8-sig', 'cp1251']
        try:
            pref = locale.getpreferredencoding(False)
            if pref and pref.lower() not in ('utf-8', 'utf8', 'cp1251', 'ascii'):
                encodings.append(pref)
        except Exception:
            pass
        for enc in encodings:
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode('utf-8-sig', errors='replace')

    @staticmethod
    def _pem_key_is_encrypted(text):
        upper = str(text or '').upper()
        return (
            'BEGIN ENCRYPTED PRIVATE KEY' in upper
            or 'PROC-TYPE: 4,ENCRYPTED' in upper
            or 'DEK-INFO:' in upper
        )

    @staticmethod
    def _pkcs12_requires_password(raw_bytes):
        if not raw_bytes:
            return False
        try:
            from cryptography.hazmat.primitives.serialization.pkcs12 import load_key_and_certificates
            from cryptography.exceptions import UnsupportedAlgorithm
        except ImportError:
            return False
        for candidate_pw in (None, b''):
            try:
                load_key_and_certificates(raw_bytes, candidate_pw)
                return False
            except UnsupportedAlgorithm:
                return False
            except ValueError as exc:
                msg = str(exc).lower()
                if 'unsupported' in msg or 'algorithm' in msg:
                    return False
                continue
            except Exception:
                return False
        return True

    def inspect_profile(self, profile):
        p = self._resolve_profile_path(profile)
        if not p:
            return {'exists': False, 'needs_auth': False, 'needs_askpass': False, 'needs_password': False}
        needs_auth = False
        needs_askpass = False
        base_dir = os.path.dirname(os.path.abspath(p))
        try:
            text = self._read_text_with_fallback(p)
            inline_tag = None
            inline_buf = []
            for raw in text.splitlines():
                stripped = raw.strip()
                low = stripped.lower()
                if inline_tag is not None:
                    if low == f'</{inline_tag}>':
                        content = '\n'.join(inline_buf)
                        if inline_tag == 'key' and self._pem_key_is_encrypted(content):
                            needs_askpass = True
                        elif inline_tag == 'pkcs12':
                            b64 = ''.join(line.strip() for line in inline_buf if not line.strip().startswith('-'))
                            try:
                                raw_p12 = base64.b64decode(b64, validate=False) if b64 else b''
                            except Exception:
                                raw_p12 = b''
                            if raw_p12 and self._pkcs12_requires_password(raw_p12):
                                needs_askpass = True
                        elif inline_tag == 'auth-user-pass':
                            non_empty = [ln.strip() for ln in inline_buf if ln.strip()]
                            if len(non_empty) < 2:
                                needs_auth = True
                        inline_tag = None
                        inline_buf = []
                    else:
                        inline_buf.append(raw.rstrip('\r\n'))
                    continue

                if not stripped or stripped.startswith('#') or stripped.startswith(';'):
                    continue
                if low in ('<key>', '<pkcs12>', '<auth-user-pass>'):
                    inline_tag = low[1:-1]
                    inline_buf = []
                    continue

                line = self._strip_ovpn_inline_comment(stripped)
                words = self._unquote_ovpn_arg(line)
                if not words:
                    continue
                directive = words[0].lower()
                if directive == 'cd' and len(words) >= 2:
                    cand_dir = self._ovpn_resolve_ref(base_dir, words[1])
                    if cand_dir and os.path.isdir(cand_dir):
                        base_dir = os.path.abspath(cand_dir)
                elif directive == 'auth-user-pass':
                    if len(words) == 1 or words[1].lower() == 'stdin':
                        needs_auth = True
                    else:
                        ref = self._ovpn_resolve_ref(base_dir, words[1])
                        if not os.path.isfile(ref):
                            needs_auth = True
                elif directive == 'askpass':
                    if len(words) == 1 or words[1].lower() == 'stdin':
                        needs_askpass = True
                    else:
                        ref = self._ovpn_resolve_ref(base_dir, words[1])
                        if not os.path.isfile(ref):
                            needs_askpass = True
                elif directive == 'key' and len(words) >= 2:
                    ref = self._ovpn_resolve_ref(base_dir, words[1])
                    if os.path.isfile(ref):
                        try:
                            head = self._read_text_with_fallback(ref, max_bytes=4096)
                            if self._pem_key_is_encrypted(head):
                                needs_askpass = True
                        except Exception:
                            pass
                elif directive == 'pkcs12' and len(words) >= 2:
                    ref = self._ovpn_resolve_ref(base_dir, words[1])
                    if os.path.isfile(ref):
                        try:
                            with open(ref, 'rb') as pf:
                                raw_p12 = pf.read(256 * 1024)
                            if self._pkcs12_requires_password(raw_p12):
                                needs_askpass = True
                        except Exception:
                            pass
        except Exception as exc:
            return {
                'exists': True,
                'path': p,
                'needs_auth': False,
                'needs_askpass': False,
                'needs_password': False,
                'error': str(exc),
            }
        return {
            'exists': True,
            'path': p,
            'needs_auth': needs_auth,
            'needs_askpass': needs_askpass,
            'needs_password': bool(needs_auth or needs_askpass),
        }

    def _wipe_temp_secret_file(self, path):
        if not path:
            return
        try:
            if os.path.isfile(path):
                size = max(os.path.getsize(path), 64)
                with open(path, 'wb') as f:
                    f.write(b'\x00' * size)
                os.remove(path)
        except Exception:
            try:
                if os.path.isfile(path):
                    os.remove(path)
            except Exception:
                pass

    def _cleanup_auth_file(self):
        auth_path = self._auth_temp_file
        ask_path = self._askpass_temp_file
        self._auth_temp_file = None
        self._askpass_temp_file = None
        self._wipe_temp_secret_file(auth_path)
        self._wipe_temp_secret_file(ask_path)

    def _find_free_port(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(('127.0.0.1', 0))
            return sock.getsockname()[1]

    def connect_vless(self, link):
        if platform.system() != 'Windows':
            return {'error': 'Embedded VLESS is available on Windows x64.'}
        raw = str(link or '').strip()
        quick_prefixes = ('http://', 'https://', 'happ://') + tuple(
            sch + '://' for sch in happ_client.SUPPORTED_SCHEMES if sch != 'vless'
        )
        if raw.lower().startswith(quick_prefixes):
            imp = self.happ_import(raw)
            if imp.get('error'):
                return imp
            if imp.get('routing_imported'):
                return imp
            return self.happ_connect()
        with self._vpn_control:
            if self.openvpn_process and self.openvpn_process.poll() is None:
                return {'error': 'Disconnect the active VPN first.'}
            try:
                config = vless.configuration(link)
            except ValueError as exc:
                return {'error': str(exc)}
            exe = resource(os.path.join('assets', 'vless', 'sing-box.exe'))
            if not os.path.isfile(exe):
                return {'error': 'Embedded VLESS engine missing. Reinstall the NEON Windows build.'}
            self._cleanup_orphaned_neon_tunnels(target_exe='sing-box.exe')
            proc = None
            try:
                # stdin avoids putting UUIDs in the process list or temp files.
                proc = subprocess.Popen([exe, 'run', '-c', 'stdin'], cwd=os.path.dirname(exe),
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        encoding='utf-8', errors='replace', creationflags=self._creation_flags())
                proc.stdin.write(json.dumps(config))
                proc.stdin.close()
                with self.vpn_lock:
                    self.openvpn_process = proc  # common owner for both engines and ICS teardown
                    self._vpn_stop_requested = False
                    self._mgmt_port = None
                    self.vpn_profile = 'VLESS'
                    self.vpn_adapter_name = self.vpn_adapter_guid = self.vpn_ifindex = None
                    self.vpn_state = 'CONNECTING'
                    self.vpn_logs = ['[NEON] Starting embedded VLESS tunnel.']
                self._record_runtime_pids([('sing-box.exe', proc.pid)])
                threading.Thread(target=self._read_openvpn_log, args=(proc, True), daemon=True).start()
                return {'ok': True, 'output': 'Starting NEON-VLESS.'}
            except OSError:
                if proc is not None:
                    proc.kill()
                    proc.wait()
                return {'error': 'Cannot start the embedded VLESS engine. Check the Windows build and permissions.'}

    def connect_vpn(self, profile, username='', password='', key_passphrase=''):
        with self._vpn_control:
            return self._connect_openvpn(profile, username, password, key_passphrase)

    def _connect_openvpn(self, profile, username, password, key_passphrase=''):
        if platform.system() != 'Windows':
            return {'error': 'Headless Conf engine control is available in the Windows build.'}
        info = self.inspect_profile(profile)
        if not info.get('exists'):
            return {'error': 'Choose an existing .ovpn Conf profile first.'}
        p = info['path']
        engine = self._openvpn_exe()
        if not engine:
            return {
                'error': (
                    'Conf engine binary not found. Install the Conf runtime driver package once so NEON can run '
                    'profiles silently in the background.'
                )
            }
        if (self.openvpn_process and self.openvpn_process.poll() is None) or (
            self._vpn_aux_process and self._vpn_aux_process.poll() is None
        ):
            return {'error': 'A Conf session is already active in NEON. Disconnect it first.'}

        cleaned_orphans = []
        if platform.system() == 'Windows':
            cleaned_orphans = self._cleanup_orphaned_neon_tunnels(target_exe='openvpn.exe')

        cmd = [engine, '--config', os.path.abspath(p), '--verb', '4']
        self._cleanup_auth_file()
        data_dir = self._data_dir()
        if info.get('needs_auth'):
            user = str(username or '').strip()
            pw = str(password or '')
            if not user or not pw:
                return {
                    'needs_auth': True,
                    'needs_askpass': bool(info.get('needs_askpass')),
                    'error': 'This Conf profile requires username and password (auth-user-pass).',
                }
            os.makedirs(data_dir, exist_ok=True)
            fd, auth_path = tempfile.mkstemp(prefix='neon_auth_', suffix='.txt', dir=data_dir)
            with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
                f.write(f'{user}\n{pw}\n')
            self._auth_temp_file = auth_path
            cmd.extend(['--auth-user-pass', auth_path, '--auth-nocache'])

        if info.get('needs_askpass'):
            kp = str(key_passphrase or '')
            if not kp and not info.get('needs_auth'):
                kp = str(password or '')
            if not kp:
                self._cleanup_auth_file()
                return {
                    'needs_askpass': True,
                    'needs_auth': bool(info.get('needs_auth')),
                    'error': 'This Conf profile requires a private-key / certificate password (askpass).',
                }
            os.makedirs(data_dir, exist_ok=True)
            fd_k, ask_path = tempfile.mkstemp(prefix='neon_askpass_', suffix='.txt', dir=data_dir)
            with os.fdopen(fd_k, 'w', encoding='utf-8', newline='\n') as f:
                f.write(f'{kp}\n')
            self._askpass_temp_file = ask_path
            cmd.extend(['--askpass', ask_path, '--auth-nocache'])

        mgmt_port = None
        try:
            mgmt_port = self._find_free_port()
            cmd.extend(['--management', '127.0.0.1', str(mgmt_port)])
        except Exception:
            mgmt_port = None

        try:
            start_logs = []
            for exe_name, old_pid in cleaned_orphans:
                start_logs.append(f'[!] Cleaned leftover NEON child {exe_name} (PID {old_pid}) from an earlier session.')
            start_logs.append('[NEON] Starting Conf engine in background: ' + profile)
            with self.vpn_lock:
                self._vpn_stop_requested = False
                self.vpn_profile = profile
                self.vpn_state = 'CONNECTING'
                self._mgmt_port = mgmt_port
                self.vpn_adapter_name = None
                self.vpn_adapter_guid = None
                self.vpn_ifindex = None
                self.vpn_logs = start_logs
            proc = subprocess.Popen(
                cmd,
                cwd=os.path.dirname(os.path.abspath(p)),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                universal_newlines=True,
                encoding='utf-8',
                errors='replace',
                bufsize=1,
                creationflags=self._creation_flags(),
            )
            with self.vpn_lock:
                self.openvpn_process = proc
            self._record_runtime_pids([('openvpn.exe', proc.pid)])
            self.save_settings({'last_profile': profile})
            self._logger.info('Started Conf profile %s', profile)
            threading.Thread(target=self._read_openvpn_log, args=(proc,), daemon=True).start()
            return {
                'ok': True,
                'output': 'Conf engine started inside NEON (background process; no third-party window). Watch the live log for “Initialization Sequence Completed”.',
            }
        except Exception as exc:
            self._cleanup_auth_file()
            with self.vpn_lock:
                self.vpn_state = 'DISCONNECTED'
                self.openvpn_process = None
                self._mgmt_port = None
            self._logger.warning('Failed to start Conf engine: %s', exc)
            return {'error': str(exc)}

    def _emergency_stop_sharing(self):
        try:
            if self.hotspot_active:
                res = self.stop_vpn_hotspot()
                self._logger.warning('Emergency hotspot teardown after Conf drop: %s', res)
            if self.ethernet_active:
                res = self.stop_vpn_ethernet()
                self._logger.warning('Emergency Ethernet sharing teardown after Conf drop: %s', res)
            elif self.app_shared_pair:
                res = self._disable_app_shared_pair()
                self._logger.warning('Emergency ICS teardown after Conf drop: %s', res)
        except Exception as exc:
            self._logger.warning('Emergency sharing teardown error: %s', exc)

    def _read_openvpn_log(self, process, is_vless=False, display_name='VLESS', has_tun=True):
        fatal_markers = (
            'AUTH_FAILED',
            'Exiting due to fatal error',
            'Options error:',
            'All TAP-Windows adapters on this system are currently in use',
            'Cannot open TUN/TAP dev',
            'Enter Private Key Password',
            'private key password verification failed',
            'mac verify failure',
            'bad decrypt',
            'Error reading PKCS12',
        )
        key_err_markers = (
            'Enter Private Key Password',
            'private key password verification failed',
            'mac verify failure',
            'bad decrypt',
            'Error reading PKCS12',
        )
        sb_log_warns = 0
        try:
            for raw in iter(process.stdout.readline, ''):
                line = raw.rstrip()
                if not line:
                    continue
                drop_auth = False
                with self.vpn_lock:
                    if is_vless:
                        # Do not forward raw proxy URIs, credentials, or user browsing activity.
                        low = line.lower()
                        if self.openvpn_process is process and 'sing-box started (' in line:
                            self.vpn_state = 'CONNECTED'
                            self.vpn_adapter_name = vless.ADAPTER if has_tun else None
                            kind_lbl = 'tunnel interface' if has_tun else 'proxy'
                            self.vpn_logs.append(f'[NEON] {display_name} {kind_lbl} ready.')
                        elif 'strict routing is not supported' in low:
                            if sb_log_warns < 35:
                                sb_log_warns += 1
                                self.vpn_logs.append('[NEON] Windows < 10: strict_route skipped (gVisor + explicit excludes active).')
                        elif (
                            'inbound connection to' not in low
                            and not any(sch in low for sch in ('vless://', 'vmess://', 'trojan://', 'ss://', 'hy2://', 'hysteria://', 'hysteriya://'))
                            and any(m in low for m in ('fatal', 'error', 'warn', 'panic:', 'failed', 'x509', 'wintun', 'weak host', 'forwarding', 'firewall', 'handshake', 'timeout', 'refused', 'permission'))
                        ):
                            if 'fatal' in low or 'panic:' in low:
                                self.vpn_state = 'ERROR'
                            if sb_log_warns < 35:
                                sb_log_warns += 1
                                self.vpn_logs.append('[sing-box] ' + self._sanitize_engine_log_line(line))
                        continue
                    self.vpn_logs.append(line)
                    if len(self.vpn_logs) > 1500:
                        self.vpn_logs = self.vpn_logs[-1000:]
                    # Capture the exact virtual adapter opened by OpenVPN (TAP / Wintun / DCO)
                    m_tap = re.search(
                        r'(?:Open(?:ed)?\s+(?:TAP|Wintun|ovpn-dco(?:-win)?)\s+(?:device|adapter)|Using\s+(?:Wintun|ovpn-dco(?:-win)?)\s+(?:device|adapter))\s+"([^"]+)"',
                        line,
                        re.IGNORECASE,
                    )
                    if m_tap:
                        self.vpn_adapter_name = m_tap.group(1).strip()
                    m_win32 = re.search(r'TAP-WIN(?:32|64)\s+device\s+\[([^\]]+)\]\s+opened', line, re.IGNORECASE)
                    if m_win32:
                        self.vpn_adapter_name = m_win32.group(1).strip()
                    m_guid = re.search(r'PATH="[^"]*?(\{[0-9A-Fa-f-]{36}\})', line)
                    if m_guid:
                        self.vpn_adapter_guid = m_guid.group(1).upper()
                    m_list = re.search(r"TAP ADAPTERS:.*?guid='(\{[0-9A-Fa-f-]{36}\})'\s+index=(\d+)\s+name='([^']+)'", line, re.IGNORECASE)
                    if m_list:
                        self.vpn_adapter_guid = m_list.group(1).upper()
                        self.vpn_ifindex = int(m_list.group(2))
                        self.vpn_adapter_name = m_list.group(3).strip()
                    m_idx = re.search(r'(?:interface|iface_index)\s*=\s*(\d+)', line, re.IGNORECASE)
                    if m_idx and ('netsh' in line.lower() or 'iphelper' in line.lower() or 'metric' in line.lower()):
                        self.vpn_ifindex = int(m_idx.group(1))
                    if 'Initialization Sequence Completed' in line:
                        self.vpn_state = 'CONNECTED'
                        drop_auth = True
                        if platform.system() == 'Windows':
                            try:
                                cfg = self._get_dns_config_from_settings()
                                if cfg.get('servers'):
                                    threading.Thread(
                                        target=self._apply_dns_after_vpn_connect,
                                        daemon=True,
                                    ).start()
                            except Exception:
                                pass
                    elif any(marker in line for marker in fatal_markers):
                        self.vpn_state = 'ERROR'
                        drop_auth = True
                        if 'AUTH_FAILED' in line:
                            self.vpn_logs.append('[!] Conf authentication failed. Check profile username/password.')
                        elif any(km in line for km in key_err_markers):
                            self.vpn_logs.append('[!] Conf private-key / certificate password failed. Check key passphrase.')
                        elif 'All TAP-Windows adapters on this system are currently in use' in line or 'Cannot open TUN/TAP dev' in line:
                            self.vpn_logs.append(
                                '[!] TAP/Wintun adapter is busy or missing (often held by OpenVPN GUI/service or a previous crash). '
                                'Close external OpenVPN / tapctl add, or retry in a few seconds.'
                            )
                if drop_auth:
                    self._cleanup_auth_file()
        except Exception as exc:
            with self.vpn_lock:
                self.vpn_logs.append('[NEON] Log reader: ' + str(exc))
        finally:
            try:
                if process.stdout:
                    process.stdout.close()
            except Exception:
                pass
            if not is_vless:
                self._cleanup_auth_file()
            rc = process.wait() if is_vless else process.poll()
            need_teardown = False
            aux_to_stop = None
            with self.vpn_lock:
                is_current = self.openvpn_process is process
                stop_requested = self._vpn_stop_requested
                if is_current:
                    self.openvpn_process = None
                    self._mgmt_port = None
                    aux_to_stop = self._vpn_aux_process
                    self._vpn_aux_process = None
                    if stop_requested:
                        self.vpn_state = 'DISCONNECTED'
                    else:
                        if is_vless and rc:
                            self.vpn_logs.append('[!] %s stopped (exit %s). Check the profile and administrator permissions.' % (display_name, rc))
                        if self.vpn_state != 'ERROR':
                            self.vpn_state = 'ERROR' if (rc is not None and rc != 0) else 'DISCONNECTED'
                        if self.hotspot_active or self.ethernet_active or self.app_shared_pair:
                            need_teardown = True
                            self.vpn_logs.append('[!] Conf channel stopped unexpectedly — disabling hotspot/Ethernet ICS automatically.')
            if is_current:
                if aux_to_stop and aux_to_stop.poll() is None:
                    self._terminate_proc(aux_to_stop)
                self._clear_runtime_pids()
                if platform.system() == 'Windows':
                    self._restore_windows_proxy()
            if need_teardown:
                threading.Thread(target=self._emergency_stop_sharing, daemon=True).start()

    def _read_proxy_log(self, process, is_aux=False, display_name='Xray'):
        """Read stdout/stderr from Xray-core without leaking node/traffic details."""
        try:
            for raw in iter(process.stdout.readline, ''):
                line = raw.rstrip()
                if not line:
                    continue
                low = line.lower()
                with self.vpn_lock:
                    if not is_aux and self.openvpn_process is process and ' started' in low and 'xray' in low:
                        self.vpn_state = 'CONNECTED'
                        self.vpn_logs.append(f'[NEON] {display_name} proxy ready.')
                    elif is_aux and self._vpn_aux_process is process and ' started' in low and 'xray' in low:
                        self.vpn_logs.append(f'[NEON] {display_name} upstream core started.')
                    elif 'failed to' in low or 'panic:' in low:
                        self.vpn_logs.append(f'[!] {display_name}: {line[:220]}')
        except Exception as exc:
            with self.vpn_lock:
                self.vpn_logs.append(f'[NEON] {display_name} reader: {exc}')
        finally:
            try:
                if process.stdout:
                    process.stdout.close()
            except Exception:
                pass
            rc = process.wait()
            main_to_stop = None
            with self.vpn_lock:
                stop_requested = self._vpn_stop_requested
                if is_aux and self._vpn_aux_process is process:
                    self._vpn_aux_process = None
                    if not stop_requested:
                        self.vpn_logs.append(f'[!] {display_name} upstream stopped unexpectedly (exit {rc}).')
                        main_to_stop = self.openvpn_process
                elif not is_aux and self.openvpn_process is process:
                    self.openvpn_process = None
                    if stop_requested:
                        self.vpn_state = 'DISCONNECTED'
                    else:
                        if rc:
                            self.vpn_logs.append(f'[!] {display_name} stopped (exit {rc}).')
                        self.vpn_state = 'ERROR' if (rc is not None and rc != 0) else 'DISCONNECTED'
            if main_to_stop and main_to_stop.poll() is None:
                self._terminate_proc(main_to_stop)
            if not is_aux:
                self._clear_runtime_pids()
                if platform.system() == 'Windows':
                    self._restore_windows_proxy()

    @staticmethod
    def _terminate_proc(proc, mgmt_port=None, sigterm_fn=None):
        if not proc or proc.poll() is not None:
            return
        if mgmt_port and sigterm_fn and sigterm_fn(mgmt_port):
            try:
                proc.wait(timeout=4)
            except Exception:
                pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=3)
                except Exception:
                    pass

    def read_vpn_logs(self):
        with self.vpn_lock:
            lines = self.vpn_logs[:]
            self.vpn_logs.clear()
            proc = self.openvpn_process
            state = self.vpn_state
            if proc and proc.poll() is not None and state not in ('ERROR', 'DISCONNECTED'):
                state = 'DISCONNECTED'
                self.vpn_state = state
        return {'logs': lines, 'state': state, 'hotspot_active': self.hotspot_active, 'ethernet_active': self.ethernet_active}

    def _send_mgmt_sigterm(self, port):
        if not port:
            return False
        try:
            with socket.create_connection(('127.0.0.1', int(port)), timeout=1.5) as s:
                s.settimeout(1.5)
                try:
                    s.recv(512)
                except Exception:
                    pass
                s.sendall(b'signal SIGTERM\r\n')
                return True
        except Exception:
            return False

    def disconnect_vpn(self, profile=None):
        with self._vpn_control:
            return self._disconnect_vpn()

    def _disconnect_vpn(self):
        with self.vpn_lock:
            self._vpn_stop_requested = True
            proc = self.openvpn_process
            aux_proc = self._vpn_aux_process
            mgmt_port = self._mgmt_port

        # Stop hotspot/Ethernet/ICS first so clients are never left on an unencrypted tunnel.
        if self.hotspot_active:
            self.stop_vpn_hotspot()
        if self.ethernet_active:
            self.stop_vpn_ethernet()
        elif self.app_shared_pair:
            self._disable_app_shared_pair()

        self._terminate_proc(proc, mgmt_port=mgmt_port, sigterm_fn=self._send_mgmt_sigterm)
        self._terminate_proc(aux_proc)
        self._clear_runtime_pids()

        if platform.system() == 'Windows':
            self._restore_windows_proxy()

        self._cleanup_auth_file()
        if self._uplink_dns_backups and platform.system() == 'Windows':
            try:
                self._restore_uplink_dns_backups()
            except Exception:
                pass
        with self.vpn_lock:
            self.openvpn_process = None
            self._vpn_aux_process = None
            self._mgmt_port = None
            self.vpn_state = 'DISCONNECTED'
            self.vpn_adapter_name = None
            self.vpn_adapter_guid = None
            self.vpn_ifindex = None
            self.vpn_logs.append('[NEON] Conf engine disconnected.')
        self._logger.info('Conf engine disconnected')
        return {
            'ok': True,
            'output': 'NEON stopped its hosted-network sharing (if active) and disconnected the background Conf engine.',
        }

    # --- Built-in Happ-compatible (Xray-core + sing-box) client + official Happ Desktop bridge ---

    def _happ_store(self):
        path = os.path.join(self._data_dir(), 'happ_store.json')
        if self._happ_store_obj is None or self._happ_store_path_cached != path:
            self._happ_store_obj = happ_client.HappStore(path)
            self._happ_store_path_cached = path
        return self._happ_store_obj

    @staticmethod
    def _xray_exe():
        exe = resource(os.path.join('assets', 'vless', 'xray.exe'))
        return exe if os.path.isfile(exe) else None

    @staticmethod
    def _singbox_exe():
        exe = resource(os.path.join('assets', 'vless', 'sing-box.exe'))
        return exe if os.path.isfile(exe) else None

    @staticmethod
    def _lan_ipv4s():
        ips = []
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(('8.8.8.8', 80))
                primary = s.getsockname()[0]
                if primary and not primary.startswith('127.'):
                    ips.append(primary)
        except Exception:
            pass
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                ip = info[4][0]
                if ip and not ip.startswith('127.') and not ip.startswith('169.254.') and ip not in ips:
                    ips.append(ip)
        except Exception:
            pass
        return ips

    @staticmethod
    def _sanitize_engine_log_line(line):
        txt = str(line or '').strip()
        txt = re.sub(r'\b(?:vless|vmess|trojan|ss|hy2|hysteria2?|hysteriya2?|socks5?)://\S+', '[URI]', txt, flags=re.I)
        txt = re.sub(r'\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b', '[UUID]', txt, flags=re.I)
        txt = re.sub(r'((?:password|auth|token|secret)\s*[=:]\s*)\S+', r'\1***', txt, flags=re.I)
        return txt[:220]

    @staticmethod
    def _collect_uplink_dns_cidrs():
        """Collect public IPv4 DNS servers of active physical Windows gateways so local bootstrap DNS avoids TUN loops."""
        if platform.system() != 'Windows':
            return []
        try:
            import winreg
        except ImportError:
            return []
        cidrs = []
        base = r'SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces'
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base, 0, winreg.KEY_READ) as root:
                count = winreg.QueryInfoKey(root)[0]
                for idx in range(count):
                    try:
                        subname = winreg.EnumKey(root, idx)
                        with winreg.OpenKey(root, subname, 0, winreg.KEY_READ) as iface:
                            def _read_val(name):
                                try:
                                    v, _t = winreg.QueryValueEx(iface, name)
                                    return v
                                except FileNotFoundError:
                                    return None
                            gws = []
                            for k in ('DefaultGateway', 'DhcpDefaultGateway'):
                                val = _read_val(k)
                                if isinstance(val, list):
                                    gws.extend(str(x).strip() for x in val if str(x).strip())
                                elif isinstance(val, str) and val.strip():
                                    gws.extend(x.strip() for x in re.split(r'[,\s]+', val) if x.strip())
                            gws = [g for g in gws if g and g != '0.0.0.0']
                            if not gws:
                                continue
                            ips = []
                            for k in ('IPAddress', 'DhcpIPAddress'):
                                val = _read_val(k)
                                if isinstance(val, list):
                                    ips.extend(str(x).strip() for x in val if str(x).strip())
                                elif isinstance(val, str) and val.strip():
                                    ips.extend(x.strip() for x in re.split(r'[,\s]+', val) if x.strip())
                            if any(ip.startswith('172.19.0.') for ip in ips):
                                continue
                            for k in ('NameServer', 'DhcpNameServer'):
                                raw_ns = _read_val(k)
                                if not raw_ns:
                                    continue
                                items = raw_ns if isinstance(raw_ns, list) else re.split(r'[,\s]+', str(raw_ns))
                                for tok in items:
                                    s = str(tok or '').strip()
                                    if not s:
                                        continue
                                    try:
                                        ip_obj = ipaddress.ip_address(s)
                                    except ValueError:
                                        continue
                                    if (
                                        ip_obj.version != 4
                                        or ip_obj.is_private
                                        or ip_obj.is_loopback
                                        or ip_obj.is_link_local
                                        or ip_obj.is_multicast
                                    ):
                                        continue
                                    c = f'{ip_obj}/32'
                                    if c not in cidrs:
                                        cidrs.append(c)
                    except OSError:
                        continue
        except OSError:
            return []
        return cidrs

    @staticmethod
    def _resolve_server_ips(node, xcfg=None):
        hosts = []
        if node and node.get('host'):
            hosts.append(node['host'])
        for h in happ_client._collect_xray_server_hosts(xcfg):
            if h not in hosts:
                hosts.append(h)
        cidrs = []
        for h in hosts:
            for c in happ_client._resolve_server_ips(h):
                if c not in cidrs:
                    cidrs.append(c)
        return cidrs

    def _prepare_tun_network_context(self, node, xcfg=None, include_uplink_dns=True):
        """Resolve VPN server IPs (with DoH fallback) and active uplink DNS IPs before starting TUN."""
        hosts = []
        if node and node.get('host'):
            hosts.append(str(node['host']).strip())
        for h in happ_client._collect_xray_server_hosts(xcfg):
            hs = str(h or '').strip()
            if hs and hs not in hosts:
                hosts.append(hs)
        excludes = []
        predefined_hosts = {}
        for h in hosts:
            sys_cidrs = happ_client._resolve_server_ips(h, doh_fallback=False)
            if sys_cidrs:
                for c in sys_cidrs:
                    if c not in excludes:
                        excludes.append(c)
                continue
            try:
                ipaddress.ip_address(h)
                continue
            except ValueError:
                pass
            doh_cidrs = happ_client._resolve_domain_doh(h)
            if doh_cidrs:
                predefined_hosts[h] = [c.split('/', 1)[0] for c in doh_cidrs]
                for c in doh_cidrs:
                    if c not in excludes:
                        excludes.append(c)
        if include_uplink_dns:
            for c in self._collect_uplink_dns_cidrs():
                if c not in excludes:
                    excludes.append(c)
        return excludes, predefined_hosts

    def _clear_stale_local_proxy(self, ports):
        """Clear a dangling 127.0.0.1:<port> WinINET proxy left over after a prior crash when switching to TUN."""
        if platform.system() != 'Windows' or self._sys_proxy_backup is not None:
            return False
        try:
            import winreg
        except ImportError:
            return False
        targets = {f'127.0.0.1:{int(p)}' for p in (ports or []) if int(p or 0) > 0}
        if not targets:
            return False
        key_path = r'Software\Microsoft\Windows\CurrentVersion\Internet Settings'
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
                try:
                    enabled, _ = winreg.QueryValueEx(key, 'ProxyEnable')
                    srv, _ = winreg.QueryValueEx(key, 'ProxyServer')
                except FileNotFoundError:
                    return False
                if int(enabled or 0) == 1 and str(srv or '').strip() in targets:
                    winreg.SetValueEx(key, 'ProxyEnable', 0, winreg.REG_DWORD, 0)
                    self._refresh_windows_wininet()
                    return True
        except Exception:
            pass
        return False

    def _refresh_windows_wininet(self):
        try:
            wininet = ctypes.windll.wininet
            wininet.InternetSetOptionW(0, 39, 0, 0)  # INTERNET_OPTION_SETTINGS_CHANGED
            wininet.InternetSetOptionW(0, 37, 0, 0)  # INTERNET_OPTION_REFRESH
        except Exception:
            pass

    def _enable_windows_proxy(self, http_port):
        if platform.system() != 'Windows':
            return False
        try:
            import winreg
        except ImportError:
            return False
        key_path = r'Software\Microsoft\Windows\CurrentVersion\Internet Settings'
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
                if self._sys_proxy_backup is None:
                    backup = {}
                    for val_name in ('ProxyEnable', 'ProxyServer', 'ProxyOverride'):
                        try:
                            val, reg_type = winreg.QueryValueEx(key, val_name)
                            backup[val_name] = (val, reg_type)
                        except FileNotFoundError:
                            backup[val_name] = None
                    self._sys_proxy_backup = backup
                winreg.SetValueEx(key, 'ProxyEnable', 0, winreg.REG_DWORD, 1)
                winreg.SetValueEx(key, 'ProxyServer', 0, winreg.REG_SZ, f'127.0.0.1:{int(http_port)}')
                winreg.SetValueEx(
                    key,
                    'ProxyOverride',
                    0,
                    winreg.REG_SZ,
                    '<local>;localhost;127.*;10.*;172.16.*;192.168.*',
                )
            self._refresh_windows_wininet()
            return True
        except Exception as exc:
            self._logger.warning('Failed to set Windows system proxy: %s', exc)
            return False

    def _restore_windows_proxy(self):
        backup = self._sys_proxy_backup
        if backup is None:
            return
        self._sys_proxy_backup = None
        if platform.system() != 'Windows':
            return
        try:
            import winreg
        except ImportError:
            return
        key_path = r'Software\Microsoft\Windows\CurrentVersion\Internet Settings'
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                for val_name, item in backup.items():
                    if item is None:
                        try:
                            winreg.DeleteValue(key, val_name)
                        except FileNotFoundError:
                            pass
                    else:
                        val, reg_type = item
                        winreg.SetValueEx(key, val_name, 0, reg_type, val)
            self._refresh_windows_wininet()
        except Exception as exc:
            self._logger.warning('Failed to restore Windows system proxy: %s', exc)

    def _happ_engines_info(self):
        xray = self._xray_exe()
        sb = self._singbox_exe()
        desktop = happ_client.find_happ_desktop_exe()
        geoip = os.path.isfile(os.path.join(os.path.dirname(xray), 'geoip.dat')) if xray else False
        geosite = os.path.isfile(os.path.join(os.path.dirname(xray), 'geosite.dat')) if xray else False
        return {
            'xray_ready': bool(xray),
            'xray_path': xray or '',
            'singbox_ready': bool(sb),
            'singbox_path': sb or '',
            'geo_ready': bool(geoip and geosite),
            'happ_desktop_installed': bool(desktop),
            'happ_desktop_path': desktop or '',
        }

    def happ_get_state(self):
        store = self._happ_store()
        data = store.summary()
        data['engines'] = self._happ_engines_info()
        data['lan_ips'] = self._lan_ipv4s()
        data['vpn_state'] = self.vpn_state
        data['vpn_profile'] = self.vpn_profile or ''
        data['system_proxy_active'] = self._sys_proxy_backup is not None
        return {'ok': True, **data}

    def happ_desktop_status(self):
        exe = happ_client.find_happ_desktop_exe()
        return {
            'ok': True,
            'installed': bool(exe),
            'path': exe or '',
            'download_url': happ_client.HAPP_DESKTOP_RELEASES_URL,
        }

    def happ_open_in_official(self, uri=''):
        if platform.system() != 'Windows':
            return {'error': 'Launching local Happ Desktop is available on Windows.'}
        exe = happ_client.find_happ_desktop_exe()
        target = str(uri or '').strip()
        allowed_schemes = ('happ://',) + tuple(sch + '://' for sch in happ_client.SUPPORTED_SCHEMES)
        if target and target.lower().startswith(allowed_schemes):
            try:
                if exe:
                    subprocess.Popen([exe, target], creationflags=self._creation_flags())
                    return {'ok': True, 'output': f'Sent link to installed Happ Desktop: {exe}'}
                os.startfile(target)
                return {'ok': True, 'output': 'Opened URI via Windows happ:// protocol handler.'}
            except Exception as exc:
                return {'error': str(exc)}
        if not exe:
            return {'error': 'Happ Desktop is not installed on this PC.', 'installed': False}
        try:
            subprocess.Popen([exe], creationflags=self._creation_flags())
            return {'ok': True, 'output': f'Launched Happ Desktop: {exe}'}
        except Exception as exc:
            return {'error': str(exc)}

    def happ_import(self, text, title=''):
        raw = str(text or '').strip()
        if not raw:
            return {'error': 'Paste a subscription URL, happ:// link, proxy URI(s), or Xray JSON.'}

        store = self._happ_store()
        try:
            res = store.import_input(raw, title=title)
        except Exception as exc:
            return {'error': str(exc)}

        if res.get('encrypted_happ'):
            exe = happ_client.find_happ_desktop_exe()
            return {
                'crypt_link': True,
                'happ_desktop_installed': bool(exe),
                'happ_desktop_path': exe or '',
                'raw_uri': res.get('uri', raw),
                'error': (
                    'Encrypted happ://crypt links use Happ Desktop private keys that NEON cannot decrypt directly. '
                    + ('Click "Open in Happ Desktop" to import it into your installed Happ client (and share its TUN adapter in NEON).'
                       if exe else 'Install official Happ Desktop to decrypt happ://crypt links, then share its TUN adapter via NEON Hotspot/Ethernet.')
                ),
            }

        state = self.happ_get_state()
        if res.get('kind') == 'routing':
            state['routing_imported'] = res.get('profile')
        else:
            sub = store.get_sub(res.get('subscription_id'))
            state['subscription'] = sub
        return state

    def happ_update_subscription(self, sub_id=None):
        store = self._happ_store()
        try:
            updated = store.update_subscription(sub_id)
        except Exception as exc:
            return {'error': str(exc)}
        res = self.happ_get_state()
        res['updated_count'] = len(updated)
        res['updated'] = updated
        return res

    def happ_delete_subscription(self, sub_id):
        store = self._happ_store()
        if not store.delete_subscription(sub_id):
            return {'error': 'Subscription not found.'}
        return self.happ_get_state()

    def happ_delete_node(self, sub_id, node_id):
        store = self._happ_store()
        if not store.delete_node(sub_id, node_id):
            return {'error': 'Node not found.'}
        return self.happ_get_state()

    def happ_select_node(self, sub_id, node_id):
        store = self._happ_store()
        try:
            store.select_node(sub_id, node_id)
        except ValueError as exc:
            return {'error': str(exc)}
        return self.happ_get_state()

    def happ_ping_nodes(self, sub_id=None):
        store = self._happ_store()
        latencies = store.ping_subscription(sub_id)
        if not latencies:
            return {'error': 'No nodes in this subscription to test.'}
        state = self.happ_get_state()
        state['latencies'] = latencies
        return state

    def happ_select_fastest(self, sub_id=None):
        store = self._happ_store()
        try:
            best = store.select_fastest_node(sub_id)
        except ValueError as exc:
            return {'error': str(exc)}
        state = self.happ_get_state()
        state['fastest_node'] = best
        return state

    def happ_update_settings(self, patch):
        store = self._happ_store()
        saved = store.update_settings(patch or {})
        state = self.happ_get_state()
        state['settings'] = saved
        return state

    def happ_connect(self, sub_id=None, node_id=None):
        if platform.system() != 'Windows':
            return {'error': 'Built-in Xray/sing-box proxy & tunnel engine is available in the Windows build.'}
        with self._vpn_control:
            store = self._happ_store()
            sub, node = store.get_active_node(sub_id, node_id)
            if not node:
                return {'error': 'Import a subscription or proxy link and select a node first.'}
            if sub_id or node_id:
                try:
                    store.select_node(sub['id'], node['id'])
                except ValueError as exc:
                    return {'error': str(exc)}

            active_main = self.openvpn_process and self.openvpn_process.poll() is None
            active_aux = self._vpn_aux_process and self._vpn_aux_process.poll() is None
            if active_main or active_aux:
                prof = str(self.vpn_profile or '')
                if prof.startswith('Happ:') or prof == 'VLESS':
                    self._disconnect_vpn()
                else:
                    return {'error': 'Disconnect the active .ovpn Conf session first.'}

            xray_exe = self._xray_exe()
            sb_exe = self._singbox_exe()
            settings = dict(store.data['settings'])
            routing_profile = store.active_routing_profile()
            mode = str(settings.get('mode') or 'tun').lower()
            try:
                plan = happ_client.choose_engine_plan(node, settings, bool(xray_exe), bool(sb_exe))
            except ValueError as exc:
                return {'error': str(exc)}

            display = f"Happ: {node.get('name', 'Node')}"
            asset_dir = os.path.dirname(xray_exe or sb_exe or '.')
            socks_port = int(settings.get('socks_port') or 10808)
            http_port = int(settings.get('http_port') or 10809)
            sys_proxy_want = bool(settings.get('system_proxy', True))
            fallback_notes = []
            for exe_name, old_pid in self._cleanup_orphaned_neon_tunnels():
                fallback_notes.append(f'[!] Cleaned leftover NEON child {exe_name} (PID {old_pid}) from an earlier session.')

            if mode == 'tun':
                if self._clear_stale_local_proxy((http_port, socks_port, 10808, 10809)):
                    fallback_notes.append(f'[NEON] Cleared stale local system proxy (127.0.0.1:{http_port}).')

            if plan == 'xray_proxy':
                try:
                    xcfg = happ_client.build_xray_config(
                        node,
                        socks_port=socks_port,
                        http_port=http_port,
                        settings=settings,
                        routing_profile=routing_profile,
                        asset_dir=asset_dir,
                    )
                except ValueError as exc:
                    return {'error': str(exc)}
                proc = None
                try:
                    proc = subprocess.Popen(
                        [xray_exe, 'run', '-format', 'json', '-c', 'stdin:'],
                        cwd=asset_dir,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        encoding='utf-8',
                        errors='replace',
                        creationflags=self._creation_flags(),
                    )
                    proc.stdin.write(json.dumps(xcfg))
                    proc.stdin.close()
                except OSError as exc:
                    if proc is not None:
                        self._terminate_proc(proc)
                    proc = None
                    if sb_exe and happ_client.can_singbox_run(node):
                        fallback_notes.append(f'[NEON] Xray-core failed to start ({exc}); using sing-box proxy.')
                        plan = 'singbox_proxy'
                    else:
                        return {'error': f'Cannot start Xray-core: {exc}'}

                if proc is not None:
                    time.sleep(0.2)
                    if proc.poll() is not None:
                        out_err = ''
                        try:
                            out_err = (proc.stdout.read() or '').strip()
                        except Exception:
                            pass
                        if sb_exe and happ_client.can_singbox_run(node):
                            fallback_notes.append('[NEON] Xray-core exited immediately; using sing-box proxy fallback.')
                            plan = 'singbox_proxy'
                            proc = None
                        else:
                            return {'error': f'Xray-core exited immediately: {out_err[-300:] or proc.returncode}'}

                if plan == 'xray_proxy':
                    listen_ip = '0.0.0.0' if settings.get('allow_lan') else '127.0.0.1'
                    with self.vpn_lock:
                        self.openvpn_process = proc
                        self._vpn_aux_process = None
                        self._vpn_stop_requested = False
                        self._mgmt_port = None
                        self.vpn_profile = display
                        self.vpn_adapter_name = self.vpn_adapter_guid = self.vpn_ifindex = None
                        self.vpn_state = 'CONNECTING'
                        self.vpn_logs = fallback_notes + [
                            f'[NEON] Starting Xray-core proxy ({node.get("name", "")}) on {listen_ip}:{http_port}/{socks_port}.'
                        ]
                    if sys_proxy_want:
                        self._enable_windows_proxy(http_port)
                    self._record_runtime_pids([('xray.exe', proc.pid)])
                    threading.Thread(target=self._read_proxy_log, args=(proc, False, 'Xray'), daemon=True).start()
                    return {'ok': True, 'plan': plan, 'http_port': http_port, 'socks_port': socks_port, 'output': f'Starting {display} (Proxy).'}

            if plan == 'xray_with_singbox_tun':
                xray_socks = self._find_free_port()
                try:
                    xcfg = happ_client.build_xray_config(
                        node,
                        socks_port=xray_socks,
                        http_port=0,
                        settings={**settings, 'allow_lan': False},
                        routing_profile=routing_profile,
                        asset_dir=asset_dir,
                    )
                except ValueError as exc:
                    return {'error': str(exc)}
                excludes, predefined_hosts = self._prepare_tun_network_context(node, xcfg=xcfg, include_uplink_dns=True)
                xproc = None
                try:
                    xproc = subprocess.Popen(
                        [xray_exe, 'run', '-format', 'json', '-c', 'stdin:'],
                        cwd=asset_dir,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        encoding='utf-8',
                        errors='replace',
                        creationflags=self._creation_flags(),
                    )
                    xproc.stdin.write(json.dumps(xcfg))
                    xproc.stdin.close()
                except OSError as exc:
                    if xproc is not None:
                        self._terminate_proc(xproc)
                    xproc = None
                    if happ_client.can_singbox_run(node):
                        fallback_notes.append(f'[NEON] Xray-core failed to start ({exc}); switching to sing-box TUN.')
                        plan = 'singbox_tun'
                    else:
                        return {'error': f'Cannot start Xray-core: {exc}'}

                if xproc is not None:
                    time.sleep(0.25)
                    if xproc.poll() is not None:
                        out_err = ''
                        try:
                            out_err = (xproc.stdout.read() or '').strip()
                        except Exception:
                            pass
                        if happ_client.can_singbox_run(node):
                            fallback_notes.append('[NEON] Xray-core exited immediately; switching to sing-box TUN.')
                            plan = 'singbox_tun'
                            xproc = None
                        else:
                            return {'error': f'Xray-core exited immediately: {out_err[-300:] or xproc.returncode}'}

                if plan == 'xray_with_singbox_tun':
                    try:
                        scfg = happ_client.build_singbox_config(
                            node=None,
                            mode=mode,
                            upstream_socks_port=xray_socks,
                            extra_excludes=excludes,
                            socks_port=socks_port,
                            http_port=http_port,
                            settings=settings,
                            routing_profile=routing_profile,
                            predefined_hosts=predefined_hosts,
                        )
                    except ValueError as exc:
                        self._terminate_proc(xproc)
                        return {'error': str(exc)}
                    sb_proc = None
                    try:
                        sb_proc = subprocess.Popen(
                            [sb_exe, 'run', '-c', 'stdin'],
                            cwd=os.path.dirname(sb_exe),
                            stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            encoding='utf-8',
                            errors='replace',
                            creationflags=self._creation_flags(),
                        )
                        sb_proc.stdin.write(json.dumps(scfg))
                        sb_proc.stdin.close()
                    except OSError as exc:
                        self._terminate_proc(xproc)
                        if sb_proc is not None:
                            self._terminate_proc(sb_proc)
                        return {'error': f'Cannot start sing-box TUN engine: {exc}'}

                    tun_in = next((i for i in scfg.get('inbounds', []) if i.get('type') == 'tun'), {})
                    with self.vpn_lock:
                        self._vpn_aux_process = xproc
                        self.openvpn_process = sb_proc
                        self._vpn_stop_requested = False
                        self._mgmt_port = None
                        self.vpn_profile = display
                        self.vpn_adapter_name = self.vpn_adapter_guid = self.vpn_ifindex = None
                        self.vpn_state = 'CONNECTING'
                        self.vpn_logs = fallback_notes + [
                            f'[NEON] Starting Xray-core + sing-box TUN ({node.get("name", "")}, stack={tun_in.get("stack", "gvisor")}, mtu={tun_in.get("mtu", 1500)}, excludes={len(excludes)}).'
                        ]
                    if mode == 'mixed' and sys_proxy_want:
                        self._enable_windows_proxy(http_port)
                    self._record_runtime_pids([('xray.exe', xproc.pid), ('sing-box.exe', sb_proc.pid)])
                    threading.Thread(target=self._read_proxy_log, args=(xproc, True, 'Xray'), daemon=True).start()
                    threading.Thread(target=self._read_openvpn_log, args=(sb_proc, True, display), daemon=True).start()
                    return {'ok': True, 'plan': plan, 'output': f'Starting {display} (Xray + TUN).'}

            # singbox_tun or singbox_proxy (including fallback)
            try:
                sb_mode = 'proxy' if plan == 'singbox_proxy' else mode
                excludes, predefined_hosts = self._prepare_tun_network_context(
                    node,
                    include_uplink_dns=(sb_mode != 'proxy'),
                )
                scfg = happ_client.build_singbox_config(
                    node=node,
                    mode=sb_mode,
                    extra_excludes=excludes if sb_mode != 'proxy' else None,
                    socks_port=socks_port,
                    http_port=http_port,
                    settings=settings,
                    routing_profile=routing_profile,
                    predefined_hosts=predefined_hosts,
                )
            except ValueError as exc:
                return {'error': str(exc)}
            sb_proc = None
            try:
                sb_proc = subprocess.Popen(
                    [sb_exe, 'run', '-c', 'stdin'],
                    cwd=os.path.dirname(sb_exe),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    encoding='utf-8',
                    errors='replace',
                    creationflags=self._creation_flags(),
                )
                sb_proc.stdin.write(json.dumps(scfg))
                sb_proc.stdin.close()
            except OSError as exc:
                if sb_proc is not None:
                    self._terminate_proc(sb_proc)
                return {'error': f'Cannot start sing-box engine: {exc}'}

            tun_in = next((i for i in scfg.get('inbounds', []) if i.get('type') == 'tun'), {})
            with self.vpn_lock:
                self.openvpn_process = sb_proc
                self._vpn_aux_process = None
                self._vpn_stop_requested = False
                self._mgmt_port = None
                self.vpn_profile = display
                self.vpn_adapter_name = self.vpn_adapter_guid = self.vpn_ifindex = None
                self.vpn_state = 'CONNECTING'
                if sb_mode == 'proxy':
                    start_msg = f'[NEON] Starting sing-box proxy ({node.get("name", "")}) on {http_port}/{socks_port}.'
                else:
                    start_msg = (
                        f'[NEON] Starting sing-box ({sb_mode}) for {node.get("name", "")} '
                        f'(stack={tun_in.get("stack", "gvisor")}, mtu={tun_in.get("mtu", 1500)}, excludes={len(excludes)}).'
                    )
                self.vpn_logs = fallback_notes + [start_msg]
            if sb_mode in ('proxy', 'mixed') and sys_proxy_want:
                self._enable_windows_proxy(http_port)
            self._record_runtime_pids([('sing-box.exe', sb_proc.pid)])
            threading.Thread(
                target=self._read_openvpn_log,
                args=(sb_proc, True, display, sb_mode != 'proxy'),
                daemon=True,
            ).start()
            return {'ok': True, 'plan': plan, 'output': f'Starting {display} ({sb_mode}).'}

    @staticmethod
    def _classify_adapter(adapter):
        name = str(adapter.get('name', '') or '')
        device = str(adapter.get('device', '') or '')
        phys_media = str(adapter.get('phys_media', '') or '').lower()
        ndis_medium = adapter.get('ndis_medium')
        virtual_flag = adapter.get('virtual')
        hardware_flag = adapter.get('hardware')
        netcon_media = adapter.get('netcon_media')
        has_vpn_route = bool(adapter.get('has_vpn_route'))
        has_default_gw = bool(adapter.get('has_default_gw'))
        label = (name + ' ' + device).lower()

        vpn_keys = (
            'openvpn', 'tap-windows', 'tap-win32', 'tap-win64', 'tap0901',
            'wintun', 'ovpn-dco', 'data channel offload',
            'wireguard', 'zerotier', 'tailscale', 'nordlynx', 'amnezia',
            'neon-vless', 'sing-box', 'singbox', 'happ', 'xray', 'tun2proxy',
        )
        if any(k in label for k in vpn_keys) or re.search(r'\bdco\b', label) or netcon_media == 5:
            return 'vpn'
        if has_vpn_route and not has_default_gw:
            return 'vpn'

        hotspot_keys = (
            'microsoft hosted network', 'wi-fi direct virtual adapter',
            'hosted network', 'wi-fi direct',
            'размещенной сети', 'размещённой сети',
            'local area connection*', 'подключение по локальной сети*',
        )
        if any(k in label for k in hotspot_keys):
            return 'hotspot'

        virtual_keys = (
            'vmware', 'virtualbox', 'vbox', 'hyper-v', 'vethernet',
            'loopback', 'bluetooth', 'npcap', 'hamachi', 'radmin',
            'teredo', 'isatap', 'wan miniport', '6to4', 'ip-https',
            'virtual switch', 'host-only', 'bridge miniport', 'km-test',
        )
        if any(k in label for k in virtual_keys) or virtual_flag is True:
            return 'virtual'

        wifi_keys = (
            'wi-fi', 'wifi', 'wireless', 'wlan', 'беспроводн', '802.11',
            'broadcom 802', 'bcm43', 'centrino', 'qualcomm atheros',
        )
        if (
            ndis_medium in (1, 8, 9)
            or '802.11' in phys_media
            or 'wireless' in phys_media
            or any(k in label for k in wifi_keys)
        ):
            return 'wifi'

        eth_keys = (
            'ethernet', 'gigabit', 'gbe', 'fast ethernet',
            'realtek pcie', 'realtek usb', 'realtek gaming',
            'intel(r) i2', 'intel(r) ethernet', 'intel(r) 825',
            'killer e', 'asix', 'ax88', 'rtl81', 'usb lan', 'usb to ethernet',
            'broadcom netlink', 'broadcom netxtreme', 'marvell', 'aquantia',
            'local area connection', 'подключение по локальной сети',
        )
        if (
            ndis_medium == 14
            or ('802.3' in phys_media and hardware_flag is not False)
            or any(k in label for k in eth_keys)
        ):
            return 'ethernet'
        if hardware_flag is True and netcon_media == 3 and not phys_media:
            return 'ethernet'
        return 'other'

    def _is_matching_vpn_adapter(self, adapter):
        name = str(adapter.get('name', '') or '')
        guid = str(adapter.get('guid', '') or '').upper()
        if_idx = adapter.get('if_index')
        if self.vpn_adapter_name and name and name == self.vpn_adapter_name:
            return True
        if self.vpn_adapter_guid and guid and guid == self.vpn_adapter_guid:
            return True
        if self.vpn_ifindex is not None and if_idx is not None and int(if_idx) == int(self.vpn_ifindex):
            return True
        return False

    def network_connections(self):
        if platform.system() != 'Windows':
            return {'adapters': [], 'error': 'Available in the Windows build.'}
        script = (
            "$netInfo=@{}; "
            "try{"
            "Get-NetAdapter -IncludeHidden -ErrorAction SilentlyContinue | ForEach-Object {"
            "$g=[string]$_.InterfaceGuid; if($g){$g=$g.Trim().ToUpperInvariant()}; "
            "$nm=$null; try{$nm=[int]$_.NdisPhysicalMedium}catch{}; "
            "$netInfo[$g]=@{phys=[string]$_.PhysicalMediaType;ndis=$nm;hw=[bool]$_.HardwareInterface;virt=[bool]$_.Virtual;ifidx=[int]$_.ifIndex;drv=[string]$_.DriverDescription}"
            "}"
            "}catch{}; "
            "$ipMap=@{}; "
            "try{"
            "Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object {$_.IPAddress -notlike '169.254.*' -and $_.IPAddress -ne '127.0.0.1'} | ForEach-Object {"
            "if(-not $ipMap.ContainsKey([int]$_.InterfaceIndex)){$ipMap[[int]$_.InterfaceIndex]=[string]$_.IPAddress}"
            "}"
            "}catch{}; "
            "$dnsMap=@{}; "
            "try{"
            "Get-DnsClientServerAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | ForEach-Object {"
            "$dnsMap[[int]$_.InterfaceIndex]=@($_.ServerAddresses)"
            "}"
            "}catch{}; "
            "$gwMap=@{}; $vpnRtMap=@{}; "
            "try{"
            "Get-NetRoute -AddressFamily IPv4 -ErrorAction SilentlyContinue | ForEach-Object {"
            "$idx=[int]$_.ifIndex; "
            "if($_.DestinationPrefix -eq '0.0.0.0/1' -or $_.DestinationPrefix -eq '128.0.0.0/1'){ $vpnRtMap[$idx]=$true } "
            "elseif($_.DestinationPrefix -eq '0.0.0.0/0'){"
            "if($_.NextHop -and $_.NextHop -ne '0.0.0.0'){ if(-not $gwMap.ContainsKey($idx)){$gwMap[$idx]=[string]$_.NextHop} } "
            "else { $vpnRtMap[$idx]=$true }"
            "}"
            "}"
            "}catch{}; "
            "$m=New-Object -ComObject HNetCfg.HNetShare; $a=@(); "
            "foreach($c in $m.EnumEveryConnection){"
            "$p=$m.NetConnectionProps.Invoke($c);"
            "$q=$m.INetSharingConfigurationForINetConnection.Invoke($c);"
            "$st=$null; if($q.SharingEnabled){$st=[int]$q.SharingConnectionType};"
            "$g=[string]$p.Guid; if($g){$g=$g.Trim().ToUpperInvariant()};"
            "$ni=$netInfo[$g];"
            "$idx=$(if($ni){[int]$ni.ifidx}else{$null});"
            "$ip=''; if($idx -ne $null -and $ipMap.ContainsKey($idx)){$ip=$ipMap[$idx]};"
            "$dns=@(); if($idx -ne $null -and $dnsMap.ContainsKey($idx)){$dns=$dnsMap[$idx]};"
            "$gw=''; if($idx -ne $null -and $gwMap.ContainsKey($idx)){$gw=$gwMap[$idx]};"
            "$hasGw=($gw -ne '');"
            "$hasVpnRt=($idx -ne $null -and $vpnRtMap.ContainsKey($idx));"
            "$devStr=[string]$p.DeviceName; if(-not $devStr -and $ni -and $ni.drv){$devStr=$ni.drv};"
            "$a+=@{name=$p.Name;device=$devStr;shared=[bool]$q.SharingEnabled;sharing_type=$st;status=[int]$p.Status;"
            "netcon_media=[int]$p.MediaType;guid=$g;if_index=$idx;"
            "phys_media=$(if($ni){$ni.phys}else{''});ndis_medium=$(if($ni){$ni.ndis}else{$null});"
            "hardware=$(if($ni){$ni.hw}else{$null});virtual=$(if($ni){$ni.virt}else{$null});"
            "ipv4=$ip;dns_servers=$dns;default_gw=$gw;has_default_gw=$hasGw;has_vpn_route=$hasVpnRt}"
            "}; "
            "$j=ConvertTo-Json -InputObject @($a) -Compress; "
            "[Console]::WriteLine([Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($j)))"
        )
        try:
            raw = self._powershell(script)
            decoded = base64.b64decode(raw.strip()).decode('utf-16le') if raw else '[]'
            data = json.loads(decoded) if decoded else []
            if isinstance(data, dict):
                data = [data]
            for item in data:
                if isinstance(item, dict):
                    if self._is_matching_vpn_adapter(item):
                        item['category'] = 'vpn'
                        item['vpn_matched_log'] = True
                    else:
                        item['category'] = self._classify_adapter(item)
            return {'adapters': data}
        except Exception as exc:
            return {'adapters': [], 'error': str(exc)}

    def dns_presets(self):
        return {
            'presets': [
                {'id': k, 'label_en': v['label_en'], 'label_ru': v['label_ru'], 'servers': list(v['servers'])}
                for k, v in DNS_PRESETS.items()
            ],
            'current': self._get_dns_config_from_settings(),
        }

    @staticmethod
    def _validate_ipv4_dns(addr):
        txt = str(addr or '').strip()
        if not txt:
            return ''
        try:
            ip = ipaddress.IPv4Address(txt)
        except Exception as exc:
            raise ValueError(f'Invalid IPv4 DNS address "{txt}": {exc}')
        if ip.is_unspecified or ip.is_loopback or ip.is_multicast or ip.is_link_local or int(ip) >= 0xE0000000:
            raise ValueError(f'DNS address "{txt}" cannot be used for client routing (reserved/loopback/multicast).')
        return str(ip)

    def validate_dns_config(self, dns_mode='auto', dns_primary='', dns_secondary='', apply_uplink=False):
        mode = str(dns_mode or 'auto').strip().lower()
        p_raw = str(dns_primary or '').strip()
        s_raw = str(dns_secondary or '').strip()
        uplink = bool(apply_uplink)

        if mode not in DNS_PRESETS:
            if p_raw:
                mode = 'custom'
            else:
                return {'ok': False, 'error': f'Unknown DNS mode: {dns_mode}'}

        if mode == 'auto':
            return {
                'ok': True,
                'mode': 'auto',
                'primary': '',
                'secondary': '',
                'servers': [],
                'apply_uplink': False,
            }

        preset_servers = DNS_PRESETS[mode]['servers']
        if preset_servers:
            if not p_raw and not s_raw:
                p_raw = preset_servers[0]
                s_raw = preset_servers[1] if len(preset_servers) > 1 else ''
            else:
                # If caller supplied addresses differing from preset, auto-promote to custom.
                exp_p = preset_servers[0]
                exp_s = preset_servers[1] if len(preset_servers) > 1 else ''
                if p_raw != exp_p or s_raw != exp_s:
                    mode = 'custom'

        if mode == 'custom' and not p_raw:
            return {'ok': False, 'error': 'Enter Primary DNS IPv4 address (for example 1.1.1.1 or 8.8.8.8).'}

        try:
            p = self._validate_ipv4_dns(p_raw)
            s = self._validate_ipv4_dns(s_raw)
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}

        if not p and s:
            p, s = s, ''
        if s and s == p:
            s = ''
        servers = [x for x in (p, s) if x]
        return {
            'ok': True,
            'mode': mode,
            'primary': p,
            'secondary': s,
            'servers': servers,
            'apply_uplink': uplink,
        }

    def _get_dns_config_from_settings(self):
        st = self.load_settings()
        res = self.validate_dns_config(
            st.get('dns_mode', 'auto'),
            st.get('dns_primary', ''),
            st.get('dns_secondary', ''),
            st.get('dns_apply_uplink', False),
        )
        if res.get('ok'):
            return res
        return {
            'ok': True,
            'mode': 'auto',
            'primary': '',
            'secondary': '',
            'servers': [],
            'apply_uplink': False,
        }

    def _set_adapter_ipv4_dns(self, adapter_name, servers):
        if platform.system() != 'Windows':
            return {'ok': False, 'error': 'DNS configuration is Windows-only.'}
        if not adapter_name:
            return {'ok': False, 'error': 'Adapter name is required.'}
        clean_servers = []
        for s in (servers or []):
            v = self._validate_ipv4_dns(s)
            if v and v not in clean_servers:
                clean_servers.append(v)

        payload = base64.b64encode(
            json.dumps({'name': str(adapter_name), 'servers': clean_servers}).encode('utf-8')
        ).decode('ascii')
        script = (
            f"$d=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{payload}'))|ConvertFrom-Json; "
            "$ad=Get-NetAdapter -IncludeHidden -ErrorAction SilentlyContinue | Where-Object { $_.Name -eq $d.name } | Select-Object -First 1; "
            "$idx=$null; $guid=''; if($ad){ $idx=[int]$ad.ifIndex; $guid=[string]$ad.InterfaceGuid }; "
            "$wasStatic=$false; $prevStatic=@(); "
            "if($guid){"
            "if(-not $guid.StartsWith('{')){$guid='{'+$guid+'}'}; "
            "$reg='HKLM:\\SYSTEM\\CurrentControlSet\\Services\\Tcpip\\Parameters\\Interfaces\\' + $guid; "
            "try{ "
            "$ns=(Get-ItemProperty -Path $reg -Name NameServer -ErrorAction SilentlyContinue).NameServer; "
            "if($ns){ $wasStatic=$true; $prevStatic=@($ns -split '[,\\s]+' | Where-Object { $_ }) } "
            "}catch{}"
            "}; "
            "$prev=@(); "
            "if($idx -ne $null){"
            "try{ $c=Get-DnsClientServerAddress -InterfaceIndex $idx -AddressFamily IPv4 -ErrorAction SilentlyContinue; "
            "if($c -and $c.ServerAddresses){ $prev=@($c.ServerAddresses) } }catch{}"
            "}; "
            "$srv=@($d.servers | Where-Object { $_ }); "
            "if($srv.Count -gt 0){"
            "$done=$false; "
            "if($idx -ne $null){ try{ Set-DnsClientServerAddress -InterfaceIndex $idx -ServerAddresses $srv -ErrorAction Stop; $done=$true }catch{} }; "
            "if(-not $done){ "
            "$r1=& netsh interface ipv4 set dnsservers name=\"$($d.name)\" source=static address=\"$($srv[0])\" register=primary 2>&1; "
            "if($LASTEXITCODE -ne 0){ [Console]::WriteLine('NEON_ERROR: Failed to set DNS on ' + $d.name + ': ' + ($r1 -join ' ')); exit 2 }; "
            "if($srv.Count -gt 1){ "
            "$r2=& netsh interface ipv4 add dnsservers name=\"$($d.name)\" address=\"$($srv[1])\" index=2 2>&1; "
            "if($LASTEXITCODE -ne 0){ [Console]::WriteLine('NEON_ERROR: Failed to add secondary DNS on ' + $d.name + ': ' + ($r2 -join ' ')); exit 2 } "
            "} "
            "}"
            "} else {"
            "$done=$false; "
            "if($idx -ne $null){ try{ Set-DnsClientServerAddress -InterfaceIndex $idx -ResetServerAddresses -ErrorAction Stop; $done=$true }catch{} }; "
            "if(-not $done){ "
            "$r0=& netsh interface ipv4 set dnsservers name=\"$($d.name)\" source=dhcp 2>&1; "
            "if($LASTEXITCODE -ne 0){ [Console]::WriteLine('NEON_ERROR: Failed to reset DNS on ' + $d.name + ': ' + ($r0 -join ' ')); exit 2 } "
            "}"
            "}; "
            "try{ Clear-DnsClientCache -ErrorAction Stop }catch{ try{ & ipconfig /flushdns | Out-Null }catch{} }; "
            "$after=@(); "
            "if($idx -ne $null){"
            "try{ $c2=Get-DnsClientServerAddress -InterfaceIndex $idx -AddressFamily IPv4 -ErrorAction SilentlyContinue; "
            "if($c2 -and $c2.ServerAddresses){ $after=@($c2.ServerAddresses) } }catch{}"
            "}; "
            "$res=@{adapter=$d.name;was_static=$wasStatic;prev_static=$prevStatic;previous=$prev;current=$after}; "
            "$j=ConvertTo-Json -InputObject $res -Compress; "
            "[Console]::WriteLine([Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($j)))"
        )
        raw = self._powershell(script, timeout=20)
        decoded = base64.b64decode(raw.strip()).decode('utf-16le') if raw else '{}'
        data = json.loads(decoded) if decoded else {}
        return {
            'ok': True,
            'adapter': data.get('adapter', adapter_name),
            'was_static': bool(data.get('was_static')),
            'prev_static': list(data.get('prev_static') or []),
            'previous': list(data.get('previous') or []),
            'current': list(data.get('current') or clean_servers),
        }

    def _restore_uplink_dns_backups(self):
        notes = []
        if platform.system() != 'Windows' or not self._uplink_dns_backups:
            self._uplink_dns_backups.clear()
            return notes
        for name, prev_servers in list(self._uplink_dns_backups.items()):
            try:
                res = self._set_adapter_ipv4_dns(name, prev_servers or [])
                if prev_servers:
                    notes.append(f'[+] Restored Uplink DNS on "{name}" -> {", ".join(prev_servers)}')
                else:
                    notes.append(f'[+] Restored Uplink DNS on "{name}" -> Auto (DHCP)')
                self._logger.info('Restored uplink DNS on %s: %s', name, res.get('current'))
            except Exception as exc:
                notes.append(f'[!] Failed to restore Uplink DNS on "{name}": {exc}')
                self._logger.warning('Failed to restore uplink DNS on %s: %s', name, exc)
            finally:
                self._uplink_dns_backups.pop(name, None)
        return notes

    def _apply_configured_dns_for_sharing(self, public_name, adapters=None):
        cfg = self._get_dns_config_from_settings()
        servers = cfg.get('servers') or []
        apply_uplink = bool(cfg.get('apply_uplink'))
        notes = []

        if not servers:
            if self._uplink_dns_backups:
                notes.extend(self._restore_uplink_dns_backups())
            return notes

        if platform.system() != 'Windows':
            return notes

        if public_name:
            try:
                res = self._set_adapter_ipv4_dns(public_name, servers)
                actual = ', '.join(res.get('current') or servers)
                notes.append(f'[+] Sharing DNS ({cfg["mode"]}): {actual} applied on "{public_name}"')
                self._logger.info('Applied sharing DNS (%s) on %s: %s', cfg['mode'], public_name, actual)
            except Exception as exc:
                notes.append(f'[!] Could not set DNS on "{public_name}": {exc}')
                self._logger.warning('Failed setting DNS on %s: %s', public_name, exc)

        if apply_uplink:
            ad_list = list(adapters or [])
            if not ad_list:
                try:
                    ad_list = self.network_connections().get('adapters', [])
                except Exception:
                    ad_list = []
            uplinks = [
                a for a in ad_list
                if a.get('name') and a.get('name') != public_name
                and a.get('has_default_gw')
                and (a.get('category') or self._classify_adapter(a)) in ('wifi', 'ethernet', 'other')
            ]
            for u in uplinks:
                uname = u.get('name')
                try:
                    res = self._set_adapter_ipv4_dns(uname, servers)
                    if uname not in self._uplink_dns_backups:
                        self._uplink_dns_backups[uname] = (res.get('prev_static') or []) if res.get('was_static') else None
                    notes.append(f'[+] Uplink DNS ({cfg["mode"]}): {", ".join(servers)} applied on "{uname}" (auto-restore enabled)')
                except Exception as exc:
                    notes.append(f'[!] Could not set Uplink DNS on "{uname}": {exc}')
        elif self._uplink_dns_backups:
            notes.extend(self._restore_uplink_dns_backups())

        return notes

    def _apply_dns_after_vpn_connect(self):
        time.sleep(0.55)
        try:
            cfg = self._get_dns_config_from_settings()
            servers = cfg.get('servers') or []
            if not servers or platform.system() != 'Windows':
                return
            with self.vpn_lock:
                if self.vpn_state != 'CONNECTED':
                    return
            adapters = self.network_connections().get('adapters', [])
            pub = self._select_vpn_public_adapter(adapters)
            if not pub:
                return
            notes = self._apply_configured_dns_for_sharing(pub.get('name'), adapters=adapters)
            if notes:
                with self.vpn_lock:
                    self.vpn_logs.extend(notes)
        except Exception as exc:
            self._logger.warning('Post-connect DNS apply warning: %s', exc)

    def get_sharing_dns(self):
        cfg = self._get_dns_config_from_settings()
        vpn_adapter = ''
        vpn_dns = []
        uplinks = []
        if platform.system() == 'Windows':
            try:
                adapters = self.network_connections().get('adapters', [])
                pub = None
                if self.app_shared_pair and self.app_shared_pair[0]:
                    pub = next((a for a in adapters if a.get('name') == self.app_shared_pair[0]), None)
                if not pub:
                    pub = self._select_vpn_public_adapter(adapters)
                if pub:
                    vpn_adapter = str(pub.get('name', ''))
                    vpn_dns = list(pub.get('dns_servers') or [])
                for a in adapters:
                    if a.get('has_default_gw') and (a.get('category') or self._classify_adapter(a)) in ('wifi', 'ethernet', 'other'):
                        uplinks.append({'name': a.get('name'), 'dns_servers': list(a.get('dns_servers') or [])})
            except Exception:
                pass
        return {
            'ok': True,
            'dns_mode': cfg['mode'],
            'dns_primary': cfg['primary'],
            'dns_secondary': cfg['secondary'],
            'servers': cfg['servers'],
            'apply_uplink': cfg['apply_uplink'],
            'vpn_adapter': vpn_adapter,
            'vpn_dns': vpn_dns,
            'uplinks': uplinks,
        }

    def apply_sharing_dns(self, dns_mode='auto', dns_primary='', dns_secondary='', apply_uplink=False, target_adapter=None, reapply_ics=True):
        cfg = self.validate_dns_config(dns_mode, dns_primary, dns_secondary, apply_uplink)
        if not cfg.get('ok'):
            return {'ok': False, 'error': cfg.get('error', 'Invalid DNS configuration.')}

        self.save_settings({
            'dns_mode': cfg['mode'],
            'dns_primary': cfg['primary'],
            'dns_secondary': cfg['secondary'],
            'dns_apply_uplink': cfg['apply_uplink'],
        })

        servers = cfg['servers']
        mode_desc = 'Auto (from Conf / DHCP)' if not servers else f"{cfg['mode']}: {', '.join(servers)}"

        if platform.system() != 'Windows':
            return {
                'ok': True,
                'saved_only': True,
                'mode': cfg['mode'],
                'primary': cfg['primary'],
                'secondary': cfg['secondary'],
                'dns_mode': cfg['mode'],
                'dns_primary': cfg['primary'],
                'dns_secondary': cfg['secondary'],
                'servers': servers,
                'apply_uplink': cfg['apply_uplink'],
                'applied_adapters': [],
                'output': f'[+] DNS profile saved ({mode_desc}). Applies on Windows Conf connect & sharing.',
            }

        adapters_res = self.network_connections()
        adapters = adapters_res.get('adapters', [])
        explicit = str(target_adapter or '').strip()
        pub_name = explicit or (self.app_shared_pair[0] if self.app_shared_pair else '')
        if not pub_name:
            pub_adapter = self._select_vpn_public_adapter(adapters)
            pub_name = pub_adapter.get('name') if pub_adapter else ''

        lines = []
        applied = []

        if pub_name:
            try:
                res = self._set_adapter_ipv4_dns(pub_name, servers)
                applied.append(pub_name)
                if servers:
                    lines.append(f'[+] DNS ({cfg["mode"]}) set to {", ".join(res.get("current") or servers)} on "{pub_name}".')
                else:
                    cur = ', '.join(res.get('current') or [])
                    lines.append(f'[+] Reset DNS on "{pub_name}" to Auto (Conf / DHCP)' + (f' (current: {cur})' if cur else '') + '.')
            except Exception as exc:
                return {'ok': False, 'error': f'Failed to apply DNS on "{pub_name}": {exc}'}
        else:
            lines.append(f'[+] DNS profile saved ({mode_desc}). No active Conf adapter right now — will apply automatically when Conf connects and sharing starts.')

        if cfg['apply_uplink'] and servers:
            uplinks = [
                a for a in adapters
                if a.get('name') and a.get('name') != pub_name
                and a.get('has_default_gw')
                and (a.get('category') or self._classify_adapter(a)) in ('wifi', 'ethernet', 'other')
            ]
            for u in uplinks:
                uname = u.get('name')
                try:
                    res = self._set_adapter_ipv4_dns(uname, servers)
                    if uname not in self._uplink_dns_backups:
                        self._uplink_dns_backups[uname] = (res.get('prev_static') or []) if res.get('was_static') else None
                    applied.append(uname)
                    lines.append(f'[+] Uplink DNS set to {", ".join(servers)} on "{uname}" (will restore automatically on stop).')
                except Exception as exc:
                    lines.append(f'[!] Failed to apply DNS on Uplink "{uname}": {exc}')
        elif self._uplink_dns_backups:
            lines.extend(self._restore_uplink_dns_backups())

        # Refresh active ICS route if sharing is live so Windows SharedAccess (192.168.137.1:53) picks up new upstream DNS immediately.
        ics_refreshed = False
        if reapply_ics and self._combined_sharing:
            lines.append('[i] Restart combined sharing to refresh the ICS DNS proxy.')
        elif reapply_ics and pub_name and self.app_shared_pair and self.app_shared_pair[1]:
            pair_pub, pair_priv = self.app_shared_pair
            if self.hotspot_active and self.hotspot_mode == 'winrt':
                lines.append('[i] Win10/11 Mobile Hotspot is live: Windows DNS cache flushed. If TV keeps cached DNS, restart the hotspot (Stop -> Start).')
            else:
                dis = self._disable_app_shared_pair()
                if not dis.get('error'):
                    self._skip_set_sharing_dns = True
                    try:
                        rebind = self.set_sharing(pair_pub, pair_priv)
                    finally:
                        self._skip_set_sharing_dns = False
                    if rebind.get('ok'):
                        ics_refreshed = True
                        lines.append(f'[+] Refreshed active ICS proxy ({pair_pub} -> {pair_priv}) so clients immediately use updated DNS.')
                    elif rebind.get('error'):
                        lines.append(f'[!] Could not refresh active ICS proxy: {rebind["error"]}')

        self._logger.info('Sharing DNS updated: mode=%s servers=%s uplink=%s applied=%s', cfg['mode'], servers, cfg['apply_uplink'], applied)
        return {
            'ok': True,
            'saved_only': not bool(applied),
            'mode': cfg['mode'],
            'primary': cfg['primary'],
            'secondary': cfg['secondary'],
            'dns_mode': cfg['mode'],
            'dns_primary': cfg['primary'],
            'dns_secondary': cfg['secondary'],
            'servers': servers,
            'apply_uplink': cfg['apply_uplink'],
            'applied_adapters': applied,
            'ics_refreshed': ics_refreshed,
            'output': '\n'.join(lines),
        }

    def reset_sharing_dns(self, target_adapter=None):
        return self.apply_sharing_dns(
            dns_mode='auto',
            dns_primary='',
            dns_secondary='',
            apply_uplink=False,
            target_adapter=target_adapter,
            reapply_ics=True,
        )

    def _clear_conflicting_ics(self, public_name, private_name):
        if platform.system() != 'Windows':
            return
        payload = base64.b64encode(json.dumps({'public': public_name, 'private': private_name}).encode('utf-8')).decode('ascii')
        script = (
            f"$d=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{payload}'))|ConvertFrom-Json; "
            "$m=New-Object -ComObject HNetCfg.HNetShare; $changed=$false; $stopHotspot=$false; "
            "foreach($c in $m.EnumEveryConnection){"
            "$p=$m.NetConnectionProps.Invoke($c);"
            "$q=$m.INetSharingConfigurationForINetConnection.Invoke($c);"
            "if($q.SharingEnabled){"
            "$want=(($p.Name -eq $d.public -and $q.SharingConnectionType -eq 0) -or ($p.Name -eq $d.private -and $q.SharingConnectionType -eq 1));"
            "if(-not $want){"
            "$dn=($p.Name + ' ' + $p.DeviceName).ToLower();"
            "if($dn -match 'hosted network|wi-fi direct|размещен|размещён|local area connection\\*|подключение по локальной сети\\*'){$stopHotspot=$true};"
            "$q.DisableSharing(); $changed=$true"
            "}"
            "}"
            "}; "
            "if($changed){ "
            "if($stopHotspot){ try{ & netsh.exe wlan stop hostednetwork | Out-Null }catch{} }; "
            "foreach($c in $m.EnumEveryConnection){"
            "$q=$m.INetSharingConfigurationForINetConnection.Invoke($c);"
            "if($q.SharingEnabled){ try{$q.DisableSharing()}catch{} }"
            "}; "
            "try{ Restart-Service -Name SharedAccess -Force -ErrorAction SilentlyContinue }catch{}; "
            "for($try=0; $try -lt 15; $try++){"
            "$rem=0; "
            "foreach($c in $m.EnumEveryConnection){"
            "$q=$m.INetSharingConfigurationForINetConnection.Invoke($c);"
            "if($q.SharingEnabled){ try{$q.DisableSharing()}catch{}; $rem++ }"
            "}; "
            "if($rem -eq 0){ break }; "
            "Start-Sleep -Milliseconds 300"
            "}; "
            "'Cleared non-VPN ICS' "
            "} else { 'No conflicting ICS' }"
        )
        try:
            out = self._powershell(script, timeout=30)
            self._logger.info('Pre-share ICS cleanup: %s', out)
            return out
        except Exception as exc:
            self._logger.warning('Pre-share ICS cleanup warning: %s', exc)
            return ''

    def set_sharing(self, public_name, private_name):
        if platform.system() != 'Windows':
            return {'error': 'ICS sharing is Windows-only.'}
        if not public_name or not private_name or public_name == private_name:
            return {'error': 'Choose two different network adapters.'}
        dns_notes = []
        if not self._skip_set_sharing_dns:
            cfg = self._get_dns_config_from_settings()
            if cfg.get('servers') or self._uplink_dns_backups:
                dns_notes = self._apply_configured_dns_for_sharing(public_name)
        payload = base64.b64encode(json.dumps({'public': public_name, 'private': private_name}).encode('utf-8')).decode('ascii')
        script = (
            f"$d=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{payload}'))|ConvertFrom-Json; "
            "try{ "
            "$w=Get-CimInstance Win32_Service -Filter \"Name='SharedAccess'\" -ErrorAction SilentlyContinue; "
            "if($w -and $w.StartMode -eq 'Disabled'){ Set-Service -Name SharedAccess -StartupType Manual -ErrorAction SilentlyContinue } "
            "}catch{}; "
            "$m=New-Object -ComObject HNetCfg.HNetShare; $pub=$null;$priv=$null;$active=@();$pubOn=$false;$privOn=$false; "
            "foreach($c in $m.EnumEveryConnection){"
            "$p=$m.NetConnectionProps.Invoke($c);"
            "$q=$m.INetSharingConfigurationForINetConnection.Invoke($c);"
            "if($p.Name -eq $d.public){$pub=$c};"
            "if($p.Name -eq $d.private){$priv=$c};"
            "if($q.SharingEnabled){"
            "$active+=($p.Name+':'+$q.SharingConnectionType);"
            "if($p.Name -eq $d.public -and $q.SharingConnectionType -eq 0){$pubOn=$true};"
            "if($p.Name -eq $d.private -and $q.SharingConnectionType -eq 1){$privOn=$true}"
            "}"
            "}; "
            "if(-not $pub -or -not $priv){[Console]::WriteLine('NEON_ERROR: Adapter not found. Refresh the list and select exact adapter names.'); exit 2}; "
            "if($pubOn -and $privOn){[Console]::WriteLine('ICS is already configured for selected Conf -> target adapters.'); exit 0}; "
            "if($active.Count -gt 0){[Console]::WriteLine('NEON_ERROR: Another ICS route is already active ('+($active -join ', ')+'). Stop existing sharing first.'); exit 2}; "
            "$pubCfg=$m.INetSharingConfigurationForINetConnection.Invoke($pub); "
            "$privCfg=$m.INetSharingConfigurationForINetConnection.Invoke($priv); "
            "$pubCfg.EnableSharing(0); "
            "try{ $privCfg.EnableSharing(1) } catch { try{ $pubCfg.DisableSharing() } catch {}; throw }; "
            "$boundPub=$null; $boundPriv=$null; "
            "foreach($c in $m.EnumEveryConnection){"
            "$p=$m.NetConnectionProps.Invoke($c);"
            "$q=$m.INetSharingConfigurationForINetConnection.Invoke($c);"
            "if($q.SharingEnabled){"
            "if($q.SharingConnectionType -eq 0){$boundPub=$p.Name};"
            "if($q.SharingConnectionType -eq 1){$boundPriv=$p.Name}"
            "}"
            "}; "
            "if($boundPub -ne $d.public -or $boundPriv -ne $d.private){"
            "[Console]::WriteLine('NEON_ERROR: ICS bound unexpectedly ('+$boundPub+' -> '+$boundPriv+'). Expected '+$d.public+' -> '+$d.private); exit 2"
            "}; "
            "'Internet Connection Sharing enabled: ' + $d.public + ' -> ' + $d.private"
        )
        try:
            result = self._powershell(script)
            self.app_shared_pair = (public_name, private_name)
            self._logger.info('ICS enabled: %s -> %s', public_name, private_name)
            out_lines = dns_notes + ([result] if result else [])
            return {'ok': True, 'output': '\n'.join(out_lines)}
        except Exception as exc:
            msg = str(exc)
            if 'wintun' in public_name.lower():
                msg += (
                    ' (Note: Windows ICS sometimes rejects Wintun TUN adapters; '
                    'if this persists, remove "windows-driver wintun" from the .ovpn or switch OpenVPN driver to TAP-Windows6 / ovpn-dco.)'
                )
            self._logger.warning('ICS failed (%s -> %s): %s', public_name, private_name, msg)
            return {'error': msg}

    def _disable_app_shared_pair(self):
        if platform.system() != 'Windows' or not self.app_shared_pair:
            self.app_shared_pair = None
            return {'ok': True, 'output': ''}
        payload = base64.b64encode(json.dumps(list(self.app_shared_pair)).encode('utf-8')).decode('ascii')
        script = (
            f"$n=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{payload}'))|ConvertFrom-Json; "
            "$m=New-Object -ComObject HNetCfg.HNetShare; "
            "foreach($c in $m.EnumEveryConnection){"
            "$p=$m.NetConnectionProps.Invoke($c);"
            "$q=$m.INetSharingConfigurationForINetConnection.Invoke($c);"
            "if($q.SharingEnabled -and ($p.Name -eq $n[0] -or $p.Name -eq $n[1])){$q.DisableSharing()}"
            "}; 'NEON ICS route disabled.'"
        )
        try:
            out = self._powershell(script)
            self.app_shared_pair = None
            return {'ok': True, 'output': out}
        except Exception as exc:
            return {'error': str(exc)}

    def stop_sharing(self):
        if self._combined_sharing:
            return self.stop_combined_sharing()
        if platform.system() != 'Windows':
            return {'error': 'Windows only.'}
        script = (
            "$m=New-Object -ComObject HNetCfg.HNetShare; "
            "foreach($c in $m.EnumEveryConnection){"
            "$q=$m.INetSharingConfigurationForINetConnection.Invoke($c);"
            "if($q.SharingEnabled){$q.DisableSharing()}"
            "}; 'Internet Connection Sharing disabled.'"
        )
        try:
            result = self._powershell(script)
            self.app_shared_pair = None
            self.ethernet_active = False
            self.ethernet_adapter = None
            restore_notes = self._restore_uplink_dns_backups() if self._uplink_dns_backups else []
            self._logger.info('All ICS sharing disabled')
            out_lines = ([result] if result else []) + restore_notes
            return {'ok': True, 'output': '\n'.join(out_lines)}
        except Exception as exc:
            return {'error': str(exc)}

    def _driver_supports_hosted_network(self):
        if platform.system() != 'Windows':
            return None
        rc, out, _err = self._run_netsh('wlan', 'show', 'drivers', timeout=10)
        if rc != 0 or not out:
            return None
        for line in out.splitlines():
            low = line.lower()
            if 'hosted network supported' in low or 'поддержка размещенной сети' in low or 'поддержка размещённой сети' in low:
                val = line.split(':', 1)[-1].strip().lower()
                if val in ('yes', 'да'):
                    return True
                if val in ('no', 'нет'):
                    return False
        return None

    def _start_winrt_hotspot(self, ssid, password):
        payload = base64.b64encode(json.dumps({'ssid': ssid, 'password': password}).encode('utf-8')).decode('ascii')
        script = (
            f"$d=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{payload}'))|ConvertFrom-Json; "
            "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
            "$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { "
            "$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]; "
            "Function Await($WinRtTask, $ResultType) { "
            "$netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask)); "
            "$netTask.Wait(-1) | Out-Null; return $netTask.Result }; "
            "$asTaskAction = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { "
            "$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' })[0]; "
            "Function AwaitAction($WinRtTask) { $netTask = $asTaskAction.Invoke($null, @($WinRtTask)); $netTask.Wait(-1) | Out-Null }; "
            "$null = [Windows.Networking.Connectivity.NetworkInformation, Windows.Networking.Connectivity, ContentType=WindowsRuntime]; "
            "$null = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager, Windows.Networking.NetworkOperators, ContentType=WindowsRuntime]; "
            "$profile = [Windows.Networking.Connectivity.NetworkInformation]::GetInternetConnectionProfile(); "
            "if(-not $profile){ [Console]::WriteLine('NEON_ERROR: No active internet connection profile found for Mobile Hotspot.'); exit 2 }; "
            "$mgr = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager]::CreateFromConnectionProfile($profile); "
            "$cfg = $mgr.GetCurrentAccessPointConfiguration(); "
            "$cfg.Ssid = $d.ssid; $cfg.Passphrase = $d.password; "
            "AwaitAction ($mgr.ConfigureAccessPointAsync($cfg)); "
            "$res = Await ($mgr.StartTetheringAsync()) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult]); "
            "if($res.Status -ne 'Success'){ [Console]::WriteLine('NEON_ERROR: Windows Mobile Hotspot failed: ' + $res.Status + ' ' + $res.AdditionalErrorMessage); exit 2 }; "
            "'Windows Mobile Hotspot started'"
        )
        return self._powershell(script, timeout=30)

    def _stop_winrt_hotspot(self):
        script = (
            "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
            "$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { "
            "$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]; "
            "Function Await($WinRtTask, $ResultType) { "
            "$netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask)); "
            "$netTask.Wait(-1) | Out-Null; return $netTask.Result }; "
            "$null = [Windows.Networking.Connectivity.NetworkInformation, Windows.Networking.Connectivity, ContentType=WindowsRuntime]; "
            "$null = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager, Windows.Networking.NetworkOperators, ContentType=WindowsRuntime]; "
            "$profile = [Windows.Networking.Connectivity.NetworkInformation]::GetInternetConnectionProfile(); "
            "if(-not $profile){ 'No active profile'; exit 0 }; "
            "$mgr = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager]::CreateFromConnectionProfile($profile); "
            "if($mgr.TetheringOperationalState -eq 'On'){ "
            "$null = Await ($mgr.StopTetheringAsync()) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult]); "
            "'Windows Mobile Hotspot stopped.' } else { 'Mobile Hotspot already stopped.' }"
        )
        return self._powershell(script, timeout=20)

    def _select_vpn_public_adapter(self, adapters, exclude_name=None):
        def _rank(a):
            active = 0 if (a.get('status') == 2 or a.get('has_vpn_route')) else 1
            exact = 0 if self._is_matching_vpn_adapter(a) else 1
            st = 0 if a.get('status') == 2 else 1
            rt = 0 if a.get('has_vpn_route') else 1
            gw = 0 if not a.get('has_default_gw') else 1
            return (active, exact, st, rt, gw)

        candidates = []
        for a in adapters:
            if a.get('name') == exclude_name:
                continue
            cat = a.get('category') or self._classify_adapter(a)
            if cat in ('wifi', 'hotspot'):
                continue
            if self._is_matching_vpn_adapter(a) or cat == 'vpn' or (a.get('has_vpn_route') and not a.get('has_default_gw')):
                candidates.append(a)
        candidates.sort(key=_rank)
        return candidates[0] if candidates else None

    def _has_live_vpn_session(self):
        proc_alive = bool(
            (self.openvpn_process and self.openvpn_process.poll() is None)
            or (self._vpn_aux_process and self._vpn_aux_process.poll() is None)
        )
        return self.vpn_state in ('CONNECTED', 'CONNECTING') or proc_alive

    def _detect_hotspot_and_vpn_adapters(self):
        found = self.network_connections()
        adapters = found.get('adapters', [])

        def label(a):
            return (str(a.get('name', '')) + ' ' + str(a.get('device', ''))).lower()

        priv_device_keys = (
            'microsoft hosted network virtual adapter',
            'wi-fi direct virtual adapter',
            'hosted network',
            'wi-fi direct',
            'размещенной сети',
            'размещённой сети',
        )
        priv_name_keys = ('local area connection*', 'подключение по локальной сети*')

        private_candidates = [
            a for a in adapters
            if any(k in str(a.get('device', '')).lower() for k in priv_device_keys)
        ]
        if not private_candidates:
            private_candidates = [
                a for a in adapters
                if any(k in label(a) for k in priv_name_keys)
            ]
        # Prefer connected adapter (status == 2) if multiple virtual adapters exist
        private_candidates.sort(key=lambda a: 0 if a.get('status') == 2 else 1)
        private = private_candidates[0].get('name') if private_candidates else None

        pub_adapter = self._select_vpn_public_adapter(adapters, exclude_name=private)
        public = pub_adapter.get('name') if pub_adapter else None
        return public, private, adapters

    def _detect_ethernet_and_vpn_adapters(self, preferred_ethernet=None):
        found = self.network_connections()
        if found.get('error') and not found.get('adapters'):
            return None, None, None, [], found.get('error')
        adapters = found.get('adapters', [])

        pub_adapter = self._select_vpn_public_adapter(adapters)
        public = pub_adapter.get('name') if pub_adapter else None

        pref = str(preferred_ethernet or '').strip()
        if pref:
            for a in adapters:
                if a.get('name') == pref and a.get('name') != public:
                    cat = a.get('category') or self._classify_adapter(a)
                    if cat in ('vpn', 'hotspot', 'wifi'):
                        return public, None, None, adapters, (
                            f'Adapter "{pref}" is classified as {cat}, not a wired Ethernet target.'
                        )
                    return public, a.get('name'), a, adapters, None

        saved_pref = ''
        try:
            saved_pref = str(self.load_settings().get('ethernet_adapter', '') or '').strip()
        except Exception:
            saved_pref = ''

        eth_all = [
            a for a in adapters
            if a.get('name') != public and (a.get('category') or self._classify_adapter(a)) == 'ethernet'
        ]
        eth_candidates = [a for a in eth_all if not a.get('has_default_gw')]
        if not eth_candidates and eth_all:
            uplink = eth_all[0]
            return public, None, None, adapters, (
                f'Skipped "{uplink.get("name")}" because incoming regular internet arrives through it '
                f'(gateway {uplink.get("default_gw") or "active"}). '
                'Use Wi-Fi for incoming internet and connect TV to a separate Ethernet port.'
            )

        eth_candidates.sort(key=lambda a: (
            0 if a.get('status') == 2 else 1,
            0 if (saved_pref and a.get('name') == saved_pref) else 1,
            0 if a.get('hardware') is True else 1,
        ))
        priv_adapter = eth_candidates[0] if eth_candidates else None
        private = priv_adapter.get('name') if priv_adapter else None
        return public, private, priv_adapter, adapters, None

    def start_vpn_ethernet(self, ethernet_name=None):
        if platform.system() != 'Windows':
            return {'error': 'Windows-only Ethernet ICS sharing.'}
        if self.vpn_state == 'CONNECTING':
            return {'error': 'Conf is still connecting — wait for Initialization Sequence Completed first.'}

        notes = []
        if self.hotspot_active:
            hs_res = self.stop_vpn_hotspot()
            if hs_res.get('error'):
                return {'error': 'Failed to stop active Wi-Fi hotspot first: ' + hs_res['error']}
            notes.append('Stopped previous Wi-Fi hotspot sharing cleanly before switching to Ethernet.')
        elif self.app_shared_pair and not self.ethernet_active:
            self._disable_app_shared_pair()

        public, private, priv_adapter, adapters, net_err = self._detect_ethernet_and_vpn_adapters(ethernet_name)
        if net_err and not public and not private:
            return {'error': 'Unable to inspect Windows network adapters: ' + str(net_err)}

        pub_adapter = next((a for a in adapters if a.get('name') == public), None) if public else None
        external_vpn_up = bool(
            pub_adapter and (pub_adapter.get('status') == 2 or pub_adapter.get('has_vpn_route'))
        )
        if self.vpn_state != 'CONNECTED' and not external_vpn_up:
            return {
                'error': 'Wait for Conf / OpenVPN to connect first (no active OpenVPN virtual adapter detected).'
            }
        if not public:
            return {
                'ok': False,
                'error': 'OpenVPN / Conf virtual adapter (TAP / Wintun / DCO) not found. Confirm VPN is connected, then click Refresh Adapters.',
            }
        if not private:
            return {
                'ok': False,
                'error': net_err or 'No physical target Ethernet adapter detected. Connect your Ethernet / USB-LAN adapter and click Refresh Adapters.',
            }

        # Clear any stale or Windows-created ICS binding (e.g. on Broadcom Wi-Fi/uplink) before binding VPN -> Ethernet
        if any(a.get('shared') for a in adapters):
            already_ok = (
                any(a.get('name') == public and a.get('shared') and a.get('sharing_type') == 0 for a in adapters)
                and any(a.get('name') == private and a.get('shared') and a.get('sharing_type') == 1 for a in adapters)
            )
            if not already_ok:
                prev_shared = [f"{a.get('name')}:{a.get('sharing_type')}" for a in adapters if a.get('shared')]
                self._clear_conflicting_ics(public, private)
                notes.append('Cleared previous non-VPN ICS route (' + ', '.join(prev_shared) + ').')

        dns_notes = self._apply_configured_dns_for_sharing(public, adapters=adapters)
        notes.extend(dns_notes)

        self._skip_set_sharing_dns = True
        try:
            sharing = self.set_sharing(public, private)
            if sharing.get('error') and 'Another ICS route is already active' in sharing['error']:
                self._clear_conflicting_ics(public, private)
                time.sleep(0.6)
                sharing = self.set_sharing(public, private)
        finally:
            self._skip_set_sharing_dns = False
        if sharing.get('error'):
            if self._uplink_dns_backups and platform.system() == 'Windows':
                self._restore_uplink_dns_backups()
            return {
                'ok': False,
                'error': 'Conf Ethernet sharing failed: ' + sharing['error'],
            }

        self.ethernet_active = True
        self.ethernet_adapter = private
        self.save_settings({'ethernet_adapter': private})

        eth_ip = '192.168.137.1'
        cable_connected = bool(priv_adapter and priv_adapter.get('status') == 2)
        try:
            time.sleep(0.5)
            post = self.network_connections().get('adapters', [])
            for a in post:
                if a.get('name') == private:
                    if a.get('ipv4'):
                        eth_ip = a['ipv4']
                    cable_connected = (a.get('status') == 2)
                    break
        except Exception:
            pass

        uplinks = [
            f"{a.get('name')} ({a.get('device') or a.get('default_gw') or 'uplink'})"
            for a in adapters
            if a.get('name') not in (public, private) and (
                a.get('has_default_gw') or (a.get('category') or self._classify_adapter(a)) == 'wifi'
            )
        ]
        lines = notes + [
            f'[+] ICS Public (VPN tunnel): {public}',
            f'[+] ICS Private (Ethernet out): {private}',
            f'PC Ethernet gateway IP: {eth_ip} (DHCP subnet 192.168.137.0/24)',
        ]
        if uplinks:
            lines.append('[i] Excluded incoming internet adapter(s): ' + '; '.join(uplinks))
        try:
            ovpn_path = self.profile_map.get(self.vpn_profile) if self.vpn_profile else None
            if ovpn_path and os.path.isfile(ovpn_path):
                txt = open(ovpn_path, 'r', encoding='utf-8', errors='replace').read().lower()
                if 'block-outside-dns' in txt and 'wintun' in str(public).lower():
                    lines.append('[i] Profile uses block-outside-dns with Wintun: if TV fails DNS lookup, set manual DNS on TV or switch profile driver to tap-windows6.')
        except Exception:
            pass
        if cable_connected:
            lines.append('Ethernet cable link is UP. Connected TV/device routes exclusively through OpenVPN -> Wi-Fi.')
        else:
            lines.append('[!] Ethernet port currently shows cable unplugged/device off. Plug Ethernet cable into TV (Auto/DHCP) to route through OpenVPN.')
        self._logger.info('Ethernet Conf sharing active: %s -> %s (ip=%s, link=%s)', public, private, eth_ip, cable_connected)
        return {
            'ok': True,
            'vpn_adapter': public,
            'ethernet_adapter': private,
            'ethernet_ip': eth_ip,
            'cable_connected': cable_connected,
            'output': '\n'.join(lines),
        }

    def _configure_combined_ics(self, public, ethernet, hotspot):
        # Never alter an existing ICS configuration; rollback only adapters we enabled.
        payload = base64.b64encode(json.dumps([public, ethernet, hotspot]).encode('utf-8')).decode('ascii')
        script = (
            f"$n=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{payload}'))|ConvertFrom-Json; "
            "$m=New-Object -ComObject HNetCfg.HNetShare; $cs=@{}; "
            "foreach($c in $m.EnumEveryConnection){"
            "$p=$m.NetConnectionProps.Invoke($c); $q=$m.INetSharingConfigurationForINetConnection.Invoke($c); "
            "if($q.SharingEnabled){throw 'Another ICS configuration is active; it was not changed.'}; "
            "if($p.Name -in $n){$cs[$p.Name]=$c}}; "
            "foreach($name in $n){if(-not $cs.ContainsKey($name)){throw ('Adapter not found: '+$name)}}; "
            "$enabled=@(); try{ "
            "foreach($i in @(0,1,2)){ $q=$m.INetSharingConfigurationForINetConnection.Invoke($cs[$n[$i]]); "
            "$q.EnableSharing([int]($i -ne 0)); $enabled+=,$q }; "
            "foreach($i in @(0,1,2)){ $q=$m.INetSharingConfigurationForINetConnection.Invoke($cs[$n[$i]]); "
            "if(-not $q.SharingEnabled -or $q.SharingConnectionType -ne [int]($i -ne 0)){throw ('ICS did not retain adapter: '+$n[$i])} }; "
            "'Combined ICS enabled.' "
            "}catch{ $failure=$_; $rollbackErrors=@(); "
            "foreach($q in $enabled){try{$q.DisableSharing()}catch{$rollbackErrors+=($_.Exception.Message)}}; "
            "if($rollbackErrors.Count){throw ('ICS setup failed and rollback failed: '+$failure+'; '+($rollbackErrors -join '; '))}; throw $failure }"
        )
        return self._powershell(script, timeout=45)

    def start_combined_sharing(self, ssid, password, ethernet_name=None, use_vpn=True):
        """Attempt ICS on Ethernet and Hosted Network; never switch VPN traffic to the uplink."""
        if platform.system() != 'Windows':
            return {'error': 'Combined sharing is Windows-only.'}
        if not isinstance(use_vpn, bool):
            return {'error': 'Choose VPN or direct sharing explicitly.'}
        if self.hotspot_active or self.ethernet_active or self.app_shared_pair or self._combined_sharing:
            return {'error': 'Stop existing NEON sharing before starting combined sharing.'}
        if use_vpn and self.vpn_state != 'CONNECTED':
            return {'error': 'Connect Conf / OpenVPN before starting VPN sharing.'}
        if not use_vpn:
            if self._has_live_vpn_session():
                return {'error': 'Disconnect Conf / OpenVPN before starting direct sharing.'}
            if self.vpn_state == 'ERROR':
                self.vpn_state = 'DISCONNECTED'
        ssid = str(ssid or '').strip()
        password = str(password or '')
        if not re.fullmatch(r'[A-Za-z0-9 _.-]{1,32}', ssid):
            return {'error': 'SSID must be 1–32 ASCII letters, numbers, spaces, dots, underscores or hyphens.'}
        if not re.fullmatch(r'[A-Za-z0-9!@#$%^&*()_+\-=.]{8,63}', password):
            return {'error': 'Hotspot password must be 8–63 supported ASCII characters.'}
        if self._driver_supports_hosted_network() is not True:
            return {'error': 'Simultaneous sharing requires Hosted Network support. This Wi-Fi driver does not report support; Windows Mobile Hotspot is not supported for this mode.'}
        found = self.network_connections()
        adapters = found.get('adapters', [])
        if found.get('error') and not adapters:
            return {'error': found['error']}
        if any(a.get('shared') for a in adapters):
            return {'error': 'Windows ICS is already active. Stop the existing configuration first; it was not changed.'}
        if use_vpn:
            pub = self._select_vpn_public_adapter(adapters)
            if (not pub or not self._is_matching_vpn_adapter(pub)
                    or not (pub.get('status') == 2 or pub.get('has_vpn_route'))):
                return {'error': 'The NEON VPN adapter could not be verified; no sharing was started.'}
        else:
            choices = [a for a in adapters if a.get('status') == 2 and a.get('has_default_gw')
                       and (a.get('category') or self._classify_adapter(a)) in ('wifi', 'ethernet')]
            if len(choices) != 1:
                return {'error': 'Expected exactly one connected physical internet uplink with a default gateway.'}
            pub = choices[0]
        public = pub.get('name')
        wired = [a for a in adapters if a.get('name') != public and not a.get('has_default_gw')
                 and (a.get('category') or self._classify_adapter(a)) == 'ethernet']
        requested = str(ethernet_name or '').strip()
        if requested:
            wired = [a for a in wired if a.get('name') == requested]
        else:
            wired.sort(key=lambda a: (a.get('status') != 2, a.get('hardware') is not True))
        if not wired:
            return {'error': 'A separate physical Ethernet target is required.'}
        ethernet = wired[0]['name']
        started = False
        configured = False
        try:
            rc, out, err = self._run_netsh('wlan', 'set', 'hostednetwork', 'mode=allow',
                                           'ssid=' + ssid, 'key=' + password, 'keyUsage=persistent', timeout=15)
            if rc:
                raise RuntimeError(err or out or 'Hosted Network configuration failed.')
            rc, out, err = self._run_netsh('wlan', 'start', 'hostednetwork', timeout=15)
            if rc:
                raise RuntimeError(err or out or 'Hosted Network failed to start.')
            started = True
            hotspot = None
            for _ in range(8):
                _, hotspot, _ = self._detect_hotspot_and_vpn_adapters()
                if hotspot:
                    break
                time.sleep(1)
            if not hotspot or hotspot in (public, ethernet):
                raise RuntimeError('Could not identify a separate hotspot adapter.')
            self._configure_combined_ics(public, ethernet, hotspot)
            configured = True
            self._combined_sharing = {'public': public, 'ethernet': ethernet, 'hotspot': hotspot, 'vpn': use_vpn}
            self.app_shared_pair = (public, hotspot)
            self.hotspot_active, self.hotspot_mode = True, 'hostednetwork'
            self.ethernet_active, self.ethernet_adapter = True, ethernet
            # If the tunnel exited while the hotspot/ICS were being configured, tear down immediately.
            if use_vpn and self.vpn_state != 'CONNECTED':
                stopped = self.stop_combined_sharing()
                return {'error': 'VPN disconnected during setup. Combined sharing was stopped.' +
                        (' Cleanup failed: ' + stopped['error'] if stopped.get('error') else '')}
            self.save_settings({'ethernet_adapter': ethernet, 'hotspot_ssid': ssid})
            return {'ok': True, 'public_adapter': public, 'ethernet_adapter': ethernet,
                    'hotspot_adapter': hotspot, 'vpn': use_vpn,
                    'output': 'ICS configured for Ethernet and hotspot. Verify public IP and DNS on BOTH clients; this is not an OS-level kill switch.'}
        except Exception as exc:
            if configured:
                self.stop_combined_sharing()
            elif started:
                try:
                    rc, out, err = self._run_netsh('wlan', 'stop', 'hostednetwork', timeout=15)
                    if rc:
                        return {'error': str(exc) + '; hotspot cleanup failed: ' + (err or out)}
                except Exception as cleanup:
                    return {'error': str(exc) + '; hotspot cleanup failed: ' + str(cleanup)}
            return {'error': str(exc)}

    def stop_combined_sharing(self):
        session = self._combined_sharing
        if not session:
            return {'ok': True, 'output': 'Combined sharing is not active.'}
        names = [session['public'], session['ethernet'], session['hotspot']]
        payload = base64.b64encode(json.dumps(names).encode('utf-8')).decode('ascii')
        script = (
            f"$n=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{payload}'))|ConvertFrom-Json; "
            "$m=New-Object -ComObject HNetCfg.HNetShare; $errors=@(); "
            "foreach($c in $m.EnumEveryConnection){$p=$m.NetConnectionProps.Invoke($c); "
            "if($p.Name -in $n){$q=$m.INetSharingConfigurationForINetConnection.Invoke($c); "
            "if($q.SharingEnabled){try{$q.DisableSharing()}catch{$errors+=($_.Exception.Message)}}}}; "
            "if($errors.Count){throw ($errors -join '; ')}; 'Combined ICS disabled.'"
        )
        errors = []
        try:
            self._powershell(script, timeout=30)
        except Exception as exc:
            errors.append('ICS: ' + str(exc))
        try:
            rc, out, err = self._run_netsh('wlan', 'stop', 'hostednetwork', timeout=15)
            if rc:
                errors.append('Hotspot: ' + (err or out or 'stop failed'))
        except Exception as exc:
            errors.append('Hotspot: ' + str(exc))
        if errors:
            return {'error': 'Cleanup incomplete; inspect Windows ICS and hotspot settings: ' + '; '.join(errors)}
        self._combined_sharing = None
        self.app_shared_pair = None
        self.hotspot_active = False
        self.hotspot_mode = None
        self.ethernet_active = False
        self.ethernet_adapter = None
        return {'ok': True, 'output': 'Combined Ethernet and hotspot sharing stopped.'}

    def start_direct_ethernet(self, ethernet_name=None):
        """Share a physical uplink over Ethernet, explicitly without NEON VPN."""
        if platform.system() != 'Windows':
            return {'error': 'Ethernet ICS sharing is Windows-only.'}
        if self._has_live_vpn_session():
            return {'error': 'Disconnect Conf / OpenVPN before starting direct Ethernet sharing.'}
        if self.vpn_state == 'ERROR':
            self.vpn_state = 'DISCONNECTED'
        if self.hotspot_active or self.ethernet_active or self.app_shared_pair:
            return {'error': 'Stop the existing NEON sharing session before starting direct Ethernet sharing.'}
        found = self.network_connections()
        adapters = found.get('adapters', [])
        if found.get('error') and not adapters:
            return {'error': found['error']}
        uplinks = [a for a in adapters if a.get('has_default_gw') and a.get('status') == 2
                   and (a.get('category') or self._classify_adapter(a)) in ('wifi', 'ethernet')]
        if len(uplinks) != 1:
            if len(uplinks) > 1:
                names = ', '.join(str(u.get('name') or '') for u in uplinks)
                return {'error': f'Expected one connected Wi-Fi or Ethernet internet uplink with a default gateway (found {len(uplinks)}: {names}). Check adapters and disconnect extra uplinks.'}
            return {'error': 'Expected one connected Wi-Fi or Ethernet internet uplink with a default gateway. Check adapters and disconnect extra uplinks.'}
        public = uplinks[0]['name']
        wired = [a for a in adapters if a.get('name') != public and not a.get('has_default_gw')
                 and (a.get('category') or self._classify_adapter(a)) == 'ethernet']
        requested = str(ethernet_name or '').strip()
        if requested:
            wired = [a for a in wired if a.get('name') == requested]
        else:
            wired.sort(key=lambda a: (a.get('status') != 2, a.get('hardware') is not True))
        if not wired:
            return {'error': 'No separate physical Ethernet target found. Do not select the internet uplink.'}
        private = wired[0]['name']
        shared_adapters = [a for a in adapters if a.get('shared')]
        if shared_adapters:
            desc = ', '.join(
                f"{a.get('name')} ({'Public' if a.get('sharing_type') == 0 else 'Private' if a.get('sharing_type') == 1 else 'ICS'})"
                for a in shared_adapters
            )
            return {'error': f'Windows ICS is already active ({desc}). Stop the existing sharing configuration first (or click "Disable All ICS"); it was not changed.'}
        sharing = self.set_sharing(public, private)
        if sharing.get('error'):
            if self._uplink_dns_backups:
                self._restore_uplink_dns_backups()
            return {'error': 'Direct Ethernet sharing failed: ' + sharing['error']}
        self.ethernet_active = True
        self.ethernet_adapter = private
        self.save_settings({'ethernet_adapter': private})
        return {'ok': True, 'ethernet_adapter': private, 'public_adapter': public,
                'output': 'Direct internet sharing: ' + public + ' -> ' + private +
                          '. No NEON VPN is used. Set the client to DHCP and verify its public IP and DNS. Other VPN software may affect routing.'}

    def stop_vpn_ethernet(self):
        if self._combined_sharing:
            return self.stop_combined_sharing()
        messages = []
        errors = []
        target = self.ethernet_adapter
        if self.app_shared_pair:
            res = self._disable_app_shared_pair()
            if res.get('error'):
                errors.append(res['error'])
            elif res.get('output'):
                messages.append(res['output'])
        elif target and platform.system() == 'Windows':
            payload = base64.b64encode(json.dumps(target).encode('utf-8')).decode('ascii')
            script = (
                f"$t=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{payload}'))|ConvertFrom-Json; "
                "$m=New-Object -ComObject HNetCfg.HNetShare; "
                "foreach($c in $m.EnumEveryConnection){"
                "$p=$m.NetConnectionProps.Invoke($c);"
                "$q=$m.INetSharingConfigurationForINetConnection.Invoke($c);"
                "if($q.SharingEnabled -and ($p.Name -eq $t -or $q.SharingConnectionType -eq 0)){$q.DisableSharing()}"
                "}; 'Ethernet ICS route disabled.'"
            )
            try:
                out = self._powershell(script)
                if out:
                    messages.append(out)
            except Exception as exc:
                errors.append(str(exc))

        self.ethernet_active = False
        self.ethernet_adapter = None
        if self._uplink_dns_backups and platform.system() == 'Windows':
            messages.extend(self._restore_uplink_dns_backups())
        if not messages and not errors:
            messages.append('Ethernet Conf sharing stopped.')
        res = {'ok': not errors, 'output': '\n'.join(m for m in messages if m)}
        if errors:
            res['error'] = '; '.join(errors)
        return res

    def start_vpn_hotspot(self, ssid, password):
        if platform.system() != 'Windows':
            return {'error': 'Windows-only hosted network.'}
        if self.vpn_state == 'CONNECTING':
            return {'error': 'Conf engine is still connecting — wait for Initialization Sequence Completed first.'}
        if self.vpn_state != 'CONNECTED':
            pre_adapters = self.network_connections().get('adapters', [])
            pre_pub = self._select_vpn_public_adapter(pre_adapters)
            if not pre_pub or not (pre_pub.get('status') == 2 or pre_pub.get('has_vpn_route')):
                return {'error': 'Wait for Conf / OpenVPN to connect before starting the hotspot.'}
        ssid = str(ssid or '').strip()
        password = str(password or '')
        if not re.fullmatch(r'[A-Za-z0-9 _.-]{1,32}', ssid):
            return {'error': 'SSID must be 1–32 characters: letters, numbers, spaces, dot, underscore or hyphen.'}
        if not re.fullmatch(r'[A-Za-z0-9!@#$%^&*()_+\-=.]{8,63}', password):
            return {'error': 'Hotspot password must be 8–63 ASCII characters (letters, numbers, or common symbols, no spaces or quotes).'}

        win = self.windows_info()
        hosted_supported = self._driver_supports_hosted_network()
        mode_used = None
        start_notes = []

        if self.ethernet_active:
            eth_res = self.stop_vpn_ethernet()
            if eth_res.get('error'):
                return {'error': 'Failed to stop active Ethernet sharing first: ' + eth_res['error']}
            start_notes.append('Stopped previous Ethernet ICS sharing before starting Wi-Fi hotspot.')
        elif self.app_shared_pair:
            self._disable_app_shared_pair()

        try:
            use_hosted = hosted_supported is not False
            if use_hosted:
                rc1, out1, err1 = self._run_netsh(
                    'wlan', 'set', 'hostednetwork',
                    'mode=allow', 'ssid=' + ssid, 'key=' + password, 'keyUsage=persistent',
                    timeout=15,
                )
                if rc1 == 0:
                    rc2, out2, err2 = self._run_netsh('wlan', 'start', 'hostednetwork', timeout=15)
                    if rc2 == 0:
                        mode_used = 'hostednetwork'
                        start_notes.append(out2 or 'Hosted network started.')
                    else:
                        hosted_err = err2 or out2 or 'Hosted Network failed to start.'
                        if win.get('supports_winrt_hotspot'):
                            start_notes.append(f'Hosted Network unavailable ({hosted_err}); switching to Windows Mobile Hotspot…')
                        else:
                            return {'error': hosted_err + ' Check `netsh wlan show drivers` for Hosted network support.'}
                else:
                    hosted_err = err1 or out1 or 'Unable to configure Windows Hosted Network.'
                    if win.get('supports_winrt_hotspot'):
                        start_notes.append(f'Hosted Network unavailable ({hosted_err}); switching to Windows Mobile Hotspot…')
                    else:
                        return {'error': hosted_err}

            if mode_used is None:
                if win.get('supports_winrt_hotspot'):
                    self._start_winrt_hotspot(ssid, password)
                    mode_used = 'winrt'
                    start_notes.append('Windows 10/11 Mobile Hotspot started.')
                else:
                    return {'error': 'Wi-Fi adapter driver reports Hosted Network is unsupported on Windows 8.1. Check driver or use Ethernet + compatible Wi-Fi USB adapter.'}

            self.hotspot_active = True
            self.hotspot_mode = mode_used
            self.save_settings({'hotspot_ssid': ssid})

            public = None
            private = None
            for _ in range(8):
                public, private, _adapters = self._detect_hotspot_and_vpn_adapters()
                if private and public:
                    break
                time.sleep(1)

            if not private or not public:
                return {
                    'ok': False,
                    'hotspot_started': True,
                    'mode': mode_used,
                    'error': (
                        'Wi-Fi hotspot started, but could not reliably identify both Conf and hotspot adapters. '
                        'Confirm Conf is active, then refresh and select the adapters manually.'
                    ),
                }

            if any(a.get('shared') for a in _adapters):
                already_ok = (
                    any(a.get('name') == public and a.get('shared') and a.get('sharing_type') == 0 for a in _adapters)
                    and any(a.get('name') == private and a.get('shared') and a.get('sharing_type') == 1 for a in _adapters)
                )
                if not already_ok:
                    self._clear_conflicting_ics(public, private)
                    start_notes.append('Replaced Windows default uplink ICS with Conf -> hotspot route.')

            dns_notes = self._apply_configured_dns_for_sharing(public, adapters=_adapters)
            start_notes.extend(dns_notes)

            self._skip_set_sharing_dns = True
            try:
                sharing = self.set_sharing(public, private)
            finally:
                self._skip_set_sharing_dns = False
            if sharing.get('error'):
                if self._uplink_dns_backups and platform.system() == 'Windows':
                    self._restore_uplink_dns_backups()
                return {
                    'ok': False,
                    'hotspot_started': True,
                    'mode': mode_used,
                    'error': 'Hotspot is on, but Conf sharing failed: ' + sharing['error'],
                }

            lines = start_notes + [
                'Hosted Wi-Fi started: ' + ssid + f' ({mode_used})',
                'Conf adapter: ' + public,
                'Hotspot adapter: ' + private,
                'ICS routed via Conf. Verify public IP and DNS on a client.',
            ]
            return {'ok': True, 'mode': mode_used, 'output': '\n'.join(lines)}
        except Exception as exc:
            self._logger.warning('start_vpn_hotspot failed: %s', exc)
            return {'error': str(exc)}

    def stop_vpn_hotspot(self):
        if self._combined_sharing:
            return self.stop_combined_sharing()
        messages = []
        errors = []
        if self.app_shared_pair:
            res = self._disable_app_shared_pair()
            if res.get('error'):
                errors.append(res['error'])
            elif res.get('output'):
                messages.append(res['output'])

        if platform.system() == 'Windows':
            if self.hotspot_mode == 'winrt':
                try:
                    messages.append(self._stop_winrt_hotspot())
                except Exception as exc:
                    errors.append(str(exc))
            else:
                try:
                    rc, out, err = self._run_netsh('wlan', 'stop', 'hostednetwork', timeout=15)
                    if out:
                        messages.append(out)
                    if rc != 0 and err:
                        errors.append(err)
                except Exception as exc:
                    errors.append(str(exc))

        self.hotspot_active = False
        self.hotspot_mode = None
        if self._uplink_dns_backups and platform.system() == 'Windows':
            messages.extend(self._restore_uplink_dns_backups())
        res = {'ok': not errors, 'output': '\n'.join(m for m in messages if m)}
        if errors:
            res['error'] = '; '.join(errors)
        return res

    def open_hotspot_settings(self):
        if platform.system() != 'Windows':
            return {'error': 'Windows only.'}
        try:
            os.startfile('ms-settings:network-mobilehotspot')
            return {'ok': True, 'output': 'Windows Mobile Hotspot settings opened. Turn on the hotspot and refresh adapters here.'}
        except Exception as exc:
            return {'error': str(exc)}

    def system_diagnostics(self):
        win = self.windows_info()
        ovpn = self._openvpn_exe()
        engines = self._happ_engines_info()
        hosted = self._driver_supports_hosted_network() if win['is_windows'] else None
        adapters_res = self.network_connections() if win['is_windows'] else {'adapters': []}
        adapters = adapters_res.get('adapters', [])
        vpn_adapters = [
            a for a in adapters
            if self._is_matching_vpn_adapter(a) or (a.get('category') or self._classify_adapter(a)) == 'vpn'
        ]
        active_ics = [a.get('name') for a in adapters if a.get('shared')]
        return {
            'os': win,
            'is_admin': self.is_admin(),
            'openvpn_path': ovpn or '',
            'xray_path': engines.get('xray_path', ''),
            'singbox_path': engines.get('singbox_path', ''),
            'happ_desktop_path': engines.get('happ_desktop_path', ''),
            'hosted_network_supported': hosted,
            'vpn_adapters': vpn_adapters,
            'adapters': adapters,
            'adapters_error': adapters_res.get('error', ''),
            'active_ics': active_ics,
            'vpn_state': self.vpn_state,
            'hotspot_active': self.hotspot_active,
            'ethernet_active': self.ethernet_active,
            'ethernet_adapter': self.ethernet_adapter or '',
            'dns_config': self._get_dns_config_from_settings(),
            'log_path': self._log_path(),
            'settings_path': self._settings_path(),
        }

    def close(self):
        try:
            self._adb_close_client()
        except Exception:
            pass
        if platform.system() == 'Windows' and (self.app_shared_pair or self.ethernet_active):
            try:
                self.stop_vpn_ethernet()
            except Exception:
                pass
        if platform.system() == 'Windows' and self.hotspot_active:
            try:
                if self.hotspot_mode == 'winrt':
                    self._stop_winrt_hotspot()
                else:
                    self._run_netsh('wlan', 'stop', 'hostednetwork', timeout=10)
            except Exception:
                pass
            self.hotspot_active = False
            self.hotspot_mode = None

        with self.vpn_lock:
            self._vpn_stop_requested = True
            proc = self.openvpn_process
            aux_proc = self._vpn_aux_process
            mgmt_port = self._mgmt_port

        self._terminate_proc(proc, mgmt_port=mgmt_port, sigterm_fn=self._send_mgmt_sigterm)
        self._terminate_proc(aux_proc)
        if proc or aux_proc:
            with self.vpn_lock:
                self.openvpn_process = None
                self._vpn_aux_process = None
                self._mgmt_port = None
                self.vpn_state = 'DISCONNECTED'

        if platform.system() == 'Windows':
            self._restore_windows_proxy()
        if platform.system() == 'Windows' and self._uplink_dns_backups:
            try:
                self._restore_uplink_dns_backups()
            except Exception:
                pass

        self._cleanup_auth_file()
        self.cancel_samsung_auth()
        try:
            self._samsung_time_server.stop()
        except Exception:
            pass
        lg_source = getattr(self, '_lg_time_source_server', None)
        if lg_source is not None:
            try:
                lg_source.stop()
            except Exception:
                pass
            self._lg_time_source_server = None
        try:
            self._hisense_ctrl.close()
        except Exception:
            pass
        try:
            self._hisense_portal.stop()
        except Exception:
            pass
        self.disconnect_tv()
        self.disconnect_lg_remote()
        self.disconnect_samsung()

    # LG webOS remote: independent of the SSH Developer Mode session.
    def _lg_remote_key_path(self):
        return os.path.join(self._data_dir(), 'lg_remote_keys.json')

    def connect_lg_remote(self, ip):
        host = self._normalize_ip(ip)
        if not host:
            return {'ok': False, 'error': 'Enter a valid LG TV IP address or hostname.'}
        with self._lg_remote_lock:
            self.disconnect_lg_remote()
            path = self._lg_remote_key_path()
            try:
                with open(path, 'r', encoding='utf-8') as file:
                    keys = json.load(file)
                if not isinstance(keys, dict):
                    keys = {}
            except (OSError, ValueError):
                keys = {}
            remote = LGRemote(host)
            try:
                key = remote.connect(keys.get(host))
                self.lg_remote = remote
                keys[host] = key
                try:
                    os.makedirs(self._data_dir(), exist_ok=True)
                    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    with os.fdopen(fd, 'w', encoding='utf-8') as file:
                        json.dump(keys, file)
                except OSError as exc:
                    return {'ok': True, 'output': 'LG remote connected, but pairing could not be saved: ' + str(exc)}
                return {'ok': True, 'output': 'LG remote connected. Accept the connection request on the TV if prompted.'}
            except Exception as exc:
                remote.close()
                return {'ok': False, 'error': 'LG remote connection failed: ' + str(exc)}

    def disconnect_lg_remote(self):
        with self._lg_remote_lock:
            remote, self.lg_remote = self.lg_remote, None
            if remote:
                remote.close()
        return {'ok': True, 'output': 'LG remote disconnected.'}

    def lg_remote_send_key(self, key):
        clean = str(key or '').strip().lower()
        if clean not in LG_REMOTE_KEYS:
            return {'ok': False, 'error': 'Unsupported LG remote button.'}
        with self._lg_remote_lock:
            if not self.lg_remote:
                return {'ok': False, 'error': 'Connect the LG remote first.'}
            try:
                self.lg_remote.send_key(clean)
                return {'ok': True}
            except Exception as exc:
                self.disconnect_lg_remote()
                return {'ok': False, 'error': 'LG remote disconnected. Reconnect and try again: ' + str(exc)}

    # ── Samsung Smart TV (Tizen WS/WSS 8001/8002 + Legacy Orsay 55000) ──────

    SAMSUNG_SEQUENCES = {
        'service_menu_factory': [
            ('KEY_INFO', 0.65, 'Click'),
            ('KEY_FACTORY', 0.25, 'Click'),
        ],
        'service_menu_3speed': [
            ('KEY_FACTORY', 0.65, 'Click'),
            ('KEY_3SPEED', 0.25, 'Click'),
        ],
        'unlock_advanced_tv': [
            ('KEY_0', 0.55, 'Click'),
            ('KEY_0', 0.55, 'Click'),
            ('KEY_9', 0.55, 'Click'),
            ('KEY_8', 0.25, 'Click'),
        ],
        'unlock_advanced_mon': [
            ('KEY_0', 0.55, 'Click'),
            ('KEY_0', 0.55, 'Click'),
            ('KEY_3', 0.55, 'Click'),
            ('KEY_8', 0.25, 'Click'),
        ],
        'hospitality_step1': [
            ('KEY_MUTE', 0.7, 'Click'),
            ('KEY_1', 0.7, 'Click'),
            ('KEY_1', 0.7, 'Click'),
            ('KEY_9', 0.7, 'Click'),
            ('KEY_ENTER', 0.35, 'Click'),
        ],
        'hospitality_step2': [
            ('KEY_1', 0.7, 'Click'),
            ('KEY_2', 0.7, 'Click'),
            ('KEY_3', 0.7, 'Click'),
            ('KEY_4', 0.7, 'Click'),
            ('KEY_UP', 0.35, 'Click'),
        ],
        'hospitality_step3': [
            ('KEY_VOLUP', 5.1, 'Press'),
            ('KEY_VOLUP', 0.3, 'Release'),
        ],
        'open_option': [
            ('KEY_ENTER', 0.25, 'Click'),
        ],
        'factory_reset_from_option': [
            ('KEY_ENTER', 0.9, 'Click'),
            ('KEY_ENTER', 0.25, 'Click'),
        ],
        'factory_reset_from_menu': [
            ('KEY_ENTER', 0.9, 'Click'),
            ('KEY_ENTER', 0.25, 'Click'),
        ],
        'factory_reset_current': [
            ('KEY_ENTER', 0.7, 'Click'),
            ('KEY_ENTER', 0.25, 'Click'),
        ],
        'smart_hub_region_unlock': [
            ('KEY_MUTE', 0.45, 'Click'),
            ('KEY_RETURN', 0.45, 'Click'),
            ('KEY_VOLUP', 0.45, 'Click'),
            ('KEY_CHUP', 0.45, 'Click'),
            ('KEY_MUTE', 0.25, 'Click'),
        ],
        'exit_service_menu': [
            ('KEY_FACTORY', 2.8, 'Click'),
            ('KEY_FACTORY', 0.25, 'Click'),
        ],
        'exit_factory_loop': [
            ('KEY_FACTORY', 0.25, 'Click'),
        ],
        'hospitality_menu': [
            ('KEY_MUTE', 0.35, 'Click'),
            ('KEY_1', 0.35, 'Click'),
            ('KEY_1', 0.35, 'Click'),
            ('KEY_9', 0.35, 'Click'),
            ('KEY_ENTER', 0.25, 'Click'),
        ],
        'reboot_tv': [
            ('KEY_POWER', 0.25, 'Click'),
        ],
    }

    def samsung_local_sets(self):
        return list(SAMSUNG_LOCAL_SETS)

    def discover_samsung(self):
        try:
            devices = discover_samsung_tvs(timeout=1.6)
            return {'ok': True, 'devices': devices}
        except Exception as exc:
            return {'ok': False, 'devices': [], 'error': str(exc)}

    def _save_samsung_token(self, ip, token):
        if not token:
            return
        settings = self.load_settings()
        tokens = settings.get('samsung_tokens')
        if not isinstance(tokens, dict):
            tokens = {}
        tokens[ip] = str(token)
        self.save_settings({'samsung_tokens': tokens})

    def _clear_samsung_token(self, ip):
        settings = self.load_settings()
        tokens = settings.get('samsung_tokens')
        if isinstance(tokens, dict) and ip in tokens:
            tokens.pop(ip, None)
            self.save_settings({'samsung_tokens': tokens})

    def connect_samsung(self, ip, port='auto'):
        try:
            clean_ip = self._normalize_ip(ip)
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}

        port_mode = str(port or 'auto').strip().lower()
        info = fetch_samsung_device_info(clean_ip, timeout=2.5)

        if port_mode in ('8002', 'wss'):
            candidates = [8002]
        elif port_mode in ('8001', 'ws'):
            candidates = [8001]
        elif port_mode in ('55000', 'legacy'):
            candidates = [55000]
        else:
            if info:
                if info.get('token_auth') or info.get('port') == 8002:
                    candidates = [8002, 8001]
                else:
                    candidates = [8001, 8002]
            else:
                candidates = [8002, 8001, 55000]

        settings = self.load_settings()
        tokens = settings.get('samsung_tokens') if isinstance(settings.get('samsung_tokens'), dict) else {}
        saved_token = tokens.get(clean_ip)

        last_err = None
        chosen_client = None
        chosen_port = None
        chosen_proto = None
        token_saved = False

        for cand_port in candidates:
            if cand_port == 55000:
                try:
                    client = SamsungLegacyClient(clean_ip, port=55000, timeout=6.0)
                    client.connect(auth_timeout=15.0)
                    chosen_client = client
                    chosen_port = 55000
                    chosen_proto = 'legacy-55000'
                    break
                except Exception as exc:
                    last_err = exc
                    continue

            use_ssl = (cand_port == 8002)
            # First try saved token (fast timeout), then fall back to fresh pairing if rejected.
            attempts = [saved_token, None] if saved_token else [None]
            for idx, tok in enumerate(attempts):
                auth_timeout = 6.0 if tok else 30.0
                client = SamsungWsClient(
                    clean_ip,
                    port=cand_port,
                    token=tok,
                    use_ssl=use_ssl,
                    timeout=8.0,
                )
                try:
                    new_tok = client.connect(auth_timeout=auth_timeout)
                    is_first_pairing = (tok is None)
                    if new_tok:
                        self._save_samsung_token(clean_ip, new_tok)
                        token_saved = True
                        if is_first_pairing:
                            # Reconnect once with the issued token so subsequent keys are authorized.
                            client.close()
                            client2 = SamsungWsClient(
                                clean_ip,
                                port=cand_port,
                                token=new_tok,
                                use_ssl=use_ssl,
                                timeout=8.0,
                            )
                            client2.connect(auth_timeout=6.0)
                            client = client2
                    chosen_client = client
                    chosen_port = cand_port
                    chosen_proto = 'wss-8002' if use_ssl else 'ws-8001'
                    break
                except PermissionError as exc:
                    last_err = exc
                    client.close()
                    if tok:
                        self._clear_samsung_token(clean_ip)
                        continue
                    break
                except Exception as exc:
                    last_err = exc
                    client.close()
                    if idx == 0 and tok and 'timed out' in str(exc).lower():
                        self._clear_samsung_token(clean_ip)
                        continue
                    break

            if chosen_client is not None:
                break

        if chosen_client is None:
            return {
                'ok': False,
                'error': f'Samsung TV connection failed ({clean_ip}): {last_err}',
            }

        with self._samsung_lock:
            if self.samsung_client is not None:
                try:
                    self.samsung_client.close()
                except Exception:
                    pass
            self.samsung_client = chosen_client
            self.samsung_ip = clean_ip
            self.samsung_port = chosen_port
            self.samsung_protocol = chosen_proto
            self.samsung_info = info or {
                'name': 'Samsung TV',
                'model': 'Legacy' if chosen_port == 55000 else 'Smart TV',
                'os': 'Orsay' if chosen_port == 55000 else 'Tizen',
                'power_state': 'on',
                'country': '',
                'language': '',
                'mac': '',
            }

        self.save_settings({'samsung_ip': clean_ip, 'samsung_port': port_mode})
        tv_name = self.samsung_info.get('name', 'Samsung TV')
        tv_model = self.samsung_info.get('model', '')
        self._logger.info('Connected Samsung TV: %s (%s) via %s', clean_ip, tv_model, chosen_proto)
        return {
            'ok': True,
            'ip': clean_ip,
            'port': chosen_port,
            'protocol': chosen_proto,
            'info': self.samsung_info,
            'token_saved': token_saved or bool(saved_token),
            'output': f'Connected to {tv_name} ({tv_model}) at {clean_ip} via {chosen_proto}',
        }

    def disconnect_samsung(self):
        with self._samsung_lock:
            if self.samsung_client is not None:
                try:
                    self.samsung_client.close()
                except Exception:
                    pass
                self.samsung_client = None
            self.samsung_ip = None
            self.samsung_port = None
            self.samsung_protocol = None
            self.samsung_info = None
        return {'ok': True}

    def _ensure_samsung_connected(self):
        with self._samsung_lock:
            if self.samsung_client is not None and self.samsung_client.is_connected():
                return self.samsung_client
            ip = self.samsung_ip
            port = str(self.samsung_port or 'auto')
        if ip:
            res = self.connect_samsung(ip, port=port)
            if res.get('ok'):
                with self._samsung_lock:
                    return self.samsung_client
        return None

    def samsung_send_key(self, key, cmd='Click'):
        clean_key = str(key or '').strip().upper()
        if not re.match(r'^KEY_[A-Z0-9_]+$', clean_key):
            return {'ok': False, 'error': f'Invalid Samsung key name: {key}'}
        if cmd not in ('Click', 'Press', 'Release'):
            return {'ok': False, 'error': f'Invalid key cmd: {cmd}'}

        client = self._ensure_samsung_connected()
        if client is None:
            return {'ok': False, 'error': 'Samsung TV is not connected'}

        for attempt in range(2):
            try:
                with self._samsung_lock:
                    if not self.samsung_client:
                        raise ConnectionError('Samsung TV disconnected')
                    self.samsung_client.send_key(clean_key, cmd=cmd)
                return {'ok': True, 'key': clean_key, 'cmd': cmd, 'output': f'Sent {clean_key} ({cmd})'}
            except Exception as exc:
                if attempt == 0 and self.samsung_ip:
                    # TV idle timeout closes WS; silently reopen with saved token once.
                    ip = self.samsung_ip
                    port = str(self.samsung_port or 'auto')
                    res = self.connect_samsung(ip, port=port)
                    if res.get('ok'):
                        continue
                return {'ok': False, 'error': f'Samsung send_key failed ({clean_key}): {exc}'}
        return {'ok': False, 'error': 'Samsung send_key failed'}

    def samsung_send_text(self, text):
        raw = str(text or '')
        if not raw:
            return {'ok': False, 'error': 'Enter text or IP address to send to TV.'}
        client = self._ensure_samsung_connected()
        if client is None:
            return {'ok': False, 'error': 'Samsung TV is not connected'}
        if not hasattr(client, 'send_text'):
            return {'ok': False, 'error': 'Text entry is supported on Tizen WebSocket TVs (8001/8002), not legacy 55000.'}

        for attempt in range(2):
            try:
                with self._samsung_lock:
                    if not self.samsung_client:
                        raise ConnectionError('Samsung TV disconnected')
                    self.samsung_client.send_text(raw)
                return {'ok': True, 'text': raw, 'output': f'Sent text to TV input field: {raw}'}
            except Exception as exc:
                if attempt == 0 and self.samsung_ip:
                    ip = self.samsung_ip
                    port = str(self.samsung_port or 'auto')
                    res = self.connect_samsung(ip, port=port)
                    if res.get('ok'):
                        continue
                return {'ok': False, 'error': f'Samsung send_text failed: {exc}'}
        return {'ok': False, 'error': 'Samsung send_text failed'}

    def samsung_send_sequence(self, steps):
        if not steps:
            return {'ok': False, 'error': 'Empty key sequence'}
        sent = []
        for step in steps:
            if len(step) == 2:
                key, delay = step
                cmd = 'Click'
            else:
                key, delay, cmd = step
            res = self.samsung_send_key(key, cmd=cmd)
            if not res.get('ok'):
                res['sent'] = sent
                return res
            sent.append(f'{key}:{cmd}' if cmd != 'Click' else key)
            if delay and delay > 0:
                time.sleep(float(delay))
        return {
            'ok': True,
            'sent': sent,
            'output': 'Sequence sent: ' + ' -> '.join(sent),
        }

    def samsung_action(self, action_id):
        key = str(action_id or '').strip()
        seq = self.SAMSUNG_SEQUENCES.get(key)
        if not seq:
            return {'ok': False, 'error': f'Unknown Samsung action: {action_id}'}
        res = self.samsung_send_sequence(seq)
        if res.get('ok'):
            self._logger.info('Samsung action %s: %s', key, res.get('output'))
        return res

    # ── Samsung Tizen SDB (26101), Certificates & Belet App ─────────────────

    def _sam_log(self, msg):
        with self._sam_log_lock:
            self._sam_logs.append(str(msg))
            if len(self._sam_logs) > 300:
                self._sam_logs = self._sam_logs[-300:]

    def read_samsung_logs(self):
        with self._sam_log_lock:
            out = list(self._sam_logs)
            self._sam_logs.clear()
        return {'logs': out}

    def _resolve_samsung_ip(self, ip=None):
        cand = str(ip or '').strip() or self.samsung_ip or str(self.load_settings().get('samsung_ip') or '').strip()
        clean = self._normalize_ip(cand)
        if not clean:
            raise ValueError('Enter a valid Samsung TV IP address.')
        return clean

    def _samsung_cert_manager(self):
        return SamsungCertManager(self._data_dir())

    def _belet_wgt_icon(self):
        for rel in ('assets/belet_large_icon.png', 'assets/belet_icon.png'):
            p = resource(rel)
            if os.path.isfile(p):
                with open(p, 'rb') as f:
                    return f.read()
        return None

    def _alemtv_wgt_icon(self):
        for rel in ('assets/alemtv_large_icon.png', 'assets/alemtv_icon.png'):
            p = resource(rel)
            if os.path.isfile(p):
                with open(p, 'rb') as f:
                    return f.read()
        return None

    def get_local_ip_for_tv(self, tv_ip=None):
        target = str(tv_ip or '').strip() or self.samsung_ip or '192.168.1.101'
        return {'ok': True, 'pc_ip': _tizen_local_ip(target)}

    def cancel_samsung_auth(self):
        self._samsung_auth_stop.set()
        return {'ok': True}

    def check_samsung_dev_mode(self, ip=None):
        try:
            clean_ip = self._resolve_samsung_ip(ip)
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}

        pc_ip = _tizen_local_ip(clean_ip)
        info = fetch_samsung_device_info(clean_ip, timeout=2.2) or {}
        dev_mode = info.get('developer_mode', '')
        dev_ip = info.get('developer_ip', '')
        model = info.get('model') or 'Samsung Smart TV'
        cert_mgr = self._samsung_cert_manager()

        lines = [f'[INFO] PC LAN IP: {pc_ip} | TV: {clean_ip} ({model})']
        if dev_mode or dev_ip:
            lines.append(f'[API] developerMode={dev_mode or "?"} developerIP={dev_ip or "?"}')
            if dev_ip and dev_ip != pc_ip and dev_ip != '0.0.0.0':
                lines.append(f'[!] TV Host IP ({dev_ip}) differs from this PC ({pc_ip}). Update Host IP on TV!')

        try:
            with SdbClient(clean_ip, timeout=6.0) as sdb:
                caps = sdb.capability()
                duid = sdb.get_duid(caps=caps)
                platform_ver = caps.get('platform_version', '')
                sdk_toolpath = sdb.resolve_sdk_toolpath(caps)
                applist = ''
                try:
                    applist = sdb.list_apps()
                except Exception:
                    pass
                belet_installed = BELET_PKG_ID in applist
                saved = cert_mgr.find_saved_samsung_certs(duid)
                lines.append(f'[+] SDB 26101 OPEN | DUID={duid} | Tizen={platform_ver or "?"} | toolpath={sdk_toolpath}')
                if saved:
                    lines.append(f'[+] Samsung certificate ready: {saved["source"]}')
                else:
                    lines.append('[i] No Samsung certificate cached yet for this DUID (will auto-create or use SDK on Tizen < 7).')
                if belet_installed:
                    lines.append(f'[+] Belet ({BELET_PKG_ID}) is currently installed on this TV.')
                return {
                    'ok': True,
                    'sdb_open': True,
                    'ip': clean_ip,
                    'pc_ip': pc_ip,
                    'duid': duid,
                    'platform_version': platform_ver,
                    'sdk_toolpath': sdk_toolpath,
                    'developer_mode': dev_mode,
                    'developer_ip': dev_ip,
                    'has_cert': bool(saved),
                    'cert_source': saved['source'] if saved else '',
                    'belet_installed': belet_installed,
                    'output': '\n'.join(lines),
                }
        except Exception as exc:
            err_s = str(exc)
            lines.append(f'[!] SDB 26101 unavailable: {err_s}')
            if 'closed' in err_s.lower() or 'clse' in err_s.lower():
                lines.append(
                    f'[i] TV accepted TCP but closed the SDB stream — check Host PC IP on TV matches "{pc_ip}", '
                    f'close any competing Tizen Studio/sdb process on PC, then reboot TV (hold Power 5s).'
                )
            else:
                lines.append(
                    f'[i] On Samsung TV: Apps -> press 1 2 3 4 5 -> Developer Mode: ON -> '
                    f'Host PC IP: {pc_ip} -> OK -> hold Power 5s to reboot TV.'
                )
            return {
                'ok': False,
                'sdb_open': False,
                'ip': clean_ip,
                'pc_ip': pc_ip,
                'developer_mode': dev_mode,
                'developer_ip': dev_ip,
                'error': err_s,
                'output': '\n'.join(lines),
            }

    def samsung_auth_create_cert(self, ip=None, force=False, timeout=240):
        try:
            clean_ip = self._resolve_samsung_ip(ip)
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}

        cert_mgr = self._samsung_cert_manager()
        self._samsung_auth_stop.clear()
        lines = []
        try:
            with SdbClient(clean_ip, timeout=8.0) as sdb:
                caps = sdb.capability()
                duid = sdb.get_duid(caps=caps)
            lines.append(f'[+] SDB connected · DUID: {duid}')
            self._sam_log(f'[CERT] TV DUID: {duid}')

            if not force:
                existing = cert_mgr.find_saved_samsung_certs(duid)
                if existing:
                    a_sum = _format_chain_summary(existing.get('author_certs'))
                    d_sum = _format_chain_summary(existing.get('dist_certs'))
                    msg = f'[+] Valid Samsung certificate already cached for DUID {duid} ({existing["source"]}).'
                    lines.append(msg)
                    lines.append(f'[+] Author chain: {a_sum}')
                    lines.append(f'[+] Distributor chain: {d_sum}')
                    self._sam_log(f'[CERT] Cached chain verified · Author ({a_sum}) | Dist ({d_sum})')
                    return {
                        'ok': True,
                        'duid': duid,
                        'already_exists': True,
                        'source': existing['source'],
                        'output': '\n'.join(lines),
                    }

            self._sam_log('[CERT] Preparing Samsung VD CA certificates...')

            def on_url(url):
                self._sam_log('[CERT] Browser opened for Samsung Account sign-in (port 4794):')
                self._sam_log('[CERT] ' + url)

            bundle = cert_mgr.sign_in_and_provision(
                duid,
                open_browser=True,
                timeout=timeout,
                stop_event=self._samsung_auth_stop,
                url_cb=on_url,
            )
            a_sum = _format_chain_summary(bundle.get('author_certs'))
            d_sum = _format_chain_summary(bundle.get('dist_certs'))
            lines.append(f'[+] Samsung certificate created & saved to {bundle["source"]}')
            lines.append(f'[+] Author chain: {a_sum}')
            lines.append(f'[+] Distributor chain: {d_sum}')
            self._sam_log(f'[CERT] Provisioned Author ({a_sum}) | Dist ({d_sum})')
            return {
                'ok': True,
                'duid': duid,
                'source': bundle['source'],
                'output': '\n'.join(lines),
            }
        except Exception as exc:
            lines.append(f'[!] Certificate creation failed: {exc}')
            return {
                'ok': False,
                'error': str(exc),
                'output': '\n'.join(lines),
            }

    def install_samsung_belet(self, ip=None, target_url=BELET_URL, cert_mode='auto'):
        try:
            clean_ip = self._resolve_samsung_ip(ip)
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}

        pkg_id = BELET_PKG_ID
        app_id = BELET_APP_ID
        pc_ip = _tizen_local_ip(clean_ip)
        cert_mgr = self._samsung_cert_manager()
        self._samsung_auth_stop.clear()
        lines = [f'[+] Preparing Belet (.wgt) for Samsung TV {clean_ip} (PC IP {pc_ip})...']
        try:
            with SdbClient(clean_ip, timeout=10.0) as sdb:
                caps = sdb.capability()
                duid = sdb.get_duid(caps=caps)
                platform_ver = caps.get('platform_version', '')
                sdk_toolpath = sdb.resolve_sdk_toolpath(caps)
                lines.append(f'[+] SDB 26101 connected · DUID={duid} · Tizen={platform_ver or "?"} · path={sdk_toolpath}')
                self._sam_log(f'[SDB] Connected to {clean_ip} (DUID={duid}, Tizen={platform_ver or "?"})')

                ver_num = None
                m_ver = re.match(r'(\d+(?:\.\d+)?)', str(platform_ver or ''))
                if m_ver:
                    try:
                        ver_num = float(m_ver.group(1))
                    except ValueError:
                        ver_num = None

                bundle = cert_mgr.find_saved_samsung_certs(duid)
                used_sdk_local = False

                if bundle is not None:
                    lines.append(f'[+] Using saved Samsung certificate: {bundle["source"]}')
                else:
                    if cert_mode != 'samsung' and ver_num is not None and ver_num < 7.0:
                        try:
                            self._sam_log('[CERT] Tizen < 7.0 detected — trying zero-login Tizen SDK local certificate...')
                            bundle = cert_mgr.ensure_tizen_sdk_certs()
                            used_sdk_local = True
                            lines.append('[+] Using Tizen SDK local certificate (no Samsung login required)')
                        except Exception as sdk_exc:
                            lines.append(f'[i] Tizen SDK local cert skipped ({sdk_exc}); using Samsung sign-in...')

                    if bundle is None:
                        self._sam_log('[CERT] Samsung Account sign-in required for this TV. Opening browser...')
                        bundle = cert_mgr.sign_in_and_provision(
                            duid,
                            open_browser=True,
                            timeout=240.0,
                            stop_event=self._samsung_auth_stop,
                            url_cb=lambda u: self._sam_log('[CERT] Sign-in URL: ' + u),
                        )
                        lines.append(f'[+] Samsung certificate saved: {bundle["source"]}')

                # Prefer the fullscreen in-app proxy. If the TV rejects the service
                # manifest, retry with the service-free in-app WebView package.
                enable_service = True
                remote_wgt = f'{sdk_toolpath}/{pkg_id}.wgt'

                def _build_sign_push(use_service, active_bundle):
                    u_wgt = build_belet_wgt(
                        target_url=target_url,
                        pkg_id=pkg_id,
                        app_name='Belet',
                        icon_bytes=self._belet_wgt_icon(),
                        enable_service=use_service,
                        tv_ip=clean_ip,
                    )
                    s_wgt = sign_wgt_bytes(
                        u_wgt,
                        active_bundle['author_key'],
                        active_bundle['author_certs'],
                        active_bundle['dist_key'],
                        active_bundle['dist_certs'],
                    )
                    verify_wgt_signatures(s_wgt)
                    a_sum = _format_chain_summary(active_bundle.get('author_certs'))
                    d_sum = _format_chain_summary(active_bundle.get('dist_certs'))
                    lines.append(f'[+] Signed {pkg_id}.wgt ({len(s_wgt) // 1024} KB, service={"on" if use_service else "fallback"})')
                    lines.append(f'[+] Author chain: {a_sum} | Distributor chain: {d_sum}')
                    self._sam_log(f'[WGT] Signed {pkg_id}.wgt ({len(s_wgt) // 1024} KB) · Author ({a_sum}) | Dist ({d_sum}). Uploading via SDB...')
                    sdb.push_bytes(s_wgt, remote_wgt)
                    lines.append(f'[+] Uploaded to {remote_wgt}')
                    return u_wgt

                unsigned_wgt = _build_sign_push(enable_service, bundle)
                self._sam_log(f'[SDB] Installing {pkg_id} on TV...')

                install_out = sdb.install_wgt(pkg_id, remote_wgt, timeout=120.0)
                if install_out.strip():
                    lines.extend(install_out.strip().splitlines())
                diag = diagnose_install_output(install_out, pkg_id)

                if enable_service and diag['status'] in ('manifest_error', 'api_mismatch'):
                    reason_line = (install_out or '').strip().splitlines()[-1] if (install_out or '').strip() else diag['status']
                    self._sam_log(f'[WGT] TV rejected service manifest ({diag["status"]}: {reason_line}) — rebuilding pure-WebView fallback .wgt...')
                    lines.append(f'[i] TV firmware rejected background service manifest ({reason_line}); retrying pure-WebView package...')
                    enable_service = False
                    unsigned_wgt = _build_sign_push(False, bundle)
                    install_out = sdb.install_wgt(pkg_id, remote_wgt, timeout=120.0)
                    if install_out.strip():
                        lines.extend(install_out.strip().splitlines())
                    diag = diagnose_install_output(install_out, pkg_id)

                if diag['status'] == 'cert_mismatch':
                    self._sam_log('[SDB] Existing Belet has different cert (118012). Uninstalling old copy and retrying...')
                    lines.append('[i] Removing previous Belet installation (certificate mismatch) and retrying...')
                    try:
                        sdb.uninstall_app(pkg_id)
                    except Exception:
                        pass
                    install_out = sdb.install_wgt(pkg_id, remote_wgt, timeout=120.0)
                    if install_out.strip():
                        lines.extend(install_out.strip().splitlines())
                    diag = diagnose_install_output(install_out, pkg_id)

                elif diag['status'] == 'cert_invalid_chain' and (
                    used_sdk_local or (bundle.get('source') and os.path.abspath(str(bundle['source'])) != os.path.abspath(cert_mgr.cert_dir))
                ):
                    self._sam_log('[CERT] TV rejected cert chain (118/-12). Launching Samsung Account sign-in...')
                    lines.append('[i] TV rejected previous certificate chain; provisioning fresh Samsung certificate...')
                    bundle = cert_mgr.sign_in_and_provision(
                        duid,
                        open_browser=True,
                        timeout=240.0,
                        stop_event=self._samsung_auth_stop,
                        url_cb=lambda u: self._sam_log('[CERT] Sign-in URL: ' + u),
                    )
                    signed_wgt = sign_wgt_bytes(
                        unsigned_wgt,
                        bundle['author_key'],
                        bundle['author_certs'],
                        bundle['dist_key'],
                        bundle['dist_certs'],
                    )
                    verify_wgt_signatures(signed_wgt)
                    sdb.push_bytes(signed_wgt, remote_wgt)
                    install_out = sdb.install_wgt(pkg_id, remote_wgt, timeout=120.0)
                    if install_out.strip():
                        lines.extend(install_out.strip().splitlines())
                    diag = diagnose_install_output(install_out, pkg_id)

                applist_out = ''
                try:
                    applist_out = sdb.list_apps()
                except Exception:
                    pass

                installed_ok = (diag['status'] == 'ok') or (pkg_id in applist_out)
                if not installed_ok:
                    # Some Tizen firmwares expect full app_id (<pkg>.<name>) instead of 10-char pkg_id
                    try:
                        self._sam_log(f'[SDB] Retrying vd_appinstall with app ID {app_id}...')
                        install_out_app = sdb.install_wgt(app_id, remote_wgt, timeout=120.0)
                        if install_out_app.strip():
                            lines.extend(install_out_app.strip().splitlines())
                        diag_app = diagnose_install_output(install_out_app, pkg_id)
                        if diag_app['status'] == 'ok':
                            diag = diag_app
                            installed_ok = True
                        else:
                            try:
                                applist_out = sdb.list_apps()
                                if pkg_id in applist_out:
                                    installed_ok = True
                            except Exception:
                                pass
                    except Exception:
                        pass

                if not installed_ok:
                    reason = diag.get('reason') or 'Samsung TV did not complete Belet installation.'
                    if diag['status'] in ('cert_not_yet_valid', 'cert_expired'):
                        reason += ' Check TV Date/Time & internet connection.'
                    elif diag['status'] == 'pkg_blocked':
                        reason += ' Uninstall any old Belet copy from TV Apps or run Smart Hub reset.'
                    return {
                        'ok': False,
                        'duid': duid,
                        'diagnostic': diag['status'],
                        'error': reason,
                        'output': '\n'.join(lines),
                    }

                lines.append(f'[+] Belet ({app_id}) installed successfully!')
                launch_note = ''
                try:
                    launch_note = sdb.launch_app(app_id)
                    lines.append(f'[+] Launched {app_id}: {launch_note}')
                except Exception as lex:
                    lines.append(f'[i] Installed OK (auto-launch note: {lex})')

                return {
                    'ok': True,
                    'duid': duid,
                    'app_id': app_id,
                    'pkg_id': pkg_id,
                    'output': '\n'.join(lines),
                }
        except Exception as exc:
            err = str(exc)
            if '26101' in err or 'timed out' in err.lower() or 'refused' in err.lower():
                lines.append(
                    f'[i] Enable Developer Mode on Samsung TV: Apps -> 1 2 3 4 5 -> Developer Mode ON -> '
                    f'Host PC IP: {pc_ip} -> hold Power 5s to reboot TV.'
                )
            lines.append(f'[!] Belet install failed: {err}')
            return {'ok': False, 'error': err, 'output': '\n'.join(lines)}

    def launch_samsung_belet(self, ip=None):
        try:
            clean_ip = self._resolve_samsung_ip(ip)
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}
        try:
            with SdbClient(clean_ip, timeout=10.0) as sdb:
                reply = sdb.launch_app(BELET_APP_ID)
            return {
                'ok': True,
                'app_id': BELET_APP_ID,
                'output': f'[+] Launched Belet ({BELET_APP_ID}): {reply}',
            }
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': f'[!] Launch failed: {exc}'}

    def remove_samsung_belet(self, ip=None):
        try:
            clean_ip = self._resolve_samsung_ip(ip)
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}
        try:
            with SdbClient(clean_ip, timeout=10.0) as sdb:
                reply = sdb.uninstall_app(BELET_PKG_ID)
            return {
                'ok': True,
                'pkg_id': BELET_PKG_ID,
                'output': f'[+] Removed Belet ({BELET_PKG_ID}): {reply.strip() or "done"}',
            }
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': f'[!] Uninstall failed: {exc}'}

    def build_samsung_alemtv_wgt(self, target_url=ALEMTV_DEFAULT_PORTAL):
        clean_url = self._normalize_portal_url(target_url)
        return build_alemtv_wgt(
            target_url=clean_url,
            pkg_id=ALEMTV_SAMSUNG_PKG_ID,
            app_name=ALEMTV_SAMSUNG_APP_NAME,
            icon_bytes=self._alemtv_wgt_icon(),
            version=ALEMTV_SAMSUNG_VERSION,
            display_name=ALEMTV_SAMSUNG_DISPLAY_NAME,
        )

    def install_samsung_alemtv(self, ip=None, target_url=ALEMTV_DEFAULT_PORTAL, cert_mode='auto', _callback=False):
        try:
            clean_ip = self._resolve_samsung_ip(ip)
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}

        clean_url = self._normalize_portal_url(target_url)
        pkg_id = msb_callback.SAMSUNG_PKG_ID if _callback else ALEMTV_SAMSUNG_PKG_ID
        app_id = msb_callback.SAMSUNG_APP_ID if _callback else ALEMTV_SAMSUNG_APP_ID
        app_name = "MSB Callback" if _callback else "Alem TV"
        pc_ip = _tizen_local_ip(clean_ip)
        cert_mgr = self._samsung_cert_manager()
        self._samsung_auth_stop.clear()
        lines = [f'[+] Preparing {app_name} (.wgt) for Samsung TV {clean_ip} (PC IP {pc_ip})' + ('' if _callback else f', portal {clean_url}') + '...']
        try:
            with SdbClient(clean_ip, timeout=10.0) as sdb:
                caps = sdb.capability()
                duid = sdb.get_duid(caps=caps)
                platform_ver = caps.get('platform_version', '')
                sdk_toolpath = sdb.resolve_sdk_toolpath(caps)
                lines.append(f'[+] SDB 26101 connected · DUID={duid} · Tizen={platform_ver or "?"} · path={sdk_toolpath}')
                self._sam_log(f'[SDB] Connected to {clean_ip} (DUID={duid}, Tizen={platform_ver or "?"})')

                ver_num = None
                m_ver = re.match(r'(\d+(?:\.\d+)?)', str(platform_ver or ''))
                if m_ver:
                    try:
                        ver_num = float(m_ver.group(1))
                    except ValueError:
                        ver_num = None

                bundle = cert_mgr.find_saved_samsung_certs(duid)
                used_sdk_local = False

                if bundle is not None:
                    lines.append(f'[+] Using saved Samsung certificate: {bundle["source"]}')
                else:
                    if cert_mode != 'samsung' and ver_num is not None and ver_num < 7.0:
                        try:
                            self._sam_log('[CERT] Tizen < 7.0 detected — trying zero-login Tizen SDK local certificate...')
                            bundle = cert_mgr.ensure_tizen_sdk_certs()
                            used_sdk_local = True
                            lines.append('[+] Using Tizen SDK local certificate (no Samsung login required)')
                        except Exception as sdk_exc:
                            lines.append(f'[i] Tizen SDK local cert skipped ({sdk_exc}); using Samsung sign-in...')

                    if bundle is None:
                        self._sam_log('[CERT] Samsung Account sign-in required for this TV. Opening browser...')
                        bundle = cert_mgr.sign_in_and_provision(
                            duid,
                            open_browser=True,
                            timeout=240.0,
                            stop_event=self._samsung_auth_stop,
                            url_cb=lambda u: self._sam_log('[CERT] Sign-in URL: ' + u),
                        )
                        lines.append(f'[+] Samsung certificate saved: {bundle["source"]}')

                remote_wgt = f'{sdk_toolpath}/{pkg_id}.wgt'
                u_wgt = msb_callback.build_wgt() if _callback else self.build_samsung_alemtv_wgt(target_url=clean_url)
                s_wgt = sign_wgt_bytes(
                    u_wgt,
                    bundle['author_key'],
                    bundle['author_certs'],
                    bundle['dist_key'],
                    bundle['dist_certs'],
                )
                verify_wgt_signatures(s_wgt)
                a_sum = _format_chain_summary(bundle.get('author_certs'))
                d_sum = _format_chain_summary(bundle.get('dist_certs'))
                lines.append(f'[+] Signed {pkg_id}.wgt ({len(s_wgt) // 1024} KB)')
                lines.append(f'[+] Author chain: {a_sum} | Distributor chain: {d_sum}')
                self._sam_log(f'[WGT] Signed {pkg_id}.wgt ({len(s_wgt) // 1024} KB) · Author ({a_sum}) | Dist ({d_sum}). Uploading via SDB...')
                sdb.push_bytes(s_wgt, remote_wgt)
                lines.append(f'[+] Uploaded to {remote_wgt}')

                self._sam_log(f'[SDB] Installing {pkg_id} on TV...')
                install_out = sdb.install_wgt(pkg_id, remote_wgt, timeout=120.0)
                if install_out.strip():
                    lines.extend(install_out.strip().splitlines())
                diag = diagnose_install_output(install_out, pkg_id)

                if diag['status'] == 'cert_mismatch':
                    self._sam_log(f'[SDB] Existing {pkg_id} has different cert. Uninstalling old copy and retrying...')
                    lines.append(f'[i] Removing previous {pkg_id} installation (certificate mismatch) and retrying...')
                    try:
                        sdb.uninstall_app(pkg_id)
                    except Exception:
                        pass
                    install_out = sdb.install_wgt(pkg_id, remote_wgt, timeout=120.0)
                    if install_out.strip():
                        lines.extend(install_out.strip().splitlines())
                    diag = diagnose_install_output(install_out, pkg_id)

                elif diag['status'] == 'cert_invalid_chain' and (
                    used_sdk_local or (bundle.get('source') and os.path.abspath(str(bundle['source'])) != os.path.abspath(cert_mgr.cert_dir))
                ):
                    self._sam_log('[CERT] TV rejected cert chain. Launching Samsung Account sign-in...')
                    lines.append('[i] TV rejected previous certificate chain; provisioning fresh Samsung certificate...')
                    bundle = cert_mgr.sign_in_and_provision(
                        duid,
                        open_browser=True,
                        timeout=240.0,
                        stop_event=self._samsung_auth_stop,
                        url_cb=lambda u: self._sam_log('[CERT] Sign-in URL: ' + u),
                    )
                    signed_wgt = sign_wgt_bytes(
                        u_wgt,
                        bundle['author_key'],
                        bundle['author_certs'],
                        bundle['dist_key'],
                        bundle['dist_certs'],
                    )
                    verify_wgt_signatures(signed_wgt)
                    sdb.push_bytes(signed_wgt, remote_wgt)
                    install_out = sdb.install_wgt(pkg_id, remote_wgt, timeout=120.0)
                    if install_out.strip():
                        lines.extend(install_out.strip().splitlines())
                    diag = diagnose_install_output(install_out, pkg_id)

                applist_out = ''
                try:
                    applist_out = sdb.list_apps()
                except Exception:
                    pass

                installed_ok = (diag['status'] == 'ok') or (pkg_id in applist_out)
                if not installed_ok:
                    try:
                        self._sam_log(f'[SDB] Retrying vd_appinstall with app ID {app_id}...')
                        install_out_app = sdb.install_wgt(app_id, remote_wgt, timeout=120.0)
                        if install_out_app.strip():
                            lines.extend(install_out_app.strip().splitlines())
                        diag_app = diagnose_install_output(install_out_app, pkg_id)
                        if diag_app['status'] == 'ok':
                            diag = diag_app
                            installed_ok = True
                        else:
                            try:
                                applist_out = sdb.list_apps()
                                if pkg_id in applist_out:
                                    installed_ok = True
                            except Exception:
                                pass
                    except Exception:
                        pass

                if not installed_ok:
                    reason = diag.get('reason') or f'Samsung TV did not complete {app_name} installation.'
                    if diag['status'] in ('cert_not_yet_valid', 'cert_expired'):
                        reason += ' Check TV Date/Time & internet connection.'
                    elif diag['status'] == 'pkg_blocked':
                        reason += f' Check for a blocked or conflicting {app_name} package on TV.'
                    return {
                        'ok': False,
                        'duid': duid,
                        'diagnostic': diag['status'],
                        'error': reason,
                        'output': '\n'.join(lines),
                    }

                lines.append(f'[+] {app_name} ({app_id}) installed successfully!')
                launch_note = ''
                try:
                    launch_note = sdb.launch_app(app_id)
                    lines.append(f'[+] Launched {app_id}: {launch_note}')
                except Exception as lex:
                    lines.append(f'[i] Installed OK (auto-launch note: {lex})')

                return {
                    'ok': True,
                    'duid': duid,
                    'app_id': app_id,
                    'pkg_id': pkg_id,
                    'output': '\n'.join(lines),
                }
        except Exception as exc:
            err = str(exc)
            if '26101' in err or 'timed out' in err.lower() or 'refused' in err.lower():
                lines.append(
                    f'[i] Enable Developer Mode on Samsung TV: Apps -> 1 2 3 4 5 -> Developer Mode ON -> '
                    f'Host PC IP: {pc_ip} -> hold Power 5s to reboot TV.'
                )
            lines.append(f'[!] {app_name} install failed: {err}')
            return {'ok': False, 'error': err, 'output': '\n'.join(lines)}

    def install_samsung_callback(self, ip=None):
        return self.install_samsung_alemtv(ip=ip, _callback=True)

    def launch_samsung_alemtv(self, ip=None):
        try:
            clean_ip = self._resolve_samsung_ip(ip)
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}
        try:
            with SdbClient(clean_ip, timeout=10.0) as sdb:
                reply = sdb.launch_app(ALEMTV_SAMSUNG_APP_ID)
            return {
                'ok': True,
                'app_id': ALEMTV_SAMSUNG_APP_ID,
                'output': f'[+] Launched Alem TV ({ALEMTV_SAMSUNG_APP_ID}): {reply}',
            }
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': f'[!] Launch failed: {exc}'}

    def remove_samsung_alemtv(self, ip=None):
        try:
            clean_ip = self._resolve_samsung_ip(ip)
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}
        try:
            with SdbClient(clean_ip, timeout=10.0) as sdb:
                reply = sdb.uninstall_app(ALEMTV_SAMSUNG_PKG_ID)
            return {
                'ok': True,
                'pkg_id': ALEMTV_SAMSUNG_PKG_ID,
                'output': f'[+] Removed Alem TV ({ALEMTV_SAMSUNG_PKG_ID}): {reply.strip() or "done"}',
            }
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': f'[!] Uninstall failed: {exc}'}

    def _samsung_catalog_manager(self):
        return SamsungCatalogManager(self._data_dir())

    def get_samsung_catalog(self, force_refresh=False):
        try:
            catalog = self._samsung_catalog_manager().get_catalog(force_refresh=bool(force_refresh))
            settings = self.load_settings()
            show_adult = bool(settings.get('samsung_catalog_show_adult', False))
            saved_map = settings.get('samsung_catalog_settings')
            if not isinstance(saved_map, dict):
                saved_map = {}
            groups = build_catalog_groups(catalog.get('apps'), show_adult=show_adult)
            return {
                'ok': True,
                'catalog': catalog,
                'groups': groups,
                'show_adult': show_adult,
                'saved_settings': saved_map,
                'repo_url': CATALOG_REPO_URL,
            }
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'repo_url': CATALOG_REPO_URL}

    def set_samsung_catalog_preferences(self, show_adult=None):
        updates = {}
        if show_adult is not None:
            updates['samsung_catalog_show_adult'] = bool(show_adult)
        saved = self.save_settings(updates) if updates else self.load_settings()
        return {'ok': True, 'show_adult': bool(saved.get('samsung_catalog_show_adult', False))}

    def _save_catalog_app_user_values(self, app_entry, user_values):
        if not isinstance(user_values, dict):
            return
        fields = {f['id']: f for f in (app_entry.get('user_settings_fields') or ())}
        storable = {}
        for k, v in user_values.items():
            fmeta = fields.get(k) or {}
            if fmeta.get('secret'):
                continue
            val = '' if v is None else str(v).strip()
            if val:
                storable[k] = val
        cfg = self.load_settings()
        saved_map = dict(cfg.get('samsung_catalog_settings') or {})
        key = app_entry.get('group') or app_entry.get('file')
        if key:
            saved_map[key] = storable
            self.save_settings({'samsung_catalog_settings': saved_map})

    def check_samsung_tv_installed(self, ip=None):
        try:
            clean_ip = self._resolve_samsung_ip(ip)
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}
        try:
            with SdbClient(clean_ip, timeout=8.0) as sdb:
                caps = sdb.capability()
                duid = sdb.get_duid(caps=caps)
                platform_ver = caps.get('platform_version', '')
                raw_applist = sdb.list_apps()
            parsed = parse_vd_applist(raw_applist)
            return {
                'ok': True,
                'ip': clean_ip,
                'duid': duid,
                'platform_version': platform_ver,
                'package_ids': parsed['package_ids'],
                'app_ids': parsed['app_ids'],
                'output': f'[+] SDB {clean_ip} | DUID={duid} | Tizen={platform_ver or "?"} | Found {len(parsed["package_ids"])} package(s)',
            }
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': f'[!] SDB check failed: {exc}'}

    def install_samsung_catalog_app(
        self,
        ip=None,
        file_name='',
        user_values=None,
        force_version_override=False,
        launch=False,
    ):
        lines = []
        try:
            clean_ip = self._resolve_samsung_ip(ip)
            fname = safe_asset_filename(file_name)
        except (ValueError, CatalogError) as exc:
            return {'ok': False, 'error': str(exc)}

        try:
            cat_mgr = self._samsung_catalog_manager()
            catalog = cat_mgr.get_catalog(force_refresh=False)

            # Never install packages listed under removed[]
            for rem in catalog.get('removed') or ():
                if fname in (rem.get('files') or ()):
                    msg = f'{fname} was removed from the catalog ({rem.get("reason_en")}).'
                    return {'ok': False, 'removed': True, 'error': msg, 'output': f'[!] {msg}'}

            app_entry = next((a for a in (catalog.get('apps') or ()) if a.get('file') == fname), None)
            if app_entry is None:
                return {'ok': False, 'error': f'Package {fname} was not found in the Samsung catalog.'}

            if app_entry.get('has_user_settings') and not app_entry.get('user_settings_valid'):
                return {
                    'ok': False,
                    'error': app_entry.get('user_settings_error') or 'Invalid user_settings definition in catalog.',
                }

            specs = app_entry.get('user_settings') or ()
            if specs:
                # Validate user_values before downloading/signing; do not log secret inputs.
                validate_user_values(specs, user_values)
                self._save_catalog_app_user_values(app_entry, user_values)

            pc_ip = _tizen_local_ip(clean_ip)
            lines.append(f'[+] Preparing {app_entry.get("name") or fname} ({fname}) for Samsung TV {clean_ip}...')
            if app_entry.get('is_root'):
                lines.append('[i] Root-flagged app: ensure TV Developer Mode Host PC IP matches this app\'s instructions (often 127.0.0.1).')

            require_digest = bool(catalog.get('digests_available', True))
            pkg_bytes, sha_hex, verified = cat_mgr.download_and_verify_package(app_entry, require_digest=require_digest)
            if verified:
                lines.append(f'[+] Verified SHA-256 ({sha_hex[:12]}...) · {len(pkg_bytes) // 1024} KB')
            else:
                lines.append(f'[i] Downloaded {fname} ({len(pkg_bytes) // 1024} KB; API rate limit skipped asset digest check)')

            pkg_meta = validate_tizen_package(pkg_bytes, allow_tpk=True)
            pkg_kind = pkg_meta['kind']
            pkg_id = pkg_meta['pkg_id'] or app_entry.get('package_id') or ''
            app_id = pkg_meta['app_id'] or app_entry.get('app_id') or pkg_id

            if specs:
                pkg_bytes, _ = apply_user_settings_to_package(pkg_bytes, specs, user_values)
                pkg_meta = validate_tizen_package(pkg_bytes, allow_tpk=True)
                pkg_id = pkg_meta['pkg_id'] or pkg_id
                app_id = pkg_meta['app_id'] or app_id
                lines.append(f'[+] Applied {len(app_entry.get("user_settings_fields") or ())} custom setting(s) into {pkg_kind.upper()} package.')

            cert_mgr = self._samsung_cert_manager()
            self._samsung_auth_stop.clear()
            req_ver = app_entry.get('required_version') or pkg_meta.get('required_version') or ''
            req_level = app_entry.get('cert_level') or 'public'

            with SdbClient(clean_ip, timeout=10.0) as sdb:
                caps = sdb.capability()
                duid = sdb.get_duid(caps=caps)
                platform_ver = caps.get('platform_version', '')
                sdk_toolpath = sdb.resolve_sdk_toolpath(caps)
                if not re.fullmatch(r'/[A-Za-z0-9_./-]+', sdk_toolpath) or '..' in sdk_toolpath.split('/'):
                    raise ValueError('Invalid SDK upload path returned by TV.')
                lines.append(f'[+] SDB 26101 connected · DUID={duid} · Tizen={platform_ver or "?"} · path={sdk_toolpath}')
                self._sam_log(f'[CATALOG] Connected to {clean_ip} (DUID={duid}, Tizen={platform_ver or "?"}) for {fname}')

                if req_ver and is_version_below(platform_ver, req_ver) and not force_version_override:
                    warn_msg = f'{app_entry.get("name") or fname} requires Tizen {req_ver}+, but your TV reports Tizen {platform_ver}.'
                    lines.append('[!] ' + warn_msg)
                    return {
                        'ok': False,
                        'needs_version_confirm': True,
                        'tv_version': platform_ver,
                        'required_version': req_ver,
                        'pkg_id': pkg_id,
                        'app_id': app_id,
                        'error': warn_msg,
                        'output': '\n'.join(lines),
                    }

                bundle = cert_mgr.find_saved_samsung_certs(duid, cert_level=req_level)
                used_partner_fallback = False
                ver_num = None
                m_ver = re.match(r'(\d+(?:\.\d+)?)', str(platform_ver or ''))
                if m_ver:
                    try:
                        ver_num = float(m_ver.group(1))
                    except ValueError:
                        ver_num = None

                if bundle is not None:
                    lines.append(f'[+] Using saved {bundle.get("cert_level", req_level)} certificate: {bundle["source"]}')
                else:
                    if req_level == 'public' and ver_num is not None and ver_num < 7.0:
                        try:
                            self._sam_log('[CERT] Tizen < 7.0 detected — trying zero-login Tizen SDK certificate...')
                            bundle = cert_mgr.ensure_tizen_sdk_certs()
                            lines.append('[+] Using Tizen SDK local certificate (no Samsung login required)')
                        except Exception as sdk_exc:
                            lines.append(f'[i] Tizen SDK local cert skipped ({sdk_exc}); using Samsung sign-in...')

                    if bundle is None:
                        self._sam_log(f'[CERT] Samsung Account sign-in required ({req_level}) for DUID {duid}...')
                        try:
                            bundle = cert_mgr.sign_in_and_provision(
                                duid,
                                open_browser=True,
                                timeout=240.0,
                                stop_event=self._samsung_auth_stop,
                                url_cb=lambda u: self._sam_log('[CERT] Sign-in URL: ' + u),
                                cert_level=req_level,
                            )
                            lines.append(f'[+] Provisioned {req_level} certificate: {bundle["source"]}')
                        except SamsungPartnerPrivilegeError as pexc:
                            lines.append(f'[!] Samsung rejected Partner certificate provisioning ({pexc}); falling back to Public cert...')
                            used_partner_fallback = True
                            bundle = cert_mgr.find_saved_samsung_certs(duid, cert_level='public')
                            if bundle is None and getattr(pexc, 'token_info', None):
                                bundle = cert_mgr.provision_with_oauth_token(duid, pexc.token_info, cert_level='public')
                            if bundle is None:
                                bundle = cert_mgr.sign_in_and_provision(
                                    duid,
                                    open_browser=True,
                                    timeout=240.0,
                                    stop_event=self._samsung_auth_stop,
                                    url_cb=lambda u: self._sam_log('[CERT] Sign-in URL: ' + u),
                                    cert_level='public',
                                )

                signed = sign_wgt_bytes(
                    pkg_bytes,
                    bundle['author_key'],
                    bundle['author_certs'],
                    bundle['dist_key'],
                    bundle['dist_certs'],
                )
                verify_wgt_signatures(signed)
                a_sum = _format_chain_summary(bundle.get('author_certs'))
                d_sum = _format_chain_summary(bundle.get('dist_certs'))
                lines.append(f'[+] Signed {pkg_id}.{pkg_kind} ({len(signed) // 1024} KB) · Author ({a_sum}) | Dist ({d_sum})')

                remote_path = f'{sdk_toolpath}/{pkg_id}.{pkg_kind}'
                sdb.push_bytes(signed, remote_path)
                lines.append(f'[+] Uploaded to {remote_path}')

                result = sdb.install_wgt(pkg_id, remote_path, timeout=180.0)
                if result.strip():
                    lines.extend(result.strip().splitlines())
                diag = diagnose_install_output(result, pkg_id)

                if diag.get('status') == 'cert_mismatch':
                    lines.append(f'[i] Removing existing {pkg_id} (different signature) and retrying...')
                    try:
                        sdb.uninstall_app(pkg_id)
                    except Exception:
                        pass
                    result = sdb.install_wgt(pkg_id, remote_path, timeout=180.0)
                    if result.strip():
                        lines.extend(result.strip().splitlines())
                    diag = diagnose_install_output(result, pkg_id)

                if diag.get('status') != 'ok':
                    reason = diag.get('reason') or 'Installation did not succeed; see log.'
                    if used_partner_fallback and diag.get('status') == 'api_mismatch':
                        reason += ' This app requires a Partner-level Samsung certificate.'
                    return {'ok': False, 'error': reason, 'output': '\n'.join(lines)}

                lines.append(f'[+] Installed {app_entry.get("name") or fname} ({pkg_id}) successfully!')
                if launch and app_id:
                    try:
                        lreply = sdb.launch_app(app_id)
                        lines.append(f'[+] Launched {app_id}: {lreply}')
                    except Exception as lex:
                        lines.append(f'[i] Installed OK (launch note: {lex})')

                return {
                    'ok': True,
                    'duid': duid,
                    'pkg_id': pkg_id,
                    'app_id': app_id,
                    'pkg_kind': pkg_kind,
                    'sha256': sha_hex,
                    'cert_level': bundle.get('cert_level', req_level),
                    'output': '\n'.join(lines),
                }
        except (CatalogError, UserSettingsError, ValueError) as exc:
            lines.append(f'[!] {exc}')
            return {'ok': False, 'error': str(exc), 'output': '\n'.join(lines)}
        except Exception as exc:
            err = str(exc)
            if '26101' in err or 'timed out' in err.lower() or 'refused' in err.lower():
                pc_ip = _tizen_local_ip(clean_ip)
                lines.append(
                    f'[i] On Samsung TV: Apps -> 1 2 3 4 5 -> Developer Mode ON -> '
                    f'Host PC IP: {pc_ip} -> hold Power 5s to reboot TV.'
                )
            lines.append(f'[!] Catalog install failed: {err}')
            return {'ok': False, 'error': err, 'output': '\n'.join(lines)}

    def launch_samsung_app(self, ip=None, app_id=''):
        clean_id = str(app_id or '').strip()
        if not re.fullmatch(r'[A-Za-z0-9._-]{1,128}', clean_id):
            return {'ok': False, 'error': 'Invalid Samsung app ID.'}
        try:
            clean_ip = self._resolve_samsung_ip(ip)
            with SdbClient(clean_ip, timeout=10.0) as sdb:
                reply = sdb.launch_app(clean_id)
            return {'ok': True, 'app_id': clean_id, 'output': f'[+] Launched {clean_id}: {reply}'}
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': f'[!] Launch failed: {exc}'}

    def uninstall_samsung_app(self, ip=None, pkg_id=''):
        clean_pkg = str(pkg_id or '').strip()
        if not re.fullmatch(r'[A-Za-z0-9._-]{1,128}', clean_pkg):
            return {'ok': False, 'error': 'Invalid Samsung package ID.'}
        try:
            clean_ip = self._resolve_samsung_ip(ip)
            with SdbClient(clean_ip, timeout=10.0) as sdb:
                reply = sdb.uninstall_app(clean_pkg)
            return {
                'ok': True,
                'pkg_id': clean_pkg,
                'output': f'[+] Uninstalled {clean_pkg}: {reply.strip() or "done"}',
            }
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': f'[!] Uninstall failed: {exc}'}

    def _effective_samsung_time_upstream(self, upstream_dns=None):
        raw = str(upstream_dns or '').strip()
        if raw:
            return parse_samsung_upstream_dns(raw)
        cfg = self._get_dns_config_from_settings()
        if cfg.get('servers'):
            return parse_samsung_upstream_dns(cfg['servers'])
        return parse_samsung_upstream_dns(None)

    def get_samsung_time_status(self, tv_ip=None):
        s = self.load_settings()
        target_tv = str(tv_ip or '').strip() or self.samsung_ip or str(s.get('samsung_ip') or '192.168.1.101')
        st = self._samsung_time_server.get_status()
        if not st.get('running'):
            st['mode'] = str(s.get('samsung_time_mode', 'gateway') or 'gateway')
            st['target'] = str(s.get('samsung_time_target', 'time.cloudflare.com') or 'time.cloudflare.com')
            st['sources_text'] = str(s.get('samsung_time_sources') or ', '.join(SAMSUNG_TIME_DEFAULT_SOURCES))
            st['intercept_check'] = bool(s.get('samsung_time_intercept_check', True))
            st['upstream_dns_text'] = str(s.get('samsung_time_upstream_dns', '') or '')
            st['auto_stop_after_sync'] = bool(s.get('samsung_time_autostop', False))
            st['pc_ip'] = _tizen_local_ip(target_tv)
        else:
            st['sources_text'] = ', '.join(
                d for d in st.get('source_domains', [])
                if d not in ('cdn.samsungcloudsolution.com', 'cdn.samsungcloudsolution.net')
            ) or ', '.join(SAMSUNG_TIME_DEFAULT_SOURCES)
            st['upstream_dns_text'] = str(s.get('samsung_time_upstream_dns', '') or '')
        return st

    def save_samsung_time_settings(
        self,
        target=None,
        mode=None,
        source_domains=None,
        intercept_check=None,
        upstream_dns=None,
        auto_stop_after_sync=None,
    ):
        s = self.load_settings()
        clean_mode = 'dns_direct' if str(mode or s.get('samsung_time_mode') or 'gateway').strip().lower() == 'dns_direct' else 'gateway'
        tgt_raw = str(target if target is not None else s.get('samsung_time_target') or 'time.cloudflare.com').strip()
        spec = normalize_samsung_time_target(tgt_raw)
        if clean_mode == 'dns_direct' and spec['is_local']:
            raise ValueError('Direct DNS A-record mode needs a remote domain or IPv4 server (or use NEON Time Gateway).')
        src_raw = source_domains if source_domains is not None else s.get('samsung_time_sources')
        chk = bool(s.get('samsung_time_intercept_check', True) if intercept_check is None else intercept_check)
        parsed_sources = parse_samsung_source_domains(src_raw, intercept_check=chk)
        if spec['host'] in parsed_sources:
            raise ValueError(f'Target "{spec["host"]}" cannot be inside Samsung intercepted source domains.')
        user_sources_text = ', '.join(
            d for d in parsed_sources
            if d not in ('cdn.samsungcloudsolution.com', 'cdn.samsungcloudsolution.net')
        ) or ', '.join(SAMSUNG_TIME_DEFAULT_SOURCES)
        up_raw = str(s.get('samsung_time_upstream_dns', '') if upstream_dns is None else upstream_dns).strip()
        autostop = bool(s.get('samsung_time_autostop', False) if auto_stop_after_sync is None else auto_stop_after_sync)
        self.save_settings({
            'samsung_time_mode': clean_mode,
            'samsung_time_target': spec['raw'],
            'samsung_time_sources': user_sources_text,
            'samsung_time_intercept_check': chk,
            'samsung_time_upstream_dns': up_raw,
            'samsung_time_autostop': autostop,
        })
        return {
            'mode': clean_mode,
            'target': spec['raw'],
            'source_domains': user_sources_text,
            'intercept_check': chk,
            'upstream_dns': up_raw,
            'auto_stop_after_sync': autostop,
        }

    def start_samsung_time_override(
        self,
        target=None,
        mode=None,
        source_domains=None,
        intercept_check=True,
        upstream_dns=None,
        tv_ip=None,
        auto_stop_after_sync=None,
    ):
        try:
            saved = self.save_samsung_time_settings(
                target=target,
                mode=mode,
                source_domains=source_domains,
                intercept_check=intercept_check,
                upstream_dns=upstream_dns,
                auto_stop_after_sync=auto_stop_after_sync,
            )
            eff_upstreams = self._effective_samsung_time_upstream(saved['upstream_dns'])
            clean_tv_ip = str(tv_ip or '').strip() or self.samsung_ip or str(self.load_settings().get('samsung_ip') or '192.168.1.101')
            res = self._samsung_time_server.start(
                target=saved['target'],
                mode=saved['mode'],
                source_domains=saved['source_domains'],
                intercept_check=saved['intercept_check'],
                upstream_dns=eff_upstreams,
                tv_ip=clean_tv_ip,
                auto_stop_after_sync=saved['auto_stop_after_sync'],
            )
            res['sources_text'] = saved['source_domains']
            res['upstream_dns_text'] = saved['upstream_dns']
            return res
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': f'[!] Samsung Time Override failed: {exc}'}

    def stop_samsung_time_override(self):
        try:
            st = self._samsung_time_server.stop()
            return st
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': f'[!] Stop failed: {exc}'}

    def sync_samsung_time_now(self, target=None):
        try:
            s = self.load_settings()
            tgt = str(target if target is not None else s.get('samsung_time_target') or 'time.cloudflare.com').strip()
            up = self._effective_samsung_time_upstream(s.get('samsung_time_upstream_dns', ''))
            if self._samsung_time_server.get_status().get('running') and (target is None or tgt == self._samsung_time_server.target):
                res = self._samsung_time_server.sync_now(target=tgt, upstream_dns=up)
            else:
                res = sync_samsung_clock_from_target(tgt, upstream_dns=up)
            msg = (
                f"[+] Time sync OK from {res.get('target', tgt)} ({res.get('method', '')})"
                f" | UTC {res.get('utc_iso', '')} | offset {res.get('offset_ms', 0):+d} ms"
            )
            res['output'] = msg
            res['status'] = self.get_samsung_time_status()
            return res
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': f'[!] Time sync failed: {exc}'}

    def diagnose_samsung_time_reachability(self, resolvers=None):
        try:
            return probe_samsung_time_reachability(resolvers=resolvers)
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': f'[!] Diagnostic failed: {exc}'}

    def get_samsung_time_router_snippets(self, gateway_ip='', source_domains=None, intercept_check=None):
        try:
            s = self.load_settings()
            src = source_domains if source_domains is not None else s.get('samsung_time_sources')
            chk = bool(s.get('samsung_time_intercept_check', True) if intercept_check is None else intercept_check)
            gw = str(gateway_ip or '').strip() or _tizen_local_ip(s.get('samsung_ip') or '192.168.1.101')
            snips = make_samsung_router_snippets(gw, source_domains=src, intercept_check=chk)
            snips['ok'] = True
            return snips
        except Exception as exc:
            return {'ok': False, 'error': str(exc)}

    def export_samsung_time_gateway(
        self,
        save_path='',
        target=None,
        source_domains=None,
        intercept_check=None,
        upstream_dns=None,
        advertise_ip='',
    ):
        try:
            s = self.load_settings()
            tgt = str(target if target is not None else s.get('samsung_time_target') or 'time.cloudflare.com').strip()
            src = source_domains if source_domains is not None else s.get('samsung_time_sources')
            chk = bool(s.get('samsung_time_intercept_check', True) if intercept_check is None else intercept_check)
            up = self._effective_samsung_time_upstream(
                upstream_dns if upstream_dns is not None else s.get('samsung_time_upstream_dns', '')
            )
            script_text = build_samsung_standalone_gateway(
                target=tgt,
                source_domains=src,
                intercept_check=chk,
                upstream_dns=up,
                advertise_ip=advertise_ip,
            )
            if not save_path:
                out_dir = self._data_dir()
                os.makedirs(out_dir, exist_ok=True)
                save_path = os.path.join(out_dir, 'neon_samsung_time_gateway.py')
            with open(save_path, 'w', encoding='utf-8', newline='\n') as f:
                f.write(script_text)
            return {
                'ok': True,
                'path': save_path,
                'script': script_text,
                'output': f'[+] Saved standalone 24/7 gateway script: {save_path}',
            }
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': f'[!] Export failed: {exc}'}

    def deploy_samsung_time_remote(
        self,
        host,
        username='root',
        password='',
        port=22,
        target=None,
        source_domains=None,
        intercept_check=None,
        upstream_dns=None,
        advertise_ip='',
        gateway_ip='',
    ):
        try:
            s = self.load_settings()
            clean_host = str(host or '').strip()
            clean_user = str(username or 'root').strip() or 'root'
            clean_port = int(port or 22)
            tgt = str(target if target is not None else s.get('samsung_time_target') or 'time.cloudflare.com').strip()
            src = source_domains if source_domains is not None else s.get('samsung_time_sources')
            chk = bool(s.get('samsung_time_intercept_check', True) if intercept_check is None else intercept_check)
            up = self._effective_samsung_time_upstream(
                upstream_dns if upstream_dns is not None else s.get('samsung_time_upstream_dns', '')
            )
            # Save only non-secret remote host/user/port; never persist password.
            self.save_settings({
                'samsung_time_remote_host': clean_host,
                'samsung_time_remote_user': clean_user,
                'samsung_time_remote_port': clean_port,
            })
            return deploy_samsung_time_ssh(
                host=clean_host,
                username=clean_user,
                password=password,
                port=clean_port,
                target=tgt,
                source_domains=src,
                intercept_check=chk,
                upstream_dns=up,
                advertise_ip=advertise_ip,
                gateway_ip=gateway_ip,
            )
        except Exception as exc:
            return {'ok': False, 'error': str(exc), 'output': f'[!] Remote deploy failed: {exc}'}

    # ------------------------------------------------------------------
    # Hisense / Toshiba VIDAA Smart TV
    # ------------------------------------------------------------------

    def _hisense_log(self, msg):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        with self._hisense_log_lock:
            self._hisense_logs.append(line)
            if len(self._hisense_logs) > 400:
                self._hisense_logs = self._hisense_logs[-300:]
        try:
            self._logger.info('[HISENSE] %s', msg)
        except Exception:
            pass

    def read_hisense_logs(self):
        with self._hisense_log_lock:
            out = list(self._hisense_logs)
            self._hisense_logs.clear()
            return {'logs': out}

    def _resolve_hisense_ip(self, ip=None):
        val = str(ip if ip is not None else '').strip()
        if not val:
            val = str(self.load_settings().get('hisense_ip') or '').strip()
        return val

    def discover_hisense(self):
        try:
            self._hisense_log('Сканирование сети (SSDP/UPnP) на наличие Hisense/Toshiba VIDAA…')
            tvs = hisense_vidaa.discover_vidaa_tvs(timeout=2.5)
            devices = [t.to_dict() for t in tvs]
            self._hisense_log(f'Найдено устройств VIDAA: {len(devices)}')
            return {'ok': True, 'devices': devices}
        except Exception as exc:
            self._hisense_log(f'Ошибка поиска VIDAA: {exc}')
            return {'ok': False, 'devices': [], 'error': str(exc)}

    def get_hisense_status(self, ip=None):
        host = self._resolve_hisense_ip(ip)
        sess = self._hisense_store.get(host) if host else None
        pc_ip = hisense_vidaa.get_local_ip_for_tv(host)
        all_ips = [x for x in hisense_vidaa.list_local_ipv4_addresses() if x not in hisense_vidaa._VPN_TUN_IPS]
        alt_ips = [x for x in all_ips if x != pc_ip]
        p_running = self._hisense_portal.running
        p80_active = bool(p_running and self._hisense_portal._http80_server is not None)
        p80_port = self._hisense_portal._http80_actual_port if p80_active else 0
        short_url = (
            (f'http://{pc_ip}/' if p80_port == 80 else f'http://{pc_ip}:{p80_port}/')
            if (p80_active and p80_port) else ''
        )
        return {
            'ok': True,
            'host': host,
            'paired': bool(sess and sess.is_paired),
            'auth_profile': sess.auth_profile if sess else '',
            'brand': sess.brand if sess else 'his',
            'friendly_name': sess.friendly_name if sess else '',
            'model_name': sess.model_name if sess else '',
            'portal_running': p_running,
            'portal_url': self._hisense_portal.base_url(host) if p_running else '',
            'short_url': short_url,
            'port80_active': p80_active,
            'vidaahub_running': self._hisense_portal.vidaahub_running,
            'pc_ip': pc_ip,
            'alt_ips': alt_ips,
            'last_tv_probe': self._hisense_portal.last_tv_probe,
        }

    def probe_hisense_platform(self, ip=None):
        """Identify what the TV actually is (VIDAA / Android TV / Roku ...) and its install channels."""
        host = self._resolve_hisense_ip(ip)
        try:
            probe = hisense_vidaa.probe_platform(host)
        except Exception as exc:
            self._hisense_log(f'Ошибка проверки платформы {host}: {exc}')
            return {
                'ok': False,
                'ip': host,
                'platform': 'unknown',
                'platform_label': hisense_vidaa.PLATFORM_LABELS['unknown'],
                'error': str(exc),
                'hints': [],
            }
        sess = self._hisense_store.get(host) if host else None
        probe['paired'] = bool(sess and sess.is_paired)
        probe['auth_profile'] = (sess.auth_profile if sess else '') or ''
        label = probe.get('platform_label') or probe.get('platform')
        model = probe.get('model') or ''
        self._hisense_log(f'[PLATFORM] {host}: {label}' + (f' · {model}' if model else ''))
        for line in probe.get('hints') or []:
            self._hisense_log('[PLATFORM] ' + line)
        return probe

    def hisense_install_plan(self, ip=None):
        """Tell the user which install method works on this particular TV, and why."""
        host = self._resolve_hisense_ip(ip)
        probe = self.probe_hisense_platform(host)
        try:
            status = self.get_hisense_status(host)
        except Exception:
            status = {}
        tv_probe = getattr(self._hisense_portal, 'last_tv_probe', None) or {}
        portal_url = str(status.get('short_url') or status.get('portal_url') or '')
        plan = hisense_vidaa.build_install_plan(
            platform=probe.get('platform') or 'unknown',
            paired=bool(probe.get('paired')),
            tv_probe=tv_probe,
            portal_url=portal_url,
        )
        plan['ip'] = host
        plan['probe'] = probe
        plan['tv_probe'] = tv_probe
        plan['status'] = status
        plan['portal_url'] = portal_url
        plan['lines'] = plan.get('summary', '').splitlines()
        for line in plan['lines']:
            self._hisense_log('[PLAN] ' + line)
        return plan

    def start_hisense_pairing(self, ip=None, auth_profile=None):
        host = self._resolve_hisense_ip(ip)
        if not host:
            return {'ok': False, 'error': 'Укажите IP-адрес Hisense VIDAA TV.'}
        prof = str(auth_profile or self.load_settings().get('hisense_auth_profile') or 'auto').strip()
        self.save_settings({'hisense_ip': host, 'hisense_auth_profile': prof})
        return self._hisense_ctrl.start_pairing(host, auth_profile=prof)

    def confirm_hisense_pairing(self, pairing_id, pin):
        return self._hisense_ctrl.confirm_pairing(pairing_id, pin)

    def cancel_hisense_pairing(self, pairing_id=None):
        return self._hisense_ctrl.cancel_pairing(pairing_id)

    def forget_hisense_pairing(self, ip=None):
        host = self._resolve_hisense_ip(ip)
        if not host:
            return {'ok': False, 'error': 'Укажите IP-адрес ТВ.'}
        removed = self._hisense_store.delete(host)
        self._hisense_log(f'Удалена сохранённая сессия для {host}' if removed else f'Сессия для {host} не найдена')
        return {'ok': True, 'removed': removed}

    def list_hisense_apps(self, ip=None):
        host = self._resolve_hisense_ip(ip)
        if not host:
            return {'ok': False, 'apps': [], 'error': 'Укажите IP-адрес ТВ.'}
        try:
            apps = self._hisense_ctrl.list_apps(host)
            return {'ok': True, 'apps': apps}
        except Exception as exc:
            self._hisense_log(f'Ошибка получения списка приложений {host}: {exc}')
            return {'ok': False, 'apps': [], 'error': str(exc)}

    def _hisense_asset_url(self, host, asset_name):
        try:
            self._hisense_portal.ensure_started(tv_ip=host)
            return self._hisense_portal.icon_url(asset_name, tv_ip=host)
        except Exception:
            return ''

    def _resolve_hisense_belet_url(self, host, mode, target_url=''):
        clean_mode = (mode or 'lan_server').strip().lower()
        if clean_mode == 'custom_url':
            url = (target_url or 'https://belet.tm/').strip()
            if not url:
                raise ValueError('Укажите URL для режима Custom URL')
            return url
        if clean_mode == 'data_url':
            return belet_vidaa_client.build_vidaa_data_url()
        self._hisense_portal.ensure_started(tv_ip=host)
        return f"{self._hisense_portal.base_url(host)}/apps/belet/"

    def install_hisense_belet(self, ip=None, mode=None, target_url=None, launch=True):
        host = self._resolve_hisense_ip(ip)
        if not host:
            return {'ok': False, 'error': 'Укажите IP-адрес Hisense VIDAA TV.'}
        if isinstance(mode, str) and mode.strip().lower().startswith(('http://', 'https://', 'data:')):
            target_url = mode
            mode = 'custom_url'
        s = self.load_settings()
        clean_mode = str(mode or s.get('hisense_belet_mode') or 'lan_server').strip().lower()
        url = str(target_url if target_url is not None else s.get('hisense_belet_url') or 'https://belet.tm/').strip()
        self.save_settings({'hisense_ip': host, 'hisense_belet_mode': clean_mode, 'hisense_belet_url': url})

        if clean_mode == 'tv_flash':
            return self.open_hisense_portal_on_tv(host)

        preset = hisense_vidaa.APP_PRESETS['belet']
        icon = self._hisense_asset_url(host, preset['icon_asset'])
        try:
            app_url = self._resolve_hisense_belet_url(host, clean_mode, url)
            res = self._hisense_ctrl.install_tile(
                host,
                preset['app_id'],
                preset['title'],
                app_url,
                icon_url=icon,
                auto_launch=bool(launch),
                poll_delays=(2.0, 4.5, 6.0),
                reinstall_on_miss=True,
            )
            res['mode'] = clean_mode
            if getattr(self._hisense_portal, '_firewall_warnings', None):
                res['warnings'] = list(self._hisense_portal._firewall_warnings)
            return res
        except Exception as exc:
            self._hisense_log(f'Ошибка установки Belet на {host}: {exc}')
            return {'ok': False, 'error': str(exc)}

    def launch_hisense_belet(self, ip=None, mode=None, target_url=None):
        host = self._resolve_hisense_ip(ip)
        if not host:
            return {'ok': False, 'error': 'Укажите IP-адрес Hisense VIDAA TV.'}
        if isinstance(mode, str) and mode.strip().lower().startswith(('http://', 'https://', 'data:')):
            target_url = mode
            mode = 'custom_url'
        s = self.load_settings()
        clean_mode = str(mode or s.get('hisense_belet_mode') or 'lan_server').strip().lower()
        url = str(target_url if target_url is not None else s.get('hisense_belet_url') or 'https://belet.tm/').strip()
        if clean_mode == 'tv_flash':
            return self.open_hisense_portal_on_tv(host)
        preset = hisense_vidaa.APP_PRESETS['belet']
        try:
            app_url = self._resolve_hisense_belet_url(host, clean_mode, url)
            return self._hisense_ctrl.launch_app(host, preset['app_id'], preset['title'], app_url)
        except Exception as exc:
            return {'ok': False, 'error': str(exc)}

    def _resolve_hisense_alemtv_url(self, host, target_url, mode):
        clean_mode = (mode or 'lan_server').strip().lower()
        portal = (target_url or ALEMTV_DEFAULT_PORTAL).strip()
        if clean_mode == 'portal_url':
            return portal
        if clean_mode == 'data_url':
            return build_alemtv_vidaa_data_url(default_portal=portal)
        self._hisense_portal.ensure_started(tv_ip=host, alem_portal=portal)
        q = urllib.parse.urlencode({'portal': portal})
        return f"{self._hisense_portal.base_url(host)}/apps/alemtv?{q}"

    def install_hisense_alemtv(self, ip=None, target_url=None, mode=None, launch=True):
        host = self._resolve_hisense_ip(ip)
        if not host:
            return {'ok': False, 'error': 'Укажите IP-адрес Hisense VIDAA TV.'}
        s = self.load_settings()
        portal = str(target_url or s.get('hisense_alem_portal') or ALEMTV_DEFAULT_PORTAL).strip()
        clean_mode = str(mode or s.get('hisense_alem_mode') or 'lan_server').strip().lower()
        self.save_settings({'hisense_ip': host, 'hisense_alem_portal': portal, 'hisense_alem_mode': clean_mode})

        if clean_mode == 'tv_flash':
            return self.open_hisense_portal_on_tv(host, alem_portal=portal)

        preset = hisense_vidaa.APP_PRESETS['alemtv']
        icon = self._hisense_asset_url(host, preset['icon_asset'])
        app_url = self._resolve_hisense_alemtv_url(host, portal, clean_mode)
        try:
            res = self._hisense_ctrl.install_tile(
                host,
                ALEMTV_VIDAA_ID,
                preset['title'],
                app_url,
                icon_url=icon,
                auto_launch=bool(launch),
                poll_delays=(2.0, 4.5, 6.0),
                reinstall_on_miss=True,
            )
            res['mode'] = clean_mode
            res['portal'] = portal
            if getattr(self._hisense_portal, '_firewall_warnings', None):
                res['warnings'] = list(self._hisense_portal._firewall_warnings)
            return res
        except Exception as exc:
            self._hisense_log(f'Ошибка установки Alem TV на {host}: {exc}')
            return {'ok': False, 'error': str(exc)}

    def launch_hisense_alemtv(self, ip=None, target_url=None, mode=None):
        host = self._resolve_hisense_ip(ip)
        if not host:
            return {'ok': False, 'error': 'Укажите IP-адрес Hisense VIDAA TV.'}
        s = self.load_settings()
        portal = str(target_url or s.get('hisense_alem_portal') or ALEMTV_DEFAULT_PORTAL).strip()
        clean_mode = str(mode or s.get('hisense_alem_mode') or 'lan_server').strip().lower()
        if clean_mode == 'tv_flash':
            return self.open_hisense_portal_on_tv(host, alem_portal=portal)
        app_url = self._resolve_hisense_alemtv_url(host, portal, clean_mode)
        try:
            return self._hisense_ctrl.launch_app(host, ALEMTV_VIDAA_ID, 'Alem TV', app_url)
        except Exception as exc:
            return {'ok': False, 'error': str(exc)}

    def _resolve_hisense_callback_url(self, host, mode, custom_url=''):
        clean_mode = (mode or 'data_url').strip().lower()
        if clean_mode == 'custom_url':
            url = (custom_url or '').strip()
            if not url:
                raise ValueError('Укажите URL для режима Custom URL')
            return url
        if clean_mode == 'lan_server':
            self._hisense_portal.ensure_started(tv_ip=host)
            return f"{self._hisense_portal.base_url(host)}/apps/msbcallback"
        return msb_callback.build_hisense_data_url()

    def install_hisense_callback(self, ip=None, mode=None, custom_url=None, launch=True):
        host = self._resolve_hisense_ip(ip)
        if not host:
            return {'ok': False, 'error': 'Укажите IP-адрес Hisense VIDAA TV.'}
        s = self.load_settings()
        clean_mode = str(mode or s.get('hisense_callback_mode') or 'data_url').strip().lower()
        c_url = str(custom_url if custom_url is not None else s.get('hisense_callback_custom_url') or '').strip()
        self.save_settings({
            'hisense_ip': host,
            'hisense_callback_mode': clean_mode,
            'hisense_callback_custom_url': c_url,
        })

        if clean_mode == 'tv_flash':
            return self.open_hisense_portal_on_tv(host)

        preset = hisense_vidaa.APP_PRESETS['msbcallback']
        icon = self._hisense_asset_url(host, preset['icon_asset'])
        try:
            app_url = self._resolve_hisense_callback_url(host, clean_mode, c_url)
            res = self._hisense_ctrl.install_tile(
                host,
                msb_callback.HISENSE_ID,
                msb_callback.HISENSE_TITLE,
                app_url,
                icon_url=icon,
                auto_launch=bool(launch),
                poll_delays=(2.0, 4.5, 6.0),
                reinstall_on_miss=True,
            )
            res['mode'] = clean_mode
            if getattr(self._hisense_portal, '_firewall_warnings', None):
                res['warnings'] = list(self._hisense_portal._firewall_warnings)
            return res
        except Exception as exc:
            self._hisense_log(f'Ошибка установки MSB Callback на {host}: {exc}')
            return {'ok': False, 'error': str(exc)}

    def launch_hisense_callback(self, ip=None, mode=None, custom_url=None):
        host = self._resolve_hisense_ip(ip)
        if not host:
            return {'ok': False, 'error': 'Укажите IP-адрес Hisense VIDAA TV.'}
        s = self.load_settings()
        clean_mode = str(mode or s.get('hisense_callback_mode') or 'data_url').strip().lower()
        c_url = str(custom_url if custom_url is not None else s.get('hisense_callback_custom_url') or '').strip()
        if clean_mode == 'tv_flash':
            return self.open_hisense_portal_on_tv(host)
        try:
            app_url = self._resolve_hisense_callback_url(host, clean_mode, c_url)
            return self._hisense_ctrl.launch_app(
                host, msb_callback.HISENSE_ID, msb_callback.HISENSE_TITLE, app_url
            )
        except Exception as exc:
            return {'ok': False, 'error': str(exc)}

    def install_hisense_custom_app(self, ip=None, app_id='', title='', url='', icon_url='', launch=True):
        host = self._resolve_hisense_ip(ip)
        if not host:
            return {'ok': False, 'error': 'Укажите IP-адрес Hisense VIDAA TV.'}
        clean_title = (title or '').strip() or 'Custom App'
        clean_url = (url or '').strip()
        clean_id = hisense_vidaa.sanitize_app_id(app_id, clean_title)
        clean_icon = (icon_url or '').strip()
        self.save_settings({
            'hisense_ip': host,
            'hisense_custom_id': clean_id,
            'hisense_custom_title': clean_title,
            'hisense_custom_url': clean_url,
            'hisense_custom_icon': clean_icon,
        })
        try:
            return self._hisense_ctrl.install_tile(
                host, clean_id, clean_title, clean_url, icon_url=clean_icon,
                auto_launch=bool(launch), poll_delays=(2.0, 4.5, 6.0), reinstall_on_miss=True,
            )
        except Exception as exc:
            self._hisense_log(f'Ошибка установки кастомного приложения на {host}: {exc}')
            return {'ok': False, 'error': str(exc)}

    def launch_hisense_app(self, ip=None, app_id='', title='', url=''):
        host = self._resolve_hisense_ip(ip)
        if not host:
            return {'ok': False, 'error': 'Укажите IP-адрес Hisense VIDAA TV.'}
        try:
            return self._hisense_ctrl.launch_app(host, app_id, title=title, url=url)
        except Exception as exc:
            return {'ok': False, 'error': str(exc)}

    def hisense_send_key(self, ip=None, key='KEY_OK'):
        host = self._resolve_hisense_ip(ip)
        if not host:
            return {'ok': False, 'error': 'Укажите IP-адрес Hisense VIDAA TV.'}
        try:
            return self._hisense_ctrl.send_key(host, key)
        except Exception as exc:
            return {'ok': False, 'error': str(exc)}

    def hisense_show_toast(self, ip=None, text='', title='NEON'):
        host = self._resolve_hisense_ip(ip)
        if not host:
            return {'ok': False, 'error': 'Укажите IP-адрес Hisense VIDAA TV.'}
        try:
            return self._hisense_ctrl.show_toast(host, text or 'NEON connected', title=title)
        except Exception as exc:
            return {'ok': False, 'error': str(exc)}

    def start_hisense_portal_server(self, ip=None, start_vidaahub=False, upstream_dns='8.8.8.8', alem_portal=None):
        host = self._resolve_hisense_ip(ip)
        try:
            if start_vidaahub:
                return self._hisense_portal.start_vidaahub_bridge(
                    tv_ip=host, upstream_dns=upstream_dns, alem_portal=alem_portal
                )
            return self._hisense_portal.ensure_started(tv_ip=host, alem_portal=alem_portal)
        except Exception as exc:
            return {'ok': False, 'error': str(exc)}

    def open_hisense_portal_on_tv(self, ip=None, use_vidaahub=False, alem_portal=None):
        host = self._resolve_hisense_ip(ip)
        info = self.start_hisense_portal_server(
            ip=host, start_vidaahub=bool(use_vidaahub), alem_portal=alem_portal
        )
        if not info.get('ok'):
            return info
        can_vidaahub_on_tv = bool(use_vidaahub and info.get('dns_port') and info.get('https_port'))
        target_url = 'https://vidaahub.com/' if can_vidaahub_on_tv else info['url']
        short_url = '' if can_vidaahub_on_tv else (info.get('short_url') or '')
        manual_urls = f'{short_url} (или {target_url})' if short_url else target_url
        launched = False
        sess = self._hisense_store.get(host) if host else None
        if host and sess and sess.is_paired:
            try:
                res = self._hisense_ctrl.open_browser_url(host, target_url)
                launched = bool(res.get('ok'))
                if not launched:
                    err = res.get('error') or 'Браузер не запустился'
                    if short_url and target_url in err:
                        err = err.replace(target_url, manual_urls)
                    info['launch_error'] = err
                    self._hisense_log(
                        f'Не удалось авто-открыть портал на ТВ {host} ({err}). Откройте {manual_urls} в браузере ТВ вручную.'
                    )
            except Exception as exc:
                self._hisense_log(
                    f'Не удалось авто-открыть портал на ТВ {host}: {exc}. Откройте {manual_urls} в браузере ТВ вручную.'
                )
        info['mode'] = 'tv_flash'
        info['portal_url'] = short_url or target_url
        info['full_portal_url'] = target_url
        info['launched'] = launched
        return info

    def diagnose_hisense_connection(self, ip=None):
        host = self._resolve_hisense_ip(ip)
        try:
            return self._hisense_portal.diagnose_connection(tv_ip=host)
        except Exception as exc:
            self._hisense_log(f'Ошибка диагностики Hisense: {exc}')
            return {'ok': False, 'error': str(exc), 'issues': [str(exc)], 'lines': []}

    def stop_hisense_portal_server(self):
        self._hisense_portal.stop()
        self._hisense_log('Локальный сервер / мост Hisense VIDAA остановлен')
        return {'ok': True}

    # ------------------------------------------------------------------
    # Android TV / ADB (installing APK packages without the adb binary)
    # ------------------------------------------------------------------
    def _adb_log(self, msg):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        with self._adb_log_lock:
            self._adb_logs.append(line)
            if len(self._adb_logs) > 400:
                self._adb_logs = self._adb_logs[-300:]
        try:
            self._logger.info('[ADB] %s', msg)
        except Exception:
            pass

    def read_adb_logs(self):
        with self._adb_log_lock:
            return list(self._adb_logs)

    def _adb_progress_update(self, phase='', sent=0, total=0, message=''):
        percent = int(sent * 100 / total) if total else 0
        self._adb_progress = {'phase': phase, 'sent': sent, 'total': total,
                              'percent': percent, 'message': message}

    def adb_progress(self):
        return dict(self._adb_progress)

    def adb_status(self):
        client = self.adb_client
        if client is None or not client.connected:
            return {'connected': False, 'host': '', 'model': '', 'android': ''}
        info = dict(getattr(client, 'last_info', {}) or {})
        info['connected'] = True
        return info

    def adb_scan(self, networks=None):
        """Find Android TVs with ADB enabled (TCP 5555) on the local network."""
        try:
            if isinstance(networks, str):
                networks = [item.strip() for item in networks.split(',') if item.strip()]
            hosts = android_adb.scan_adb_hosts(networks=networks or None)
        except Exception as exc:
            self._adb_log(f'Сканирование ADB не удалось: {exc}')
            return {'ok': False, 'error': str(exc), 'hosts': []}
        self._adb_log(f'ADB: найдено устройств — {len(hosts)}'
                      + ((' (' + ', '.join(hosts) + ')') if hosts else ''))
        return {'ok': True, 'hosts': hosts}

    def adb_connect(self, ip=None, port=None):
        """Connect to an Android TV over ADB (Developer options -> debugging)."""
        host = self._normalize_ip(ip or (self.adb_client.host if self.adb_client else ''))
        if not host:
            return {'ok': False, 'error': 'Введите IP-адрес Android TV.'}
        raw_port = '' if port in (None, '') else str(port).strip()
        try:
            port_number = int(raw_port) if raw_port else android_adb.ADB_PORT
        except (TypeError, ValueError):
            return {'ok': False, 'error': 'Порт ADB должен быть числом (обычно 5555).'}
        if not 0 < port_number < 65536:
            return {'ok': False, 'error': 'Порт ADB должен быть в диапазоне 1–65535.'}
        with self._adb_lock:
            self._adb_close_client()
            client = android_adb.AdbClient(host=host, port=port_number,
                                           key_dir=os.path.join(self._data_dir(), 'adb'))
            try:
                banner = client.connect()
            except android_adb.AdbAuthError as exc:
                self._adb_log(f'ADB {host}:{port_number} — не авторизовано: {exc}')
                return {'ok': False, 'needs_authorization': True, 'error': str(exc)}
            except android_adb.AdbError as exc:
                self._adb_log(f'ADB {host}:{port_number} — ошибка: {exc}')
                return {'ok': False, 'error': str(exc)}
            try:
                info = client.device_info()
            except android_adb.AdbError as exc:
                info = {'model': '', 'host': f'{host}:{port_number}'}
                self._adb_log(f'ADB подключён, но getprop не ответил: {exc}')
            client.last_info = info
            self.adb_client = client
            label = info.get('model') or info.get('device') or host
            self._adb_log(f'ADB подключён: {label} (Android {info.get("android") or "?"}) '
                          f'— {host}:{port_number}')
            result = dict(info)
            result.update({'ok': True, 'connected': True, 'banner': banner[:200]})
            return result

    def _adb_close_client(self):
        client = self.adb_client
        self.adb_client = None
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    def adb_disconnect(self):
        with self._adb_lock:
            self._adb_close_client()
        self._adb_progress = {}
        self._adb_log('ADB отключён')
        return {'ok': True}

    def adb_pair(self, ip=None, port=None, code=''):
        """Pair with Android 11+ "Wireless debugging" (needs the adb binary)."""
        host = self._normalize_ip(ip or '')
        if not host or not code:
            return {'ok': False, 'error': 'Нужны IP, порт сопряжения и код с экрана ТВ.'}
        raw_port = '' if port in (None, '') else str(port).strip()
        try:
            port_number = int(raw_port) if raw_port else 0
        except (TypeError, ValueError):
            return {'ok': False, 'error': 'Порт сопряжения должен быть числом.'}
        if port_number <= 0:
            return {'ok': False, 'error': 'Укажите порт сопряжения с экрана ТВ (например 37711).'}
        result = android_adb.pair(host, port_number or 0, str(code).strip())
        self._adb_log(('Сопряжение OK: ' if result.get('ok') else 'Сопряжение не удалось: ')
                      + (result.get('output') or result.get('error') or ''))
        return result

    def browse_apk(self):
        if not self.window:
            return {'error': 'File picker is not ready.'}
        try:
            selected = self.window.create_file_dialog(
                self.open_dialog_type, allow_multiple=False,
                file_types=['Android package (*.apk)', 'All files (*.*)'])
            if not selected:
                return {'cancelled': True}
            return {'path': selected[0] if isinstance(selected, (list, tuple)) else selected}
        except Exception as exc:
            return {'error': str(exc)}

    def adb_install_apk(self, path=None, launch=False):
        """Install an APK on the connected Android TV."""
        with self._adb_lock:
            client = self.adb_client
            if client is None or not client.connected:
                return {'ok': False, 'error': 'Сначала подключитесь к Android TV по ADB.'}
            selected = path or ''
            if not selected:
                picked = self.browse_apk()
                if picked.get('cancelled'):
                    return {'ok': False, 'cancelled': True, 'error': ''}
                if picked.get('error'):
                    return {'ok': False, 'error': picked['error']}
                selected = picked.get('path') or ''
            if not selected or not os.path.isfile(selected):
                return {'ok': False, 'error': 'Файл APK не найден.'}
            if not selected.lower().endswith('.apk'):
                return {'ok': False, 'error': 'Выберите файл .apk'}
            size = os.path.getsize(selected)
            if size > 4 * 1024 * 1024 * 1024:
                return {'ok': False, 'error': 'APK больше 4 ГБ — не поддерживается.'}
            name = os.path.basename(selected)
            self._adb_progress_update('install', 0, size, f'Установка {name}')
            self._adb_log(f'Установка {name} ({size / 1048576:.1f} МБ) …')

            def on_progress(sent, total):
                self._adb_progress_update('install', sent, total, f'Передача {name}')

            try:
                result = client.install(selected, launch=bool(launch), progress=on_progress)
            except android_adb.AdbError as exc:
                self._adb_progress_update('error', 0, 0, str(exc))
                self._adb_log(f'Ошибка установки APK: {exc}')
                return {'ok': False, 'error': str(exc)}
            except Exception as exc:
                self._adb_progress_update('error', 0, 0, str(exc))
                self._adb_log(f'Ошибка установки APK: {exc}')
                return {'ok': False, 'error': str(exc)}
            self._adb_progress_update('done' if result.get('ok') else 'error', size, size,
                                      'Готово' if result.get('ok') else 'Ошибка')
            outcome = dict(result)
            outcome['file'] = name
            if result.get('ok'):
                tail = result.get('package') or ''
                self._adb_log(f'APK установлен: {name}' + (f' → {tail}' if tail else ''))
            else:
                self._adb_log(f'APK не установлен: {result.get("error") or result.get("output")}')
            return outcome

    def adb_list_packages(self):
        with self._adb_lock:
            client = self.adb_client
            if client is None or not client.connected:
                return {'ok': False, 'error': 'Сначала подключитесь к Android TV по ADB.'}
            try:
                packages = client.list_packages()
            except android_adb.AdbError as exc:
                return {'ok': False, 'error': str(exc)}
        self._adb_log(f'Приложений установлено: {len(packages)}')
        return {'ok': True, 'packages': packages}

    def _adb_package_name(self, package):
        """Android package names are dotted identifiers: reject anything else."""
        name = (package or '').strip()
        if not re.match(r'^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$', name):
            return ''
        return name

    def adb_uninstall(self, package):
        package = self._adb_package_name(package)
        if not package:
            return {'ok': False, 'error': 'Не выбран корректный пакет для удаления.'}
        with self._adb_lock:
            client = self.adb_client
            if client is None or not client.connected:
                return {'ok': False, 'error': 'Сначала подключитесь к Android TV по ADB.'}
            try:
                result = client.uninstall(package)
            except android_adb.AdbError as exc:
                return {'ok': False, 'error': str(exc)}
        self._adb_log(f'Удаление {package}: ' + ('OK' if result.get('ok') else result.get('error', '')))
        return result

    def adb_launch(self, package):
        package = self._adb_package_name(package)
        if not package:
            return {'ok': False, 'error': 'Не выбран корректный пакет для запуска.'}
        with self._adb_lock:
            client = self.adb_client
            if client is None or not client.connected:
                return {'ok': False, 'error': 'Сначала подключитесь к Android TV по ADB.'}
            try:
                result = client.launch(package)
            except android_adb.AdbError as exc:
                return {'ok': False, 'error': str(exc)}
        self._adb_log(f'Запуск {package}: ' + ('OK' if result.get('ok') else result.get('error', '')))
        return result

    def adb_shell(self, command):
        command = (command or '').strip()
        if not command:
            return {'ok': False, 'error': 'Введите команду ADB shell.'}
        with self._adb_lock:
            client = self.adb_client
            if client is None or not client.connected:
                return {'ok': False, 'error': 'Сначала подключитесь к Android TV по ADB.'}
            try:
                output = client.shell(command, timeout=120)
            except android_adb.AdbError as exc:
                return {'ok': False, 'error': str(exc)}
        self._adb_log(f'shell $ {command}')
        return {'ok': True, 'output': output.strip()}

    def adb_reboot(self, mode=''):
        with self._adb_lock:
            client = self.adb_client
            if client is None or not client.connected:
                return {'ok': False, 'error': 'Сначала подключитесь к Android TV по ADB.'}
            try:
                result = client.reboot(mode or '')
            except android_adb.AdbError as exc:
                return {'ok': False, 'error': str(exc)}
            self._adb_close_client()
        self._adb_log('Команда перезагрузки Android TV отправлена')
        return result
