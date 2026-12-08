# 部署指南（从零跑起来）

> 目标：一台 Linux 服务器（建议 2C4G 起）+ 一个 QQ 号 + 可选一台 GPU 算力机。
> 本文不包含任何真实密钥、QQ 号或服务器地址，请替换成你自己的。
>
> 2026-11-30 补充：本地零算力、三方资源包、AstrBot/MaiBot 迁移、人格卡字数、
> 模型分配、WebUI、交给 AI 助手部署的边界，统一见
> [onboarding-and-migration.md](onboarding-and-migration.md) 与 [../HARNESS.md](../HARNESS.md)。
>
> 2026-12-04 补充：NapCat / SnowLuma 协议端、本地 RAG / node RAG、
> 功能部署矩阵、小模型选择脚本，统一见
> [deployment-matrix.md](deployment-matrix.md)。

## 0. 组成

```
NapCatQQ（QQ 协议端，Docker）
   │  OneBot v11（WebSocket）
   ▼
NoneBot2（本项目，Docker）
   ├─ plugins/   聊天 / 识图 / 画图 / 三方插件…
   ├─ services/  记忆 / 心情 / 好感 / 提示词…
   └─ core/      参数表 / 配置 / 流水线
   │  HTTP（可选）
   ▼
node.py（GPU 算力机：ComfyUI / RVC / IndexTTS）
```

最低配置：只跑聊天 + 记忆，不需要算力机。

---

## 0.1 三条路线（2026-12-02，先选路线再往下看）

| 路线 | 需要什么 | 适合谁 | 关键开关 |
|---|---|---|---|
| **A. 全云 API + 本地检索** | 1 个聊天模型 key；2C4G 即可 | 想 10 分钟跑起来 | `NODE_COMPUTE=0`（默认） |
| **B. 本地小模型 + 本地 RAG** | 8GB+ 内存/显存 + Ollama | 想省 token、数据不出门 | `NODE_COMPUTE=0` + `LOCAL_LLM_URL` + `LOCAL_RAG_VECTOR=1` |
| **C. 算力机 node** | 另起一台 GPU 机器跑 `node.py` | 要画图/翻唱/IndexTTS | `NODE_COMPUTE=1` + `AGENT_BASE_URL` |

**可以混搭**：例如检索/复盘本地、画图走 node、语音走 edge-tts。
每个能力一个开关（`NODE_RAG / NODE_LIBRARY / NODE_DRAW / NODE_COVER / NODE_TTS / NODE_REFLECT …`），
不写就继承 `NODE_COMPUTE`；老部署 `NODE_COMPUTE=1` 行为不变。

**路线 B 的兜底（2026-12-08）**：本地 Ollama 没起时，以前所有「辅助小模型」的活儿
（八股打分 / 归类 / 向量）都会**静默失效**，日志里只有一句 debug，看起来像功能正常。
现在统一走降级链：

```
aux   : local(Ollama) → <AUX_FALLBACK>     默认 roleplay（复用主对话那家）
bagu  : local(Ollama) → <BAGU_SCORE_FALLBACK>  默认 roleplay
embed : local(bge-m3) → <EMBED_FALLBACK>   默认 dashscope
```

- 熔断 60 秒：连不上就不再每轮白等一次 connect timeout；
- `/测函数 向量` 一条命令看链路、熔断状态和缓存条数；
- 想彻底关掉兜底（不接受任何额外 API 花费）：`BAGU_SCORE_FALLBACK=`（留空）。

> 详细选型、本地画图/翻唱/语音、三方 cookie、排障：
> [deploy-local.md](deploy-local.md)。
> 想让 IDE 助手代配：[deploy-with-ide.md](deploy-with-ide.md)。

### 0.1.1 我们线上 vs 发行默认（重要）

| 场景 | `NODE_COMPUTE` | 说明 |
|---|---|---|
| **我们线上（有算力机）** | `1` | 检索/复盘/画图/翻唱/TTS/视频全部走 `node.py`；`NODE_*` 不写即继承 1 |
| **开源发行默认** | `0` | 新用户零算力也能跑；检索/记忆/档案本地，画图/翻唱/语音按本地后端配置 |

线上推荐写法（`/home/admin/qq-grok-bot/.env`）：

```ini
NODE_COMPUTE=1
AGENT_BASE_URL=http://127.0.0.1:8001
# 下面不写 = 全部继承 1；想显式也可以逐项写 1
# NODE_RAG=1
# NODE_LIBRARY=1
# NODE_REFLECT=1
# NODE_DRAW=1
# NODE_COVER=1
# NODE_TTS=1
# 如果不想 node 掉线时混入本地事实，可关掉兜底：
# LOCAL_RAG_FALLBACK=0
```

