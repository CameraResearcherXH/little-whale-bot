# 部署方案总表：协议端 / 本地 RAG / node RAG / 功能与小模型

> 状态：2026-12-04 现行部署总表。
> 目标：把「QQ 协议端怎么接」「检索走本地还是 node」「哪些功能要 GPU」
> 「小模型怎么选」四件事放在一张表里，不再靠猜。
>
> 本文只写部署与开关；设计原因见 [DESIGN.md](DESIGN.md)、
> [deploy-local.md](deploy-local.md)、[node-compute.md](node-compute.md)。

---

## 0. 先选部署形态

| 形态 | 需要 | 检索 | 画图/翻唱/语音 | 适合 |
|---|---|---|---|---|
| **A. 全云 API + 本地检索** | 1 个聊天模型 key；2C4G | 本地 BM25 | 不配或三方插件 | 先跑通 |
| **B. 本地小模型 + 本地 RAG** | Ollama；8GB+ 内存/显存 | 本地 BM25 + bge-m3 向量 | 可选本地 ComfyUI/RVC | 省 token、数据不出门 |
| **C. node 算力机** | 另一台 GPU 机器 + `node.py` | node RAG / node 图书馆 | ComfyUI / RVC / IndexTTS | 要完整媒体能力 |

可以混搭：

```text
聊天云端 + 本地 RAG
本地 RAG + node 画图
node RAG + 本地小模型
```

每个能力一个开关：

```ini
NODE_COMPUTE=1        # 总算力开关
NODE_RAG=1            # 检索走 node
NODE_LIBRARY=1        # 外部图书馆走 node
NODE_DRAW=1
NODE_COVER=1
NODE_TTS=1
NODE_REFLECT=1
```

不写 = 继承 `NODE_COMPUTE`；显式写 0 才走本地。

---

## 1. QQ 协议端：NapCat / SnowLuma

### 1.1 共同点

两者都必须：

```text
QQ 号只登录一个协议端
OneBot v11 反向 WS 连到 bot
ws://127.0.0.1:8080/onebot/v11/ws
```

bot 侧：

```ini
DRIVER=~fastapi+~websockets
HOST=0.0.0.0
PORT=8080
NAPCAT_ACCOUNT=你的QQ号
OWNER_QQ=你的QQ
ALLOWED_GROUPS=...
ALLOWED_PRIVATE=...
```

> 不要让 NapCat 和 SnowLuma 同时登录同一个 QQ；会互相挤下线。
> 换协议端时先停旧的，再起新的。

### 1.2 NapCat

Docker：

```bash
docker compose up -d napcat
docker logs -f napcat
```

首次登录：

```text
日志二维码 / http://服务器IP:6099
```

OneBot v11 反向 WS：

```json
{
  "network": {
    "httpServers": [],
    "httpSseServers": [],
    "httpClients": [],
    "websocketServers": [],
    "websocketClients": [{
      "url": "ws://127.0.0.1:8080/onebot/v11/ws",
      "token": "",
      "reconnect-interval": 3000,
      "enable": true
    }],
    "plugins": []
  }
}
```

文件：

```text
napcat/config/onebot11_<QQ号>.json
```

掉线：

```bash
scripts/napcat_watchdog.sh
# cron: */2 * * * *
```

注意：

```text
NapCat WebUI 只负责扫码/改 OneBot 连接
日常管理用自己的 WebUI（webui/server.py）
```

### 1.3 SnowLuma

SnowLuma 兼容 OneBot v11，不需要单独的适配器。

在 SnowLuma 里：

```text
启用 OneBot v11
连接方式：反向 WebSocket
地址：ws://127.0.0.1:8080/onebot/v11/ws
token：与 .env 的 ONEBOT_ACCESS_TOKEN 一致（如果配了）
```

如果 bot 和 SnowLuma 不在同一台机器：

```text
把 127.0.0.1 换成 bot 所在机器的内网 IP
只在内网开放 8080，不要裸奔公网
```

SnowLuma 侧检查：

```text
QQ 已登录
OneBot v11 已启用
反向 WS 显示 connected
```

bot 侧检查：

```bash
docker logs -f qq-grok-bot
# 看到 Bot <QQ> connected
```

### 1.4 协议端选择建议

