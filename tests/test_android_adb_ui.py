"""The Android TV / ADB page must stay wired to the Python API."""
import re
from pathlib import Path

from core import Api

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / 'ui.html').read_text(encoding='utf-8')
SCRIPT = HTML[HTML.index('<script>'):]
MARKER = '/* ---------------- ANDROID TV / ADB ---------------- */'
ANDROID_JS = SCRIPT[SCRIPT.index(MARKER):]
IDS = set(re.findall(r'id="([^"]+)"', HTML))
FUNCTIONS = set(re.findall(r'function\s+([A-Za-z_$][\w$]*)\s*\(', SCRIPT))

API_METHODS = (
    'adb_status', 'adb_scan', 'adb_connect', 'adb_disconnect', 'adb_pair', 'browse_apk',
    'adb_install_apk', 'adb_progress', 'adb_list_packages', 'adb_uninstall', 'adb_launch',
    'adb_shell', 'adb_reboot', 'read_adb_logs',
    # shared settings storage: the tab remembers the last TV address
    'load_settings', 'save_settings',
)


def test_android_tab_and_page_exist():
    assert 'id="tabAndroid"' in HTML
    assert 'id="androidPage"' in HTML
    assert 'class="tab" id="tabAndroid"' in HTML
    assert 'class="vpnPage" id="androidPage"' in HTML


def test_entering_the_page_refreshes_the_session():
    assert "page==='androidPage'" in SCRIPT
    assert 'adbStatusSync()' in SCRIPT


def test_console_receives_shared_log_lines():
    log_line = [line for line in SCRIPT.splitlines() if line.startswith('function log(')][0]
    assert "$('andScreen')" in log_line


def test_every_element_the_android_page_uses_exists():
    used = set(re.findall(r"\$\('([^']+)'\)", ANDROID_JS))
    assert used, 'the Android page should reference its inputs'
    assert not (used - IDS), 'missing elements: %s' % sorted(used - IDS)


def test_every_button_handler_is_defined():
    page = HTML[HTML.index('id="androidPage"') - len('<section class="vpnPage" '):]
    page = page[:page.index('</section>')]
    handlers = set(re.findall(r'onclick="([A-Za-z_$][\w$]*)\(', page))
    assert handlers
    assert not (handlers - FUNCTIONS), 'undefined handlers: %s' % sorted(handlers - FUNCTIONS)


def test_page_calls_only_known_api_methods():
    called = set(re.findall(r"_callApi\('([\w]+)'", ANDROID_JS))
    called |= set(re.findall(r'pywebview\.api\.([\w]+)\(', ANDROID_JS))
    assert called
    assert not (called - set(API_METHODS)), 'unknown API calls: %s' % sorted(called - API_METHODS)


def test_api_exposes_the_android_methods():
    for name in API_METHODS:
        assert callable(getattr(Api, name, None)), name


def test_install_workflow_is_reachable_from_the_page():
    for text in ('adbPickApk()', 'adbInstall(false)', 'adbInstall(true)',
                 'adbRefreshApps()', 'adbLaunchApp()', 'adbUninstallApp()', 'adbReboot()',
                 'adbShellRun()', 'adbScan()', 'adbConnect()', 'adbDisconnect()'):
        assert text in HTML, text


def test_last_address_is_remembered_between_launches():
    assert "save_settings({adb_ip:ip,adb_port:port})" in ANDROID_JS
    assert 's.adb_ip' in ANDROID_JS and 's.adb_port' in ANDROID_JS


def test_pairing_help_mentions_the_adb_binary():
    page = HTML[HTML.index('id="androidPage"'):]
    page = page[:page.index('</section>')]
    assert 'Сопряжение' in page or 'СОПРЯЖЕНИЕ' in page
    assert 'adb install' in page.replace('&nbsp;', ' ') or 'apt install adb' in page
