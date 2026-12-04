# 本地部署一条龙（不用算力机也能跑）

> 目标：**新用户 clone 下来，只改 `.env` 里的开关就能跑**。
> 算力机（`node.py`）从「必需」变成「可选加速」；不搭 node 时，检索、复盘、画图、
> 翻唱、语音都有本地替代方案。
>
> ⚠️ 注意区分：
> - **发行默认**（`.env.example`）：`NODE_COMPUTE=0`，本地优先，方便新用户零算力跑通；
> - **我们线上**：`NODE_COMPUTE=1`，全部走自己的 `node.py`（检索/复盘/画图/翻唱/TTS）。
>   线上不要照抄 `.env.example` 的 0；改 `NODE_COMPUTE=1` 即可，`NODE_*` 不写就继承 1。
>
> 2026-12-04 起：NapCat / SnowLuma、本地 RAG / node RAG、功能矩阵、
> 小模型脚本的总表见 [deployment-matrix.md](deployment-matrix.md)；
> 本文继续保留本地全栈的逐步操作。

---

## 0. 三种部署形态，先选一个

| 形态 | 适合谁 | 需要什么 | 一句话 |
|---|---|---|---|
| **A. 全云 API + 本地 BM25** | 只想快速跑起来、机器没显卡 | 一个聊天模型 key（DeepSeek/GLM/Qwen…） | 最省事，记忆/检索/档案全本地，模型走云 |
| **B. 本地小模型 + 本地 RAG** | 有 8GB+ 显存/内存、想省钱、数据不出门 | Ollama + qwen2.5:3b/7b + bge-m3 | 复盘和向量检索也本地，画图/翻唱仍可选 |
| **C. 算力机 node** | 要画图/翻唱/IndexTTS、有 GPU 机器 | 另起一台机器跑 `node.py` | 功能最全，服务器只发任务 |

**可以混搭**：比如 RAG 用本地、画图用 node、复盘用云端。
每个能力一个开关，见第 2 节。

---

## 1. 一键脚本（sh + bat 都有）

### Linux / macOS

```bash
bash scripts/bootstrap.sh                  # 装依赖 + 建 .env + 体检
bash scripts/bootstrap.sh --with-ollama    # 顺便拉 qwen2.5:7b + bge-m3
bash scripts/bootstrap.sh --with-rag       # 顺便建本地向量索引
```

### Windows

```bat
scripts\bootstrap.bat
scripts\bootstrap.bat --with-ollama
scripts\bootstrap.bat --with-rag
```

脚本做的事（幂等，可重复跑）：

1. 建 `.venv`、装 `requirements.txt`；
2. 没有 `.env` 就复制 `.env.example`（**不覆盖已有配置**）；
3. 建 `data/` 下需要的目录；
4. 可选：`ollama pull` 小模型；
5. 可选：跑 `scripts/local_rag_index.py` 建向量索引；
6. 跑 `scripts/deploy_check.py` 体检，并打印推荐配置。

### 体检脚本

```bash
python3 scripts/deploy_check.py            # 人看的表格
python3 scripts/deploy_check.py --json     # 给 IDE / CI
python3 scripts/deploy_check.py --write-env # 把推荐开关追加到 .env（只加缺的）
```

它会告诉你：Python/依赖/ffmpeg 是否齐、`.env` 是否填了白名单和 key、
Ollama/ComfyUI/算力机是否在线、pixiv cookie / 网易云 API 是否配、磁盘够不够。

---

## 2. 能力开关（`.env`，1=算力机，0=本地）

```ini
# 总开关：0 = 下面所有能力强制本地
NODE_COMPUTE=0

# 逐项开关（不写 = 继承 NODE_COMPUTE）
NODE_RAG=0          # 检索（记忆 + 档案 + 设定）
NODE_LIBRARY=0      # 图书馆（外部语料 / 久远归档）
NODE_STYLE=0        # 说话风格（1=云端 LLM 蒸馏，0=本地样本）
NODE_TOOL=0         # 工具总开关（0=画图/翻唱/语音/视频的工具入口也强制本地）
NODE_MEMORY=0       # 长期记忆（本地实现本来就在）
NODE_ARCHIVE=0      # 档案库（本地 sqlite）
NODE_DRAW=0         # 画图（0=本机 ComfyUI）
NODE_COVER=0        # 翻唱（0=LOCAL_COVER_CMD）
NODE_TTS=0          # 语音（0=edge-tts / 云端 CosyVoice）
NODE_VIDEO=0        # 视频理解（本地抽帧 + 视觉模型）
NODE_REFLECT=0      # 两天一复盘（0=本地 provider）
```

