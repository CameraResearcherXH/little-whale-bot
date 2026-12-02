# HARNESS.md — 给 AI 部署助手 / Harness 的边界

> 这份文件是给 **AI 编码助手**（Qoder / Claude Code / Cursor / DeepSeek Harness 等）
> 部署或修改本项目时读的。人部署也适用。
>
> 2026-11-30 用户反馈：90% 以上的框架损坏来自「让 GLM / Gemini 等模型大段重写代码」。
> 它们会把能跑的代码改成不能跑，而且改得很像对的。**默认假设：不要改代码。**

## 1. 一句话规则

**只配置，不改代码。改代码必须由维护者来做。**

部署 = 填 `.env` + 放人格卡 + 放三方数据 + 启容器。
如果某件事必须改 `core/` `services/` `plugins/` 才能完成，那不是部署，是二次开发，
停下来告诉用户「这一步需要维护者」。

> 2026-12-02：部署脚本和提示词已经准备好，优先用它们：
> `bash scripts/bootstrap.sh` / `scripts\bootstrap.bat` 一键装依赖+建 .env+体检；
> `python3 scripts/deploy_check.py` 看缺什么、推荐哪些开关；
> 完整提示词见 `docs/deploy-with-ide.md`，本地/零算力方案见 `docs/deploy-local.md`。
> 部署阶段**不要**改 `core/services/plugins` 里的代码，只动 `.env` / `data/`。

## 2. 允许改（白名单）

| 路径 | 允许做什么 |
|---|---|
| `.env` | 按 `.env.example` 填值；只改值，不改键名 |
| `services/Personality/*.txt` | 新建 / 编辑人格卡（纯文本） |
| `data/**` | 放三方插件资源、导入表情包、导入聊天记录 |
| `docker-compose.override.yml` | 可选：端口、资源限制；**不要**改 `docker-compose.yml` 本体 |
| `napcat/config/*.json` | OneBot 连接配置（按部署文档） |
| `docs/**` | 可以读；一般不需要写 |

## 3. 禁止改（黑名单，任何模型都不许）

- `core/**`（参数表、配置、流水线、LLM 网关）
- `services/**`（除 `Personality/`）
- `plugins/**`
- `bot.py`、`requirements.txt`、`Dockerfile`、`docker-compose.yml`
- `scripts/**`（可以**运行**，不要改）
- `node.py`（算力机专用，改动必须由用户自己执行）
- `vendor/**`

理由：这些层互相有隐式契约（依赖方向、tuning 默认值、prompt 拼装、引用协议）。
模型看不到完整调用方，改一处会静默破坏别的功能，症状通常几天后才出现。

## 4. 禁止的「优化」

即使模型声称只是优化，也不允许：

- 重写文件、格式化、批量改名、批量替换；
- 新增依赖 / 升级版本；
- 修改 prompt 文案、系统提示、协议关键字（`<reply:>` `<sticker:>` 等）；
- 修改默认参数（`core/tuning.py`、`.env.example` 默认值）；
- 删除「看起来没用」的函数、分支、兼容代码；
- 用 `try/except` 包住报错让它「跑起来」；
- 在 `plugins/third` 里改三方插件的逻辑（只允许放资源、改配置）。

## 5. 必须做的自检（改完 / 部署完）

在项目根目录、宿主机跑（不用进容器）：

```bash
python scripts/check_deps.py            # 依赖方向，必须 0 违规
python -m compileall -q core services plugins bot.py   # 语法
docker compose config -q                # compose 语法
docker compose up -d --force-recreate bot
docker logs --tail 80 qq-grok-bot       # 不能有 Traceback / ERROR
```

在容器里跑：

```bash
docker compose exec -T bot python scripts/verify_deploy.py
docker compose exec -T bot python scripts/verify_all.py --quick
```

任何一项失败：**回滚**，不要继续修。回滚方式见部署文档的「备份与回滚」。

## 6. 改代码时的额外规则（维护者）

1. 一次只改一个文件 / 一个行为，改完立刻自检；
2. 先读该文件与调用方，再改；不要凭印象重写；
3. 保留现有函数签名、返回结构、日志关键字（排障靠它们 grep）；
4. 不引入新依赖；不把同步代码改成异步、不把全局状态改成类；
5. 改 `.env` 结构要同步 `.env.example` 与 `docs/tuning.md`；
6. 涉及 `node.py` 的改动，只给用户命令，由用户自己在算力机执行。

## 7. 出问题时的第一反应

不要「再改一版试试」。先收集：

```bash
docker logs --tail 200 qq-grok-bot 2>&1 | tr -d '\000' | tail -50
docker compose exec -T bot python scripts/diag_report.py   # 若存在
```

然后回滚到上一个可用版本，再定位。带着报错去问，比让模型猜快得多。

## 8. 运行期模型 ≠ 编码模型

`.env` 里的 `ROLEPLAY_MODEL` / `JUDGE_MODEL` 等是**聊天用**的模型，和「谁来改代码」无关。
不要因为主对话配了 GLM / Gemini，就让它顺手改仓库。
`CODE_AGENT=off` 是普通用户的推荐值；`CODE_AGENT=harness` 只给维护者，
且 harness 必须遵守本文件第 2、3 节。
