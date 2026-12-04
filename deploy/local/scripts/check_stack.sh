#!/usr/bin/env bash
# 部署栈快速体检：协议端 / Ollama / 本地 RAG / node
# 用法：
#   bash deploy/local/scripts/check_stack.sh
#   bash deploy/local/scripts/check_stack.sh --json
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT"

PY="${PYTHON:-python3}"
JSON=0
for a in "$@"; do
  case "$a" in
    --json) JSON=1 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "未知参数：$a"; exit 2 ;;
  esac
done

ok() { printf '  ✅ %-22s %s\n' "$1" "$2"; }
warn() { printf '  ⚠️  %-22s %s\n' "$1" "$2"; }
bad() { printf '  ❌ %-22s %s\n' "$1" "$2"; }

port_open() {
  local host="$1" port="$2"
  (echo >"/dev/tcp/${host}/${port}") >/dev/null 2>&1
}

echo "== 部署栈体检 =="
echo "  root: $ROOT"

# 1. Python / 部署体检
if "$PY" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)' 2>/dev/null; then
  ok "python" "$("$PY" -V 2>&1)"
else
  bad "python" "需要 3.10+"
fi
if [ -f scripts/deploy_check.py ]; then
  if [ "$JSON" = "1" ]; then
    "$PY" scripts/deploy_check.py --json || true
  else
    "$PY" scripts/deploy_check.py || true
  fi
else
  warn "deploy_check" "scripts/deploy_check.py 不存在"
fi

# 2. bot / 协议端端口
if port_open 127.0.0.1 8080; then
  ok "bot ws" "127.0.0.1:8080 可连接"
else
  warn "bot ws" "127.0.0.1:8080 未监听（bot 未启动？）"
fi
if port_open 127.0.0.1 6099; then
  ok "NapCat WebUI" "127.0.0.1:6099 可连接"
else
  warn "NapCat WebUI" "127.0.0.1:6099 未监听（可能未用 NapCat）"
fi

# 3. Ollama
if port_open 127.0.0.1 11434; then
  ok "Ollama" "127.0.0.1:11434 可连接"
  if command -v ollama >/dev/null 2>&1; then
    ollama list 2>/dev/null | sed -n '1,8p' || true
  fi
else
  warn "Ollama" "127.0.0.1:11434 未监听（本地小模型未开）"
fi

# 4. 本地 RAG
if [ -f data/local_rag/index.json ]; then
  ok "local RAG" "data/local_rag/index.json 存在"
else
  warn "local RAG" "未建向量索引（可选：python3 scripts/local_rag_index.py）"
fi

# 5. node
if port_open 127.0.0.1 8001; then
  ok "node" "127.0.0.1:8001 可连接"
else
  warn "node" "127.0.0.1:8001 未监听（未用 node 可忽略）"
fi

echo
echo "提示：NapCat/SnowLuma 只需一个在线；同一 QQ 不要同时登录两个协议端。"
