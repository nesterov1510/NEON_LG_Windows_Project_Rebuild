"""Regression tests for the separate Samsung Alem TV client (AlemTV0002).

Covers: new package/app identity, config.xml version/name, and the -32002
recovery path in submitSubscriberLogin (a rejected stored MAC is never resent).
"""
import re
import shutil
import subprocess
import zipfile
import io

import pytest

from alemtv_app import (
    ALEMTV_SAMSUNG_APP_ID,
    ALEMTV_SAMSUNG_APP_NAME,
    ALEMTV_SAMSUNG_DISPLAY_NAME,
    ALEMTV_SAMSUNG_PKG_ID,
    ALEMTV_SAMSUNG_VERSION,
    build_alemtv_html,
    build_alemtv_js,
    build_alemtv_wgt,
)


def test_samsung_client_identity_is_separate_from_0001():
    assert ALEMTV_SAMSUNG_PKG_ID == 'AlemTV0002'
    assert ALEMTV_SAMSUNG_APP_ID == 'AlemTV0002.AlemTVClient'
    assert ALEMTV_SAMSUNG_APP_ID == f'{ALEMTV_SAMSUNG_PKG_ID}.{ALEMTV_SAMSUNG_APP_NAME}'


def test_samsung_wgt_config_uses_new_package_and_version():
    wgt = build_alemtv_wgt(
        pkg_id=ALEMTV_SAMSUNG_PKG_ID,
        app_name=ALEMTV_SAMSUNG_APP_NAME,
        version=ALEMTV_SAMSUNG_VERSION,
        display_name=ALEMTV_SAMSUNG_DISPLAY_NAME,
    )
    with zipfile.ZipFile(io.BytesIO(wgt)) as zf:
        cfg = zf.read('config.xml').decode('utf-8')
    assert f'package="{ALEMTV_SAMSUNG_PKG_ID}"' in cfg
    assert f'id="{ALEMTV_SAMSUNG_APP_ID}"' in cfg
    assert f'version="{ALEMTV_SAMSUNG_VERSION}"' in cfg
    assert f'<name>{ALEMTV_SAMSUNG_DISPLAY_NAME}</name>' in cfg


def test_login_never_resends_rejected_mac_and_retries_with_server_assigned_mac():
    js = build_alemtv_js()
    # Retry path: on -32002 with a stored MAC, drop it and register with null.
    assert 'function sendRegister(macToUse, allowRetry)' in js
    assert 'isTerminalNotFound(err)' in js
    assert 'sendRegister(null, false);' in js
    assert 'macaddr: macToUse || null' in js
    assert 'create_macaddr: !macToUse' in js
    assert 'localStorage.removeItem("alem_mac");' in js
    assert 'sendRegister(storedMac, true);' in js
    # The old buggy call that always passed the stored MAC must be gone.
    assert 'macaddr: storedMac,\n      create_macaddr: !storedMac' not in js


@pytest.mark.skipif(shutil.which('node') is None, reason='node not installed')
def test_generated_alemtv_page_script_is_valid_js():
    html = build_alemtv_html()
    scripts = re.findall(r'<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>', html, re.S)
    assert scripts, 'no inline script found'
    for i, code in enumerate(scripts):
        r = subprocess.run(['node', '--check', '-'], input=code, text=True, capture_output=True)
        assert r.returncode == 0, f'inline script {i} syntax error: {r.stderr}'
