#!/usr/bin/env bash
# Create or update the FleetMarshal account bootstrap and GitHub Actions variables.
# Pass --dry-run to print the plan. Pass --help for flags.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${root}"
exec python3 -m installer bootstrap "$@"
