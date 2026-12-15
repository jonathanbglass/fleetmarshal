#!/bin/bash
# Copy the installer tree without the hosted orchestrator.
# Usage: installer/scripts/export_public_tree.sh DEST
set -euo pipefail

dest="${1:?destination directory required}"
root="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "${dest}"

cd "${root}"
find . \( -path './hosted' -o -path './hosted/*' -o -name '__pycache__' -o -name '*.pyc' \) -prune \
  -o -type f -print | while IFS= read -r file; do
  target="${dest}/${file#./}"
  mkdir -p "$(dirname "${target}")"
  cp "${file}" "${target}"
done
