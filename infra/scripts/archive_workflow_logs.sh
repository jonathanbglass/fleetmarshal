#!/usr/bin/env bash
# Upload one GitHub Actions run's logs to the workflow log bucket.
# Skips when LOG_ARCHIVE_ENABLED is not true.
# Warns and skips when the bucket does not exist yet.
# Does not print the environment or secret values.
set -euo pipefail

if [ "${LOG_ARCHIVE_ENABLED:-}" != "true" ]; then
  echo "Log archiving is disabled. Skipping."
  exit 0
fi

: "${ARCHIVE_REPO:?ARCHIVE_REPO is required}"
: "${ARCHIVE_RUN_ID:?ARCHIVE_RUN_ID is required}"
: "${ARCHIVE_ATTEMPT:?ARCHIVE_ATTEMPT is required}"
: "${ARCHIVE_SHA:?ARCHIVE_SHA is required}"
: "${ARCHIVE_ACTOR:?ARCHIVE_ACTOR is required}"
: "${ARCHIVE_CONCLUSION:?ARCHIVE_CONCLUSION is required}"
: "${GITHUB_TOKEN:?GITHUB_TOKEN is required}"

workflow_path="${ARCHIVE_WORKFLOW_PATH:-.github/workflows/deploy.yml}"
workflow_file="${workflow_path##*/}"
workflow_name="${workflow_file%.yml}"
workflow_name="${workflow_name%.yaml}"

case "${ARCHIVE_REPO}" in
  *..* | /* | *[[:space:]]*)
    echo "ARCHIVE_REPO is not a repository name." >&2
    exit 1
    ;;
esac
case "${workflow_name}" in
  "" | */* | *..*)
    echo "Workflow name is empty." >&2
    exit 1
    ;;
esac
case "${ARCHIVE_RUN_ID}" in
  "" | *[!0-9]*)
    echo "ARCHIVE_RUN_ID must be a number." >&2
    exit 1
    ;;
esac
case "${ARCHIVE_ATTEMPT}" in
  "" | *[!0-9]*)
    echo "ARCHIVE_ATTEMPT must be a number." >&2
    exit 1
    ;;
esac
if [ "${#ARCHIVE_SHA}" -ne 40 ] || [[ ! "${ARCHIVE_SHA}" =~ ^[0-9a-fA-F]+$ ]]; then
  echo "ARCHIVE_SHA must be 40 hex characters." >&2
  exit 1
fi

prefix="${ARCHIVE_REPO}/${workflow_name}/${ARCHIVE_RUN_ID}-${ARCHIVE_ATTEMPT}"
workdir="$(mktemp -d)"
trap 'rm -rf "${workdir}"' EXIT

export ARCHIVE_WORKFLOW="${workflow_name}"
python3 - "${workdir}/metadata.json" <<'PY'
import json
import os
import sys

fields = {
    "sha": os.environ["ARCHIVE_SHA"],
    "actor": os.environ["ARCHIVE_ACTOR"],
    "workflow": os.environ["ARCHIVE_WORKFLOW"],
    "run_id": os.environ["ARCHIVE_RUN_ID"],
    "attempt": os.environ["ARCHIVE_ATTEMPT"],
    "conclusion": os.environ["ARCHIVE_CONCLUSION"],
    "created_at": os.environ.get("ARCHIVE_CREATED_AT", ""),
    "updated_at": os.environ.get("ARCHIVE_UPDATED_AT", ""),
    "run_started_at": os.environ.get("ARCHIVE_STARTED_AT", ""),
}
for key, value in fields.items():
    if "\n" in value or "\r" in value:
        sys.exit(f"{key} contains a newline")
blob = json.dumps(fields, indent=2) + "\n"
for name in (
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_ACCESS_KEY_ID",
    "SMOKE_PASSWORD",
):
    secret = os.environ.get(name) or ""
    if len(secret) >= 8 and secret in blob:
        sys.exit(f"refusing to archive {name}")
with open(sys.argv[1], "w", encoding="utf-8") as handle:
    handle.write(blob)
PY

