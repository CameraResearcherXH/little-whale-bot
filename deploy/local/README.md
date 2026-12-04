# 本地全栈部署（不依赖 node）

> 协议端 NapCat / SnowLuma、本地 RAG / node RAG、功能矩阵与小模型脚本的总表：
> [../../docs/deployment-matrix.md](../../docs/deployment-matrix.md)。

目标：别人不用搬算力机逻辑，只改 `.env` 就能跑。

```text
NODE_COMPUTE=0
  → 本地 RAG
  → 本地小模型（按硬件推荐，不固定 7B）
  → 可选本地 ComfyUI / RVC / TTS
```

---

## 1. 先探测硬件，选模型

```bash
python3 scripts/recommend_model.py
```

它会看：

```text
CPU 核数 / 内存 / NVIDIA 显存 / 磁盘
```

推荐规则：

| 硬件 | 推荐 |
|---|---|
| 显存 ≥24G | qwen2.5:14b |
| 显存 12~23G | qwen2.5:7b |
| 显存 8~11G | qwen2.5:7b（慢一点） |
| 显存 4~7G | qwen2.5:3b |
| Apple Silicon ≥16G | qwen2.5:7b |
| 纯 CPU 32G | qwen2.5:7b（慢，建议 3b） |
| 纯 CPU 16G | qwen2.5:3b |
| 内存 8~15G | qwen2.5:1.5b |
| 内存 <8G | 不建议本地模型，子 agent 走云端 |

写入 `.env`：

```bash
python3 scripts/recommend_model.py --write-env
```

> Qwen 2.5 7B 不是必须。子 agent 只做意图/摘要/压缩，3B / 1.5B 就够。

---

## 2. 安装 Ollama

Linux / macOS 引导：

```bash
bash deploy/local/scripts/bootstrap.sh
```

Windows：

```bat
deploy\local\scripts\bootstrap.bat
```

Linux / macOS：

```bash
curl -fsSL https://ollama.com/install.sh | sh
```

Windows：从 https://ollama.com/download 安装。

拉模型：

```bash
ollama pull qwen2.5:3b
# 或按推荐：
ollama pull qwen2.5:1.5b
ollama pull qwen2.5:7b
```

验证：

```bash
curl http://127.0.0.1:11434/api/tags
```

---

## 3. 配置 .env

```bash
cp .env.example .env
```

至少填：

```env
ALLOWED_GROUPS=你的群号
ALLOWED_PRIVATE=你的QQ
OWNER_QQ=你的QQ
ROLEPLAY_API_KEY=...
ROLEPLAY_BASE_URL=...
ROLEPLAY_MODEL=...
```

本地模式：

```env
NODE_COMPUTE=0
NODE_RAG=0
NODE_LIBRARY=0
NODE_REFLECT=0
NODE_DRAW=0
NODE_COVER=0
NODE_TTS=0
LOCAL_LLM_URL=http://127.0.0.1:11434/v1/chat/completions
LOCAL_LLM_MODEL=qwen2.5:3b
LOCAL_AGENT_MODEL=qwen2.5:3b
LOCAL_AGENT_TIMEOUT=5
LOCAL_RAG_VECTOR=1
LOCAL_EMBED_MODEL=bge-m3
```

---

## 4. 可选：向量检索

```bash
ollama pull bge-m3
python3 scripts/local_rag_index.py
```

内存 <8G 不建议开，`LOCAL_RAG_VECTOR=0` 走 BM25。

---

## 5. 可选：画图 / 翻唱 / 语音

```env
# ComfyUI
LOCAL_COMFY_URL=http://127.0.0.1:8188

# 翻唱
LOCAL_COVER_CMD=scripts/local_cover_demucs_rvc.sh

# 语音：装了 edge-tts 就自动用
LOCAL_TTS_VOICE=zh-CN-XiaoxiaoNeural
```

---

## 6. 启动

```bash
python3 bot.py
```

或 Docker：

```bash
docker compose -f ../../docker-compose.yml up -d
```

只起 Ollama：

```bash
docker compose -f docker-compose.yml up -d
```

---

## 7. 体检

```bash
python3 scripts/deploy_check.py
# 或
bash deploy/local/scripts/doctor.sh
# 协议端 / Ollama / 本地 RAG / node 快速体检
bash deploy/local/scripts/check_stack.sh
```

看：

```text
硬件
推荐本地模型
本地模型是否已拉取
RAG / 画图 / 翻唱 / TTS
```

---

## 8. 常见问题

| 现象 | 处理 |
|---|---|
| 推荐 3B，但想用 7B | `python3 scripts/recommend_model.py --model qwen2.5:7b`，确认显存够 |
| Ollama 没在听 | `ollama serve` 或 `docker compose up -d` |
| 模型没拉 | `ollama pull <推荐模型>` |
| 向量检索没生效 | 先 `ollama pull bge-m3`，再 `python3 scripts/local_rag_index.py` |
| 子 agent 超时 | 调大 `LOCAL_AGENT_TIMEOUT`，或换更小模型 |
| 想用 node | `NODE_COMPUTE=1` + `AGENT_BASE_URL=...` |

---

## 9. Portable HTTP 入口（不依赖 NoneBot）

适合 Discord / 自建聊天 / 任何能发 HTTP 的桥接层：

```bash
export PORTABLE_LLM_BASE_URL=http://127.0.0.1:11434/v1
export PORTABLE_LLM_MODEL=qwen2.5:7b
export PORTABLE_LLM_API_KEY=ollama
export CUSTOM_CHAT_WEBHOOK=http://你的桥接层/webhook
uvicorn portable_app:app --host 0.0.0.0 --port 8080
```

入站：

```bash
curl -X POST http://127.0.0.1:8080/chat \
  -H 'Content-Type: application/json' \
  -d '{"platform":"discord","chat_type":"group","native_id":"123",
       "message_id":"m1","sender":{"id":"u1","name":"A"},"text":"在吗"}'
```

`WAITING_USER` 后恢复：

```json
{"platform":"discord","chat_type":"group","native_id":"123",
 "message_id":"m2","sender":{"id":"u1","name":"A"},
 "text":"1","decision_id":"d_xxx"}
```

没配 `CUSTOM_CHAT_WEBHOOK` 时，最终文本直接在响应 JSON 里返回。

---

设计细节：

```text
docs/agent-flow-v4-design.md §20 Node / Local 双栈
docs/deploy-local.md
```
