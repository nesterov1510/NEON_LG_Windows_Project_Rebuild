"""Every button in the PyQt edition must have a NEON style (source-level checks).

A ``QPushButton`` whose ``objectName`` has no rule in ``build_neon_qss`` silently
falls back to the stock Qt look, which is how the ``AccentBtn`` buttons shipped
unstyled. These checks need no PyQt import, so they also run on Linux CI where
libGL is unavailable.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QT_UI = (ROOT / 'ui_qt.py').read_text(encoding='utf-8')
APP = (ROOT / 'app_legacy.py').read_text(encoding='utf-8')

# object names assigned through variables (the remote-control tables)
DYNAMIC_BUTTON_NAMES = {'SamKeyBtn', 'SamKeyPrimary', 'SamKeyWarn', 'DangerBtn', 'GhostBtn'}


def _qss():
    start = QT_UI.index('def build_neon_qss')
    end = QT_UI.index('\ndef ', start + 10)
    return QT_UI[start:end]


def _button_object_names(source):
    created = set(re.findall(r'(\w+)\s*=\s*QPushButton\(', source))
    names = set()
    for var, name in re.findall(r"(\w+)\.setObjectName\('(\w+)'\)", source):
        if var in created:
            names.add(name)
    return names


def test_stylesheet_is_present_and_balanced():
    qss = _qss()
    assert 'QPushButton#PrimaryBtn' in qss
    assert qss.count('{') == qss.count('}'), 'unbalanced braces in the Qt stylesheet'


def test_accent_and_progress_widgets_are_styled():
    qss = _qss()
    for selector in ('QPushButton#AccentBtn', 'QPushButton#AccentBtn:hover',
                     'QPushButton#AccentBtn:pressed', 'QPushButton#AccentBtn:disabled',
                     'QProgressBar', 'QProgressBar::chunk'):
        assert selector in qss, selector


def test_every_button_object_name_has_a_rule():
    qss = _qss()
    names = _button_object_names(APP) | _button_object_names(QT_UI) | DYNAMIC_BUTTON_NAMES
    assert names, 'no buttons found — the parser must have gone stale'
    unstyled = sorted(name for name in names if 'QPushButton#%s' % name not in qss)
    assert not unstyled, 'buttons without a NEON style: %s' % unstyled


def test_android_page_buttons_use_the_shared_styles():
    page = APP[APP.index('def _build_android_page'):APP.index('def _apply_android_translations')]
    used = set(re.findall(r"setObjectName\('(\w+)'\)", page))
    buttons = {name for name in used if name.endswith('Btn')}
    assert {'PrimaryBtn', 'AccentBtn', 'NormalBtn', 'GhostBtn', 'DangerBtn'} <= buttons
    qss = _qss()
    for name in buttons:
        assert 'QPushButton#%s' % name in qss, name
