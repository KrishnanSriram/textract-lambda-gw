#!/usr/bin/env bash
# Builds the Lambda package into build/package (consumed by Terraform's archive_file).
# Targets the Lambda runtime (Python 3.12, arm64) regardless of your local machine.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
PKG="$ROOT/build/package"

rm -rf "$ROOT/build"
mkdir -p "$PKG"

python3 -m pip install \
  --quiet \
  --target "$PKG" \
  --platform manylinux2014_aarch64 \
  --implementation cp \
  --python-version 3.12 \
  --only-binary=:all: \
  --upgrade \
  -r "$ROOT/src/requirements.txt"

cp "$ROOT/src/app.py" "$PKG/"

# boto3 is already in the Lambda runtime; don't ship it.
rm -rf "$PKG"/boto3* "$PKG"/botocore* "$PKG"/s3transfer* 2>/dev/null || true
find "$PKG" -name "__pycache__" -type d -prune -exec rm -rf {} +

echo "Built Lambda package in $PKG"
