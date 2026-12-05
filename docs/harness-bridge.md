# DeepSeek Harness（DSH）QQ 会话桥

> 代码：`services/harness.py`、`plugins/harness/__init__.py`
> 开关：`CODE_AGENT=harness`（同时自动关闭 `self_tool`）
> 相关：`docs/third-party-integration.md`、`docs/deployment.md`

## 1. 它解决什么

原来的「自己写工具」（`self_tool_write/run`）只能让 bot 写一些**小脚本**，
改不了仓库里的真实代码，也没法跑测试、看 diff。

Harness 桥把 QQ 会话接到本机的 **DeepSeek Harness**：
你在 QQ 里说「把 /画图 改成支持 4 张图」，DSH 真的去读仓库、改文件、跑测试，
结果原样回到 QQ。

```
QQ 私聊/群（主人）
   │  /h <需求>
   ▼
NoneBot（本项目）
   ├─ 组装上下文：人格 / 心情 / 好感 / 白月光 / 相关记忆
   ├─ services/harness.py
   │     ├─ backend=cli  → 跑本地 dsh 命令（推荐）
   │     └─ backend=http → POST 到 DSH 的 HTTP 接口
   ▼
DeepSeek Harness（本机，能读写仓库 / 跑测试）
   │  返回文本（diff / 结果 / 报错）
   ▼
QQ（原样分段发回）
```

## 2. 和 Aurabot / dsh-release 的关系

- **Aurabot（dsh-aurabot-qq）** 是一个完整的 DSH 插件：它自己接管 QQ（SnowLuma / OneBot），
  自带人格、记忆、语音、空间、B 站。它和本项目是**两种路线**，不建议同时接管同一个 QQ 号。
- **nonebot-plugin-dsh-release** 只是「DSH 发版公告推送到群」，不是会话桥。
- 本桥是**轻量版**：QQ 仍然由本项目（NoneBot）接管，只把「改代码」这一件事交给 DSH。
  人格/好感/白月光/记忆仍用本项目的，不重复造一套。

如果你已经用 Aurabot 跑 QQ，就不需要本桥；如果你用本项目跑聊天，但想要 DSH 的改代码能力，
用本桥。

## 3. 配置

`.env`：

```ini
# 关掉 self_tool，打开 harness
CODE_AGENT=harness

# 后端一：本地 CLI（推荐）
HARNESS_BACKEND=cli
HARNESS_CLI={exe} headless {prompt}

# 后端二：HTTP（DSH 暴露了接口时用）
# HARNESS_BACKEND=http
# HARNESS_URL=http://127.0.0.1:8787/api/chat
# HARNESS_TOKEN=

# 工作目录（相对项目根；也可写绝对路径）
HARNESS_CWD=.
# 是否把人格/心情/好感/白月光/记忆带给 DSH
HARNESS_CONTEXT=1
# 只有主人能用（强烈建议 1）
HARNESS_OWNER_ONLY=1
```

`{prompt}` / `{cwd}` / `{session}` / `{exe}` 会被替换；命令用 `shlex.split` 解析，**不经过 shell**。

> **2026-12-05：非交互入口是 `dsh headless`，不是 `dsh run`。**
> 任务文本是**位置参数**（`dsh headless "把测试跑一遍"`），不是 `--prompt`。
> 所以默认模板就是 `{exe} headless {prompt}`；你那版要是支持 `--prompt`，改 `HARNESS_CLI` 覆盖即可。

> 不同 DSH 版本的 CLI 参数可能不一样。先用 `dsh --help` 看你们那版的
> 「非交互执行一条 prompt」怎么写，再把模板填进 `HARNESS_CLI`。

## 4. 用法

只有主人（`SUPERUSERS`）能用：

| 命令 | 作用 |
|---|---|
| `/h` 或 `/harness` | 看当前会话 / 后端 / 目录 / 超时 |
| `/h 新` | 开一个新会话（换任务、上下文乱了） |
| `/h <需求>` | 把需求交给 harness |
| `/改代码 <需求>` | 同上 |

她也会自己判断：当你说「改一下这个功能」「加个 XX」「这个 bug 修一下」时，
模型会调 `harness_ask` 工具（结果直接原样发出来，不让模型二次改写代码）。

## 5. 上下文带什么

`HARNESS_CONTEXT=1` 时，任务前面会附一小段（不超过 ~800 字）：

- 【角色】当前人格名
- 【当前心情】她现在的状态
- 【你对某人的好感】好感名词
- 【白月光】回这个人时借的句式（如果有）
- 【相关记忆】和「代码/需求/修改」相关的 3 条

