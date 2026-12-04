"""The Android TV / ADB page must stay wired to the Python API."""
import re
from pathlib import Path

from core import Api

ROOT = Path(__file__).resolve().parents[1]
QT_APP = (ROOT / 'app_legacy.py').read_text(encoding='utf-8')
QT_STRINGS = (ROOT / 'ui_qt.py').read_text(encoding='utf-8')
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


# --------------------------------------------------------------------------
# PyQt edition (Windows 8.1 / 10 / 11 installer) — checked at source level so
# the Linux job catches regressions even where PyQt5 cannot be imported.
# --------------------------------------------------------------------------
AND_TR_KEY = 'page_and_title'


def test_pyqt_edition_builds_the_android_page():
    assert 'self._build_android_page()' in QT_APP
    assert 'def _build_android_page(self):' in QT_APP
    assert "self._build_samsung_apps_page()\n        self._build_android_page()" in QT_APP


def test_pyqt_edition_registers_the_eighth_tab():
    assert "icons = ['▣', '◈', '◆', '◉', '✦', '☎', '⊞', '▤']" in QT_APP
    assert 'for vis_idx in (0, 1, 6, 2, 7, 3, 4, 5):' in QT_APP
    assert "self.tab_buttons[7].setText('▤   ' + self.t('nav_and'))" in QT_APP
    assert "('page_and_title', 'page_and_sub')," in QT_APP
    assert 'if index == 7:' in QT_APP


def test_pyqt_edition_handlers_and_state_exist():
    for handler in ('adb_scan', 'adb_connect', 'adb_disconnect', 'adb_info', 'adb_pair',
                    'adb_browse_apk', 'adb_install', 'adb_refresh_apps', 'adb_launch_app',
                    'adb_uninstall_app', 'adb_reboot', 'adb_shell_run'):
        assert '    def %s(self' % handler in QT_APP, handler
    assert 'self.and_busy = False' in QT_APP
    assert "if channel == 'and' and self.and_busy:" in QT_APP
    assert 'self.and_term.append_line(line, kind=kind)' in QT_APP
    assert 'self._adb_render_progress(self.api.adb_progress() or {})' in QT_APP


def test_pyqt_edition_remembers_the_address():
    assert "self.settings.get('adb_ip', '192.168.1.102')" in QT_APP
    assert "'adb_ip': self.and_ip.text().strip()" in QT_APP


def test_pyqt_strings_are_translated_in_both_languages():
    keys = ('nav_and', 'page_and_title', 'page_and_sub', 'card_and_conn', 'card_and_apk',
            'btn_and_connect', 'btn_and_install', 'btn_and_uninstall_app', 'lbl_and_shell',
            'hint_and_conn', 'and_status_idle')
    for key in keys:
        assert QT_STRINGS.count("'%s':" % key) == 2, 'key %s must exist for EN and RU' % key


def test_every_pyqt_string_used_by_the_page_is_translated():
    used = set(re.findall(r"self\.t\('(\w+)'\)", QT_APP))
    assert 'nav_and' in used
    # The page header keys are used through the titles table, not through t().
    assert "('page_and_title', 'page_and_sub')," in QT_APP
    for key in sorted(used):
        if key.startswith(('and_', 'btn_and', 'lbl_and', 'card_and', 'hint_and', 'nav_and', 'page_and')):
            assert QT_STRINGS.count("'%s':" % key) == 2, key