> 改完 `.env` 必须 `docker compose up -d --force-recreate bot`；`restart` 不重读 env_file。
> 启动日志会打印 `[ENV] 能力开关：...`，`/自检` 的「能力开关」也能逐项确认。

### 0.2 一键脚本（推荐先跑这个）

```bash
# Linux / macOS
bash scripts/bootstrap.sh                  # 装依赖 + 生成 .env + 建目录 + 体检
bash scripts/bootstrap.sh --with-ollama    # 顺便拉 qwen2.5:7b + bge-m3
bash scripts/bootstrap.sh --with-rag       # 顺便建本地向量索引
```

```bat
REM Windows
scripts\bootstrap.bat
scripts\bootstrap.bat --with-ollama
scripts\bootstrap.bat --with-rag
```

体检脚本可以随时单独跑：

```bash
python3 scripts/deploy_check.py            # 人看的表格
python3 scripts/deploy_check.py --json     # 给 IDE / CI
python3 scripts/deploy_check.py --write-env # 把推荐开关追加到 .env（只加缺的）
```

它会检查：Python/依赖/ffmpeg、`.env` 白名单和模型 key、Ollama/ComfyUI/算力机是否在线、
pixiv cookie / 网易云 API / Tavily 是否配、磁盘是否够，并给出推荐配置。

## 1. 准备

- Linux（Ubuntu 22.04 验证过）、Docker + Docker Compose v2；
- 一个 QQ 小号（建议不要用主号）；
- 一个 DeepSeek（或其它 OpenAI 兼容）API Key；
- 可选：GLM Key（视觉）、DashScope Key（语音）、Tavily Key（搜索）。

## 2. 拉代码与配置

```bash
git clone <本仓库地址> qq-little-whale-bot
cd qq-little-whale-bot
cp .env.example .env
```

`.env` 最少要填：

```ini
# 框架
HOST=0.0.0.0
PORT=8080

# 白名单（换成你自己的）
SUPERUSERS=["123456789"]
ALLOWED_GROUPS=111111111,222222222
ALLOWED_PRIVATE=123456789

# NapCat 登录的 QQ
NAPCAT_ACCOUNT=123456789
# 她的人格 ID（换号时不要改，见 docs/memory-profile-design.md）
SELF_ID=123456789
SELF_ALIASES=

# 主对话模型（OpenAI 兼容）
XAI_BASE_URL=https://api.deepseek.com
XAI_API_KEY=sk-你的key
XAI_MODEL=deepseek-chat

# 角色扮演（可复用上面的 key）
ROLEPLAY_BASE_URL=https://api.deepseek.com
ROLEPLAY_MODEL=deepseek-flash

# 三方判读（心情 / 收发件人）
JUDGE_MODEL=deepseek-flash
SCENE_AUDIT_MODEL=deepseek-chat
```

> 全部参数（含默认值和说明）见 [tuning.md](tuning.md)。
> `.env` 权限建议 `chmod 600`，**永远不要提交到 git**。

### 2.1 人格卡

```bash
mkdir -p services/Personality
cp personality.example.txt services/Personality/我的角色.txt
# 编辑成你自己的角色
```

`.env` 里：

```ini
DEFAULT_PERSONA=我的角色
```

## 3. 启动 NapCat（QQ 协议端）

`docker-compose.yml` 已经包含 `napcat` 服务：

```yaml
napcat:
  image: mlikiowa/napcat-docker:latest
  network_mode: "host"
  environment:
    ACCOUNT: "${NAPCAT_ACCOUNT:-}"
    WEBUI_PORT: "6099"
  volumes:
    - ./napcat/config:/app/napcat/config
    - ./napcat/qq:/app/.config/QQ
```

启动：

```bash
docker compose up -d napcat
docker logs -f napcat
```

第一次需要扫码：日志里会出现二维码路径（或打开 `http://服务器IP:6099` 用 WebUI 登录）。

登录后，给这个号建 OneBot v11 反向 WS：

