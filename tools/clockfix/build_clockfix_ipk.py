#!/usr/bin/env python3
"""Build a tiny LG webOS test package whose Service starts at boot.

Purpose: find out, on a real TV, whether a Developer Mode installed package can

  1. have its JS service started automatically after a power cycle (``launchOnBoot``
     in ``services.json``), and
  2. set the system clock from inside that service (luna ``clock/setTime``).

The service takes the time from the ``Date:`` header of an HTTP host in the local
network (a router is usually enough — the TV itself often has no working DNS), sets
the clock through palmbus, and appends everything to
``/media/developer/temp/neon_boot.log`` so the result survives the reboot.

Nothing here is wired into the NEON application; it only produces an IPK:

    python3 tools/clockfix/build_clockfix_ipk.py /tmp/neon-clockfix.ipk

Optional: ``--host 192.168.5.1`` / ``--port 80`` choose the LAN time source.
"""

from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import struct
import tarfile
import time

APP_ID = 'com.neon.clockfix'
# webOS refuses a service whose id equals the app id ("Service id should start with
# app id"): it must be the app id plus a dot and a name, like tm.belet.neonclient.qr.
SERVICE_ID = APP_ID + '.boot'
APP_VERSION = '1.0.1'
DEFAULT_HOST = '192.168.5.1'
DEFAULT_PORT = 80
MTIME = 1700000000

# 16x16 dark PNG, so the package has a valid icon without extra assets.
ICON_PNG = bytes.fromhex(
    '89504e470d0a1a0a0000000d4948445200000010000000100806000000'
    '1ff3ff610000002049444154389f6378c0f0ff3f0326c62260d8c0f0'
    '9f8189818e80111f0100c9e20f1d1d2b1a2b0000000049454e44ae4260'
    '82'
)

INDEX_HTML = """<!doctype html>
<meta charset="utf-8">
<title>NEON clock fix</title>
<body style="font:16px sans-serif;background:#111;color:#eee">
<h1>NEON clock fix</h1>
<p>Diagnostic package: its service sets the TV clock from the LAN at boot.</p>
<p>Log: <code>/media/developer/temp/neon_boot.log</code></p>
</body>
"""

SERVICE_JS = r""""use strict";
/*
 * NEON clock fix (diagnostic service).
 *
 * Started by luna at boot when services.json carries launchOnBoot. Reads the Date
 * header of a LAN HTTP host, hands the epoch to com.webos.service.systemservice
 * clock/setTime through palmbus, and logs everything to /media/developer/temp.
 * No root, no Homebrew, no PC process.
 */
var http = require("http");
var fs = require("fs");
// /tmp is tmpfs and always writable; /media may still be unmounted when a boot
// service starts, so log to both and never fail on the first one.
var LOGS = ["/tmp/neon_boot.log", "/media/developer/temp/neon_boot.log"];
var HOST = "%HOST%";
var PORT = %PORT%;
var SETTIME = "luna://com.webos.service.systemservice/clock/setTime";

function log(msg) {
  var line = new Date().toISOString() + " [" + require("os").hostname() + "] " + msg + "\n";
  for (var i = 0; i < LOGS.length; i++) {
    try { fs.appendFileSync(LOGS[i], line); } catch (e) { /* path not ready yet */ }
  }
}

log("service started, system clock=" + Math.floor(Date.now() / 1000));

function loadPalmbus() {
  try { return require("palmbus"); } catch (e1) {
    try { return require("/usr/lib/node_modules/palmbus"); } catch (e2) { return null; }
  }
}

function setClock(utc) {
  var pb = loadPalmbus();
  if (!pb) { log("palmbus not available"); return; }
  var handle = null;
  try { handle = new pb.Handle(""); } catch (e1) {
    try { handle = new pb.Handle("", true); } catch (e2) { handle = null; }
  }
  if (!handle) { log("palmbus handle failed"); return; }
  ["sdp", "manual"].forEach(function (source) {
    try {
      handle.call(SETTIME, JSON.stringify({ utc: utc, source: source }))
        .on("response", function (msg) {
          log("setTime[" + source + "] -> " + msg.payload());
        });
    } catch (e) {
      log("setTime[" + source + "] threw " + (e && e.message ? e.message : e));
    }
  });
}

function fetchDate() {
  var done = false;
  var finish = function (utc, info) {
    if (done) return;
    done = true;
    log("lan time source " + HOST + ":" + PORT + " -> " + info);
    if (!utc) { setTimeout(function () { process.exit(0); }, 500); return; }
    setClock(utc);
    setTimeout(function () { log("done"); process.exit(0); }, 4000);
  };
  var req = http.get({ host: HOST, port: PORT, path: "/", timeout: 7000 }, function (res) {
    var header = res.headers && res.headers.date;
    res.resume();
    var parsed = header ? Date.parse(header) : NaN;
    finish(isFinite(parsed) ? Math.round(parsed / 1000) : null,
      header ? ('"' + header + '"') : "no Date header");
  });
  req.on("error", function (e) { finish(null, "error: " + e.message); });
  req.on("timeout", function () { req.destroy(); finish(null, "timeout"); });
}

fetchDate();
setTimeout(function () { log("watchdog: exiting"); process.exit(0); }, 15000);
"""


