"""Build a rootless webOS service that periodically requests a DevMode extension."""
from __future__ import annotations

import gzip
import io
import json
import tarfile

from lg_time_sync import CLOCK_ICON_PNG

APP_ID = 'com.neon.devmode.renewal'
SERVICE_ID = APP_ID + '.boot'
APP_VERSION = '1.2.2'
IPK_NAME = 'NeonDevModeRenewal-1.2.2-unsigned.ipk'
DEV_MODE_APP_ID = 'com.palmdts.devmode'
STATE_PATH = '/media/developer/temp/neon_devmode_renew.json'
LOG_PATH = '/media/developer/temp/neon_devmode_renew.log'
PID_PATH = '/media/developer/temp/neon_devmode_renew.pid'
RENEW_INTERVAL_SECONDS = 7 * 24 * 60 * 60
RETRY_INTERVAL_SECONDS = 24 * 60 * 60
CHECK_INTERVAL_SECONDS = 60 * 60

APP_HTML = """<!doctype html>
<meta charset="utf-8">
<title>NEON DevMode renewal</title>
<body style="font:16px sans-serif;background:#111;color:#eee">
<h1>NEON DevMode renewal</h1>
<p>The background service periodically requests a Developer Mode session extension.
Check the remaining time in the Developer Mode app to confirm that it changed.</p>
</body>
"""


def build_service_js() -> str:
    return r'''"use strict";
var fs = require("fs");
var childProcess = require("child_process");
var STATE = "%STATE%";
var LOG = "%LOG%";
var DEV_MODE_APP_ID = "%DEVMODE%";
var PID_FILE = "%PID%";
var WEEK_MS = %WEEK% * 1000;
var RETRY_MS = %RETRY% * 1000;
var CHECK_MS = %CHECK% * 1000;
var LAUNCH_URI = "luna://com.webos.applicationManager/launch";
var busy = false;
var scheduler = null;

function log(message) {
  var line = new Date().toISOString() + " " + message + "\n";
  try { fs.appendFileSync(LOG, line); } catch (e) { }
  try { fs.appendFileSync("/tmp/neon_devmode_renew.log", line); } catch (e) { }
}

function readState() {
  try { return JSON.parse(fs.readFileSync(STATE, "utf8")); }
  catch (e) { return null; }
}

function writeState(state) {
  state.updatedAt = Date.now();
  try { fs.writeFileSync(STATE, JSON.stringify(state)); }
  catch (e) { log("state write failed: " + e.message); }
}

function parseResponse(message) {
  var text = String(message || "").replace(/^\s+|\s+$/g, "");
  var first;
  var last;
  try { return JSON.parse(text); } catch (e) { }
  first = text.indexOf("{");
  last = text.lastIndexOf("}");
  if (first >= 0 && last > first) {
    try { return JSON.parse(text.substring(first, last + 1)); } catch (e2) { }
  }
  return { returnValue: false, errorText: text || "empty Luna response" };
}

function callLuna(uri, payload, callback) {
  var finished = false;
  var timer = setTimeout(function () {
    finish(new Error("Luna request timed out"), null);
  }, 12000);
  var child;

  function finish(error, response) {
    if (finished) return;
    finished = true;
    clearTimeout(timer);
    callback(error, response);
  }

  try {
    child = childProcess.execFile("/usr/bin/luna-send-pub",
      ["-w", "10000", "-i", "-n", "1", "-f", uri, JSON.stringify(payload)],
      function (error, stdout, stderr) {
        var response = parseResponse(stdout || stderr);
        if (error || !response || response.returnValue !== true) {
          finish(error || new Error((response && response.errorText) || "Luna request rejected"), response);
          return;
        }
        finish(null, response);
      });
  } catch (e) { finish(e, null); }
}

function finishAcceptedRenewal(state) {
  state.closeConfirmed = null;
  state.status = "launch-accepted-time-unverified";
  writeState(state);
  log("DevMode extension launch accepted; remaining time must be checked on the TV");
  busy = false;
}

function attemptRenewal(reason) {
  var state;
  if (busy) return false;
  busy = true;
  state = { lastAttemptAt: Date.now(), source: reason, status: "launch-pending", closeConfirmed: false };
  writeState(state);
  log("requesting DevMode extension, source=" + reason);
  callLuna(LAUNCH_URI, { id: DEV_MODE_APP_ID, params: { extend: "true" } }, function (error, response) {
    if (error || !response || response.returnValue !== true) {
      state.status = "launch-rejected";
      state.error = error ? error.message : (response && response.errorText) || "empty response";
      writeState(state);
      log("DevMode launch not accepted: " + state.error);
      busy = false;
      return;
    }
    state.launchAcceptedAt = Date.now();
    finishAcceptedRenewal(state);
  });
  return true;
}

function checkSchedule() {
  var state = readState();
  var elapsed;
  var interval;
  if (busy) return;
  if (!state || !state.lastAttemptAt) return attemptRenewal("first-service-start");
  elapsed = Date.now() - Number(state.lastAttemptAt);
  interval = state.status === "launch-rejected" ? RETRY_MS : WEEK_MS;
  if (!isFinite(elapsed) || elapsed < 0 || elapsed >= interval) {
    attemptRenewal(state.status === "launch-rejected" ? "retry" : "weekly");
  }
}

function existingProcess() {
  var pid;
  try { pid = Number(fs.readFileSync(PID_FILE, "utf8")); } catch (e) { return false; }
  if (!isFinite(pid) || pid < 2 || pid === process.pid) return false;
  try { process.kill(pid, 0); return true; } catch (e) { return false; }
}

process.on("exit", function () {
  try {
    if (Number(fs.readFileSync(PID_FILE, "utf8")) === process.pid) fs.unlinkSync(PID_FILE);
  } catch (e) { }
});
process.on("SIGTERM", function () { process.exit(0); });
process.on("SIGINT", function () { process.exit(0); });

if (existingProcess()) {
  log("duplicate start ignored; existing pid=" + fs.readFileSync(PID_FILE, "utf8"));
  process.exit(0);
} else {
  try { fs.writeFileSync(PID_FILE, String(process.pid)); } catch (e) { log("pid write failed: " + e.message); }
  log("service started; pid=" + process.pid + "; scheduled interval=" + Math.floor(WEEK_MS / 1000) + "s");
  scheduler = setInterval(checkSchedule, CHECK_MS);
  setTimeout(checkSchedule, 2000);
}
'''.replace('%STATE%', STATE_PATH) \
        .replace('%LOG%', LOG_PATH) \
        .replace('%DEVMODE%', DEV_MODE_APP_ID) \
        .replace('%PID%', PID_PATH) \
        .replace('%WEEK%', str(RENEW_INTERVAL_SECONDS)) \
        .replace('%RETRY%', str(RETRY_INTERVAL_SECONDS)) \
        .replace('%CHECK%', str(CHECK_INTERVAL_SECONDS))


