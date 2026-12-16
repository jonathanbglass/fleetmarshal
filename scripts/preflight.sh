#!/usr/bin/env bash
# Check credentials, config, the zone, SES, and tool versions before apply.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${root}"
exec python3 -m installer preflight "$@"
