# qq-little-whale-bot

一个跑在 QQ 上的角色扮演机器人：有记忆、有心情、有对人的好感，能自己判断「该不该接话」。

> **技术栈**：本项目基于 **NoneBot2** 框架开发，通过 **OneBot v11** 协议接入 QQ，
> 默认使用 **NapCatQQ** 作为 QQ 协议端。核心运行链路是
> `NapCatQQ → OneBot v11 → NoneBot2 → 本项目的 core / services / plugins`。

> 本仓库是**开源发行仓**（由源仓生成），不含任何私密数据、密钥或私人人格卡。
>
> 部署 / 迁移 / WebUI / 模型分配：先读 [docs/onboarding-and-migration.md](docs/onboarding-and-migration.md)。
> 把部署交给 AI 助手：先把 [HARNESS.md](HARNESS.md) 给它（里面有禁改清单和自检命令）。

## 特性

- **记忆**：每个 turn 一条目录项，按时间累积；情绪刻痕（Δ）决定加粗与检索优先级；可展开心理活动与原文。
- **心情**：现在进行时，按会话；由第三方判读的 Δ 累加；名词按 -1~1 每 0.2 一档。
- **峰值事件**：显示最近 2 小时「还没被反向波动抵消」的最大涨/跌事件，并带当时的心理活动。
- **好感**：分人的慢变量，只被「某个人导致的心情变化」推动；有每日净变化上限；带好感名词和「印象最深的一件事」。
- **群心情**：独立于整体心情的 5 小时窗口；统计「多少人喜欢你 / 讨厌你」，决定愿不愿意在这个群多说话。
- **关系底色**：看到某个人时，会想起「跟他有关的开心/难受的事」，再决定这一句怎么说。
- **群聊现场**：消息带「谁 → 谁」，按线程聚合；能判断谁在叫她、哪句不是对她说的。
- **白月光**：统计群友之间「谁最常找谁」；回某人时借他的白月光的句式/口头禅，回大家时用群白月光。
- **安静 / 破冰**：可以整群安静，也可以只屏蔽某个人（含 @ 和图片）；道歉会回暖。
- **能力开关**：`/技能` 一键关掉除核心外的所有能力（搜索/画图/表情/主动开口…）。
- **用量归因**：`/用量` 按用途给出 token、缓存命中率、Top/Bottom，并出图表；
  `/测函数 prompt` 看 prompt 各段占比与缓存报告。
- **换号不丢记忆**：人格 ID 与登录 QQ 解耦；旧号的发言/记忆仍算「她」。
- **戳一戳屏蔽**：同一个人 2 小时内戳超过 3 次就不再回，2 小时后自动恢复。
- **能力开关**：`NODE_COMPUTE` 总开关 + `NODE_RAG/LIBRARY/DRAW/COVER/TTS/REFLECT…`
  逐项 1（算力机）/0（本地）；本地检索、复盘、画图、翻唱、语音都有兜底。
- **Harness 改代码桥**：`CODE_AGENT=harness` 把 QQ 会话接到本机 DeepSeek Harness，
  可以直接改仓库代码、跑测试；与 `self_tool` 互斥。
- **分段回复**：群聊不是一条一回 —— 等这一段说完（默认安静 6 秒 / 最长 30 秒）再整体回，
  心情判读、收发件人判断、上下文都用这一整段，省 token 也不阻塞队列。
- **以图搜源**：`picsearch` 综合 TraceMoe / SauceNAO / Ascii2D / IQDB，不再裸调 trace.moe。
- **工具 RAG**：工具单独建索引，按当前这句动态挂 top N；协议工具常挂，索引挂了自动退回词面序。
- **自工具**：她可以自己写工具；写工具必须带触发词并进工具检索，写之前先查重，避免重复造轮子。
- **工具唤醒**：工具执行完可留下一步，模型停在文字上时自动回灌续跑（`WAKE_MAX` 限制轮数）。
- **引用语义**：收件人按「@ > 呼唤 > 名字 > 引用 > 相邻」判定；引用只决定话题，不等于回被引用的人。
  媒体任务唤醒 / 识图回复默认引用原消息。
