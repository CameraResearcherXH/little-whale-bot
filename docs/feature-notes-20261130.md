# 2026-11-30 功能与设计更新

> 本轮围绕五件事：**引用语义**、**人物事实**、**工具 RAG + 自工具协议 + 唤醒**、
> **记忆区 / 好感区双检索**、**段压缩前情背景**；另外实测了整份输入的字数与占比。
> 除「媒体任务账本」外，其余都已在线上跑过验证；媒体账本只完成本地合入，
> 等下一批部署。

## 0. 总览

| 模块 | 用户能感知到的变化 | 主要文件 |
|---|---|---|
| 引用语义 | 引用别人的话 + 叫她，是「把话题拉给她」，不是「回被引用那条」；媒体任务唤醒 / 识图回复默认引用原消息 | `services/group_scene.py`、`services/segments.py`、`services/scene_auditor.py`、`plugins/chat/__init__.py`、`plugins/vision_agent/__init__.py` |
| 人物事实 | 「A 是谁 / 把 A @ 出来」能硬查到人，不再答「不知道」 | `services/person_facts.py`、`plugins/chat/__init__.py` |
| 工具 RAG | 工具单独建索引，按这句话动态挂 top N；工具做完可自动唤醒续跑 | `services/tool_index.py`、`services/llm.py`、`plugins/self_tools/`、`plugins/toolkit/` |
| 记忆 / 好感分区 | 记忆和「人」分两套检索；带时间窗、情绪阈值、近义词、目录/详细两层 | `services/rag_labels.py`、`services/profile_zone.py`、`services/memdb.py`、`services/memory_v2.py` |
| 前情背景 | 题面太短时用上一段压缩 brief 补一路召回，只当背景、不主动提 | `services/segments.py`、`services/reply_pipeline.py` |
| 卡片点歌 | 引用网易云 / QQ音乐 / 酷狗 分享卡片说「唱」，解析歌曲后走翻唱；酷狗免费歌免登录，QQ 拿不到直链时按歌名改搜网易云 | `services/music_links.py`、`plugins/song_cover/__init__.py`、`plugins/chat/__init__.py` |

设计原则没有变：**检索负责「找得到」，人格 / 流水线负责「说不说、怎么说」**。
新能力都接在现有主干上，没有新开第二套回复链路。

---

## 1. 引用语义：引用 ≠ 收件人

### 1.1 问题

三种真实场景曾判错：

- a) 引用别人的话，但同时 @ / 喊她：这是**把那个话题拉给她**，不是回被引用的人；
- b) 引用她的话，实际在附和王五：收件人是王五，不是她；
- c) 引用她的话，内容却完全无关：同样不该当成「回她」。

### 1.2 设计

- 收件人判定固定优先级：**@ > 呼唤（名字）> 名字出现 > 引用 > 相邻**；
  `quote_me / quote_other` 只作为「话题来源」，不再直接等于收件人。
- `group_scene` 的观察行记录 `quote_qq / quote_name / quote_text / quote_kind`，
  审核与后续判断都用同一份结构。
- 引用行**必须进审核**（不再被「已确定」跳过）；`POWER_MODE=eco` 下审核只跑引用行
  （`audit_recent(only_quote=True)`），不重新总结整段。
- `segments.format` 的行内标注（引用了你的话）/（借了 X 的话头），
  表头明确写「**引用 ≠ 收件人**」，并删掉会把上一行 mid 当示例的 `<reply:…>`
  —— 旧示例会把「引用下一条」写进模型脑子。
- `chat._need_reply` 的 `to_qq` 同样按 @ > 名字 > 引用取值；审核后把当前段的行
  重新同步（⭐ / →X），避免「审核前是 A、审核后还按 A 回」。

### 1.3 验证

- 28 条纯逻辑断言（本地）+ `scripts/replay_quote_scenarios.py` 四个场景回放：
  - S1 引用他人 + @ → 收件人=她，回复把话题拉过来；
  - S2 引用他人 + 喊名字 → 收件人=她；
  - S3 引用她 + 附和别人 → 收件人=被附和的人，沉默；
  - S4 引用她 + 问时间 → eco 审核把她改成「面向群里」，回复让给阿明。

