#!/bin/bash
# Delete the temporary installer role with the AWS CLI.
# The caller must be the GitHub deploy role or an account admin, not the installer role.
# INSTALLER_ROLE_NAME is read from the environment.
set -euo pipefail

name="${INSTALLER_ROLE_NAME:-}"
if ! [[ "${name}" =~ ^[A-Za-z0-9+=,.@_-]{1,64}$ ]]; then
  echo "installer role name contains unsupported characters" >&2
  exit 1
fi
lower=$(printf '%s' "${name}" | tr '[:upper:]' '[:lower:]')
case "${lower}" in
  fleetmarshal-github-deploy|*-lambdarole|aws*)
    echo "refusing to delete ${name}" >&2
    exit 1
    ;;
esac

caller=$(aws sts get-caller-identity --query Arn --output text)
case "${caller}" in
  *":role/${name}"*|*"assumed-role/${name}/"*)
    echo "the installer role cannot delete itself" >&2
    exit 1
    ;;
esac

if ! err=$(aws iam get-role --role-name "${name}" 2>&1); then
  case "${err}" in
    *NoSuchEntity*)
      echo "role ${name} is already absent"
      exit 0
      ;;
    *)
      printf '%s\n' "${err}" >&2
      exit 1
      ;;
  esac
fi

attached=$(aws iam list-attached-role-policies --role-name "${name}" --query 'AttachedPolicies[].PolicyArn' --output text)
if [ -n "${attached}" ] && [ "${attached}" != "None" ]; then
  for arn in ${attached}; do
    aws iam detach-role-policy --role-name "${name}" --policy-arn "${arn}"
  done
fi

inline=$(aws iam list-role-policies --role-name "${name}" --query 'PolicyNames[]' --output text)
if [ -n "${inline}" ] && [ "${inline}" != "None" ]; then
  for policy in ${inline}; do
    aws iam delete-role-policy --role-name "${name}" --policy-name "${policy}"
  done
fi

profiles=$(aws iam list-instance-profiles-for-role --role-name "${name}" --query 'InstanceProfiles[].InstanceProfileName' --output text)
if [ -n "${profiles}" ] && [ "${profiles}" != "None" ]; then
  for profile in ${profiles}; do
    aws iam remove-role-from-instance-profile --instance-profile-name "${profile}" --role-name "${name}"
  done
fi

aws iam delete-role --role-name "${name}"
echo "deleted ${name}"
