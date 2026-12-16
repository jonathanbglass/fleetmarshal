#!/usr/bin/env bash
# Check credentials, config, the zone, SES, and tool versions before apply.
# A zone this apply will create, and an SES identity that is not verified yet, are warnings.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${root}"
exec python3 -m installer preflight "$@"
