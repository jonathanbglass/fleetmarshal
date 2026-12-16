#!/usr/bin/env bash
# Source this file. Exports TF_VAR_* only when the shell value is non-empty
# so an unset GitHub variable does not override a Terraform default.
set -euo pipefail

export TF_VAR_aws_region="${AWS_REGION:-us-east-1}"

export_if() {
  local name="$1"
  local value="$2"
  if [ -n "${value}" ]; then
    export "TF_VAR_${name}=${value}"
  fi
}

export_if ses_from_email "${SES_FROM_EMAIL:-}"
export_if ses_from_name "${SES_FROM_NAME:-}"
export_if sender_email "${SENDER_EMAIL:-}"
export_if app_url "${APP_URL:-}"
export_if stripe_price_id "${STRIPE_PRICE_ID:-}"
export_if platform_admin_emails "${PLATFORM_ADMIN_EMAILS:-}"
export_if demo_admin_emails "${DEMO_ADMIN_EMAILS:-}"
export_if cloudauditor_account_id "${CLOUDAUDITOR_ACCOUNT_ID:-}"
export_if policies_repo "${POLICIES_REPO:-}"
export_if security_contact_email "${SECURITY_CONTACT_EMAIL:-}"
export_if security_contact_name "${SECURITY_CONTACT_NAME:-}"
export_if frontend_bucket_name "${FRONTEND_BUCKET_NAME:-}"
export_if frontend_acm_certificate_arn "${FRONTEND_ACM_CERTIFICATE_ARN:-}"
export_if csp_extra_connect_src "${CSP_EXTRA_CONNECT_SRC:-}"
export_if cognito_domain_prefix "${COGNITO_DOMAIN_PREFIX:-}"
export_if cognito_callback_urls "${COGNITO_CALLBACK_URLS:-}"
export_if cognito_logout_urls "${COGNITO_LOGOUT_URLS:-}"
export_if frontend_aliases "${FRONTEND_ALIASES:-}"
export_if extra_lambda_invoke_arns "${EXTRA_LAMBDA_INVOKE_ARNS:-}"
export_if domain_name "${DOMAIN_NAME:-}"
export_if route53_zone_id "${ROUTE53_ZONE_ID:-}"
export_if frontend_hostname "${FRONTEND_HOSTNAME:-}"
export_if api_hostname "${API_HOSTNAME:-}"
export_if ses_domain "${SES_DOMAIN:-}"
export_if ses_mail_from_domain "${SES_MAIL_FROM_DOMAIN:-}"
export_if waf_rate_limit "${WAF_RATE_LIMIT:-}"
export_if workflow_log_bucket_name "${LOG_ARCHIVE_BUCKET:-}"
export_if workflow_log_transition_days "${LOG_ARCHIVE_TRANSITION_DAYS:-}"
export_if workflow_log_expiration_days "${LOG_ARCHIVE_EXPIRY_DAYS:-}"
export_if workflow_log_object_lock_days "${LOG_ARCHIVE_OBJECT_LOCK_DAYS:-}"
export_if workflow_log_kms_key_arn "${WORKFLOW_LOG_KMS_KEY_ARN:-}"

export_bool() {
  local name="$1"
  local value="$2"
  case "${value}" in
    true|false)
      export "TF_VAR_${name}=${value}"
      ;;
  esac
}

export_bool enable_ses_domain "${ENABLE_SES_DOMAIN:-}"
export_bool enable_ses_mail_from "${ENABLE_SES_MAIL_FROM:-}"
export_bool ses_wait_for_verification "${SES_WAIT_FOR_VERIFICATION:-}"
export_bool enable_waf "${ENABLE_WAF:-}"
export_bool enable_workflow_log_archive "${LOG_ARCHIVE_ENABLED:-}"
export_bool workflow_log_object_lock_enabled "${LOG_ARCHIVE_OBJECT_LOCK:-}"

# fleetmarshal.yaml sets these for a self-hosted copy. A non-empty GitHub
# variable wins, because load_fleetmarshal_config.sh does not replace one.
# Unset leaves the Terraform default (billing on, Google IdP on).
case "${BILLING_ENABLED:-}" in
  true|false) export TF_VAR_enable_billing="${BILLING_ENABLED}" ;;
esac
case "${ENABLE_GOOGLE_IDP:-}" in
  true|false) export TF_VAR_enable_google_idp="${ENABLE_GOOGLE_IDP}" ;;
esac
