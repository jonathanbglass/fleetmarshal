#!/usr/bin/env bash
# Usage: deploy_tofu.sh plan|apply
# Requires AWS credentials plus TF_STATE_BUCKET and AWS_REGION.
set -euo pipefail

mode="${1:?usage: deploy_tofu.sh plan|apply}"
infra_dir="$(cd "$(dirname "$0")/.." && pwd)"
state_key="${TF_STATE_KEY:-fleetmarshal/terraform.tfstate}"

if [ -z "${TF_STATE_BUCKET:-}" ]; then
  echo "TF_STATE_BUCKET is required" >&2
  exit 1
fi
if [ -z "${AWS_REGION:-}" ]; then
  echo "AWS_REGION is required" >&2
  exit 1
fi

cd "${infra_dir}"
kms_args=()
if [ -n "${TF_STATE_KMS_KEY_ARN:-}" ]; then
  kms_args+=(-backend-config="kms_key_id=${TF_STATE_KMS_KEY_ARN}")
fi
tofu init -input=false -reconfigure \
  -backend-config="bucket=${TF_STATE_BUCKET}" \
  -backend-config="key=${state_key}" \
  -backend-config="region=${AWS_REGION}" \
  -backend-config="encrypt=true" \
  -backend-config="use_lockfile=true" \
  "${kms_args[@]}"

case "${mode}" in
  plan)
    tofu plan -input=false -lock-timeout=10m -no-color
    ;;
  apply)
    tofu apply -input=false -lock-timeout=10m -auto-approve -no-color
    ;;
  *)
    echo "unknown mode: ${mode}" >&2
    exit 1
    ;;
esac