`napcat/config/onebot11_<QQ号>.json`：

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
  },
  "musicSignUrl": "",
  "enableLocalFile2Url": false,
  "parseMultMsg": false,
  "imageDownloadProxy": "",
  "timeout": {"baseTimeout": 10000, "uploadSpeedKBps": 256,
              "downloadSpeedKBps": 256, "maxTimeout": 1800000}
}
```

> 本项目的 bot 是 **WS 服务端**（监听 8080），NapCat 是客户端。

### 3.1 掉线自动登录 / 自动重启（2026-11-24）

腾讯会周期性把快速登录 token 作废（日志：`快速登录错误：你的用户身份已失效`），
只靠 `restart: always` 不够。现在有两层：

1. **密码回退**：`.env` 里二选一填
   ```ini
   NAPCAT_QUICK_PASSWORD=你的QQ密码
   # 或者
   NAPCAT_QUICK_PASSWORD_MD5=密码的32位小写MD5
   ```
   改完必须 `sudo docker compose up -d --force-recreate napcat`（会重建容器并重新登录）。
   配了密码后，NapCat 掉线会优先用密码快速登录；没配就只会换一张二维码。
2. **宿主机看门狗**：`scripts/napcat_watchdog.sh`，建议 cron 每 2 分钟跑一次：
   ```bash
   chmod +x ~/qq-grok-bot/scripts/napcat_watchdog.sh
   crontab -e
   */2 * * * * /home/admin/qq-grok-bot/scripts/napcat_watchdog.sh
   ```
   - 容器没跑 → `docker start napcat`；
   - 登录失效 + **已配密码** → `docker restart napcat`（冷却 10 分钟，避免死循环）；
   - 日志出现「需要验证码 / 短信验证 / proofWaterUrl」→ **只记日志、不重启**，
     等你在 NapCat WebUI 完成验证（否则每次重启都会换一张验证码，永远追不上）；
   - 没配密码 → 只写 `data/napcat_watchdog.log`，不反复重启（否则二维码一直被作废）。
   - 同时把 `napcat/config/webui.json` 的 `autoLoginAccount` 设成当前 QQ，
     下次重启会优先尝试该账号。

> ⚠️ 密码登录也可能被腾讯要求设备验证 / 短信；看门狗能减少手动重启，但不能绕过风控。
> 根治仍是把 NapCat 放到国内 IP，并避免手机端和容器同时登录同一个号。

## 4. 启动 bot

```bash
docker compose up -d --build bot
docker logs -f qq-grok-bot
```

看到这些就算成功：

```
OneBot V11 | Bot <QQ> connected
[IDENTITY] 人格 ID = ...｜登录过的号 = ...
```

> ⚠️ **改 `.env` 后必须 `docker compose up -d --force-recreate bot`**。
> `docker compose restart` 不会重新读 `env_file`（踩过坑）。

### 4.1 自己的 WebUI（`webui/server.py` + `webui/ui.html`）

**日常管理用自己的 WebUI，不再依赖 NapCat 的 WebUI。** NapCat 只负责扫码登录和 OneBot 连接。

| 入口 | 默认端口 | 用途 |
|---|---|---|
| 小鲸鱼控制台（本项目） | 8787 | 概览 / 人格 / 模型与开关 / 记忆 / 档案 / 表情 / 用量 / 三方插件 / 日志 / 维护 |
| NapCat WebUI | 6099 | 只在首次扫码登录、改 OneBot 连接时用 |

启动（在项目根目录）：

```bash
export WEBUI_TOKEN="$(head -c 24 /dev/urandom | base64 | tr -d '/+=')"
python3 webui/server.py
# 或指定端口/地址
WEBUI_PORT=8787 WEBUI_HOST=127.0.0.1 python3 webui/server.py
```

本地访问（推荐 SSH 隧道，不要把 8787 裸奔公网）：

```bash
ssh -L 8787:127.0.0.1:8787 admin@你的服务器
# 浏览器打开 http://127.0.0.1:8787，输入 WEBUI_TOKEN
```

控制台能力：

- **概览**：磁盘、记忆条数、表情数、今日 token、能力开关矩阵（node/本地 + 本地是否就绪）、今日用量 Top。
- **人格卡**：列表 / 新建 / 编辑 / 停用（移到 `data/webui_trash`，不真删）。
- **模型与开关**：`NODE_*` 能力开关、`LLM_QUOTA_DEFAULT`、各角色 provider/model、本地 Ollama/ComfyUI/翻唱/TTS 地址。
- **记忆 / 档案**：搜索、分页浏览（只读，避免误删）。
- **表情库**：按标签统计 + 缩略图预览。
- **用量**：按用途 / 按会话的 token、次数、延迟。
- **三方插件**：`plugins/third/` 清单、是否带 `plugin.toml`。
- **日志 / 维护**：最近日志、重启 bot、上传资源 zip、部署体检提示。

安全默认值：

- 无 `WEBUI_TOKEN`（至少 16 位）拒绝启动；
- 登录写 `HttpOnly + SameSite=Strict` Cookie；
- 所有写操作要求 `X-WebUI: 1`（防 CSRF）；
- 只改 `.env` 白名单键，不读取/显示密钥值；
- 资源上传做 zip 路径逃逸检查；媒体预览只允许 `data/` 下指定目录；
- 默认监听 `127.0.0.1`。

完整页面/API/安全说明见 [webui.md](webui.md)。

> 可选：用 systemd 常驻（示例，按你的路径改）：
>
> ```ini
> [Unit]
> Description=qq-little-whale WebUI
> After=network.target
>
> [Service]
> WorkingDirectory=/opt/qq-little-whale-bot
> Environment=WEBUI_TOKEN=换成你的长随机串
> Environment=WEBUI_HOST=127.0.0.1
> Environment=WEBUI_PORT=8787
> ExecStart=/usr/bin/python3 webui/server.py
> Restart=always
>
> [Install]
> WantedBy=multi-user.target
> ```

## 5. 验证

```bash
# 代码/配置一致性（宿主机或容器内都行；容器内更准，见下方说明）
python3 scripts/verify_all.py