### 1.4 媒体任务唤醒 / 识图回复默认引用原消息

用户：「多媒体相关任务处理完唤醒后，回复并没有引用；消息刷远了大家不明白她回的是什么。」

- **唤醒轮**：`_media_wake` 的段是空的，原来只有「唯一一条在叫她的消息」和
  「图片占位」两种兜底，都命中不了 → 模型没写 `<reply:…>` 就不引用。
  现在唤醒轮直接引用任务里的 `mid`；语音复读的成品已经引用过原消息（`sent=True`），
  补话不再挂第二个引用。
- **识图旧链路**：图可能被后面的文字挤出段尾，`ev` 变成文字行 → 也丢引用。
  `vision_agent` 入队时在事件上记 `_vision_mid`，回复一律引用那张图/视频。
- **长回复**：媒体唤醒 / 识图回复不切合并转发 —— 卡片只能写「回复 @名字」，
  真正的引用段会丢；这两类改为整段直发并带引用。
- **不接自己的媒体**：被引用的消息如果是她自己发的图 / 语音 / 视频 / 卡片
  （发送者 QQ 落在 `identity` 的登录号里），媒体入口直接跳过，交回正常对话；
  不再出现「复读自己的翻唱语音」「识自己发的图」。`sim_media_flow.py` 有语音、卡片两条断言。
- **验证**：`scripts/probe_wake_quote.py`（LLM 打桩、假 Bot、离线）三个断言：
  识图引用 4800、唤醒引用 4900、复读补话不重复引用，且长文都不走转发。

### 1.5 引用音乐卡片点歌（QQ音乐 / 酷狗）

用户：「有人转发一个卡片链接，我引用这个卡片让她唱，她拉过去后下载走翻唱流程。」

- 新增 `services/music_links.py`：卡片链接 → 平台 → 免费直链。
  - 网易云：沿用 `song_cover` 既有解析（含 `163cn.tv` 短链），原链接直接交翻唱。
  - 酷狗：从 `#hash=` / mixsong 页面抠 FileHash，`m.kugou.com/app/i/getSongInfo.php`
    拿 `url`（免费歌实测可免登录）；失败再用 `wwwapi.kugou.com` + 现场生成的
    设备 cookie（不是登录 cookie）。
  - QQ音乐：`musicu.fcg` 取 songmid 详情 + vkey。**2026-11 实测整平台要登录态**
    （免费歌 purl 也返回空）。拿不到直链时用卡片里的歌名 + 歌手
    （详情接口仍免登录）改搜网易云，走原翻唱链路，不让卡片白接。
- `run_cover` / `process_cover_task` 新增 `direct_url / direct_title / direct_singer`
  旁路：有直链就不再搜网易云；下载加 UA、跟随 302，非 200 诚实报错。
- 触发：引用/发送音乐卡片且这句在点唱（`_asks_sing`），在
  `_media_defer_ingress` 前置拦截；ack 引用原卡片，后台跑翻唱；
  普通提问（「这是什么歌」）仍走卡片摘要。
- 去重：**不能拿直链当 key** —— 酷狗直链每次解析都带新签名，同一张卡片连点两次
  会各跑一遍。改成解析前先按「群 + 卡片 URL」占坑，解析完再按
  `_norm_song`（去《》/空格/标点，砍「歌名 - 歌手」的歌手尾巴）做
  「群 + 歌名」查重，且与 `sing` 工具共用同一张 `_SING_RECENT`：
  工具点歌 ↔ 卡片点歌互相拦得住，15 分钟内同一首只跑一次。
- 完成话术：不再固定「哼，唱完了」「要听整首吗」。成品发完后
  `chat.song_wake` 入一轮唤醒，告诉模型「《X》已唱好、完整版在不在手里」，
  由模型按对方点歌时的语气决定怎么回、要不要主动问整首；
  用户回「要整首」仍由 `PENDING_FULL` 直接发文件，发完也走同一条唤醒。
  模型沉默时用兜底短句（`fallback`），不会让成品孤零零。
  接线不走反向 import：`chat` 通过 `media_tasks.set_song_waker` 注册 `song_wake`，
  `song_cover` 只调 `media_tasks.song_done`；`media_skills` 的识图/变声/裁剪
  改成 provider 注册表，由 `vision_agent`、`song_cover` 导入时注册，
  `services → plugins` 依赖闸门保持绿。
