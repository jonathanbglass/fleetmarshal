#!/usr/bin/env bash
# Build infra/build/lambda.zip for aws_lambda_function source_code_hash.
# boto3 is provided by the Lambda runtime. Other requirements.txt entries
# (stripe) are installed into the zip.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
BACKEND="${ROOT}/backend"
BUILD="${ROOT}/infra/build"
STAGE="${BUILD}/package"

rm -rf "${STAGE}"
mkdir -p "${STAGE}"

export BACKEND STAGE
python3 - <<'PY'
import os
import shutil
from pathlib import Path

backend = Path(os.environ["BACKEND"])
stage = Path(os.environ["STAGE"])
skip_dirs = {"tests", "scripts", "tools", "__pycache__", "venv", "node_modules", ".serverless"}

for dirpath, dirnames, filenames in os.walk(backend):
    dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.startswith(".")]
    rel = Path(dirpath).relative_to(backend)
    if any(part in skip_dirs for part in rel.parts):
        continue
    for name in filenames:
        if not name.endswith(".py"):
            continue
        if name.startswith("test_") or name.startswith("verify_") or name.startswith("check_"):
            continue
        src = Path(dirpath) / name
        dest = stage / rel / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)

data = backend / "data"
if data.is_dir():
    shutil.copytree(data, stage / "data", dirs_exist_ok=True)
PY

req="${BUILD}/requirements-lambda.txt"
grep -viE '^(boto3|botocore)([<>=!~ ].*)?$' "${BACKEND}/requirements.txt" | grep -vE '^[[:space:]]*(#|$)' > "${req}" || true
if [ -s "${req}" ]; then
  python3 -m pip install --disable-pip-version-check --no-cache-dir -r "${req}" -t "${STAGE}"
fi

rm -f "${BUILD}/lambda.zip"
(
  cd "${STAGE}"
  zip -qr "${BUILD}/lambda.zip" .
)
echo "Wrote ${BUILD}/lambda.zip"
