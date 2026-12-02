# 部署、迁移与模型分配（2026-11-30）

> 面向两类人：
> 1. **不会写代码的用户**：照本文部署、迁移、改人格、换模型；
> 2. **把部署交给 AI 助手 / Harness 的用户**：先把 [HARNESS.md](../HARNESS.md) 丢给它，再照本文验收。
>
> 本文所有命令都在项目根目录执行。仓库里已有 [deployment.md](deployment.md)（从零跑起来），
> 这里是它没覆盖的部分：本地零算力、三方资源、迁移、人格卡规范、模型分配、WebUI。

> **2026-12-02 新增（不想搭算力机先看这个）**：
> [deploy-local.md](deploy-local.md) 是「一条龙」版——`NODE_COMPUTE=0` 时检索/复盘/画图/
> 翻唱/语音怎么用本地替代，附小模型与 RAG 选型、三方 cookie 表；
> 一键脚本 `bash scripts/bootstrap.sh` / `scripts\bootstrap.bat`；
> 想让 IDE 代配看 [deploy-with-ide.md](deploy-with-ide.md)。

---

## 0. 先记三句话

1. **部署 = 填 `.env` + 放人格卡 + 放资源 + 起容器。不是改代码。**
2. **主对话模型是「聊天用」的，不是「改代码用」的。** 不要让 GLM / Gemini 顺手改仓库。
3. **出问题先回滚，不要连改三版。** 回滚方式见 deployment.md「备份与回滚」。

---

## 1. 边界：哪些能改，哪些碰了就坏

完整清单在 [HARNESS.md](../HARNESS.md)。这里只列最容易踩的：

| 想做的事 | 正确做法 | 错误做法（90% 的「框架坏了」都在这） |
|---|---|---|
| 改人格 | 编辑 `services/Personality/*.txt` 或 WebUI | 改 `services/llm.py` 里的 prompt |
| 换模型 | `.env` 的 `<ROLE>_PROVIDER/_MODEL` | 改 `services/providers.py` / `llm_gateway.py` |
| 关功能 | `.env` 开关（`NODE_COMPUTE` / `POWER_MODE`…） | 注释掉 `plugins/chat` 里的函数 |
| 加三方插件 | 插件目录放 `plugins/third/`，资源放 `data/` | 改 `plugins/third` 里插件源码 |
| 调语气 / 规则 | 人格卡写「她是谁」，规则已内置 | 往人格卡里重复写规则、工具说明 |
| 换 QQ / NapCat | NapCat 配置 + `.env` | 改 `bot.py` / `plugins/chat` 的连接逻辑 |

**禁止清单（任何模型都不许改）**：`core/**`、`services/**`（除 `Personality/`）、
`plugins/**`、`bot.py`、`requirements.txt`、`Dockerfile`、`docker-compose.yml`、`scripts/**`。

部署完必须跑（宿主机）：

```bash
python scripts/check_deps.py
python -m compileall -q core services plugins bot.py
docker compose config -q
docker compose up -d --force-recreate bot
docker logs --tail 80 qq-grok-bot | tr -d '\000' | grep -aE 'Traceback|ERROR' || echo OK
```

任何一项不过：回滚，别继续改。

---

## 2. 三种部署形态

### 2.1 服务器全量（默认，功能最全）

一台 Linux（2C4G 起）+ 可选 GPU 算力机（`node.py`）。画图 / 翻唱 / RVC / 语音合成 /
视频理解走算力机；聊天、记忆、识图、点歌卡片、表情包、摸头在服务器本地。

`.env`：`NODE_COMPUTE=1`，`AGENT_BASE_URL` 指到算力机（同机就 `127.0.0.1:8001`）。

### 2.2 纯本地 / 零算力机（没有服务器、没有 GPU）

目标：只聊天 + 记忆 + 识图 + 点歌，不要画图/翻唱也能活。

```ini
NODE_COMPUTE=0          # 不加载算力机专属工具，也不等超时
POWER_MODE=eco          # 可选：关掉花钱的审核/主动/表达蒸馏
GROUP_WATCH_MODE=lite   # 可选：群里只看 @ / 引用 / 喊名字
CODE_AGENT=off          # 普通用户必须 off
```

`NODE_COMPUTE=0` 时：