# 容器内（真实依赖 + 真实 .env）
docker exec qq-grok-bot python3 scripts/verify_all.py
docker exec qq-grok-bot python3 scripts/verify_rollbacks.py
docker exec qq-grok-bot python3 scripts/test_new_features.py
docker exec qq-grok-bot python3 scripts/audit_features.py --strict
```

> **为什么优先在容器内跑**：宿主机常常只有 python 3.8，缺 `nonebot/httpx`，
> 且 3.8 解析不了 3.9+ 语法（`match`、装饰器里套调用），会出一堆假失败。
> 容器是 3.11，才是线上真实环境。

### 5.1 三项「口径/接线」检查（2026-11-25 起）

```bash
# ① 调参表：AST 找真实读点 + 揪「模块级常量读了不用」
docker exec qq-grok-bot python3 scripts/check_tuning.py --strict

# ② 设计文档：默认只查「文档 ↔ 设计常量」；--runtime 额外查接线与线上覆盖
docker exec qq-grok-bot python3 scripts/check_design_docs.py --runtime --strict

# ③ 部署清单：仓库文件 md5 必须和清单一致
md5sum -c --quiet deploy_manifest.txt
```

`check_tuning` 的三条硬规则：

1. 数值型 `float(os.getenv("X", "1.0"))` 一律不允许（必须 `tuning.f/i`）；
2. `tuning.f/i/raw/get("X")` 的键必须注册在 `core/tuning.py::DEFAULTS`；
3. `FILES` 声明的文件里必须真有这个键的字面量，且模块级常量必须真被用到
   （`LEGACY` / `UNWIRED` 豁免）。**注释里写一句键名不再算接线。**

### 5.2 真实日志回滚（NapCat 日志 ↔ 设计文档）

```bash
# ⚠️ 用 docker logs --since 截窗口，不要只靠 --after：
#    [RECALL] 角色脑 … 这类行没有 "11-25 HH:MM" 前缀，--after 过滤不到。
docker logs --since 2h qq-grok-bot 2>&1 \
  | docker exec -i qq-grok-bot python3 scripts/verify_napcat_log.py \
      --log - --data-dir data
```

输出 `PASS / FAIL / SKIP` 三态；**SKIP 表示这段日志没覆盖到该场景，不是失败**。
重启/部署后建议只取部署之后的窗口（`--since 10m`），避免把旧版本的慢样本算进来。

### 5.2b 一键体检 + 每日体检（2026-11-26）

**部署机（宿主）一键体检** —— 容器状态、代码版本、bot/napcat 日志关键行与报错计数、
数值体检、回滚备忘，一次全出：

```bash
cd /home/admin/qq-grok-bot
bash scripts/check_live.sh          # 默认最近 6h
bash scripts/check_live.sh 24       # 最近 24h
```

> `.env` 是 root 所有，所以脚本内部用 `sudo -n docker`；如果你的账号在 docker 组且能读
> `.env`，用 `SUDO="" bash scripts/check_live.sh`。

**每日体检（容器内）** —— 心情 / 好感 / 判读链路 / 今日事件分布 / 成本，
最后一张「期望 vs 实测」表把设计意图和线上数字对起来：

```bash
docker compose exec -T bot python scripts/daily_report.py --top 10
```

输出同时落到 `data/reports/daily/YYYY-MM-DD.txt`（`--no-save` 可关）。
有 ⚠️ 时退出码 1，可以挂 watchdog。

每天自动跑一次（二选一）：

```bash
# ① 宿主机 crontab（推荐：容器重启不影响）
0 9 * * * cd /home/admin/qq-grok-bot && sudo -n docker compose exec -T bot \
  python scripts/daily_report.py >> data/reports/daily.log 2>&1