- **人物事实**：「A 是谁 / 把 A @ 出来」直接查档案与群名片，不再答「不知道」。
- **卡片点歌**：引用网易云 / QQ音乐 / 酷狗 分享卡片说「唱」，免费歌直接拉音频走翻唱；
  QQ 拿不到直链的曲目按歌名 + 歌手改搜网易云。同一首连点会去重，
  唱完由她自己接话、自己决定要不要问整首。
- **记忆 / 好感分区**：记忆和「人」分两套检索；支持时间窗、情绪阈值、近义词扩展与目录/详细两层。
- **前情背景**：题面太短时用上一段压缩 brief 补一路召回，旧事只作背景，不主动提。
- **插件商城**：把 nonebot 插件放进 `plugins/third/`，用 `plugin.toml` 声明能力即可变成 function calling skill。
- **算力机**：画图 / RVC 翻唱 / IndexTTS 语音 / 视频理解交给 `node.py`，服务器只发任务。

## 快速开始

**一键（推荐）**：

```bash
bash scripts/bootstrap.sh          # Linux/macOS
scripts\bootstrap.bat              # Windows
```

**手动**：

1. 安装 Python 3.11+，`pip install -r requirements.txt`
2. 复制配置：`cp .env.example .env`。模板已带我们线上在用的默认值
   （模型分配 / 回复节奏 / RAG / 记忆 / 额度 / 本地兜底全都填好了），只需要改：
   - `SUPERUSERS` / `OWNER_QQ`（主人）
   - `ALLOWED_GROUPS` / `ALLOWED_PRIVATE`（允许的群和私聊）
   - `NAPCAT_ACCOUNT` / `SELF_ID`（当前登录号 / 人格 ID）
   - `XAI_API_KEY`（主对话模型 key；也可以改用 `ROLEPLAY_PROVIDER` 那套按角色分配）
   - 人格：`cp personality.example.txt services/Personality/我的角色.txt`，
     并让 `DEFAULT_PERSONA` 与文件名一致
3. 启动 NapCat（QQ 协议端），配置反向 WS：`ws://127.0.0.1:8080/onebot/v11/ws`
4. 启动机器人：`python bot.py`
5. 体检：`python3 scripts/deploy_check.py`

> **不用算力机也能跑**：`.env` 里 `NODE_COMPUTE=0`（发行默认）即可，
> 检索/记忆/档案全本地；画图/翻唱/语音可接本机 ComfyUI / Demucs / edge-tts。
> 每个能力一个开关（`NODE_RAG` / `NODE_DRAW` / `NODE_COVER` / `NODE_TTS`…），
> 详见 [docs/deploy-local.md](docs/deploy-local.md)；
> 想让 IDE 代配看 [docs/deploy-with-ide.md](docs/deploy-with-ide.md)。
>
> **我们线上**：`NODE_COMPUTE=1`，全部走自己的 `node.py`（检索/复盘/画图/翻唱/TTS）；
> `NODE_*` 不写就继承 1。不要把线上 `.env` 照抄成 0。

Docker 用户：`docker compose up -d`（`data/` 与 `.env` 用挂载，不打进镜像）。
完整步骤见 [docs/deployment.md](docs/deployment.md)。

> ⚠️ 改 `.env` 后必须 `docker compose up -d --force-recreate bot`；
> `docker compose restart` 不会重新读 `env_file`。

## 算力机（可选，画图 / 翻唱 / 语音）

如果你要用 `/画图`、`/翻唱`、语音消息，需要一台有 GPU 的机器跑 `node.py`：

```bash
cp node.env.example node.env     # 填 API_SECRET / 模型路径 / 服务地址
python3 node.py --check          # 依赖自检
python3 node.py                  # 启动
```

文件：`node.py`、`node.env.example`、`node_config/`、`comfy_workflows/`、
`my_kkI_rvc.py`、`rvc_pipeline.py`。完整部署见 [docs/node-compute.md](docs/node-compute.md)。

## 常用命令

| 命令 | 作用 |
|---|---|
| `/技能` | 查看能力开关 |
| `/技能 关 全部` | 关掉所有非核心能力（急停） |
| `/技能 开 搜索,画图` | 按组开启 |
| `/用量` | token 用量、缓存命中率与 Top/Bottom（带图） |
| `/安静` / `/说话` | 让她安静 / 解除 |
| `/档案 [@某人]` | 查看人物卡 |
| `/心情` | 查看当前心情 |
| `/记忆统计` | 记忆条数与分布 |
| `/persona list` / `/persona 名字` | 查看 / 切换人格 |
| `/测函数 prompt` | prompt 分段占比 + 缓存报告 |