def _tar_gz(members: list[tuple[str, bytes]]) -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode='w', format=tarfile.USTAR_FORMAT) as archive:
        for name, payload in members:
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            info.mtime = 1700000000
            info.mode = 0o755 if name.endswith('.js') else 0o644
            info.uid = info.gid = 0
            info.uname = info.gname = ''
            archive.addfile(info, io.BytesIO(payload))
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode='wb', mtime=1700000000) as compressed:
        compressed.write(raw.getvalue())
    return out.getvalue()


def _ar_member(name: str, payload: bytes) -> bytes:
    header = '%-16s%-12d%-6d%-6d%-8s%-10d`\n' % (name, 1700000000, 0, 0, '100644', len(payload))
    return header.encode('ascii') + payload + (b'\n' if len(payload) % 2 else b'')


def build_ipk() -> bytes:
    app_root = f'usr/palm/applications/{APP_ID}'
    service_root = f'usr/palm/services/{SERVICE_ID}'
    package_root = f'usr/palm/packages/{APP_ID}'
    app_info = {
        'id': APP_ID, 'version': APP_VERSION, 'vendor': 'NEON', 'type': 'web',
        'main': 'index.html', 'title': 'NEON DevMode renewal', 'icon': 'icon.png',
        'largeIcon': 'icon.png', 'bgImage': 'icon.png',
    }
    services = {
        'id': SERVICE_ID,
        'description': 'Weekly Developer Mode extension attempts',
        'services': [{
            'name': SERVICE_ID,
            'description': 'Requests a Developer Mode extension and logs the result',
            'launchOnBoot': True,
        }],
    }
    package_json = {'name': SERVICE_ID, 'version': APP_VERSION, 'main': 'renew.js'}
    package_info = {'id': APP_ID, 'app': APP_ID, 'version': APP_VERSION, 'services': [SERVICE_ID]}
    data_members = [
        (f'{app_root}/appinfo.json', json.dumps(app_info, indent=2).encode('utf-8') + b'\n'),
        (f'{app_root}/index.html', APP_HTML.encode('utf-8')),
        (f'{app_root}/icon.png', CLOCK_ICON_PNG),
        (f'{service_root}/package.json', json.dumps(package_json).encode('utf-8') + b'\n'),
        (f'{service_root}/services.json', json.dumps(services, indent=2).encode('utf-8') + b'\n'),
        (f'{service_root}/renew.js', build_service_js().encode('utf-8')),
        (f'{package_root}/packageinfo.json', json.dumps(package_info).encode('utf-8') + b'\n'),
    ]
    control = (
        f'Package: {APP_ID}\nVersion: {APP_VERSION}\nArchitecture: all\nMaintainer: NEON\n'
        'Section: misc\nPriority: optional\n'
        'Description: Rootless weekly Developer Mode extension attempts for webOS TV\n'
    )
    return b'!<arch>\n' + b''.join([
        _ar_member('debian-binary', b'2.0\n'),
        _ar_member('control.tar.gz', _tar_gz([('./control', control.encode('utf-8'))])),
        _ar_member('data.tar.gz', _tar_gz(data_members)),
    ])