| 场景 | 建议 |
|---|---|
| Linux 服务器长期挂机 | NapCat Docker |
| Windows 桌面、想用 SnowLuma 生态 | SnowLuma |
| 需要 NapCat 的 QQ API 工具 | NapCat |
| 只想快速接 OneBot v11 | 两者都可以，看登录稳定性 |
| 同一 QQ 换端 | 先停旧端，再起新端 |

---

## 2. 本地 RAG

### 2.1 默认：BM25

`NODE_RAG=0` 时：

```text
services/local_rag.py
  ├─ memory_v2：近期记忆，BM25 + 遗忘 + 情绪 + 说话人
  ├─ archive.db：30 天以前，SQLite FTS5
  └─ lorebook：群设定，关键词命中
```

特点：

```text
毫秒级
不联网
不花钱
A 形态的全部检索能力
```

配置：

```ini
NODE_RAG=0
LOCAL_RAG_TOP=4
LOCAL_RAG_VECTOR=0
```

### 2.2 可选：向量检索

```bash
ollama pull bge-m3
python3 scripts/local_rag_index.py
```

```ini
LOCAL_RAG_VECTOR=1
LOCAL_EMBED_MODEL=bge-m3
# LOCAL_EMBED_URL=   # 留空从 LOCAL_LLM_URL 推导
```

索引：

```text
data/local_rag/index.json
```

重建：

```bash
rm -f data/local_rag/index.json
python3 scripts/local_rag_index.py
```

### 2.3 本地 RAG 边界

```text
只查本地库，不查外部语料
图书馆（RAG_node）没开时，[[LIBRARY]] 可能为空
node 掉线时可用 LOCAL_RAG_FALLBACK=1 兜底
```

---

## 3. node RAG

### 3.1 它是什么

node 不只是画图/翻唱，也可以承担检索：

```text
bot
  │  AGENT_BASE_URL
  ▼
node.py
  ├─ /api/agent/recall
  ├─ /api/agent/smart-query
  └─ RAG_node/（外部语料 / 图书馆）
```

适合：

```text
服务器不想装大索引
外部语料放在 GPU 机器
多台 bot 共用一套 RAG
```

### 3.2 开关

```ini
NODE_COMPUTE=1
NODE_RAG=1
NODE_LIBRARY=1
AGENT_BASE_URL=http://127.0.0.1:8001
# node 掉线时是否本地兜底
LOCAL_RAG_FALLBACK=1
```

如果只想检索走 node、画图走本地：

```ini
NODE_COMPUTE=0
NODE_RAG=1
NODE_LIBRARY=1
NODE_DRAW=0
NODE_COVER=0
AGENT_BASE_URL=http://node内网IP:8001
```

### 3.3 node 侧

```bash
cd ~/qq-grok-bot
cp node.env.example node.env
# 填 API_SECRET / LLM_URL / 模型 / ComfyUI / RVC
python3 node.py
```

`node.env` 和服务器 `.env` 的 `API_SECRET` 必须一致。

### 3.4 选择：本地 RAG vs node RAG

| 条件 | 选择 |
|---|---|
| 只有一台服务器 | 本地 RAG |
| 有 GPU 机器、外部语料多 | node RAG |
| 想省服务器磁盘/内存 | node RAG |
| node 经常掉线 | 本地 RAG + `LOCAL_RAG_FALLBACK=1` |
| 要画图/翻唱/TTS | node（至少媒体能力） |

---

## 4. 功能部署矩阵

| 功能 | 本地 | node | 关键开关 |
|---|---|---|---|
| 聊天 / 人格 / 工具 | ✅ | — | `ROLEPLAY_*` |
| 记忆 / 档案 / 设定 | ✅ | ✅ | `NODE_RAG` |
| 图书馆（外部语料） | 可选 | ✅ | `NODE_LIBRARY` |
| 识图 | ✅ 云端视觉 | — | `VISION_*` |
| 画图 | 本地 ComfyUI | ✅ | `NODE_DRAW` / `LOCAL_COMFY_URL` |
| 翻唱 | 本地 Demucs+RVC | ✅ | `NODE_COVER` / `LOCAL_COVER_CMD` |
| 语音 | edge-tts | ✅ IndexTTS | `NODE_TTS` |
| 视频理解 | 本地下载+抽帧 | ✅ | `NODE_VIDEO` / `video_understand` |
| 复盘 / 长文 | 本地小模型 | ✅ | `NODE_REFLECT` / `LOCAL_LLM_*` |
| WebUI | ✅ | — | `WEBUI_TOKEN` |