更多命令见 [docs/features.md](docs/features.md)。

## 目录结构

```
core/              内核：tuning（全部参数）/ pipeline / config / llm_gateway
services/          领域服务：记忆、心情、好感、群心情、提示词、插件注册…
plugins/           功能插件（chat / vision_agent / draw / song_cover / …）
plugins/third/     第三方插件（商城安装目录）
vendor/            第三方库（services 直接依赖，如 PicImageSearch；不放 plugins 下）
scripts/           工具：make_dist / verify_all / audit_features / 迁移…
docs/              文档：功能总览、设计、部署、算力机、人格卡、第三方合规
comfy_workflows/   算力机 ComfyUI workflow 模板
node_config/       算力机画图 prompt 配方
node.py            算力机主程序
my_kkI_rvc.py      RVC 单文件推理入口
rvc_pipeline.py    RVC 音域对齐 / 变调 / 混音流水线
```

依赖方向：`plugins → services → core`（`scripts/check_deps.py` 会检查）。

## 质量闸门（改完代码先跑这个）

```bash
python3 scripts/verify_all.py            # 9 道闸门：编译/依赖/调参/名字/挂载/接线/功能链路/单测/三方
python3 scripts/check_tuning.py --strict # 参数是否真接线（AST；注释里写键名不算）
python3 scripts/check_design_docs.py --runtime --strict
                                         # 文档数 = 设计常量 + 运行时接线/线上覆盖
md5sum -c --quiet deploy_manifest.txt    # 仓库文件与部署清单一致
```

> 优先在容器里跑（`docker exec qq-grok-bot python3 scripts/verify_all.py`）：
> 宿主机常常只有 Python 3.8，缺 `nonebot/httpx`，会出假失败。
> 详见 [部署指南 §5](docs/deployment.md)。

## 文档

从 [docs/README.md](docs/README.md) 开始：

- [部署指南](docs/deployment.md)：Docker + NapCat + `.env` + 验证 + 排错
- [部署总表](docs/deployment-matrix.md)：NapCat / SnowLuma、本地 RAG / node RAG、功能矩阵、小模型脚本
- [鱼八股打分/返工](docs/bagu-guard.md)：Qwen2.5-7B 最终语义质检
- [2026-12-04 版本说明](docs/releases/2026-12-04.md)
- [功能总览](docs/features.md)：每个能力是干嘛的、怎么用
- [记忆 / 档案 / 心情 / 好感 as-built](docs/memory-profile-design.md)
- [心情 / 好感 / 群心情设计](docs/mood-affinity-design.md)
- [白月光模式](docs/whitemoon.md)
- [用量与 prompt 体检](docs/usage-report.md)
- [第三方插件接入](docs/third-party-integration.md)：怎么变成 function calling 工具 + 我们对上游改了什么
- [Harness 改代码桥](docs/harness-bridge.md)：QQ ↔ DeepSeek Harness（`CODE_AGENT`）
- [算力机部署](docs/node-compute.md)
- [人格卡格式](docs/persona-card.md)
- [全部参数](docs/tuning.md)
- [更新日志](docs/CHANGELOG.md)

## 插件开发

见 `docs/plugin-dev.md`。最小示例：

```toml
[plugin]
name = "hello"
version = "0.1.0"
description = "示例插件"

[[tools]]
name = "hello_world"
description = "说一句 hello"
level = "safe"
handler = "services.hello_tool:hello_world"
scope = ["group", "private"]
```

## 致谢

- 用户对话学习：参考 **MaiBot** 的思路（独立实现；MaiBot 为 GPL-3.0）
- 群聊规则 / 档案卡 / World Info / 人格卡字段：参考 **SillyTavern（AI 酒馆）** 的思路
  （独立实现；SillyTavern 为 AGPL-3.0）
- 详见 [docs/CREDITS.md](docs/CREDITS.md) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)

## 许可证

见 [LICENSE](LICENSE)。