> 老部署不用改：`NODE_COMPUTE=1` 时所有开关默认还是走 node，行为不变。
> 新部署建议直接写 `NODE_COMPUTE=0`，再按需把某一项改成 1。
>
> 说明：**记忆 / 档案 / 视频理解本来就在本地跑**，开关保留只为统一口径；
> **风格蒸馏**用的是云端 LLM（不是 node），`NODE_STYLE=0` = 关掉蒸馏、只用
> `style_vault`/白月光的本地样本；`NODE_TOOL=0` 会同时把画图/翻唱/语音/视频的
> **工具入口**也压到本地（避免「工具注册了本地、执行时又去 node」）。

---

## 3. 本地检索 / RAG 方案

### 3.1 零依赖（默认，推荐先跑通）

`NODE_RAG=0` 时，`services/local_rag.py` 用**本地 BM25** 检索：

- `memory_v2`：近期长期记忆（BM25 + 遗忘曲线 + 情绪刻痕 + 说话人加权）；
- `archive.db`：30 天以前的档案（SQLite FTS5）；
- `lorebook`：群里聊到才生效的设定/梗。

不花钱、毫秒级、不联网。**这就是 A 形态的全部检索能力**，已经够日常聊天。

### 3.2 加向量检索（B 形态，可选）

```bash
ollama pull bge-m3
python3 scripts/local_rag_index.py
```

然后在 `.env`：

```ini
LOCAL_RAG_VECTOR=1
LOCAL_EMBED_MODEL=bge-m3
# LOCAL_EMBED_URL=            # 留空从 LOCAL_LLM_URL 推导
```

`local_rag.py` 会把向量结果和 BM25 结果合并去重；索引文件
`data/local_rag/index.json`，删掉重建即可。

### 3.3 小模型怎么选（按硬件）

| 硬件 | 聊天/复盘模型 | 向量模型 | 说明 |
|---|---|---|---|
| 无显卡 / 8GB 内存 | 云端 API（DeepSeek/GLM/Qwen） | bge-m3（CPU 可跑） | 最稳；本地只做 BM25，向量可选 |
| 8GB 显存 | `qwen2.5:3b` 或 `qwen2.5:7b-instruct-q4` | `bge-m3` | 复盘够用；主聊天仍建议云端 |
| 12–16GB 显存 | `qwen2.5:7b` / `qwen2.5:14b-q4` | `bge-m3` | 复盘 + 判读可本地，主聊天云端更稳 |
| 24GB+ 显存 | `qwen2.5:14b` / `qwen2.5:32b-q4` | `bge-m3` | 可尝试全本地 |

对应 `.env`：

```ini
LOCAL_LLM_URL=http://127.0.0.1:11434/v1/chat/completions
LOCAL_LLM_MODEL=qwen2.5:7b
LOCAL_REFLECT_PROVIDER=profile     # 复盘用 PROFILE_PROVIDER 那套模型
LOCAL_REFLECT_TIMEOUT=120
```

> 主聊天（roleplay）默认仍建议云端：本地 7B 在长上下文 + 工具调用上容易崩。
> 想全本地就把 `ROLEPLAY_PROVIDER=custom`、`ROLEPLAY_BASE_URL=http://localhost:11434/v1`
> 指到 Ollama。

---

## 4. 本地画图（ComfyUI）

1. 装 ComfyUI，放一个 SDXL 模型（如 NoobAI-XL）到 `models/checkpoints/`；
2. 启动：`python main.py --listen 127.0.0.1 --port 8188`；
3. `.env`：

```ini
NODE_DRAW=0
LOCAL_COMFY_URL=http://127.0.0.1:8188
LOCAL_SD_MODEL=NoobAI-XL-v1.1.safetensors
LOCAL_SD_WIDTH=1024
LOCAL_SD_HEIGHT=1024
# 可选：LOCAL_SD_LORAS=my_lora:0.8
# 可选：LOCAL_SD_UPSCALER=4x-UltraSharp.pth
```

