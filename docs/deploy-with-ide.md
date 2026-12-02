# 把部署交给 IDE 里的 AI（一键配置说明）

> 适用：CodeBuddy / Cursor / Claude Code / Windsurf 等能读写文件、执行命令的 IDE 助手。
> 思路：**先让它体检，再让它按推荐改 `.env`，最后让它启动并自检**。
> 不要让它改业务代码；部署阶段只动 `.env` 和 `data/`。

---

## 0. 先给 IDE 的「系统提示」/ 首条消息

把下面这段整段复制给 IDE 助手（按你的实际情况改「形态」和「机器」）：

```text
你是这个 QQ 机器人仓库（qq-grok-bot）的部署助手。请按以下规则帮我完成本地部署：

【只做这些】
1. 先读 docs/deploy-local.md 和 docs/deployment.md，不要改 core/services/plugins 里的代码。
2. 运行 `python3 scripts/deploy_check.py --json`（Windows 用 `.venv\Scripts\python.exe`），
   把结果整理成「已就绪 / 缺失 / 建议」三栏给我。
3. 根据体检结果，帮我把推荐配置写进 .env：
   - 已存在的键不要重复添加；不要覆盖我已经填的值；
   - 不要编造 API key，缺的列出来让我自己填；
   - 不要打印任何密钥到聊天里（只显示前 4 位 + ***）。
4. 帮我建好 data/ 目录，跑 `python3 scripts/local_rag_index.py`（如果 Ollama 可用）。
5. 最后跑一次 `python3 scripts/deploy_check.py`，确认没有 ❌，再告诉我启动命令。

【我的环境】
- 操作系统：Linux / Windows（选一个）
- 是否有 NVIDIA 显卡：是/否，显存 __GB
- 是否已装 Ollama：是/否
- 是否已装 ComfyUI：是/否
- 是否有一台算力机跑 node.py：是/否
- 我想要的形态：A 全云 / B 本地小模型 / C 算力机 / 混搭（说明哪项用哪边）

【禁止】
- 不要 `git commit` / `git push`；
- 不要改 requirements.txt 以外的依赖；
- 不要删除 data/ 下已有文件；
- 不要执行 `docker compose down -v`（会删数据卷）。
```

---

## 1. 让 IDE 执行的命令清单（你可以自己核对）

```bash
# 1) 体检
python3 scripts/deploy_check.py --json

# 2) 装依赖（如果没跑 bootstrap）
bash scripts/bootstrap.sh --no-venv

# 3) 建本地 RAG 索引（可选）
ollama pull bge-m3
python3 scripts/local_rag_index.py

# 4) 再体检
python3 scripts/deploy_check.py

# 5) 启动
python3 bot.py
# 或
docker compose up -d
```

Windows 对应：

```bat
scripts\bootstrap.bat
.venv\Scripts\python.exe scripts\deploy_check.py
.venv\Scripts\python.exe bot.py
```

---

## 2. 让 IDE 改 `.env` 时的「安全模板」

把这段也给它，避免它瞎填：

```text
改 .env 的规则：
- 只追加缺失的键，已有键保持原值；
- 布尔/开关只写 0 或 1；
- 路径用绝对路径（Windows 用反斜杠或正斜杠都行，但不要带引号）；
- 每个改动在回复里列成表格：键 | 旧值 | 新值 | 原因；
- 密钥类值（*_KEY / *TOKEN / *COOKIE / *SECRET）一律留空，等我填；
- 改完提醒我：docker compose 需要 `up -d --force-recreate bot` 才重新读 env_file。
```

---

## 3. 三种形态对应的「让 IDE 改什么」

### A. 全云 API（最省事）

```ini
NODE_COMPUTE=0
NODE_RAG=0
NODE_LIBRARY=0
NODE_REFLECT=0
NODE_DRAW=0
NODE_COVER=0
NODE_TTS=0
LOCAL_RAG_VECTOR=0
LLM_QUOTA_DEFAULT=1000000
# 下面这些让用户自己填：
# ROLEPLAY_PROVIDER=deepseek
# ROLEPLAY_API_KEY=sk-...
# ROLEPLAY_MODEL=deepseek-chat
```

### B. 本地小模型 + 本地 RAG

```ini
NODE_COMPUTE=0
NODE_RAG=0
NODE_LIBRARY=0
NODE_REFLECT=0
LOCAL_LLM_URL=http://127.0.0.1:11434/v1/chat/completions
LOCAL_LLM_MODEL=qwen2.5:7b
LOCAL_RAG_VECTOR=1
LOCAL_EMBED_MODEL=bge-m3
LOCAL_REFLECT_PROVIDER=profile
```

### C. 算力机 node

```ini
NODE_COMPUTE=1
AGENT_BASE_URL=http://127.0.0.1:8001
# 画图/翻唱/TTS/复盘保持 1（默认继承）
```

---

## 4. 让 IDE 自检的「验收标准」

部署完成后，让 IDE 按这个清单逐条确认：

- [ ] `scripts/deploy_check.py` 没有 ❌；
- [ ] `.env` 里 `ALLOWED_GROUPS` / `ALLOWED_PRIVATE` / `OWNER_QQ` 非空；
- [ ] 主聊天模型有 key（`ROLEPLAY_*` 或 `DEEPSEEK_API_KEY` / `XAI_API_KEY`）；
- [ ] `data/` 可写，`data/archive.db` / `data/memory/` 会在启动后生成；
- [ ] 如果 `LOCAL_RAG_VECTOR=1`，`data/local_rag/index.json` 存在且条数 > 0；
- [ ] 如果 `NODE_DRAW=0`，`LOCAL_COMFY_URL` 可访问 `/system_stats`；
- [ ] 如果 `NODE_TTS=0`，`python -c "import edge_tts"` 成功；
- [ ] 启动日志里出现 `[ENV] 启动配置体检通过`（或只有非阻断 WARN）；
- [ ] 私聊 `/自检` 能看到能力开关；`/token` 显示默认 100w。

---

## 5. 常见 IDE 踩坑

| 坑 | 处理 |
|---|---|
| IDE 在容器里跑命令，`127.0.0.1` 指向容器 | 用 `docker compose exec bot python3 scripts/deploy_check.py`，或宿主机跑 |
| Windows 上 `python3` 不存在 | 用 `python` 或 `py -3` |
| `.env` 有 BOM / CRLF | 让 IDE 存成 UTF-8 无 BOM；`.env` 不要加引号 |
| 改完 `.env` 没生效 | `docker compose up -d --force-recreate bot`（restart 不重读 env_file） |
| IDE 想「顺手重构代码」 | 拒绝；部署阶段只动 `.env` / `data/` / `scripts/` |
| 把密钥写进 README/日志 | 明确禁止；`deploy_check` 只显示是否配置，不打印值 |

---

## 6. 一句话版本

> 把 `docs/deploy-local.md` + 本文第 0 节的提示词一起丢给 IDE，
> 它会自己跑体检、改 `.env`、建索引、再体检；你只需要填 3 个值：
> **白名单、主人 QQ、模型 key**。
