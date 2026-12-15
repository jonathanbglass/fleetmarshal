#!/usr/bin/env bash
# Exit 0 when every parameter OpenTofu reads at plan time exists.
set -euo pipefail

region="${AWS_REGION:?AWS_REGION is required}"
params=(
  "${POLICY_CALLBACK_TOKEN_PARAMETER:-/fleetmarshal/policy-callback-token}"
)
if [ "${ENABLE_GOOGLE_IDP:-true}" != "false" ]; then
  params+=(
    "${GOOGLE_CLIENT_SECRET_PARAMETER:-/fleetmarshal/google-client-secret}"
    "${GOOGLE_CLIENT_ID_PARAMETER:-/fleetmarshal/google-client-id}"
  )
fi
if [ "${BILLING_ENABLED:-true}" != "false" ]; then
  params+=(
    "${STRIPE_SECRET_KEY_PARAMETER:-/fleetmarshal/stripe-secret-key}"
    "${STRIPE_PUBLISHABLE_KEY_PARAMETER:-/fleetmarshal/stripe-publishable-key}"
    "${STRIPE_WEBHOOK_SECRET_PARAMETER:-/fleetmarshal/stripe-webhook-secret}"
  )
fi

missing=0
for name in "${params[@]}"; do
  if ! aws ssm get-parameter --name "${name}" --region "${region}" >/dev/null 2>&1; then
    echo "Missing SSM parameter ${name}"
    missing=1
  fi
done

exit "${missing}"