download_logs() {
  local dest="$1"
  local attempt=1
  local tries="${ARCHIVE_ATTEMPTS:-5}"
  local pause="${ARCHIVE_RETRY_SECONDS:-15}"
  local url="https://api.github.com/repos/${ARCHIVE_REPO}/actions/runs/${ARCHIVE_RUN_ID}/logs"
  while [ "${attempt}" -le "${tries}" ]; do
    if curl --fail --silent --show-error --location \
      --header "Authorization: Bearer ${GITHUB_TOKEN}" \
      --header "Accept: application/vnd.github+json" \
      --output "${dest}.partial" \
      "${url}"; then
      local signature
      signature="$(od -An -N2 -tx1 "${dest}.partial" | tr -d ' \n')"
      if [ -s "${dest}.partial" ] && [ "${signature}" = "504b" ]; then
        mv "${dest}.partial" "${dest}"
        return 0
      fi
    fi
    rm -f "${dest}.partial"
    if [ "${attempt}" -lt "${tries}" ]; then
      sleep "${pause}"
    fi
    attempt=$((attempt + 1))
  done
  return 1
}

if ! download_logs "${workdir}/logs.zip"; then
  echo "GitHub did not return a log archive for run ${ARCHIVE_RUN_ID}." >&2
  exit 1
fi

if [ -n "${PLAN_FILE:-}" ] && [ -s "${PLAN_FILE}" ]; then
  cp "${PLAN_FILE}" "${workdir}/plan.txt"
elif command -v gh >/dev/null 2>&1; then
  artifact_id="$(
    gh api "repos/${ARCHIVE_REPO}/actions/runs/${ARCHIVE_RUN_ID}/artifacts" \
      --jq '[.artifacts[] | select(.name=="tofu-plan" and .expired==false) | .id][0] // empty' \
      2>/dev/null || true
  )"
  if [ -n "${artifact_id}" ] && [ "${artifact_id}" != "null" ]; then
    if gh api "repos/${ARCHIVE_REPO}/actions/artifacts/${artifact_id}/zip" >"${workdir}/plan.zip" 2>/dev/null; then
      python3 - "${workdir}/plan.zip" "${workdir}/plan.txt" <<'PY'
import sys
import zipfile

try:
    archive = zipfile.ZipFile(sys.argv[1])
except zipfile.BadZipFile:
    sys.exit(0)
name = next((item for item in archive.namelist() if item.endswith("plan.txt")), "")
if not name:
    sys.exit(0)
payload = archive.read(name)
if payload:
    with open(sys.argv[2], "wb") as handle:
        handle.write(payload)
PY
    fi
  fi
fi

if [ -n "${LOG_ARCHIVE_BUCKET:-}" ]; then
  bucket="${LOG_ARCHIVE_BUCKET}"
else
  account="$(aws sts get-caller-identity --query Account --output text)"
  bucket="fleetmarshal-workflow-logs-${account}"
fi
case "${bucket}" in
  fleetmarshal-workflow-logs-*) ;;
  *)
    echo "Log bucket name must start with fleetmarshal-workflow-logs-." >&2
    exit 1
    ;;
esac

key_id="${WORKFLOW_LOG_KMS_KEY_ARN:-alias/fleetmarshal-workflow-logs}"

put_object() {
  local object_key="$1"
  local body="$2"
  local content_type="$3"
  local err
  if err="$(
    aws s3api put-object \
      --bucket "${bucket}" \
      --key "${object_key}" \
      --body "${body}" \
      --server-side-encryption aws:kms \
      --ssekms-key-id "${key_id}" \
      --content-type "${content_type}" 2>&1
  )"; then
    return 0
  fi
  if printf '%s' "${err}" | grep -E -q 'NoSuchBucket|NotFound|specified bucket does not exist'; then
    echo "::warning::Log bucket ${bucket} does not exist yet. Skipping archive. Apply creates the bucket."
    exit 0
  fi
  local code first
  code="$(printf '%s\n' "${err}" | sed -n 's/.*(\([A-Za-z0-9]*\)).*/\1/p' | sed -n '1p')"
  first="${err%%$'\n'*}"
  if printf '%s' "${first}" | grep -q -F "${GITHUB_TOKEN}"; then
    first="upload failed"
  fi
  echo "Upload to s3://${bucket}/${object_key} failed (${code:-error}). ${first}" >&2
  if [ "${code}" = "AccessDenied" ]; then
    echo "Re-run bash scripts/bootstrap.sh --yes so the deploy role has s3:PutObject and kms:GenerateDataKey on the log prefix." >&2
  fi
  return 1
}

put_object "${prefix}/logs.zip" "${workdir}/logs.zip" "application/zip"
put_object "${prefix}/metadata.json" "${workdir}/metadata.json" "application/json"
if [ -s "${workdir}/plan.txt" ]; then
  put_object "${prefix}/plan.txt" "${workdir}/plan.txt" "text/plain"
fi

echo "Archived run ${ARCHIVE_RUN_ID} attempt ${ARCHIVE_ATTEMPT} to s3://${bucket}/${prefix}/"