---

## 5. 小模型怎么选

脚本：

```bash
python3 scripts/recommend_model.py
python3 scripts/recommend_model.py --json
python3 scripts/recommend_model.py --write-env
python3 scripts/recommend_model.py --model qwen2.5:3b
```

它会看：

```text
CPU / 内存 / NVIDIA 显存 / Apple Silicon / 磁盘
```

推荐口径：

| 硬件 | 模型 | 向量 |
|---|---|---|
| 显存 ≥24G | `qwen2.5:14b` | bge-m3 |
| 显存 12~23G | `qwen2.5:7b` | bge-m3 |
| 显存 8~11G | `qwen2.5:7b`（慢） | bge-m3 |
| 显存 4~7G | `qwen2.5:3b` | 可选 |
| Apple Silicon ≥16G | `qwen2.5:7b` | bge-m3 |
| CPU 32G | `qwen2.5:7b`（慢，建议 3b） | 可选 |
| CPU 16G | `qwen2.5:3b` | 可选 |
| 内存 8~15G | `qwen2.5:1.5b` | 关 |
| 内存 <8G | 不跑本地模型 | 关 |

安装：

```bash
bash deploy/local/scripts/bootstrap.sh
# 或
curl -fsSL https://ollama.com/install.sh | sh
ollama pull qwen2.5:3b
ollama pull bge-m3
```

`.env`：

```ini
LOCAL_LLM_URL=http://127.0.0.1:11434/v1/chat/completions
LOCAL_LLM_MODEL=qwen2.5:3b
LOCAL_AGENT_MODEL=qwen2.5:3b
LOCAL_AGENT_TIMEOUT=5
```

> 主聊天仍建议云端；本地 7B 在长上下文 + 工具调用上容易崩。
> 全本地：`ROLEPLAY_PROVIDER=custom` + `ROLEPLAY_BASE_URL=http://localhost:11434/v1`。

---

## 6. 部署脚本与验收

### 6.1 一键引导

```bash
bash deploy/local/scripts/bootstrap.sh
```

它只做：

```text
检查 Python
创建 .env（不覆盖）
跑 recommend_model.py
打印下一步
```

不自动装 Ollama、不覆盖已有配置。

### 6.2 体检

```bash
python3 scripts/deploy_check.py
python3 scripts/deploy_check.py --json
bash deploy/local/scripts/doctor.sh
bash deploy/local/scripts/check_stack.sh
```

看：

```text
硬件
推荐模型
Ollama 是否在线 / 模型是否已拉
本地 RAG / 向量索引
ComfyUI / 翻唱 / TTS
NapCat / node 地址
```

### 6.3 代码闸门

```bash
python3 scripts/verify_all.py
python3 scripts/check_tuning.py --strict
python3 scripts/check_design_docs.py --runtime --strict
```

容器里跑：

```bash
docker exec qq-grok-bot python3 scripts/verify_all.py
```

### 6.4 协议端验收

```text
NapCat 日志：登录成功 / 反向 WS connected
SnowLuma：OneBot v11 connected
bot 日志：Bot <QQ> connected
```

### 6.5 回滚

```text
协议端：停新端，起旧端
RAG：NODE_RAG=0 回本地 BM25
媒体：NODE_DRAW/COVER/TTS=0 回本地或关闭
```

---

## 7. 安全

```text
.env / node.env 不进 Git
NapCat WebUI 6099 不裸奔公网
8080 只在内网/反代后
API_SECRET / token 两端一致但不外传
WebUI 只监听 127.0.0.1，公网必须 HTTPS + 额外鉴权
```

---

## 8. 相关文档

- [deployment.md](deployment.md)：NapCat + Docker + .env + 排错
- [deploy-local.md](deploy-local.md)：本地全栈、能力开关、小模型
- [node-compute.md](node-compute.md)：node.py / ComfyUI / RVC / TTS
- [model-providers.md](model-providers.md)：每个角色选 provider/model
- [webui.md](webui.md)：自己的控制台
- [agent-flow-v4-design.md](agent-flow-v4-design.md)：适配器 / 多平台契约