这样 DSH 改代码时会知道「这是谁在提需求、她平时怎么说话」，
但**不会**把整份聊天记录塞过去（省 token，也避免隐私扩散）。

## 6. 安全

- 默认只有主人能触发（`HARNESS_OWNER_ONLY=1`）；
- 输出会 redact 掉 `.env` 里的密钥值；
- 超时（默认 300s）会 kill 子进程；
- 输出截断到 `HARNESS_MAX_OUTPUT`（默认 3000 字），分段发；
- 建议 `HARNESS_CWD` 指向一个**独立 clone**，不要让 DSH 直接改线上目录；
- 改完让 DSH 跑 `python scripts/verify_all.py` 再上线。

## 7. 和 self_tool 的互斥

`CODE_AGENT` 三档：

| 值 | self_tool | harness | 适用 |
|---|---|---|---|
| `self_tool`（默认） | ✅ | ❌ | 只要小脚本能力 |
| `harness` | ❌（插件不加载，工具不注册） | ✅ | 要真的改仓库代码 |
| `off` | ❌ | ❌ | 都不开 |

`bot.py` 在 `CODE_AGENT=harness` 时直接跳过 `plugins/self_tools`；
`services/llm.py::register_tool` 也会拒绝 `self_tool_*` / `mytool_*`，双保险。

## 8. 常见问题

**Q：DSH 没装 / 命令写错？**
先 `/h 自检`（看缺 CLI 还是缺 URL/token）；再 `/h 测试一下` 会真的跑一次，
返回「找不到命令 / 退出码 N / HTTP 401」，按提示改 `HARNESS_CLI` / `HARNESS_URL`。

**Q：能群聊里用吗？**
可以，但建议只在私聊。群聊里别人也能看到 diff，且 `scope` 默认只挂私聊工具。

**Q：会不会把 API Key 发出去？**
`ask()` 返回前会 redact `.env` 里的密钥值；但 DSH 自己打印的环境变量不受我们控制，
建议在 DSH 侧也做脱敏。

**Q：能双向吗（DSH 主动发 QQ）？**
本桥目前是 QQ → DSH → QQ 的请求/响应。要让 DSH 主动推送，需要 DSH 调本项目的
HTTP 接口（可以后续加一个 `/api/harness/push`）。

## 9. 桌面版（dsh-desktop）怎么接

> ⚠️ **2026-12-05 更正**：本节旧版写的是「桌面版大概率接不上，没有 CLI」——**这是错的**。
> 桌面版**自带一个 CLI**，只是不往 PATH 里装，用绝对路径就能跑：
>
> ```text
> %LOCALAPPDATA%\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd
> ```
>
> （auraBot 的 README 也是用这个路径装插件：`& "$env:LOCALAPPDATA\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd" plugin --profile desktop add …`）

### 9.1 前提：bot 和 IDE 要在**同一台机器**

| 部署方式 | CLI 能不能用 | 怎么办 |
|---|---|---|
| bot 和 IDE 都在同一台 Windows | ✅ 能 | 用下面的绝对路径配置 |
| bot 在 Linux 服务器，IDE 在用户 Windows | ❌ 不能（跨机器） | 走 HTTP（IDE 开本地 API），或文件桥/MCP |
| bot 在 WSL / 容器里，IDE 在 Windows 宿主 | ⚠️ 能但要转路径 | 挂载 `/mnt/c/...` 或改用 HTTP |

### 9.2 填法一：让程序自己找（推荐）

```ini
HARNESS_BACKEND=cli
HARNESS_CLI={exe} headless {prompt}
```

`{exe}` 会自动按顺序找：PATH 里的 `dsh` → `HARNESS_CLI_BIN` → `%LOCALAPPDATA%\Programs\DeepSeek Harness\…\dsh.cmd`
→ `%PROGRAMFILES%\…` → `D:\deepseek\resources\runtime\cli\bin\dsh.cmd`。

也可以直接钉死：

```ini
HARNESS_CLI_BIN=C:\Users\你的用户名\AppData\Local\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd
```

### 9.3 填法二：模板里写绝对路径

```ini
HARNESS_CLI=cmd /c "C:\Users\你的用户名\AppData\Local\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd" headless {prompt}
```

两个坑已经在代码里处理掉了，不用自己绕：

- **`.cmd` 不能直接 exec** → Windows 下自动套 `cmd /c`；
- **反斜杠被当转义** → Windows 下改用 `shlex.split(posix=False)` 拆分，`D:\deepseek` 不会变成 `D:deepseek`。