| 能力 | 能不能用 | 说明 |
|---|---|---|
| 聊天 / 记忆 / 档案 / 心情 / 好感 | ✅ | 全在本地 sqlite / json |
| 识图 | ✅ | 需要一个视觉模型 key（GLM / Qwen 等） |
| 点歌卡片 / 歌曲链接 | ✅ | 走网易云 / 酷狗接口，不需要 node（真唱/翻唱才算力机） |
| 表情包 / 摸头 petpet / 运势 | ✅ | 需要装三方资源包（见 §3） |
| 画图 / 翻唱 / RVC / TTS / 视频理解 | ⚠️ | 需要 `plugins/third` 里的本机插件，或算力机 |
| 主动私聊 / 心情冲动 | ✅ | 建议先 `PROACTIVE_DRY_RUN=true` 看日志 |

本机插件模式：把现成 nonebot 插件放进 `plugins/third/<插件名>/`，
它的配置和数据放 `data/<插件名>/`。不要改插件源码。

注意：`docker-compose.yml` 用 `network_mode: host`，所以 `.env` 里访问宿主机服务写
`127.0.0.1`，不要写 `host.docker.internal`。

### 2.3 混合（服务器 + 家里 GPU）

聊天在服务器，算力机在内网。算力机的 `AGENT_BASE_URL` 指向服务器反代，或把
`node.py` 跑在能访问服务器的机器上。算力机改动用 `node.py` 自己的说明，**不要让
AI 助手改 `node.py`**。

---

## 3. 三方插件资源（`data/` 里哪些能发、哪些不能发）

发行仓（`scripts/make_dist.py`）**故意排除整个 `data/`**，原因有三：

1. 隐私：`memory*` `profiles` `dialogue` `memes` `stickers` `uploads` 是用户内容；
2. 体积：实机 `data/` 约 3.8G（仅「今日运势」壁纸缓存就 2.2G）；
3. 授权：部分三方资源有各自的分发条款。

所以新用户拿到代码后，三方插件会「功能在、资源不在」。正确做法是**资源分包**：

### 3.1 公共资源 vs 用户数据

| 目录 | 性质 | 建议 |
|---|---|---|
| `data/petpet`（68M） | 摸头 GIF 模板 + 字体 | ✅ 打包分发 |
| `data/ocr`（16M） | OCR 模型 / 字典 | ✅ 打包分发 |
| `data/jinriyunshi/cache` | 运势插件缓存 | ✅ 小包；**壁纸下载目录不发**（会自己下） |
| `data/steam_judger`、`data/video_understand`、`data/bittorrents` | 可能是用户查询缓存 | ⚠️ 默认不发；确认无隐私再自行打包 |
| `data/memes`、`data/stickers` | 用户表情包 | ❌ 隐私 / 版权，用户自己导 |
| `data/memory*`、`profiles`、`dialogue`、`llm_trace`、`uploads`、`images` | 用户内容 | ❌ 绝不发 |

### 3.2 维护者：打资源包

```bash
python scripts/pack_assets.py --dest dist_assets
# 产出 dist_assets/manifest.json + petpet.zip / ocr.zip / ...
```

放到 GitHub **Release**（不要放仓库：单文件 >100MB 会被拒，仓库也会越来越胖）或网盘，
和 `manifest.json` 放同一个目录。

### 3.3 用户：装资源包

```bash
# 默认只校验，不写文件
python scripts/fetch_assets.py --zip-dir ./assets

# 确认后真正解包到 data/
python scripts/fetch_assets.py --zip-dir ./assets --write

# 也可以给显式 URL（只下载你给的地址，不做任何后台请求）
python scripts/fetch_assets.py --zip-dir ./assets \
    --url petpet=https://example.com/petpet.zip --write
```

脚本会校验 sha256、拒绝 `..` / 绝对路径 / 符号链接，解包永远落在 `data/<目标>` 内。

不会命令行：用 WebUI §7 的「资源包」页上传 zip。

---

## 4. 从 AstrBot / MaiBot / 酒馆迁移

### 4.1 能迁什么、迁不了什么

| 资产 | 能不能迁 | 方式 |
|---|---|---|
| 人格卡 | ✅ | 导出成 txt 放 `services/Personality/`，按 §5 精简 |
| 表情包 | ✅ | `scripts/import_stickers.py --src <导出目录> --tag-from name` |
| 聊天记录 | ✅ | `scripts/import_foreign_chat.py` 灌成 `data/dialogue/*.jsonl` |
| 长期记忆 | ⚠️ 部分 | 见 4.4，格式不同，不能直接拷 sqlite |
| 三方插件 | ⚠️ 部分 | nonebot2 插件可放 `plugins/third`；其它框架插件要重写 |
| 群配置 / 权限 | ✅ 手工 | `.env` 的 `ALLOWED_*` / `SUPERUSERS` |

