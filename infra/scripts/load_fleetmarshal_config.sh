#!/usr/bin/env bash
# Source this before infra/scripts/export_tfvars.sh.
# Fills empty settings from fleetmarshal.yaml. A non-empty variable already
# in the environment (a GitHub Actions variable) wins.
set -euo pipefail

_fm_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
_fm_config="${FLEETMARSHAL_CONFIG:-${_fm_root}/fleetmarshal.yaml}"

if [ ! -f "${_fm_config}" ]; then
  unset _fm_root _fm_config
  return 0 2>/dev/null || exit 0
fi

while IFS= read -r _fm_line; do
  [ -n "${_fm_line}" ] || continue
  _fm_key="${_fm_line%%=*}"
  _fm_value="${_fm_line#*=}"
  if [ -z "${!_fm_key:-}" ]; then
    export "${_fm_key}=${_fm_value}"
  fi
done < <(python3 "${_fm_root}/infra/scripts/load_fleetmarshal_config.py" "${_fm_config}")

unset _fm_root _fm_config _fm_line _fm_key _fm_value
