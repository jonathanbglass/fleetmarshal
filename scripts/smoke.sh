#!/usr/bin/env bash
# After deploy: site, API, auth, and a scan of a connected test account.
# Password is SMOKE_PASSWORD in the environment, not an argument.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${root}"
exec python3 -m installer smoke "$@"