### 4.2 人格卡

AstrBot 的 persona 一般是 prompt 文本，MaiBot 是「人设 + 记忆 + 关系」分层。
迁过来时**只保留「她是谁」**：自我认知、外貌、说话方式、2~3 组问答。
规则、工具、记忆、关系都不要写进人格卡——本项目的系统提示已经拼好了（见 §5）。

### 4.3 表情包

```bash
# 先看会怎么分类（不写文件）
python scripts/import_stickers.py --src ./导出/表情包 --tag-from name --report
# 确认后导入 data/stickers/
python scripts/import_stickers.py --src ./导出/表情包 --tag-from name
```

有 DeepSeek key 时用 `--tag-from llm` 分类更准；纯本地可以 `--tag-from name`。

### 4.4 聊天记录 / 记忆

```bash
# 支持 .jsonl / .json（数组或 {"messages": [...]}）/ .txt（"昵称: 内容"）
python scripts/import_foreign_chat.py --src ./导出/chat.json --gid 123456 \
    --bot-names 你的机器人名
# 确认条数和日期范围后加 --write
```

导入的是**对话流水**：她能读上下文、周报能统计，长期记忆仍会按本项目的方式
从新对话里长出来。迁移过来的旧记忆有两种处理：

- **推荐**：只导聊天记录，旧事实用 `/记` 或聊天里说一遍，让记忆自然形成；
- **要精确搬**：把旧记忆导出成「每人一段事实文本」，由维护者写进
  `data/memory/` 或 memdb（这属于二次开发，不要让 AI 助手批量改 `services/`）。

导入后如果历史很久：

```bash
python scripts/import_foreign_chat.py --src ... --write   # 先灌
python scripts/archive_migrate.py --dry-run               # 看会归档多少
python scripts/archive_migrate.py                         # 30 天以前搬进 archive.db
```

### 4.5 三方插件

- nonebot2 插件：整目录放 `plugins/third/<名字>/`，依赖装进容器；
- 非 nonebot2 插件：需要适配层（二次开发），不要硬塞；
- 插件数据：放 `data/<插件名>/`，并加进 §3 的资源白名单再打包；
- 插件启用/禁用：优先用插件自己的配置，不要改 `bot.py` 的加载列表。

### 4.6 迁移检查清单

```bash
docker compose exec -T bot python scripts/check_deps.py
docker compose exec -T bot python scripts/verify_all.py --quick
# 真机再试：/persona list、/技能、发一张图、点一首歌、/测函数 模型
```

---

## 5. 人格卡：写多少、写什么

### 5.1 字数和上限

- 代码里**没有硬截断**（`PERSONA_GROUP_CHARS=0` 时整份原文进系统提示）；
- WebUI 的上限是 **30000 字**，但那是防误操作，不是推荐值；
- **建议 800–4000 字**。超过 ~6000 字，注意力会被摊薄、每轮成本上升，
  模型反而更容易「只记住开头」。

### 5.2 系统提示里已经有什么（不要重复写）

长度、分条、表情、记忆、心里话、心情、人称、工具目录、引用协议、底线规则，
都由 `services/llm.py` 的固定区协议拼好。人格卡里再写一遍，会出现两套说法互相打架。

### 5.3 人格卡只写三件事

1. **自我认知**：她是谁、从哪来、怎么称呼自己、别人怎么叫她；
2. **外貌与习惯**：外形、穿着、小动作、说话节奏；
3. **问答样例**：2~3 组「用户：… / 她：…」，控制句长和标点。

可选：场景与关系（群里 / 私聊 / 对主人 / 对陌生人分别什么状态）。

**不要写**：规则复述、工具说明、记忆、别的角色的语录、真实隐私。

### 5.4 「用了别的人格，偶尔还说小鲸鱼语录」怎么排查

已知来源（2026-11-30 已修前两条，其余是配置问题）：

1. ✅ `services/llm.py` 的通信协议里曾内置例句「…别答成『我叫小鲸鱼』」，
   每轮都进 prompt。已改成「别答成自我介绍」。
2. ✅ `/persona` 名字打错 / 文件不存在时，会**静默回落到默认人格**
   `小鲸鱼proplus`。现在会打 warning：`人格 'xxx' 没有对应文件，本轮回落到默认…`。
3. ⚠️ `.env` 的 `DEFAULT_PERSONA` 仍是 `小鲸鱼proplus`：**没显式 /persona 的会话
   都用它**。改成人格卡文件名即可。
