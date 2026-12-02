#!/usr/bin/env bash
# scripts/bootstrap.sh —— Linux/macOS 一键部署
#
# 用法：
#   bash scripts/bootstrap.sh                  # 装依赖 + 建 .env + 体检
#   bash scripts/bootstrap.sh --with-ollama    # 另外拉本地小模型（qwen2.5:7b + bge-m3）
#   bash scripts/bootstrap.sh --with-rag       # 建本地向量索引
#   bash scripts/bootstrap.sh --no-venv        # 用当前 Python（容器/已有环境）
#
# 幂等：重复跑不会覆盖已有 .env，不会重复建 venv。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

WITH_OLLAMA=0
WITH_RAG=0
USE_VENV=1
for a in "$@"; do
  case "$a" in
    --with-ollama) WITH_OLLAMA=1 ;;
    --with-rag) WITH_RAG=1 ;;
    --no-venv) USE_VENV=0 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "未知参数：$a"; exit 2 ;;
  esac
done

PY="${PYTHON:-python3}"
if ! command -v "$PY" >/dev/null 2>&1; then
  echo "❌ 找不到 python3。先装 Python 3.10+：https://www.python.org/downloads/"
  exit 1
fi

echo "==> Python：$($PY -V)"

if [ "$USE_VENV" = "1" ] && [ ! -d .venv ]; then
  echo "==> 创建虚拟环境 .venv"
  "$PY" -m venv .venv
fi
if [ "$USE_VENV" = "1" ]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
  PY=python
fi

echo "==> 安装依赖"
"$PY" -m pip install -U pip wheel >/dev/null
"$PY" -m pip install -r requirements.txt

echo "==> 准备 .env"
if [ ! -f .env ]; then
  cp .env.example .env
  echo "   已生成 .env（请填 ALLOWED_GROUPS / ALLOWED_PRIVATE / OWNER_QQ / 模型 KEY）"
else
  echo "   .env 已存在，不覆盖"
fi

echo "==> 准备数据目录"
mkdir -p data/{temp_files,temp_draw,temp_audio,temp_tts,stickers,profiles,journals,local_rag}

if [ "$WITH_OLLAMA" = "1" ]; then
  if command -v ollama >/dev/null 2>&1; then
    echo "==> 拉取本地模型（qwen2.5:7b + bge-m3，约 6GB）"
    ollama pull qwen2.5:7b || true
    ollama pull bge-m3 || true
  else
    echo "⚠️ 没装 Ollama，跳过。安装：https://ollama.com/download"
  fi
fi

if [ "$WITH_RAG" = "1" ]; then
  echo "==> 建本地向量索引"
  "$PY" scripts/local_rag_index.py || true
fi

echo "==> 部署体检"
"$PY" scripts/deploy_check.py || true

cat <<'EOF'

下一步：
  1. 编辑 .env：ALLOWED_GROUPS / ALLOWED_PRIVATE / OWNER_QQ / 模型 KEY
  2. 再跑一次：python3 scripts/deploy_check.py
  3. 启动：
       source .venv/bin/activate && python bot.py
     或
       docker compose up -d
  4. 本地 RAG（可选）：
       ollama pull bge-m3
       python3 scripts/local_rag_index.py
       .env 里设 LOCAL_RAG_VECTOR=1

详细说明：docs/deploy-local.md
EOF