### 9.4 子命令要自己对一下版本

入口是 `dsh headless`（用户 2026-12-05 确认）。但它**接不接受额外参数**（`--cwd` / `--session` / `--json`）
各版本可能不同，先跑一次看帮助：

```powershell
& "$env:LOCALAPPDATA\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd" --help
& "$env:LOCALAPPDATA\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd" headless --help
```

### 9.5 自检会直接告诉你填什么

```text
/h 自检
```

现在会打印：找到的 CLI 绝对路径、`--help` 的前两行、以及一段可以直接粘进 `.env` 的
`HARNESS_CLI` / `HARNESS_CLI_BIN`。找不到时也会列出「找过哪些位置」，不用再对着
「退出码 127」猜。

### 9.6 关于 token

- **CLI 路线不需要 token**：登录态在桌面版自己的配置里，`dsh.cmd` 直接继承。
- **HTTP 路线才需要 token**：本桥不生产 token，只是把 DSH 给的 token 放进
  `Authorization: Bearer`。桌面版没开本地 API，就没有可填的东西。
- **内容**：`HARNESS_CONTEXT=1` 时带「人格/心情/好感/白月光/3 条记忆 + 需求」（≤800 字）。

## 10. IDE 接管聊天（2026-12-05）

> 和前面 1~9 节的区别：前面是「**主人发 `/h 需求`**，交给 IDE 改代码」；
> 这一节是「**整段聊天由 IDE 来写**」—— 打开后每一句回复都是 IDE 产的，关掉就回到 API。

### 10.1 开关

| 命令 | 作用 |
|---|---|
| `/接管` | 看状态（开关 / 后端 / 超时 / 工具口） |
| `/接管 开` | 回复改由 IDE 写（群聊、私聊都走） |
| `/接管 关` | 回复改回 API |
| `/接管 试 在吗` | 试跑一次，只回显 IDE 会怎么回，不真的发出去 |

状态存 `data/ide_takeover.json`，切完立刻生效，不用重启。只有主人能切。

### 10.2 配置

```ini
# 用哪个后端（你来定）
HARNESS_BACKEND=cli            # cli | http
HARNESS_CLI=...                # cli：默认 {exe} headless {prompt}，一般不用填
# HARNESS_URL=http://127.0.0.1:8787/api/chat
# HARNESS_TOKEN=

IDE_TAKEOVER=0                 # 初始是否打开（之后用 /接管 切）
IDE_TAKEOVER_TIMEOUT=120       # 单条最长等待
IDE_TAKEOVER_MAX_CHARS=300     # 回复最多多少字
IDE_TAKEOVER_SCOPE=all         # all | private
IDE_TAKEOVER_FALLBACK=1        # 失败/超时是否回退 API
```

> ⚠️ 改 `.env` 后要 `docker compose up -d --no-deps --no-build bot` 重建容器，
> `docker restart` 不会重读 env。

### 10.3 失败就回退，不会卡住

| 情况 | 行为 |
|---|---|
| IDE 超时（默认 120s） | 日志 `[IDE] 接管失败 → 回退 API`，这句用 API 回 |
| 后端没配 / 命令不存在 | 同样回退，不会把配置错误当回复发出去 |
| 同一会话上一条还没跑完 | 这条直接走 API，不排队堆积 |

### 10.4 给她调工具（对标 aurabot 的 `aurabot_*`）

aurabot 和 DSH 在**同一个进程**里，所以能 `ctx.get('tools').register(...)`
把工具注册成 IDE 的原生 function。本项目是另一个进程，注册不进去，
于是开一条带 token 的本地 HTTP 口（配了 `IDE_TOOL_TOKEN` 才挂）：

```ini
IDE_TOOL_TOKEN=<随便一串>
IDE_TOOL_URL=http://127.0.0.1:8080
```

```text
GET  /ide/tools                        工具清单（name + 一句话说明）
POST /ide/tool  {"name":"…","args":{}}  直接执行，返回结果
Header: Authorization: Bearer <IDE_TOOL_TOKEN>
```

prompt 里会自动多一段告诉 IDE 这两个地址；没配 token 就不会出现。

### 10.5 和 API 链路的差别

接管后 IDE 的输出**就是**最终文本：不走工具路由、不走表情协议、不做二次改写。
所以 prompt 里固定加了一条「别想太多：不要分析意图、不要列方案、不要自检、不要写代码」——
IDE 是整套 agent，对一句「在吗」很容易写出一篇分析。