- 验证：`scripts/probe_music_links.py` 离线 11 条断言通过；
  实测酷狗免费歌（儿歌 / 纯音乐）可拿到直链，QQ 免费歌 vkey 为空 → 按网易云兜底；
  `scripts/sim_media_flow.py` 增加「歌名归一查重」与「完成唤醒入队」断言。

---

## 2. 人物事实：谁是谁

### 2.1 问题

「老大是谁」「把小明 @ 出来」以前答「不知道」，但 QQ 号 / 昵称直接问又是对的。
根因：`person_facts.candidate()` 有一条 `len(text) > 120 → 放弃`，而群聊流水线
传进来的是整段 `segments.format`（表头 + 多行），所以群聊里这一步**从来没触发过**。

### 2.2 设计

- 从段落行格式里抽「真正的问题正文」，而不是拿整段长度做门槛：
  `[n] ⭐#mid 名字(uid) →你：正文`、`· #mid 名字：正文` 两种行都认。
- 纯数字的名字按 QQ 号处理；昵称做不可见字符归一化
  （U+200B–200F / U+202A–202E / U+2066–2069 / U+FEFF、空格、`.`/`。`/`·`）；
  带空格的昵称允许「唯一后缀」回退匹配。
- 自动引用同时修了两个坑：
  - 不再用 `ev.is_tome()` 判断（NapCat 在 @ 别人 / 引用她时也会置真）；
  - 只有「这一段里恰好一条被叫，且它就是最后一行」才自动引用；
    多条被叫时不猜，交给模型显式引用。
- 模型写「第 n 行」时，n 按 `segments.shown()`（模型真正看得到的行）映射回 mid，
  不再用完整 `_seg_records`（截断时会整体偏 N）。

### 2.3 验证

- 同一套 24 题档案问答（8 称呼 / 8 QQ / 8 昵称）：修复前 3/24，修复后 **24/24**。
- 回放：单条 @ 短问题 → 自动引用自己的 mid；同段两条 @ 问题 → 不自动引用。

---

## 3. 工具 RAG + 自工具协议 + 唤醒

### 3.1 工具语料独立

用户要求「工具做 RAG，和现有语料分开构建」。于是新增 `services/tool_index.py`：

- **建**：只索引工具文档（描述 + 别名 + 触发词），按 `TOOLS_SPEC` 指纹懒建，
  注册表变了才重建；常驻内存、不落盘、不读任何用户内容。
- **查**：别名 ×3、触发词 ×2、描述二元组 ×1，再乘全库 IDF。
  IDF 在**全部工具**上算，不受本轮可用性过滤影响，保证同一句话名次稳定。
- **降级**：索引/打分异常 → 退回纯词面序，检索挂了不影响聊天。
- 调用方 `llm.tools_for` 继续负责 scope / 群聊黑名单 / 可用性过滤；
  `send`、`stay_silent` 这类协议工具永远保留；其余按 `RET_TOOLS_TOP`（默认 6）取 top。
- 每轮记一条 `diag tools` 事件（候选数、挂载数、检索词、top3 分数），
  用于回答「为什么这次没挂某个工具」。

### 3.2 自工具协议

她可以自己写工具（`plugins/self_tools`），本轮补了三条约束：

- 写工具时**必须带 `keywords`（触发词）**，和说明一起存进 `.meta.json`；
  注册时写进 spec 的 `_keywords`，跟内置工具一起进工具 RAG
  —— 她自己造的工具也要能被动态检索到。
- 写之前拿 name + description 去现有工具里查重：命中度 ≥ `SELF_TOOL_DUP_SCORE`
  （默认 6）就**拒写并点名该用哪个现有工具**，避免重复造轮子。
- 写工具 / 跑工具仍只允许私聊；`SELF_TOOL_GUARD` 可关。

### 3.3 工具唤醒（wake）

参考 Qoder 的「工具回灌再叫模型」：工具 handler 在 `TOOL_CTX["wake_text"]`
留一句「下一步做什么」，模型停在文字上不继续时，系统把这句话回灌再跑一轮，
让一件事有头有尾。