def _tar_gz(members: list[tuple[str, bytes]]) -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode='w', format=tarfile.USTAR_FORMAT) as tar:
        for name, payload in members:
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            info.mtime = MTIME
            info.mode = 0o755 if name.endswith('.js') else 0o644
            info.uid = info.gid = 0
            info.uname = info.gname = ''
            tar.addfile(info, io.BytesIO(payload))
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode='wb', mtime=MTIME) as gz:
        gz.write(raw.getvalue())
    return out.getvalue()


def _ar_member(name: str, payload: bytes) -> bytes:
    header = '%-16s%-12d%-6d%-6d%-8s%-10d`\n' % (name, MTIME, 0, 0, '100644', len(payload))
    body = payload + (b'\n' if len(payload) % 2 else b'')
    return header.encode('ascii') + body


def build(host: str, port: int) -> bytes:
    base = f'usr/palm/applications/{APP_ID}'
    service = SERVICE_ID
    service_root = f'usr/palm/services/{service}'
    package_root = f'usr/palm/packages/{APP_ID}'

    app_info = {
        'id': APP_ID,
        'version': APP_VERSION,
        'vendor': 'NEON',
        'type': 'web',
        'main': 'index.html',
        'title': 'NEON clock fix',
        'icon': 'icon.png',
        'largeIcon': 'icon.png',
        'bgImage': 'icon.png',
        'splashBackground': 'icon.png',
    }
    services = {
        'id': service,
        'description': 'NEON TV clock from the LAN',
        'services': [{
            'name': service,
            'description': 'Set the webOS clock from a LAN Date header at boot',
            'launchOnBoot': True,
        }],
    }
    package_json = {'name': service, 'version': APP_VERSION, 'main': 'clockfix.js'}
    package_info = {'id': APP_ID, 'app': APP_ID, 'version': APP_VERSION, 'services': [service]}

    data = [
        (f'{base}/appinfo.json', json.dumps(app_info, indent=2).encode() + b'\n'),
        (f'{base}/index.html', INDEX_HTML.encode()),
        (f'{base}/icon.png', ICON_PNG),
        (f'{service_root}/package.json', json.dumps(package_json).encode()),
        (f'{service_root}/services.json', json.dumps(services, indent=2).encode() + b'\n'),
        (f'{service_root}/clockfix.js',
         SERVICE_JS.replace('%HOST%', host).replace('%PORT%', str(int(port))).encode()),
        (f'{package_root}/packageinfo.json', json.dumps(package_info).encode() + b'\n'),
    ]
    control = (
        f'Package: {APP_ID}\n'
        f'Version: {APP_VERSION}\n'
        'Architecture: all\n'
        'Maintainer: NEON\n'
        'Section: misc\n'
        'Priority: optional\n'
        'Description: NEON TV clock from the LAN (diagnostic boot service)\n'
    )
    control_tar = _tar_gz([('./control', control.encode())])
    data_tar = _tar_gz(data)
    return b''.join([
        b'!<arch>\n',
        _ar_member('debian-binary', b'2.0\n'),
        _ar_member('control.tar.gz', control_tar),
        _ar_member('data.tar.gz', data_tar),
    ])


def main() -> int:
    parser = argparse.ArgumentParser(description='Build the NEON clock-fix test IPK')
    parser.add_argument('output', nargs='?', default='neon-clockfix.ipk')
    parser.add_argument('--host', default=DEFAULT_HOST, help='LAN host whose Date header is used')
    parser.add_argument('--port', type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    payload = build(args.host, args.port)
    out = os.path.abspath(args.output)
    with open(out, 'wb') as fh:
        fh.write(payload)
    print('wrote %s (%d bytes), time source http://%s:%d/' % (out, len(payload), args.host, args.port))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