4. ⚠️ `/persona` 只切**当前会话**；别的群 / 私聊仍是默认人格。
5. ℹ️ 帮助菜单里的 `小鲸鱼 / 鲸鱼 / kki` 只是**命令别名**，不是人格内容。

排查顺序：

```bash
grep -a '\[Persona\]' <(docker logs qq-grok-bot 2>&1) | tail -20
# 看有没有「回落到默认」的 warning；再确认 .env 的 DEFAULT_PERSONA
docker compose exec -T bot python -c "from services.persona import list_personas, DEFAULT_PERSONA; print(DEFAULT_PERSONA, list_personas())"
```

---

## 6. 模型分配：主对话和其他块怎么分

### 6.1 运行期角色（每个都能单独配 provider + 模型）

代码：`services/providers.py`；查看当前：`/测函数 模型`。
写法：`<ROLE>_PROVIDER` / `<ROLE>_MODEL` / `<ROLE>_BASE_URL` / `<ROLE>_API_KEY`。

| 角色 | 干什么 | 建议 |
|---|---|---|
| `ROLEPLAY` | 主对话 + 工具循环 | 选**稳、中文口语好、会调工具、能守 `<reply:>` 协议**的模型。默认 `deepseek-chat` |
| `JUDGE` | 心情判读（短 JSON） | 便宜快、JSON 稳定；别用强制深度思考的模型 |
| `AUDIT` | 收发件人审核（短 JSON） | 同上，可与 JUDGE 不同 provider |
| `VISION` | 识图 | **必须真能收图**；`glm-4v-plus` / `qwen-vl` 一类。纯文本模型会报 1210 并自动换候选 |
| `EXPRESSION` | 说话风格学习 | 便宜 chat 即可 |
| `CONV_STATE` | 对话状态 | 便宜 chat |
| `PROFILE` | 档案挖掘 | 中等即可 |
| `REFEREE` | 三方差分 / 参考 | 便宜 chat |

原则：

- **主对话一个模型，其余块用便宜快的**。别把八个角色都配成旗舰模型，成本和延迟都会炸。
- 判读类任务要 **JSON 稳定**：推理型模型（r1 / thinking / 强制思考）容易超时或输出解释文字。
- 推理模型统一 `REASONING_EFFORT=low`（默认）。GLM-5.x 关不掉思考，只能降档；
  900 token 实测 ~23s，主对话会明显变慢。
- 视觉模型必须收图；换完用 `/测函数 模型` 和一张真图验证。
- **改 `.env` 后必须 `docker compose up -d --force-recreate bot`**，`restart` 不重读 env_file。

### 6.2 常见组合

```ini
# 主对话 DeepSeek，判读用更便宜的
ROLEPLAY_PROVIDER=deepseek
ROLEPLAY_MODEL=deepseek-chat
JUDGE_PROVIDER=deepseek
JUDGE_MODEL=deepseek-flash
AUDIT_PROVIDER=deepseek
AUDIT_MODEL=deepseek-flash

# 识图 GLM
VISION_PROVIDER=glm
VISION_MODEL=glm-4v-plus
```

### 6.3 90% 的「框架被改坏」是怎么发生的

用户反馈里最常见的一条：**用 GLM / Gemini / 其它聊天模型让 AI 助手改代码，
改完功能就坏了**。原因不是模型「笨」，而是：

- 聊天模型看到的是**片段**，不知道完整调用方，会把共享函数改得只对一个调用点正确；
- 喜欢「顺手优化」：批量重命名、格式化、加 try/except、删「看起来没用」的分支；
- 会**编造**不存在的 API / 参数，或把同步改异步、把全局状态改成类；
- 一次改十几个文件，出问题无法定位；
- 改完不跑自检，症状几天后才出现。

所以本项目把「运行期模型」和「编码」彻底分开：

- **普通用户**：`CODE_AGENT=off`。不要开 `harness`，更不要手动让聊天模型改仓库。
- **维护者**：改代码前先读 [HARNESS.md](../HARNESS.md)，一次只改一个文件，
  小 diff，改完立刻自检；`.env` 结构变更同步 `.env.example` 和 `docs/tuning.md`。
- **必须让 AI 帮手改**：只允许它改 §1 白名单；要求它给 diff 和自检结果；
  先 `tar` 备份；它说「顺手优化了」就拒绝。

### 6.4 一个安全的自检命令

```bash
python scripts/check_deps.py && \
python -m compileall -q core services plugins bot.py && \
docker compose config -q && echo SAFE_TO_RESTART
```