模板在 `comfy_workflows/`（`txt2img.json` / `img2img.json` / `lineart.json`）。
`LOCAL_SD_UPSCALER` 留空会自动跳过整条 HiRes 放大链，不需要装放大模型；
线稿模式还需要 `LOCAL_SD_CONTROL_MODEL=<controlnet 文件名>`，否则会明确报错。

> 没配 ComfyUI 也能启动：`/画图` 会提示「本地画图没配好」，不会崩。

---

## 5. 本地翻唱（Demucs + RVC）

翻唱依赖重，仓库不强制安装。两种做法：

### 5.1 用参考脚本

```ini
NODE_COVER=0
LOCAL_COVER_CMD=/绝对路径/scripts/local_cover_demucs_rvc.sh
RVC_INFER_CMD=/opt/RVC/infer_cli.py
RVC_MODEL=/opt/RVC/assets/weights/kiki.pth
RVC_INDEX=/opt/RVC/logs/kiki/added_IVF256_Flat_nprobe_1.index
```

Windows 用 `scripts\local_cover_demucs_rvc.bat`。

依赖：`pip install demucs`、`ffmpeg`、RVC WebUI。
**没装 RVC 时脚本会明确报错**（不会拿「只分离了人声」冒充翻唱）。

### 5.2 接你自己的流程

`LOCAL_COVER_CMD` 的约定：

```
命令 <输入音频> <输出文件>
环境变量：COVER_TITLE / COVER_GENDER / COVER_PITCH / COVER_WITH_INST
成功：退出码 0，成品写到 <输出文件>
失败：退出码非 0，stderr 会显示给用户
```

GPT-SoVITS、Piper、自建服务都可以包一层脚本接进来。

---

## 6. 本地语音（TTS）

```bash
pip install edge-tts
```

```ini
NODE_TTS=0
LOCAL_TTS_VOICE=zh-CN-XiaoxiaoNeural
LOCAL_TTS_RATE=+0%
LOCAL_TTS_PITCH=+0Hz
```

`speak_voice` 的顺序：node IndexTTS → 本地 edge-tts → 云端 CosyVoice → 文字。
想接 GPT-SoVITS/Piper：`LOCAL_TTS_CMD=/path/to/tts.sh`，约定 `<输出文件>` 作参数、正文从 stdin 进。

---

## 7. 三方插件：data / cookie 一条龙

| 插件 / 功能 | 需要什么 | 怎么配 |
|---|---|---|
| pixiv 搜图（`pixivrank_search`） | `PIXR_COOKIE`（PHPSESSID） | `python3 scripts/pixiv_get_cookie.py` 按提示登录拿 cookie，填进 `.env` |
| 网易云点歌 / 翻唱搜歌 | 网易云 API 服务 | 本机跑 `NeteaseCloudMusicApi`（默认 `http://127.0.0.1:3000`），`.env` 写 `NETEASE_API=` |
| 联网搜索 | `TAVILY_API_KEY` | https://tavily.com 注册后填 key |
| 识图 | 视觉模型 key | `VISION_PROVIDER=qwen` + `DASHSCOPE_API_KEY`（或 glm/openai） |
| 云端语音兜底 | `DASHSCOPE_API_KEY` | 阿里云百炼控制台拿 key |
| B 站视频理解 | 无需 cookie | 自动取 buvid；`ffmpeg` 必须在 PATH |
| NapCat | QQ 协议端 | 见 `docs/deployment.md`，反向 WS `ws://127.0.0.1:8080/onebot/v11/ws` |

插件自己的 `data/` 目录：`plugins/third/<插件>/data/` 由插件首次运行时自动建；
需要预置文件的，看各插件目录里的 `README` / `UPSTREAM.md`。

### 7.1 用脚本一次配好（可选）

```bash
python3 scripts/prepare_third_party.py --check        # 只看现状 + 指引
python3 scripts/prepare_third_party.py --write \
    --pixiv-cookie 12345678_xxxxxxxx \
    --tavily-key tvly-xxxx \
    --netease-api http://127.0.0.1:3000
```

脚本只改 `.env`、不覆盖已有值（除非 `--force`）、输出自动打码。

---

## 8. 启动与验证

```bash
# 本地
source .venv/bin/activate
python bot.py

# Docker
docker compose up -d
```

验证顺序：

