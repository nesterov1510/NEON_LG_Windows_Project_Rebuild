import io
import json
import tarfile
from pathlib import Path

import lg_devmode_renewal
from local_tv_packages import validate_ipk


ROOT = Path(__file__).resolve().parents[1]


def ar_members(data):
    assert data.startswith(b'!<arch>\n')
    pos = len(b'!<arch>\n')
    members = {}
    while pos < len(data):
        header = data[pos:pos + 60]
        assert header[58:60] == b'`\n'
        name = header[:16].decode('ascii').strip()
        size = int(header[48:58].decode('ascii').strip())
        members[name] = data[pos + 60:pos + 60 + size]
        pos += 60 + size + (size % 2)
    return members


def test_renewal_service_uses_tv_builtin_node_and_luna_cli():
    source = lg_devmode_renewal.build_service_js()
    assert 'require("child_process")' in source
    assert 'childProcess.execFile("/usr/bin/luna-send-pub"' in source
    assert 'require("webos-service")' not in source
    assert 'existingProcess()' in source
    assert 'text.lastIndexOf("}")' in source
    assert '604800' in source


def test_renewal_ipk_is_valid_and_registers_service_commands():
    data = lg_devmode_renewal.build_ipk()
    validate_ipk(data)
    members = ar_members(data)
    with tarfile.open(fileobj=io.BytesIO(members['data.tar.gz'])) as archive:
        service_root = 'usr/palm/services/' + lg_devmode_renewal.SERVICE_ID
        services = json.load(archive.extractfile(service_root + '/services.json'))
        package = json.load(archive.extractfile(service_root + '/package.json'))
        renew_js = archive.extractfile(service_root + '/renew.js').read().decode('utf-8')
    record = services['services'][0]
    assert record['name'] == lg_devmode_renewal.SERVICE_ID
    assert record['launchOnBoot'] is True
    assert 'commands' not in record
    assert package['main'] == 'renew.js'
    assert 'launch-accepted-time-unverified' in renew_js
    assert 'closeByAppId' not in renew_js


def test_neon_exposes_install_check_and_remove_actions():
    core = (ROOT / 'core.py').read_text(encoding='utf-8')
    html = (ROOT / 'ui.html').read_text(encoding='utf-8')
    desktop = (ROOT / 'app_legacy.py').read_text(encoding='utf-8')
    for method in ('install_lg_devmode_renewal', 'lg_devmode_renewal_state', 'remove_lg_devmode_renewal'):
        assert 'def ' + method in core
        assert method in html
        assert method in desktop
