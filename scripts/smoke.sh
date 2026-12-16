#!/usr/bin/env bash
# After deploy: site, API, Cognito SRP sign-in, and a scan of a connected test account.
# Password is SMOKE_PASSWORD in the environment, not an argument.
# SRP also needs SMOKE_USER_POOL_ID. The app client allows SRP and refresh tokens.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${root}"
exec python3 -m installer smoke "$@"