# ② 容器 crontab（如果镜像里有 cron）
0 9 * * * cd /app && python scripts/daily_report.py >> data/reports/daily.log 2>&1
```

**它会检查什么**（`--json` 可机读）：

| 类别 | 期望 |
|---|---|
| 档位 | full 下 4 段全 on；eco 下 audit/library/proactive/expression 全 off（脚本会**两个档位都模拟一遍**） |
| 好感 | `AFF_V1_CAP ≤ 日上限`、CAP 不是死护栏、`|a| ≤ AFF_MAX`、今日净变化 ≤ 0.15 |
| 心情 | `v ∈ [-1,1]`、标签与数值一致、`P` 有值 |
| 判读 | `anchor_level` 命中率 ≥ 90%（必填字段真填了）、`desirability` 命中率 ≥ 95% |
| 事件 | 今日有 `mood_events`、`|dv|` 均值 0.01~0.20、日常/显著/尾部三段各有几条 |
| 数据 | 没有 `*.corrupt-*.json`（mood.json 损坏备份） |

> ⚠️ **单文件挂载的坑（2026-11-26 踩了两次）**
>
> compose 里这几个是**单文件** bind mount：`bot.py`、`.env`、`docker-compose.yml`、
> `deploy_manifest.txt`。**用 `install` / `mv` / `rsync` 覆盖会换 inode**，
> 容器里挂的还是旧 inode → 改了不生效，而且 `verify_deploy` 会报旧 md5，
> 看起来像「文件没传」。单文件必须**原地覆盖**：
>
> ```bash
> sudo cp new_file 目标文件        # 保留 inode，容器立刻看到
> # 已经用 install/mv 换过 inode 的：docker restart qq-grok-bot 重新解析挂载
> ```
>
> `core/ services/ plugins/ scripts/ docs/` 是**目录**挂载，随便 rsync。

### 5.3 升级一版代码的标准动作

```bash
# 1) 备份将被覆盖的文件
tar czf /home/admin/backup_$(date +%m%d_%H%M).tgz \
    core services plugins scripts docs deploy_manifest.txt

# 2) 上传（services/core/docs 是 admin 属主；plugins/scripts 是 root 属主）
rsync -az --no-group --no-owner --no-perms -R core services docs \
      qqbot:/home/admin/qq-grok-bot/
scp scripts/xxx.py qqbot:/tmp/ && \
  ssh qqbot "sudo install -m 644 -o root -g root /tmp/xxx.py /home/admin/qq-grok-bot/scripts/xxx.py"

# 3) 重启（bind mount，改完 restart 即生效）
docker restart qq-grok-bot && docker logs --tail 30 qq-grok-bot