1. `python3 scripts/deploy_check.py` —— 没有 ❌；
2. 私聊机器人 `/自检` —— 看能力开关和模型；
3. 私聊问一句「还记得我们之前聊过什么吗」—— 验证本地检索；
4. `/画图 一只白鲸` —— 验证本地画图（如果配了 ComfyUI）；
5. `/token` —— 看默认额度 100w 是否生效。

---

## 9. 排障

| 现象 | 原因 | 处理 |
|---|---|---|
| 群里完全不回 | `ALLOWED_GROUPS` 为空 | 填群号；`/自检` 也会提示 |
| 私聊完全不回 | `ALLOWED_PRIVATE` 为空 | 填 QQ 号 |
| 一直「今天休息」 | 全局/群/人额度到顶 | `/token` 看是谁；`/tokenadd 群号 -1` 不限 |
| 图书馆一直 0 条 | `NODE_RAG=1` 但 `AGENT_BASE_URL` 空 | 改 `NODE_RAG=0`，或填算力机地址 |
| 画图说没配好 | `NODE_DRAW=0` 且 `LOCAL_COMFY_URL` 空 | 填 ComfyUI 地址，或 `NODE_DRAW=1` |
| 语音变成文字 | edge-tts 没装、云端 key 也没 | `pip install edge-tts` 或配 `DASHSCOPE_API_KEY` |
| 复盘失败 | `NODE_REFLECT=0` 但没模型 key | 配 `PROFILE_PROVIDER` / `ROLEPLAY_*` |
| 向量检索不生效 | 没建索引 / 模型名不一致 | 重跑 `scripts/local_rag_index.py`；核对 `LOCAL_EMBED_MODEL` |

---

## 10. Node 能力本地对照（Agent Flow v4）

目标：`NODE_COMPUTE=0` 时，node 上能做的事本地也有一份；不用把 node 逻辑搬来搬去。

| 能力 | node | 本地 | 关键 env |
|---|---|---|---|
| 检索 | `/api/agent/recall` | `services/local_rag.py` | `LOCAL_RAG_*` |
| 图书馆 | `/api/agent/query` | `local_rag` + `archive` | `NODE_LIBRARY=0` |
| 风格 | node Qwen 蒸馏 | `style_vault` / `style_packs` | `NODE_STYLE=0` |
| 工具 | node tasks | `plugins/third` | `NODE_TOOL=0` |
| 记忆 | node | `memory_v2` / `memdb` | `NODE_MEMORY=0` |
| 档案 | node | `archive.db` | `NODE_ARCHIVE=0` |
| 画图 | ComfyUI | 本地 ComfyUI | `LOCAL_COMFY_URL` |
| 翻唱 | Demucs + RVC | `LOCAL_COVER_CMD` | `NODE_COVER=0` |
| 语音 | IndexTTS | edge-tts / `LOCAL_TTS_CMD` | `NODE_TTS=0` |
| 视频 | VLM | 本地抽帧 + 视觉模型 | `NODE_VIDEO=0` |
| 复盘 | node qwen2 | 本地 LLM provider | `NODE_REFLECT=0` |
| 子 agent | Qwen 2.5 7B | Ollama / vLLM 同模型 | `LOCAL_AGENT_URL` |

本地子 agent 推荐：

```env
LOCAL_AGENT_URL=http://127.0.0.1:11434/v1
LOCAL_AGENT_MODEL=qwen2.5:3b
LOCAL_AGENT_TIMEOUT=5
```

不要固定 7B。先跑：

```bash
python3 scripts/recommend_model.py
```

它会按显存 / 内存推荐：

```text
显存 >=8G      7B
显存 4~7G      3B
纯 CPU 16G     3B
内存 8~15G     1.5B
内存 <8G       不建议本地模型
```

写入 `.env`：

```bash
python3 scripts/recommend_model.py --write-env
```

启动顺序：

```text
1. Ollama / vLLM 起 Qwen 2.5 7B
2. 可选：bge-m3 + scripts/local_rag_index.py
3. 可选：ComfyUI / RVC / TTS
4. bot
5. python3 scripts/deploy_check.py
6. 私聊 /自检
```

设计细节见 `docs/agent-flow-v4-design.md` §20。

---

更多：`docs/deployment.md`（Docker/NapCat）、`docs/node-compute.md`（算力机）、
`docs/model-providers.md`（模型分配）、`docs/token-quota-design.md`（额度）。