- `WAKE_MAX`（默认 3）限制唤醒轮数，0 = 关；
- 与 `MAX_TOOL_TURNS`（默认 6）共用同一轮预算，不会无限续；
- 只由工具自己声明唤醒，正文链路不猜。

### 3.4 工具组补充（toolkit）

`plugins/toolkit` 新增三个不引重依赖的工具：

- `doc_read`：本地 `data/` 或 http(s) 链接；txt/md/csv/json/log/html 用 stdlib，
  docx 用 zipfile 读 `word/document.xml`，pdf 有 pypdf 就用、没有就自带
  FlateDecode + Tj/TJ 提取；扫描件 / 坏文件直接说实话。
- `code_analyze`：Python 走 `ast`（结构 / 危险调用 / 可读性），别的语言走文本启发式；
  只做静态分析，绝不执行用户代码。
- `calc`：AST 白名单求值，只放数字、四则、幂、开方、对数、三角、阶乘、gcd。

### 3.5 验证

`scripts/probe_toolkit.py`、`probe_wake.py`、`probe_dynamic_tools.py` 全部通过；
线上日志可见 `[TOOLS] 挂 N/M 个（top6，src=…）` 与唤醒记录。

---

## 4. 记忆区 / 好感区：两套检索，一套清洗

### 4.1 为什么要分

记忆是「发生过什么」，好感 / 档案是「这个人是谁、我和他什么关系」。
语料、时间尺度、过滤条件都不同，混在一个 BM25 里会互相稀释。

### 4.2 记忆区（`services/memdb.py` + `services/rag_labels.py`）

- 时间标签：新增 `daypart`（凌晨 / 早上 / … / 深夜），`backfill_daypart()` 幂等回填。
- 结构化过滤：`recall_planned(ts_range=…, valence_min=…, valence_max=…)`
  直接进 WHERE，不再先取 top 再在 Python 里砍。
- 标签 / 近义词扩展：`rag_labels` 内置 6 个情绪簇；「高兴」能扩到「开心」；
  FTS 词项与标签重合度都参与排序，但 **bm 覆盖率仍只按原句算**，
  避免扩展词把「其实没命中」伪装成命中。
- 清洗：`clean_hits` 按时间窗、情绪阈值、心情方向、对某人的好感动线过滤。
- `memory_v2.recall` 从 query 自动推断时间窗与情绪阈值；两个后端都接 affinity 过滤。
- 记忆目录 `recall_catalog` 也改走 WHERE（时间 + 关键词），目录负责概括、
  详细内容负责检索。

### 4.3 好感 / 档案区（`services/profile_zone.py`）

- 独立于记忆的索引：自己的 IDF，语料是 `data/profiles/*_profile.json` 与 `_bond.json`。
- 指纹包含 bond 的 mtime / size，档案更新会自动重建。
- 两层接口：`catalog`（谁、关系、一句话印象）与 `detail`（详细内容），
  `search` 支持 affinity / gid 过滤。
- 主人专用 `profile_search` 工具（群聊 / 私聊都注册），并在 `tool_index`
  配了别名与触发词（档案 / 好感 / 关系 / 印象 / 谁喜欢）。

### 4.4 验证

- `scripts/probe_zones.py`：本地 13/13、离线容器 14/14；
  「昨天」只回昨天、「开心的事」valence 全 ≥ 0.2、「高兴」能扩到开心、
  群 111 的好感动线、23:00 → 深夜、目录 / 详细 / 搜索、`profile_search` 排进 top2。
- 线上只读抽查：时间窗、情绪阈值、目录 / 详细、owner 门禁均正常；
  `daypart` 回填 11,635 条。

---

## 5. 段压缩前情背景（brief）

### 5.1 背景与约束

上下文 8 句太短时，BM25 题面自然很薄。做法不是把整段历史塞进检索词
（2026-11-24 已证明会稀释），而是：

> 每段处理完，存一句压缩 brief；它**只作为第二路检索的种子**，
> 结果只当「旧背景」——**不主动提，对方提起再接**。
> —— 用户 2026-11-30 的明确约束