# 4) 跑 5.0 / 5.1 / 5.2 的检查
```

群里发：

| 命令 | 期望 |
|---|---|
| `/自检` | NapCat 在线、模型可用 |
| `/接入自检` | 工具注册、目录、开关正常 |
| `/心情` | 当前心情 |
| `/档案 @某人` | 人物卡 |
| `/用量` | token 用量 + 图表 |
| `/测函数 prompt` | prompt 分段占比 + 缓存 |

## 5.4 关键 `.env` 对照表（我们线上值，不是猜的）

发行仓的 `.env.example` 就是按线上 `.env` 生成的：**只清空了 QQ 号和 API key**
（白名单换成 `123456789` 占位），其余参数（模型分配、回复节奏、RAG、记忆、额度、
本地兜底）全部保留我们线上在用的值，`cp` 之后填 key 就能跑，不需要逐项猜。
下面这些值**决定行为**，配错就会出现「不理人 / 刷屏 / 卡住」：

| 键 | 线上值 | 作用 / 配错的后果 |
|---|---|---|
| `ALLOWED_GROUPS` | 你的群号 | **为空 = 所有群都不回** |
| `ALLOWED_PRIVATE` | 你的 QQ | **为空 = 所有私聊都不回** |
| `OWNER_QQ` / `SUPERUSERS` | 你的 QQ | 为空 = 没有主人，管理类工具全不可用 |
| `GROUP_NEED_AT` | `true` | true = 群里只在 @/引用/喊名字时回 |
| `GROUP_WATCH_MODE` | `full` | `lite` = 只回硬信号（省 token，但会显得冷淡） |
| `OUT_BUBBLE_CHARS` | `40` | 单泡字数；写成 1000 就会整段刷屏 |
| `OUT_BUBBLES_MAX` | `2` | 单轮气泡数；超了转合并转发 |
| `GROUP_MAX_HANZI` | `20` | 群聊单条目标长度（显示宽度） |
| `PRIVATE_MAX_HANZI` | `20` | 私聊同上 |
| `LONG_FORWARD_MIN` | `120` | 系统长文（视频总结等）转卡片的下限 |
| `GROUP_REPLY_COOLDOWN` | `45` | 回完一句后，**没点她**的消息只记上下文；@/喊名字/关注窗口不受限 |
| `REPLY_INTERVAL` | `6` | 同一会话两次回复的最小间隔 |
| `SLEEP_HOUR_START/END` | `0` / `8` | 群聊睡眠时段（私聊由 `PRIVATE_SLEEP` 控制） |
| `MEMORY_BACKEND` | 线上 `sqlite` / 发行 `json` | 发行仓不带 `data/` 历史库，从 `json` 起；切 `sqlite` 前先跑迁移自检 |
| `NODE_COMPUTE` | 线上 `1` / 发行 `0` | 没有算力机就设 `0`，否则相关工具会等超时 |
| `CODE_AGENT` | `self_tool` | 改成 `harness` 需要另配桥 |
| `USE_LOCAL_TTS` | `true` | 没有算力机时建议 `false`，否则每条语音先白等再降级 |

> 启动日志里会打印一行 `[ENV]` 体检结果；`/自检` 也会显示当前生效的回复长度/观察模式/记忆后端。

## 5.5 算力机 / 本机插件（`NODE_COMPUTE`）

`.env`：

```ini
# 1 = 走 node.py（默认）
# 0 = 不加载本项目的 draw / song_cover，画图/唱歌交给 plugins/third 里的现成插件
NODE_COMPUTE=1
```

`NODE_COMPUTE=0` 时：

- `plugins/draw`、`plugins/song_cover` 不加载（同名 `/画图`、`/唱歌` 让给三方插件）；
- `draw_image` / `draw_from_pixiv` / `pixiv_search` / `sing` / `video_understand`
  这些 function 工具不注册；
- 工具目录会变成「本机模式」，提示模型先去 `[[TOOLS|搜:画图]]` 找三方工具。

把本机画图/唱歌插件放进 `plugins/third/<名字>/`，如果要让她能 function call，
按 [third-party-integration.md](third-party-integration.md) 写 `plugin.toml`。

## 5.6 改代码：self_tool / harness（`CODE_AGENT`）

```ini
# self_tool = 她自己写 Python 小工具（默认）
# harness   = 接本机 DeepSeek Harness，可以真的改仓库代码（self_tool 自动关闭）
# off       = 都不开
CODE_AGENT=self_tool
```

Harness 桥的配置与用法见 [harness-bridge.md](harness-bridge.md)。

## 5.7 模型自由搭配（每个角色单独选）

```ini
# 主聊天
ROLEPLAY_PROVIDER=deepseek
ROLEPLAY_MODEL=deepseek-flash
# 识图（也可以换 deepseek-flash / qwen3-vl-plus）
VISION_PROVIDER=glm
VISION_MODEL=glm-4v-plus
# 两个 chat 检测
JUDGE_PROVIDER=deepseek
AUDIT_PROVIDER=deepseek
```

查看当前分配：`/测函数 模型`。完整说明见 [model-providers.md](model-providers.md)。

## 5.8 群聊观察模式（`GROUP_WATCH_MODE`）

```ini
# full = 所有群消息都判定（默认，最像真人，也最费 token）
# lite = 省流：消息照记（白月光/心情不受影响），只回 @她 / 引用她 / 喊名字 / 收件人是她
GROUP_WATCH_MODE=full
```

省流模式下不主动插话、不做表达学习；上下文条数仍由 `MAX_GROUP_RECENT`（默认 16）控制，
**没有单独的「只拉 8 条」分支**（旧文档写错了，2026-11-25 更正）。私聊不受影响。

## 5.9 运行档位（`POWER_MODE`，和 5.8 正交）

```ini
# full = 所有段全开（默认）
# eco  = 节能：关掉花钱的判定类调用（审核 / 图书馆 / 主动插话 / 表达蒸馏），
#        但「记录」永远不省（上下文 / 白月光 / 风格语料 / 心情 touch / 硬信号）
POWER_MODE=full
```

两者关系：`GROUP_WATCH_MODE` 管**回不回**（接话范围），`POWER_MODE` 管**算不算**（成本档位）。
代码入口：`services/config.py::power_on(stage)`；eco 下 `/状态` 仍会显示档位。
建议组合：`lite + eco` = 只在叫她时才算；`full + eco` = 全都读、但便宜地读。

### 5.10 记忆双写（`MEMORY_DUAL_WRITE`，2026-11-25）

```ini
# 1（默认）= json 每写一条，同时镜像到 sqlite；0 = 只写 json
MEMORY_DUAL_WRITE=1
```

用途：先把 `data/memory.db` 喂满，再切 `MEMORY_BACKEND=sqlite`，避免「切完旧记忆搜不到」。
对账：`python3 scripts/check_memory_dual.py --strict`（要求 sqlite ≥ json 90%、
最近 200 条 turn_id 全在）。切后端前先备份 `data/memory.db`。

### 5.11 工具 / 检索新增（2026-11-30，无需额外配置）

- **工具 RAG**：`services/tool_index.py` 自动给工具建内存索引，按当前消息挂
  `RET_TOOLS_TOP`（默认 6）个；协议工具常挂，索引异常自动退回词面序。
- **工具唤醒**：`WAKE_MAX`（默认 3）限制工具执行后的自动续跑轮数，0 = 关；
  与 `MAX_TOOL_TURNS` 共用预算。
- **自工具**：`SELF_TOOL_*` 全部有默认值；写工具 / 跑工具默认只允许私聊，
  写之前会查重（`SELF_TOOL_GUARD`、`SELF_TOOL_DUP_SCORE`）。
- **记忆 / 好感分区**：sqlite 记忆新增 `daypart` 时间标签；旧库跑一次
  `backfill_daypart()`（容器内 `python3 -c "from services import memdb; print(memdb.backfill_daypart())"`）。
  好感 / 档案走 `services/profile_zone.py`，主人可用 `profile_search`。
- **前情背景**：无需配置；短题面时自动用上一段 brief 补一路召回，旧事只作背景。
- **媒体回复引用**：无需配置；媒体任务唤醒 / 识图回复默认引用原消息，语音复读已引用
  过的不重复引；这两类长回复不切合并转发（保住真引用）。
- 验收脚本：`probe_zones.py`、`probe_brief.py`、`probe_toolkit.py`、`probe_wake.py`、
  `probe_dynamic_tools.py`、`probe_wake_quote.py`、`probe_music_links.py`、
  `replay_quote_scenarios.py`。
- **卡片点歌**：无需配置（不接 cookie）。引用网易云 / QQ音乐 / 酷狗 分享卡片说「唱」
  直接走翻唱；酷狗免费歌免登录，QQ 拿不到直链时按歌名 + 歌手改搜网易云。
  可用 `python3 scripts/probe_music_links.py --live <卡片链接>` 验证直链。

## 6. 可选：画图 / 翻唱 / 语音 / 视频（本地或算力机）

### 6.1 先决定每一项走哪边

```ini
NODE_COMPUTE=0       # 总开关；0 = 下面全部本地（默认）
NODE_DRAW=0          # 画图
NODE_COVER=0         # 翻唱
NODE_TTS=0           # 语音
NODE_VIDEO=0         # 视频理解
NODE_REFLECT=0       # 两天复盘
```

不想搭算力机时，按下面 6.2~6.5 配本地；想要完整功能再走 6.6 的 node。

### 6.2 本地画图（ComfyUI）

```bash
# 另起一个 ComfyUI（可以在同一台机器，也可以是局域网另一台）
python main.py --listen 127.0.0.1 --port 8188
```

```ini
NODE_DRAW=0
LOCAL_COMFY_URL=http://127.0.0.1:8188
LOCAL_SD_MODEL=NoobAI-XL-v1.1.safetensors
LOCAL_SD_WIDTH=1024
LOCAL_SD_HEIGHT=1024
# 可选
#LOCAL_SD_LORAS=my_lora:0.8
#LOCAL_SD_UPSCALER=4x-UltraSharp.pth
#LOCAL_SD_CONTROL_MODEL=control_v11p_sd15_lineart.pth   # 线稿模式需要
```

模板在 `comfy_workflows/`；没有放大模型会自动跳过 HiRes 链，不会报错。

### 6.3 本地翻唱（Demucs + RVC）

```bash
pip install demucs
# 另装 RVC（可选）：https://github.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI
```

```ini
NODE_COVER=0
LOCAL_COVER_CMD=/绝对路径/scripts/local_cover_demucs_rvc.sh
RVC_INFER_CMD=/opt/RVC/infer_cli.py
RVC_MODEL=/opt/RVC/assets/weights/kiki.pth
RVC_INDEX=/opt/RVC/logs/kiki/added_IVF256_Flat_nprobe_1.index
```

Windows 用 `scripts\local_cover_demucs_rvc.bat`。
没装 RVC 时脚本会明确报错（不会拿「只分离了人声」冒充翻唱）。

### 6.4 本地语音（edge-tts）

`requirements.txt` 已包含 `edge-tts`；也可以单独装：

```bash
pip install edge-tts
```

```ini
NODE_TTS=0
LOCAL_TTS_VOICE=zh-CN-XiaoxiaoNeural
LOCAL_TTS_RATE=+0%
```

语音顺序：node IndexTTS → 本地 edge-tts → 云端 CosyVoice → 文字。
想接 GPT-SoVITS/Piper：`LOCAL_TTS_CMD=/path/to/tts.sh`（`<输出文件>` 作参数、正文从 stdin 进）。

### 6.5 本地视频理解

无需额外配置：`services/video_understand.py` 用 ffmpeg 抽帧 + 视觉模型；
`NODE_VIDEO` 只是统一口径，0/1 都走本地。

### 6.6 算力机 node（要 GPU 全功能时）

在一台有 NVIDIA GPU 的机器上：

```bash
cp node.env.example node.env   # 填 API_SECRET / 模型路径 / 服务地址
python3 node.py --check        # 依赖自检
python3 node.py                # 启动，轮询服务器任务
```

服务器 `.env`：

```ini
NODE_COMPUTE=1
AGENT_BASE_URL=http://算力机IP:8001
# 画图/翻唱/语音/复盘保持 1（默认继承）
```

`node.env` 里的 `API_SECRET` 必须和服务器 `.env` 一致。
详见 [node-compute.md](node-compute.md)。

## 7. 数据与备份

| 路径 | 内容 | 建议 |
|---|---|---|
| `data/dialogue/` | 对话流水（14 天） | 每天备份 |
| `data/memory*` | 记忆 | 每天备份 |
| `data/profiles/` | 档案 | 每天备份 |
| `data/mood*.json` | 心情 / 群心情 | 每周 |
| `data/white_moon.json` | 白月光统计 | 每周 |
| `data/llm_usage.db` | 用量 | 可定期归档 |

```bash
tar czf backup-$(date +%F).tgz data .env
```

`data/` 不要进 git，`.env` 不要进 git。

## 8. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 收不到消息 | NapCat 没登录 / 反向 WS 没配 | 看 `docker logs napcat`，检查 `onebot11_<QQ>.json` |
| 改了 `.env` 不生效 | 用了 `restart` | 改 `up -d --force-recreate bot` |
| 换了 QQ 号后失忆 | 改了 `SELF_ID` | `SELF_ID` 不动，旧号写进 `SELF_ALIASES` |
| 发图失败 / 很慢 | 原图太大 | 先压缩；NapCat 传 4MB 图会超时 |
| 工具调不到 | `plugin.toml` 没声明 / 分类没写进人格卡 | 看 [third-party-integration.md](third-party-integration.md) |
| 容器内 verify 说清单不一致 | 镜像是旧清单 | 在**宿主机**跑 `verify_deploy.py`，清单按实际文件重算 |
| 磁盘满 | 日志/图片/语音堆积 | 配 docker 日志轮转；定期清 `data/temp*` |
| **群聊/私聊完全不理人** | `ALLOWED_GROUPS` / `ALLOWED_PRIVATE` 为空 → 所有消息在准入层就被丢掉 | 填上群号/QQ；启动日志有 `[ENV] ⚠️` 提示 |
| **时不时不理人（尤其 @ / 私聊）** | ① 白名单没填全 ② `SLEEP_HOUR_START/END` 撞上睡眠时段 ③ 群里 45s 回复冷却（关注窗口内已豁免） | 看 `[COOLDOWN]` / `[SWITCH]` / `[SLEEP]` 日志；`GROUP_REPLY_COOLDOWN` 可调 |
| **一条回复几千字、不转合并转发** | `OUT_BUBBLE_CHARS` / `GROUP_MAX_HANZI` 被写成 1000 之类 | 正常是 `OUT_BUBBLE_CHARS=40`、`GROUP_MAX_HANZI=20`、`LONG_FORWARD_MIN=120`；启动会告警 |
| **每次回复卡 4 分钟** | 某个工具/补资料轮次没超时（网页、视频、图书馆、算力机任务） | 已给每轮补资料加整轮预算；仍慢就看 `[LLM] 🔁 工具第 N 轮` 后面跟的秒数 |
| **猪猪 / 原神 / 表情包「拉不到内容」** | 这些插件依赖 `data/` 或上游接口，发行仓不带 `data/` | 属正常：没数据时对应功能应降级/跳过，不影响聊天 |
| 想让她收发红包 | NapCat/OneBot 没有红包 API | 见 [red-packet-feasibility.md](red-packet-feasibility.md) |

## 9. 安全

- `.env`、`data/`、`napcat/` 全部在 `.gitignore` 里；
- 不要把 `SUPERUSERS` 设成不认识的号；
- 高风险工具（踢人/禁言/退群）保持 `confirm` 或 `owner`；
- 反向代理只暴露必要端口，NapCat WebUI 不要裸奔公网。
