#!/usr/bin/env bash
# Check credentials, config, the zone, SES, and tool versions before apply.
# A zone this apply will create, and an SES identity that is not verified yet, are warnings.
# When log archiving is on, a missing log bucket is a warning. Apply creates it.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${root}"
exec python3 -m installer preflight "$@"