---

## 7. WebUI（不会命令行也能改）

代码：`webui/server.py`，只用 Python 标准库，**不碰 bot 本体**。

### 7.1 启动

宿主机（项目根目录）：

```bash
WEBUI_TOKEN=$(head -c 24 /dev/urandom | base64 | tr -d '/+=') python webui/server.py
# 打开 http://127.0.0.1:8787，输入上面打印/设置的 token
```

服务器上不建议直接开公网。用 SSH 隧道：

```bash
# 你本地机器执行
ssh -L 8787:127.0.0.1:8787 admin@你的服务器
# 然后浏览器开 http://127.0.0.1:8787
```

> 如果项目目录是 root 所有（用 `sudo` 部署的），WebUI 也要用 `sudo env WEBUI_TOKEN=... python3 webui/server.py` 启动，
> 否则读不到 `.env`、也写不了人格卡/资源；页面会用黄字提示「读不到 .env」。

用 Docker 跑（容器里已有 Python）：

```bash
docker run --rm -it --network host \
  -v "$PWD:/project" -w /project \
  -e WEBUI_TOKEN=换成你的长随机串 \
  python:3.11-slim python webui/server.py
```

### 7.2 能做什么

- 人格卡：列出、编辑、新建、停用（移到 `data/webui_trash`，不真删）；
- 模型分配：八个角色的 provider / model；
- 运行开关：`NODE_COMPUTE` / `POWER_MODE` / `GROUP_WATCH_MODE` / `PROACTIVE_DRY_RUN` /
  `REASONING_EFFORT` / `CODE_AGENT`；
- 资源包：上传 zip 解到 `data/<目标>`（petpet / ocr / stickers / memes …）；
- 状态：人格字数、data 各目录大小、磁盘剩余；`WEBUI_ALLOW_DOCKER=1` 时还能看容器日志。

**不能做**：改任何代码、读密钥、删人格（只移回收站）、改白名单之外的 `.env` 项。
`.env` 每次写入前会自动备份为 `.env.webui_bak_<时间>`。

### 7.3 安全

- 没有 `WEBUI_TOKEN`（≥16 字符）直接拒绝启动；
- 默认只监听 `127.0.0.1`；
- 登录 Cookie：HttpOnly + SameSite=Strict；写操作要求 `X-WebUI: 1` 头（防 CSRF）；
- 解包做路径逃逸检查；人格名限制为中英文 / 数字 / `·-_`，1–32 字。

---

## 8. 上线前自检清单

- [ ] `.env` 从 `.env.example` 复制，密钥只在本机，`chmod 600`；
- [ ] `DEFAULT_PERSONA` 与 `services/Personality/<名字>.txt` 一致；
- [ ] 人格卡 800–4000 字，只写自我认知 / 外貌 / 问答；
- [ ] 没有算力机：`NODE_COMPUTE=0`；只想聊天省钱：`POWER_MODE=eco`；
- [ ] 普通用户 `CODE_AGENT=off`；
- [ ] 三方资源用 `fetch_assets.py` 或 WebUI 装好；`data/` 不进 git；
- [ ] 模型分配：主对话 1 个，判读/审核用便宜模型，视觉模型能收图；
- [ ] `python scripts/check_deps.py` 0 违规；`docker logs` 无 Traceback；
- [ ] 真机走一遍：私聊一句、群里 @ 一句、发张图、点首歌、`/测函数 模型`。

---

## 9. 关键开关速查

| 键 | 值 | 作用 |
|---|---|---|
| `NODE_COMPUTE` | 1 / 0 | 1=用算力机；0=纯本地，画图/翻唱交给 `plugins/third` |
| `POWER_MODE` | full / eco | eco 关掉花钱的审核/图书馆/主动/表达蒸馏 |
| `GROUP_WATCH_MODE` | full / lite | lite 群里只看 @ / 引用 / 喊名字 |
| `CODE_AGENT` | off / self_tool / harness | 普通用户 **off** |
| `PROACTIVE_DRY_RUN` | true / false | true=主动消息只打日志 |
| `REASONING_EFFORT` | low / medium / high / off / auto | 推理模型思考档，默认 low |
| `DEFAULT_PERSONA` | 人格名 | 没显式 `/persona` 的会话都用它 |
| `PERSONA_GROUP_CHARS` | 0 / N | 群聊里人格卡裁到前 N 字，0=不限（默认） |

改 `.env`：`docker compose up -d --force-recreate bot`。
