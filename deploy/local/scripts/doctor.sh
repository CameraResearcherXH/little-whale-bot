#!/usr/bin/env bash
# 本地全栈体检：直接复用根目录 scripts/deploy_check.py
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT"
PY="${PYTHON:-python3}"
exec "$PY" scripts/deploy_check.py "$@"
