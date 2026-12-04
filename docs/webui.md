# 自己的 WebUI（小鲸鱼控制台）

> 2026-12-02：不再依赖 NapCat 的 WebUI 做日常管理。
> NapCat WebUI 只保留「扫码登录 / 改 OneBot 连接」两件事。

## 1. 组成

```
webui/server.py   后端：标准库 ThreadingHTTPServer，只读 .env / data/
webui/ui.html     前端：单文件 SPA（无构建、无 CDN），刷新即生效
```

启动：

```bash
export WEBUI_TOKEN="$(head -c 24 /dev/urandom | base64 | tr -d '/+=')"
python3 webui/server.py
# 可选：WEBUI_HOST=127.0.0.1 WEBUI_PORT=8787
```

访问（推荐 SSH 隧道）：

```bash
ssh -L 8787:127.0.0.1:8787 admin@服务器
# 浏览器 http://127.0.0.1:8787
```

## 2. 页面

| 页面 | 内容 | 读写 |
|---|---|---|
| 概览 | 磁盘、记忆条数、表情数、今日 token、能力开关矩阵、今日用量 Top、按用途 | 只读 |
| 人格卡 | 列表 / 新建 / 编辑 / 停用（移到 `data/webui_trash`） | 写人格文件 |
| 模型与开关 | `NODE_*`、`LLM_QUOTA_DEFAULT`、各角色 provider/model、本地 Ollama/ComfyUI/翻唱/TTS | 写 `.env` 白名单键 |
| 记忆 | 搜索 + 分页（JSON / SQLite 后端都支持） | 只读 |
| 档案 | 搜索 30 天以前的旧事 | 只读 |
| 表情库 | 按标签统计 + 缩略图预览 | 只读 |
| 用量 | 按用途 / 按会话的 token、次数、延迟 | 只读 |
| 三方插件 | `plugins/third/` 清单、是否带 `plugin.toml` | 只读 |
| 日志 | 最近 200 行（需 `WEBUI_ALLOW_DOCKER=1`） | 只读 |
| 维护 | 重启 bot、上传资源 zip、部署体检提示 | 受限写 |

## 3. API（前端用，也可脚本调）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/login` | `{"token": "..."}`，写 HttpOnly Cookie |
| POST | `/api/logout` | 清 Cookie |
| GET | `/api/state` | 概览：人格 / env / 磁盘 / 能力 / 额度 / 记忆 / 表情 / 用量 / 插件 |
| GET | `/api/persona?name=` | 读人格卡 |
| POST | `/api/persona` | `{"name","text"}` 新建/保存 |
| DELETE | `/api/persona?name=` | 移到回收站 |
| POST | `/api/env` | 写白名单键（`ENV_FIELDS`） |
| GET | `/api/memory?q=&limit=&offset=` | 记忆搜索/分页 |
| GET | `/api/archive?q=&limit=` | 档案搜索 |
| GET | `/api/usage?days=1` | 用量聚合 |
| GET | `/api/stickers` | 标签统计 + 缩略图路径 |
| GET | `/api/plugins` | 三方插件清单 |
| GET | `/api/logs` | 最近日志 |
| GET | `/media?path=` | 只允许 `data/` 下指定目录的图片 |
| POST | `/api/upload?target=` | zip 解到 `data/<target>`（路径逃逸检查） |
| POST | `/api/restart` | `docker compose restart bot`（需 `WEBUI_ALLOW_DOCKER=1`） |

## 4. 安全

- 无 `WEBUI_TOKEN`（≥16 位）拒绝启动；
- 登录写 `HttpOnly + SameSite=Strict` Cookie；
- 所有写操作要求 `X-WebUI: 1`（防 CSRF）；
- `.env` 只写 `ENV_FIELDS` 白名单，不读取/显示密钥值；
- zip 解压拒绝 `..` / 绝对路径 / 冒号；媒体只允许 `data/stickers`、`data/profile_cards`、
  `data/avatars`、`data/uploads`、`data/memes`、`data/images`；
- 默认只监听 `127.0.0.1`；公网必须反向代理 + HTTPS + 额外鉴权。

## 5. 为什么不用 NapCat WebUI 做日常

- NapCat WebUI 是 QQ 协议端的登录/配置页，不是业务控制台；
- 把人格、模型、开关、记忆、表情都塞进 NapCat 会耦合两个进程；
- 自己的 WebUI 坏了不影响聊天，重启 WebUI 不需要动 bot。

## 6. 排障

| 现象 | 处理 |
|---|---|
| 打不开 | 确认 `WEBUI_TOKEN` ≥16 位；确认监听地址/端口；SSH 隧道是否建对 |
| 登录后立刻 401 | 浏览器禁用 Cookie / 反向代理没转发 Cookie |
| 保存 `.env` 不生效 | `docker compose up -d --force-recreate bot`（restart 不重读 env_file） |
| 记忆页空白 | `MEMORY_BACKEND=sqlite` 时看 `data/memory.db` 是否存在；JSON 看 `data/memory/index.json` |
| 表情缩略图 404 | `data/stickers/index.json` 里的路径可能已失效；重新导入/整理表情 |
| 日志提示未开启 | `WEBUI_ALLOW_DOCKER=1` 启动 WebUI |

## 7. 部署 / 协议端 / RAG 可见性（2026-12-04 审计）

现在 WebUI 已有：

```text
概览：能力开关矩阵
模型与开关：NODE_* / 各角色 provider/model / 本地 Ollama / ComfyUI / 翻唱 / TTS
维护：重启 bot / 上传资源 / 部署体检提示
```

还**没有**专门展示：

```text
NapCat / SnowLuma 协议端是否 connected
反向 WS 地址 / 最后一条事件时间
本地 RAG：BM25 条数、向量索引条数、最后重建时间
node RAG：AGENT_BASE_URL 健康、/api/agent/recall 延迟、fallback 次数
```

建议下一步加一个「部署」页或 `/api/deploy`，只读展示：

```text
protocol: napcat|snowluma|unknown
ws_connected: bool
local_rag: {bm25: n, vector: n, index_at: ts}
node_rag: {online: bool, latency_ms: n, fallback: n}
```

不需要在 WebUI 里改协议端配置；协议端登录仍交给 NapCat/SnowLuma 自己的界面。