### 5.2 实现

- `segments.add_processed(..., brief=…)`：brief ≤ 240 字，
  由「流水线已有的总结 + 她这条回复的前 50 字」拼成，**不新增模型调用**。
- `reply_pipeline`：主路「真正命中」少于 `BG_TRIGGER=2` 时，
  用上一段 brief 再召回一次，最多补 `BG_HITS=2` 条，去重后标 `bg=True`。
- `memdb` 结果新增 `matched / fallback`：只有 `bm > 0` 或标签重合才算真命中；
  「最近记忆兜底」和「说话人匹配」都不算 —— 否则主路永远看起来有 4 条，
  背景一路永远不触发（集成探针踩到过）。
- prompt 里每条 bg 标「（旧背景：对方没提就别主动说）」，
  块头再写一句「**不要主动提起这些旧事**；对方提起再接」。
- brief 本身**不进 prompt**，只做检索词。

### 5.3 验证

- `scripts/probe_brief.py`（断网容器）：短题面 0 真命中 → brief 捞回 20 天前的旧事
  → prompt 出现旧背景标注与「不要主动提」，5/5 通过，约 0.3s。
- 线上 `recall` 已带 `matched / fallback`，重启后无 Traceback。

---

## 6. 实测：整份输入有多大

只读统计线上 `data/llm_trace`（每次调用的完整 messages）与 `data/diag`
（含工具 schema），最近 120 轮（群 73 / 私 47）：

| | 中位 | 均值 | p95 | 最大 |
|---|---:|---:|---:|---:|
| 群聊 | 10,847 字 | 11,119 | 12,548 | 13,876 |
| 私聊 | ~8,900 字 | 8,992 | ~9,100 | — |

群聊构成（含工具 schema，按总输入占比）：

| 块 | 每轮字数 | 占比 |
|---|---:|---:|
| 固定规矩 00–12 | 2,815 | 25.3% |
| 工具 schema | 2,504 | 22.5% |
| 群聊现场 8 句 | 1,538 | 13.8% |
| user 本条（媒体轮 1.7k，文字轮 ~0.8k） | 1,324 | 11.9% |
| 人格卡 | 917 | 8.2% |
| 流水线动态块（约一半轮次有） | 345 | 3.1% |
| 滚动总结 / 交接 | 339 | 3.1% |
| 裸「历史对话」 | 295 | 2.7% |
| 人称 / 收件人 | 236 | 2.1% |
| 风格 / 人物卡 / 好感底色 / 时间 | ~190 | 1.7% |

结论：**固定成本（规矩 + 人格 + 工具 schema）约占 56%**；
动态取数很轻（有流水线时中位 ~850 字，约 8%）。
真要压体积，优先级是：工具 schema 按需挂 → 规矩固定区 → 8 句现场。

---

## 7. 配置与脚本

- 新增 / 生效参数（`core/tuning.py`，`.env` 可覆盖）：
  - `WAKE_MAX=3`（唤醒轮数上限，0 关）
  - `RET_TOOLS_TOP=6`（每轮最多挂几个工具）
  - `SELF_TOOL_DUP_SCORE=6.0`、`SELF_TOOL_GUARD`（查重）
- 新增脚本：
  - 验收：`probe_zones.py`、`probe_brief.py`、`probe_toolkit.py`、
    `probe_wake.py`、`probe_dynamic_tools.py`、`probe_wake_quote.py`、
    `probe_music_links.py`
  - 回放：`replay_quote_scenarios.py`、`replay_profile_quiz.py`
  - 运维：`backfill_self_tools_keywords.py`
- 没有新增必填 `.env` 项；默认值即可跑。

---

## 8. 未完成 / 下一批

- 媒体任务账本（`services/media_tasks.py`、`services/media_skills.py`）只完成本地合入，
  线上尚未部署；启动日志里的 `[MEDIA] 唤醒回调注册失败` 属于这一项，不是回归。
- `profile_zone.detail()` 对完全不存在的纯数字目标会合成一张空档案（显示「陌生」），
  不会写文件；属于已知小瑕疵。
- `WAKE_MAX=3` 先按默认跑，观察真实日志后再决定是否调整。
