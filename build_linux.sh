#!/usr/bin/env bash
# Backwards-compatible entry point: builds dist/NeonLGControl.AppImage.
# The real implementation lives in scripts/build_appimage.sh (shared with CI).
set -euo pipefail
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/scripts/build_appimage.sh" "$@"
