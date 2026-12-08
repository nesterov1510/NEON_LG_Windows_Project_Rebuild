#!/usr/bin/env python3
"""Build the NEON clock-fix IPK (``com.neon.clockfix``) as a standalone file.

The same package is now produced by the application itself
(``core.Api.install_lg_clock_service`` → ``lg_time_sync.build_clock_fix_ipk``);
this script is only a convenience for building it on the PC, e.g. to install it by
hand over SSH:

    python3 tools/clockfix/build_clockfix_ipk.py /tmp/neon-clockfix.ipk
    python3 tools/clockfix/build_clockfix_ipk.py /tmp/neon-clockfix.ipk --host 192.168.5.1

The package is a webOS app plus a service with ``"launchOnBoot": true``. At every boot
the service reads time from the TV's current gateway, then tries NTP on the current
network (Cloudflare and Google fallbacks) and sets the clock through palmbus
``clock/setTime``. No PC address is baked into the package, so it follows the TV when
Wi-Fi changes. Internet and outbound UDP 123 are needed when the gateway does not
provide time. Logs: ``/tmp/neon_boot.log`` and ``/media/developer/temp/neon_boot.log``.
"""

from __future__ import annotations

import argparse
import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import lg_time_sync  # noqa: E402  (path set above)

APP_ID = lg_time_sync.CLOCK_APP_ID
# webOS refuses a service whose id equals the app id ("Service id should start with
# app id"): it must be the app id plus a dot and a name, like tm.belet.neonclient.qr.
SERVICE_ID = lg_time_sync.CLOCK_SERVICE_ID
APP_VERSION = lg_time_sync.CLOCK_APP_VERSION
DEFAULT_HOST = ''
DEFAULT_PORT = 80


def build(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> bytes:
    """IPK bytes for the boot clock service baked with ``host``/``port``."""
    return lg_time_sync.build_clock_fix_ipk(host, port)


def main() -> int:
    parser = argparse.ArgumentParser(description='Build the NEON clock-fix IPK')
    parser.add_argument('output', nargs='?', default='neon-clockfix.ipk')
    parser.add_argument('--host', default=DEFAULT_HOST,
                        help='deprecated compatibility option; no fixed host is embedded')
    parser.add_argument('--port', type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    if args.host and not lg_time_sync.valid_host(args.host):
        parser.error('invalid --host: %r' % (args.host,))
    payload = build(args.host, args.port)
    out = os.path.abspath(args.output)
    with open(out, 'wb') as fh:
        fh.write(payload)
    print('wrote %s (%d bytes), time source: current gateway and NTP' % (out, len(payload)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
