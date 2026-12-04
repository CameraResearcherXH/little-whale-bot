#!/usr/bin/env bash
# 本地全栈引导：只做准备，不自动装 Ollama / 不覆盖已有 .env
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT"

PY="${PYTHON:-python3}"
if ! command -v "$PY" >/dev/null 2>&1; then
  echo "找不到 python3；先装 Python 3.10+"
  exit 1
fi

"$PY" - <<'PY'
import sys
if sys.version_info < (3, 10):
    raise SystemExit("需要 Python 3.10+")
print("Python OK:", sys.version.split()[0])
PY

if [ ! -f .env ]; then
  cp deploy/local/.env.example .env
  echo "已创建 .env（deploy/local/.env.example）"
else
  echo "已有 .env，不覆盖"
fi

echo
echo "== 硬件 / 模型推荐 =="
"$PY" scripts/recommend_model.py || true

echo
echo "下一步："
echo "  1. 安装 Ollama：https://ollama.com/download"
echo "  2. 拉推荐模型：ollama pull <上面推荐>"
echo "  3. 填 .env：ALLOWED_GROUPS / ALLOWED_PRIVATE / OWNER_QQ / ROLEPLAY_*"
echo "  4. 启动：python3 bot.py"
echo "  5. 体检：python3 scripts/deploy_check.py"
