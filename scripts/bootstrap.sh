#!/usr/bin/env bash
# Create or update the FleetMarshal account bootstrap and GitHub Actions variables.
# Pass --dry-run to print the plan. Pass --help for flags.
# This creates the workflow log KMS key. It does not create the log bucket.
# OpenTofu creates that bucket after logs.archive_enabled is true.
# A missing log bucket does not fail this command.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${root}"
exec python3 -m installer bootstrap "$@"
