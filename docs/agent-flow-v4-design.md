# Agent Flow v4 设计：原逻辑 + Qoder 契约

> 状态：设计稿，待确认后实施。  
> 目标：保留现有 8 段流水线和心情/好感因果链，把内层“拼 prompt + 调模型”升级成 `ReplySession` 化的 agent 流程。  
> 代码备份：`backups/20261204_pre_agentflow_code.tar.gz`。

---

## 0. 结论

```text
外层：保留原来的 8 段流水线
中层：一次回复 = 一个 ReplySession
内层：ContextBuilder / RetrievalRouter / ToolRegistry / Subagent
状态层：THINK → mood_judge → 心情/好感/记忆，唯一链路不变
```

不推翻原设计，只把“取数、决策、工具、子 agent、结果回填”流程化。

---

## 1. 原逻辑必须保留

### 1.1 八段流水线

```text
① 接入
② 收发件人 Address
③ 该不该回
④ 会话队列 / 分段
⑤ 路由取数
⑥ 状态卡 + 生成
⑦ 输出解析
⑧ 判读 + 写回
```

### 1.2 唯一因果链

```text
Address（谁对谁说）
  → 她的 [[THINK]]
  → mood_judge
  → impact / anchor_level
  → mood.observe → dv
  → 好感 / 记忆 / 群心情
```

工具、RAG、子 agent 都不能直接改心情。

### 1.3 取数分脑

```text
角色脑：近 30 天，本地 sqlite，毫秒级
档案库：30 天以前，本地 sqlite
图书馆：外部语料，node RAG
风格库：她自己的回复语料 / 对方说话样本
梗百科：本地词库，零模型
```

### 1.4 外层硬闸门

```text
白名单 / 睡眠 / 安静 / 配额 / 防抖 / 去重 / 已回
```

这些是安全与成本闸门，不交给 LLM。

---

## 2. 从 Qoder 借什么

| Qoder | 本设计 |
|---|---|
| Session | `ReplySession`，一次回复一个 |
| Query | 当前段 |
| system prompt | persona + protocol + session env |
| tools 白名单 | `ToolRegistry`，按 lane 和权限 |
| tool_use / tool_result | `ToolCall` / `ToolResult` |
| subagent | node Qwen 7B 的 `AgentTask` / `AgentResult` |
| context compaction | `ContextSlice` + `ObservationStore` |
| artifacts | 原始结果进 artifact，prompt 只留 id |
| session snapshot | `ReplySession.open` 时冻结 prefix / tools |

不照抄具体 prompt，只借调用契约。

---

## 3. 总体架构

```mermaid
flowchart TB
    subgraph IN[接入层]
        A[QQ 事件] --> B[Address]
        B --> C[should_reply / 队列 / 分段]
    end

    subgraph CTX[上下文层]
        C --> D[ReplySession.open]
        D --> E[Context Builders]
        E --> F[RetrievalRouter]
        F --> G[ContextBundle]
    end

    subgraph ACT[行动层]
        G --> H[Main Agent + ToolRegistry]
        H --> I[ToolResult / AgentResult]
        I --> J[ObservationStore]
        J --> H
    end

    subgraph OUT[输出层]
        H --> K[parse_reply]
        K --> L[气泡 / 引用 / 表情 / 语音]
        L --> M[send]
    end

    subgraph POST[状态层]
        M --> N[THINK]
        N --> O[mood_judge]
        O --> P[affinity / memory / conv_state]
        P --> D
    end
```

---

## 4. 一条消息的完整 pipeline

| 阶段 | 原阶段 | 做什么 | 决策者 |
|---|---|---|---|
| 0 接入 | ① | 收消息、媒体、引用 | 代码 |
| 1 Address | ② | 谁对谁说、⭐、线程 | 代码 + 置信度 |
| 2 准入 | ③④ | 白名单/睡眠/安静/防抖/分段 | 代码 |
| 3 Session open | 新增 | 冻结 prefix、tools、预算 | 代码 |
| 4 Context | ⑤ | state/profile/memory/style/meme/scene | Context Builder |
| 5 Plan | 新增 | 要不要查、怎么回 | LLM |
| 6 Act | ⑥ | 工具/子 agent/检索 | LLM + 代码护栏 |
| 7 Final | ⑥ | 最终文本 | 主 LLM |
| 8 Output | ⑦ | 解析、气泡、引用、发送 | 代码 |
| 9 Post | ⑧ | THINK → 判读 → 状态 | DeepSeek + 代码 |
| 10 Close | 新增 | 写 ReplyOutcome，丢原始流水 | 代码 |

---

## 5. ReplySession

### 5.1 结构

```python
@dataclass
class ReplySession:
    id: str
    key: str
    segment: list
    address: dict
    target: dict
    state_snapshot: dict
    context_bundle: dict
    messages: list
    plan: dict
    tool_rounds: int
    artifacts: dict
    outcome: dict | None
```

### 5.2 生命周期

```text
OPEN
  → CONTEXT
  → PLAN
  → ACT / OBSERVE
  → FINAL
  → CLOSED
```

失败/取消：

```text
CANCELLED  新 @ 插队 / 用户撤回
FAILED     工具超时 → 用已有信息收尾
```

### 5.3 关闭时只留摘要

```json
{
  "target": {"qq": "...", "name": "..."},
  "intent": "ask",
  "tools_used": ["tarot_draw"],
  "evidence": ["mem:456"],
  "style_used": "S2",
  "meme_used": "补天",
  "final_text": "...",
  "think": "...",
  "cost": {"ms": 3200, "tokens": 1800}
}
```

原始 `tool_call` / `tool_result` 不进入下一轮。

---

## 6. 四类统一契约

### 6.1 ContextSlice

Context Builder 返回：

```json
{
  "key": "style",
  "priority": 60,
  "text": "▍语气候选\n· [S1] ...",
  "evidence": ["style:123"],
  "confidence": 0.8
}
```

组装器按 `priority` 排序、按 `key` 去重、按预算裁剪。

### 6.2 ToolResult

```json
{
  "status": "ok",
  "summary": "逆位愚者，给余念安",
  "data": {"card": "愚者", "position": "逆位"},
  "artifact_id": "a13",
  "evidence": []
}
```

### 6.3 AgentResult

```json
{
  "agent": "intent",
  "version": "v3",
  "status": "ok",
  "summary": "最后一句在叫鱼宝，想抽塔罗",
  "data": {"need_reply": "yes", "kind": "ask"},
  "confidence": 0.82,
  "cost": {"ms": 840, "tokens": 210}
}
```

### 6.4 StatePatch

```json
{
  "mood": {"word": "被逗笑", "impact": 1, "anchor_level": 1},
  "affinity_delta": 0.004,
  "conv_state": {"pending": ["答应帮老大抽塔罗"]},
  "memory_patch": {"turn_id": "t_001", "salience": 0.3}
}
```

---

## 7. Context Builders

### 7.1 默认注入

```text
state       心情 / 好感 / 关系温度
profile     当前目标人物卡
history     最近 8~12 条
scene       群气氛 / 意图
style       语气候选
meme        梗百科命中
```

### 7.2 按需注入

```text
memory      近 30 天记忆
archive     30 天以前旧事
library     外部语料
web         最新事实
media       视频/图片背景
```

### 7.3 原则

```text
每块只回答一个问题
同一事实只出现一次
空块整块不出现
不写“暂无 / 没查到”
```

---

## 8. RetrievalRouter

### 8.1 目标

把现在分散的检索收成一个入口：

```text
prompt_builder.recall_hits
reply_pipeline._mem_stage / _lib_stage / _arc_stage
llm._fulfill_requests 的 [[MEMORY]] / [[LIBRARY]] / [[ARCHIVE]]
agent_client.recall
```

### 8.2 分层

```text
L0 结构化：profile / mood / scene / memewiki
L1 近期记忆：memory_recent
L2 旧档案：archive
L3 外部图书馆：library
L4 现查：web
```

升级顺序：

```text
memory_recent
  → 不够 → archive
  → 还不够且是外部知识 → library
  → 需要最新事实 → web
```

### 8.3 决策方式

不再用“场景 → 分数”的硬表。  
检索决策由 LLM 通过工具调用完成：

```text
主模型看到 memory_search / profile_search / archive_search /
library_search / web_search / style_search / meme_lookup
→ 自己决定要不要调、调哪个
```

代码只保留护栏：

```text
allowed_tools
max_retrieval_calls
timeout_ms
scope
privacy
budget
```

场景表只放离线评估脚本，不进线上。

### 8.4 结果格式

```json
{
  "source": "memory_recent",
  "status": "ok",
  "query": "塔罗 抽牌",
  "hits": [
    {"id": "m456", "summary": "...", "ago": "11-20", "score": 0.82}
  ],
  "confidence": 0.8,
  "cost_ms": 120
}
```

主对话只看到摘要和 evidence id。

---

## 9. ToolRegistry

### 9.1 四条 lane

```text
action     塔罗、唱歌、画图、戳一戳、改名片
knowledge  memory/profile/archive/library/web/style/meme
media      video_understand / video_gen / tts / rvc
protocol   send / stay_silent
```

### 9.2 工具元数据

```json
{
  "name": "memory_search",
  "lane": "knowledge",
  "side_effect": false,
  "timeout_ms": 1500,
  "description": "用户问上次/记得/那个时使用"
}
```

### 9.3 调用

```text
tool_search(query) → 工具 spec
tool_call(name, args) → ToolResult
```

工具结果先过 `observation.compress`，再作为 `tool` 消息回填。

---

## 10. Node 子 agent

### 10.1 放 node Qwen 7B 的任务

```text
intent                 读气氛 + 判意图
summarize              事实摘要 + 检索词
observation_compress   工具结果压 3 行
conv_state             5 类状态压缩
```

### 10.2 继续用大模型的任务

```text
main_reply             人格 + 工具循环 + 最终回复
mood_judge             THINK → 心情/好感
```

### 10.3 输入 / 输出

```json
{
  "task_id": "t_001",
  "type": "intent.classify",
  "goal": "判断最后一句是否需要回复",
  "context": {},
  "schema": {},
  "constraints": {"no_persona": true, "no_tools": true},
  "budget": {"timeout_ms": 2500, "max_tokens": 300}
}
```

```json
{
  "task_id": "t_001",
  "agent": "intent",
  "version": "v3",
  "status": "ok",
  "summary": "...",
  "data": {},
  "evidence": [],
  "confidence": 0.82,
  "cost": {"ms": 840, "tokens": 210}
}
```

---

## 11. 风格 RAG：检索归检索，选择归 LLM

### 11.1 现状

```text
style_packs._ranked   按 scene / persona / gid / quality / 向量打分
style_packs.menu      取 2 条性格 + 2 条梗 + 1 条语义
style_packs.polish    按 mood / scene 硬选 desired 风格
```

问题：

```text
· 选哪种风格是代码规则，不是模型判断
· mood 在 menu 里没真正参与
· polish 的 desired 元组是硬编码
· 候选给了，但没有“为什么选它”的记录
```

### 11.2 新分工

```text
检索：统计 + 向量 + 质量 + 场景，只负责“找候选”
选择：主 LLM 结合人设 / 心情 / 好感 / 场景，自己选
安全：人格白名单、长度、禁用词，代码兜底
```

### 11.3 候选格式

```json
{
  "id": "S1",
  "text": "别难过啦，我在呢",
  "style": "温柔",
  "tone": "软",
  "scene": "安慰",
  "source": "style_packs",
  "quality": 0.82,
  "why": "温柔池，最近用过"
}
```

主 prompt 只显示：

```text
▍语气候选（候选，不是命令）
· [S1] 温柔/软｜别难过啦，我在呢
· [S2] 傲娇/冲｜谁要管你啊
· [S3] 梗/阴阳｜这波属于是
（选一个最贴的，改成自己的话；都不贴就按自己的说）
```

### 11.4 策略提示

```text
· 先看人设底色、当前心情、对他的好感、场景。
· 选一个最贴的，改成自己的话；不要照抄。
· 安慰 / 正经 / 道歉时，别选梗 / 阴阳。
· 现在烦 / 被冒犯时，可以更冲，但别骂人、别攻击家人。
· 都不贴就按自己的话说。
```

这不是硬规则，是给模型的策略提示。

### 11.5 心情 / 好感怎么参与

```text
mood       影响“现在更想软还是更想冲”
affinity   影响“对这个人能多随意 / 多亲近”
scene      影响“这是安慰、接梗、吐槽还是正经”
```

但不再：

```text
if scene == "安慰": 只给温柔
if mood < -0.15: 只给毒舌
```

候选可以有偏向，但最终由 LLM 选。

### 11.6 选择记录

主模型可以输出隐藏标记：

```text
[[STYLE|S2]]
```

解析时剥掉，只用于日志：

```json
{
  "candidates": ["S1", "S2", "S3"],
  "chosen": "S2",
  "final_text": "...",
  "mood_delta": 0.02,
  "next_user_reaction": "笑了"
}
```

没有标记时，用后置分类器推断，不阻塞回复。

### 11.7 学习闭环

```text
候选 → LLM 选 → 回复 → 用户反应 / 心情变化 → 日志
  → 离线评估哪种选择更好
  → 调整检索权重 / few-shot
  → 后续可用日志微调 Qwen 7B 风格选择器
```

先不做微调，先用日志和 few-shot 让模型学会。

---

## 12. 梗百科：知识归知识，用不用归 LLM

### 12.1 现状

```text
memewiki.scan   关键词/别名/前缀/包含匹配
memewiki.render 命中就注入“先接梗、别科普”
```

问题：

```text
· 命中后默认“要接梗”，但有些场景不该接
· 没有“用 / 解释 / 忽略”的显式决策
· 梗百科和风格梗池容易混
```

### 12.2 新分工

```text
memewiki       知识：这个梗是什么、怎么接
style_packs    风格：她以前怎么接梗
主 LLM         决策：接住 / 解释 / 忽略
```

### 12.3 注入格式

```text
▍梗百科（知识，不是命令）
· 「补天」｜标签：...
  怎么接：...
  含义：...
（对方只是玩梗就接住，别科普；明确问出处才解释）
```

### 12.4 策略提示

```text
· 对方只是玩梗：接住，别科普。
· 明确问“什么梗/出处”：解释一两句。
· 不确定 / 没查到：按字面理解，别编。
· 安慰 / 正经场景：别硬接梗。
```

### 12.5 决策记录

```text
[[MEME|补天|use]]
[[MEME|补天|explain]]
[[MEME|补天|ignore]]
```

解析时剥掉，只用于日志和后续学习。

### 12.6 学习闭环

```text
命中 → LLM 决策 → 回复 → 用户反应
  → 统计“接住 / 解释 / 忽略”哪种更合适
  → 调整 memewiki 使用权重和 few-shot
```

---

## 13. 主 prompt 排版

```python
messages = [
    system PERSONA,          # 稳定
    system PROTOCOL,         # 稳定
    system SESSION_ENV,      # 群号/权限/工具策略
    system STATE,            # 心情/好感
    system HISTORY,          # 最近 8~12 条
    system SCENE,            # 气氛/意图
    system TARGET,           # 我在跟谁说话
    system CONTEXT_BUNDLE,   # memory/style/meme/profile
    system PLAN,             # 准备怎么回
    system RULES,            # 引用/长度/已回
    user CURRENT,            # 唯一 user
]
tools = STABLE_TOOL_SCHEMAS
```

工具轮只追加：

```text
assistant tool_call
tool result
assistant final
```

不重新拼 prompt。

---

## 14. 状态反馈闭环

```text
主回复
  → THINK
  → mood_judge
  → impact / anchor_level
  → mood.observe
  → affinity / memory / conv_state
  → 下一轮 Context Builders
```

风格 / 梗的选择日志也进这个闭环：

```text
style_used / meme_used
  → 与下一轮用户反应、mood_delta 关联
  → 离线评估
```

---

## 15. 迁移原则

```text
· 旧链路必须可回滚：PROMPT_V3 / RUNTIME_MODE=nonebot 都是开关
· 先加新层，再切调用；不要先删旧代码
· 每一步都能单独验收，不要求一次改完
· 唯一实施顺序以 §22 为准（本节不再维护第二份 P 列表）
```

---

## 16. 验收

```text
连续 3 轮 prefix hash 不变
同一事实不在两个块出现
tool 结果 role=tool
检索次数下降，但使用率上升
风格候选有 chosen 记录
梗百科有 use/explain/ignore 记录
mood/affinity 行为不变
输出气泡/引用/表情不变
p95 不高于现在
```

---

## 17. 开放问题

1. `[[STYLE]]` / `[[MEME]]` 隐藏标记是否默认开启，还是只做日志推断？
2. 风格候选数量：3 条够不够，是否需要按场景动态 2~5 条？
3. 梗百科命中后，是否允许模型主动 `meme_lookup` 深查？
4. 风格选择日志是否进入 memory，还是只进 metrics？
5. Qwen 7B 先接 intent/summarize/compress 三个，还是先只接 intent？

---

## 18. 接入适配层：不绑 NoneBot / NapCat

### 18.1 目标

核心流程只认 `ChatEvent` / `OutgoingMessage`，不认 NoneBot 的 `Event` / `Bot`。

```text
QQ / NapCat / OneBot11  → OneBot11Adapter
SnowLuma / 其他聊天软件 → OneBot11Adapter（SnowLuma 兼容 OneBot v11）/ CustomHTTPAdapter
自定义 HTTP / WebSocket  → HTTPAdapter
                ↓
          ChatEvent Bus
                ↓
          Agent Flow Core
                ↓
          OutgoingMessage
                ↓
          Adapter.send()
```

### 18.2 架构图

```mermaid
flowchart LR
    QQ[QQ / NapCat] --> A1[OneBot11Adapter]
    SL[SnowLuma] --> A1
    XX[其他平台] --> A3[CustomHTTPAdapter]
    A1 --> BUS[ChatEvent Bus]
    A2 --> BUS
    A3 --> BUS
    BUS --> CORE[Agent Flow Core]
    CORE --> OUT[OutgoingMessage]
    OUT --> A1
    OUT --> A2
    OUT --> A3
```

### 18.3 ChatEvent

```python
@dataclass
class ChatEvent:
    platform: str          # qq / snowluma / discord / ...
    adapter: str           # onebot11 / snowluma / custom
    event_id: str
    session_id: str        # group_123 / private_456 / snowluma:group:123
    chat_type: str         # group / private
    message_id: str
    sender_id: str
    sender_name: str
    text: str
    segments: list[dict]
    reply_to: str
    at_ids: list[str]
    timestamp: float
    raw: Any
```

### 18.4 会话 id 兼容

```text
QQ 群      group_<id>          保持旧格式，mood/memory 现有 key 不变
QQ 私聊    private_<id>        保持旧格式
其他平台   <platform>:<chat_type>:<native_id>
```

由 `normalize_session_id()` / `split_session_id()` 统一。

### 18.5 Adapter 能力协商

```python
@dataclass
class AdapterCapabilities:
    text: bool = True
    image: bool = True
    voice: bool = False
    sticker: bool = False
    quote: bool = True
    at: bool = True
    history: bool = False
    member_name: bool = False
    media_download: bool = False
```

核心按能力降级：

```text
不支持引用 → 正文里写“回某某”
不支持表情 → 降级成文字/图片
不支持语音 → 降级成文字
不支持历史 → 用本地 dialogue_log
```

### 18.6 出站统一结构

```json
{
  "session_id": "group_100000016",
  "segments": [
    {"type": "reply", "data": {"message_id": "123"}},
    {"type": "at", "data": {"qq": "100000009"}},
    {"type": "text", "data": {"text": "在呢"}}
  ],
  "reply_to": "123",
  "metadata": {}
}
```

### 18.7 配置

```env
CHAT_ADAPTER=onebot11
CHAT_ADAPTERS=onebot11,custom_http
# SnowLuma 兼容 OneBot v11，仍然用 onebot11
```

一个进程可以注册多个 adapter；核心按 `session_id` 前缀或 `platform` 路由。

### 18.8 运行模式：NoneBot 仍然是默认

“核心去 NoneBot 依赖”是**可选能力**，不是强制迁移。

```env
RUNTIME_MODE=nonebot    # 默认，现有部署；plugins/chat 照常工作
RUNTIME_MODE=portable   # 新 core，不依赖 NoneBot；走 CustomHTTPAdapter
```

两种模式：

| 模式 | 入口 | 说明 |
|---|---|---|
| `nonebot` | `plugins/chat` + `NoneBotBridge` | 我们线上继续用；不改现有行为 |
| `portable` | 新 core + `CustomHTTPAdapter` | 给不想装 NoneBot 的用户 |

`NoneBotBridge` 只做三件事：

```text
NoneBot Event -> ChatEvent
OutgoingMessage -> 中立 segments
ToolContext -> 旧 llm.TOOL_CTX
```

不删除 `plugins/chat`，不替换现有发送/解析/队列。  
只有 `portable` 模式才完全不 import NoneBot。

---

## 19. 工具扩展协议：自由增加，自动进动态检索

### 19.1 目标

```text
plugins/third/<name>/plugin.toml
  → 扫描
  → 校验
  → 注册 ToolManifest
  → 自动进 ToolIndex
  → tool_search 可检索
  → tool_call 可执行
```

用户加插件只需要写 manifest + handler，不改核心代码。

### 19.2 架构图

```mermaid
flowchart TB
    P[plugins/third/*/plugin.toml] --> S[ToolScanner]
    S --> V[Validator]
    V --> R[ToolRegistry]
    R --> I[ToolIndex]
    I --> G[ToolGateway]
    G --> H1[Python Handler]
    G --> H2[HTTP Tool]
    G --> H3[MCP Server]
    H1 --> O[ToolResult]
    H2 --> O
    H3 --> O
```

### 19.3 `plugin.toml` v2

```toml
[plugin]
name = "tarot"
version = "0.2.0"
description = "塔罗牌"

[[tools]]
name = "tarot_draw"
description = "抽一张塔罗牌"
lane = "action"              # action / knowledge / media / protocol
kind = "python"              # python / http / mcp
handler = "services.tarot_tool:draw"
scope = ["private", "group"]
side_effect = true
timeout_ms = 8000
permission = "safe"          # safe / confirm / owner
sandbox = false              # true=无状态工具走子进程（不能依赖 bot/event）
version = "1"

aliases = ["塔罗", "占卜", "抽牌"]
keywords = ["塔罗", "牌", "逆位", "正位"]
examples = [
  "帮我抽张塔罗",
  "今天运势怎么样",
]
when_to_use = "用户明确要抽塔罗/占卜时"
when_not_to_use = "只是问塔罗怎么玩时，不要抽"

parameters = { type = "object", properties = { qq = { type = "string" } } }
```

### 19.4 Handler 协议

```python
async def handler(args: dict, ctx: ToolContext) -> ToolResult:
    ...
```

兼容旧 handler：

```text
旧：async def handler(args) -> str
新：包装成 ToolResult(status="ok", summary=str, data={})
```

### 19.5 HTTP 工具

```toml
[[tools]]
name = "weather"
kind = "http"
endpoint = "https://example.com/tools/weather"
```

请求：

```json
{
  "tool": "weather",
  "args": {"city": "杭州"},
  "context": {"session_id": "group_123", "speaker_id": "456"}
}
```

响应：

```json
{
  "status": "ok",
  "summary": "杭州 18 度，多云",
  "data": {"temp": 18},
  "evidence": []
}
```

### 19.6 自动索引

索引字段：

```text
name + description + aliases + keywords + examples
+ when_to_use + when_not_to_use + lane
```

`tool_search` 用这些字段排序；`tool_call` 只执行 `allowed_tools` 内的工具。

### 19.7 安全

已落地：

```text
PLUGIN_TRUSTED_DIRS      bot.py 只加载显式信任的 third 目录
TOOL_AUTO_DISCOVER=0     默认不扫全量；1 仅开发机
TOOL_TRUSTED_PLUGINS      function-calling 只注册显式信任项
permission                safe 直接执行；owner 校验主人；confirm 未确认时拒绝
TOOL_HTTP_ALLOWLIST      HTTP 工具域名白名单；空 = 全拒绝
TOOL_MAX_CALLS_PER_TURN  _run_tool_calls 强制上限
```

仍未落地：

```text
安装前静态扫描：subprocess / os.system / eval / exec / 外联
返回 data 的硬截断（现在只截 summary）
插件不能直接改 mood / affinity（没有进程级隔离）
```

---

## 20. Node / Local 双栈

### 20.1 目标

同一套核心代码，`NODE_COMPUTE=0/1` 决定走本地还是 node；别人不用搬 node 逻辑。

```text
NODE_COMPUTE=1  → NodeBackend
NODE_COMPUTE=0  → LocalBackend
```

逐项开关继续保留：

```env
NODE_RAG=0
NODE_LIBRARY=0
NODE_STYLE=0
NODE_TOOL=0
NODE_DRAW=0
NODE_COVER=0
NODE_TTS=0
NODE_VIDEO=0
NODE_REFLECT=0
```

### 20.2 ComputeBackend 协议

```python
class ComputeBackend(Protocol):
    name: str
    kind: str  # node / local

    async def health(self) -> bool: ...
    async def run_agent(self, task: AgentTask) -> AgentResult: ...
    async def recall(self, query: str, **kwargs) -> dict: ...
    async def library(self, query: str, **kwargs) -> dict: ...
```

### 20.3 能力对照

| 能力 | node | 本地 |
|---|---|---|
| 检索 | `/api/agent/recall` | `local_rag` |
| 图书馆 | `/api/agent/query` | `local_rag` + `archive` |
| 风格 | node Qwen | `style_vault` / `style_packs` |
| 工具 | node tasks | 本地插件 |
| 记忆 | node | `memory_v2` / `memdb` |
| 档案 | node | `archive.db` |
| 画图 | ComfyUI | 本地 ComfyUI |
| 翻唱 | Demucs + RVC | `LOCAL_COVER_CMD` |
| 语音 | IndexTTS | edge-tts / `LOCAL_TTS_CMD` |
| 视频 | VLM | 本地抽帧 + 视觉模型 |
| 复盘 | node qwen2 | 本地 LLM provider |
| 子 agent | Qwen 2.5 7B | Ollama / vLLM；按硬件推荐 1.5B / 3B / 7B |

### 20.4 本地全栈图

```mermaid
flowchart TB
    BOT[bot] --> LLM[local-llm<br/>Ollama / vLLM<br/>1.5B / 3B / 7B + bge-m3]
    BOT --> RAG[local-rag<br/>BM25 + 可选向量]
    BOT --> MEDIA[media-worker<br/>视频 / TTS / RVC]
    BOT --> DRAW[ComfyUI]
    RAG --> DB[(memory / archive / memewiki)]
    LLM --> BOT
    MEDIA --> BOT
```

### 20.5 本地目录建议

```text
deploy/local/
  README.md                   已建：硬件推荐 + 本地全栈步骤
  .env.example                已建：本地最小配置
  docker-compose.yml          已建：Ollama 服务
  scripts/
    bootstrap.sh              已建：环境检查 + 推荐 + 下一步
    bootstrap.bat             已建：Windows 版
    doctor.sh                 已建：复用 scripts/deploy_check.py
```

服务：

```text
bot            主进程
local-llm      Ollama / vLLM，OpenAI 兼容
local-rag      可选独立进程；也可以直接在 bot 内
comfyui        可选
rvc-worker     可选
tts-worker     可选
```

### 20.6 部署形态

| 形态 | 配置 | 说明 |
|---|---|---|
| A 全云 API + 本地检索 | `NODE_COMPUTE=0` | 默认，最轻 |
| B 本地小模型 + 本地 RAG | `NODE_COMPUTE=0` + `LOCAL_LLM_URL` | 不依赖 node |
| C 算力机 node | `NODE_COMPUTE=1` + `AGENT_BASE_URL` | 现有线上 |

### 20.7 降级

```text
node 健康检查失败 → 尝试 local（local_ready 为真）
local 也失败 → 该能力降级为空/文字，不阻断回复
```

---

## 21. 目录与配置

### 21.1 新增目录

```text
services/contracts.py          统一契约（已建）
services/adapters/
  __init__.py                 已建
  base.py                     已建：AdapterRegistry / route / send
  onebot11.py                 已建：ChatEvent 归一化 + OutgoingMessage 转换
  snowluma.py                 不需要：SnowLuma 兼容 OneBot v11，直接用 OneBot11Adapter
  custom_http.py              已建：通用 HTTP 桥（任意消息软件）
  nonebot_bridge.py           已建：NoneBot 兼容桥（默认模式）
  runtime.py                  已建：RUNTIME_MODE=nonebot/portable
services/tooling/
  __init__.py                 已建
  manifest.py                 已建：plugin.toml v2 -> ToolManifest / OpenAI spec / 校验
  scanner.py                  已建：目录扫描 + sync(registry)
  registry.py                 已建：注册 / specs / search / call
  gateway.py                  已建：python / http 执行 + ToolResult 归一化
  index.py                    待建：更细的 lane/成本/权限索引
services/backends/
  __init__.py                 已建
  base.py                     已建：get_backend / get_healthy_backend
  node.py                     已建：agent_client + /api/agent/run
  local.py                    已建：local_rag + LOCAL_AGENT_URL
services/decisions.py          已建：WAITING_USER 待决请求存储
services/ask_user.py           已建：发问题 / 挂起 tool loop / 接回复 / 恢复同一轮
services/reply_session.py      已建：ReplySession / 工具循环 / WAITING_USER / close
services/context/
  __init__.py                 已建
  style.py                    已建：风格候选 ContextSlice + [[STYLE|S2]] 解析
  meme.py                     已建：梗百科 ContextSlice + [[MEME|…|use]] 解析
deploy/local/
  README.md                   已建：硬件推荐 + 本地全栈步骤
  .env.example                已建：本地最小配置
  docker-compose.yml          已建：Ollama 服务
  scripts/bootstrap.sh        已建：环境检查 + 推荐 + 下一步
```

### 21.2 新增 env

```env
# 接入
RUNTIME_MODE=nonebot
AGENT_FLOW_MODE=off       # off / shadow / on
CHAT_ADAPTER=onebot11
CHAT_ADAPTERS=onebot11,custom_http
# SnowLuma 兼容 OneBot v11，仍然用 onebot11

# 工具
TOOL_AUTO_DISCOVER=0
TOOL_TRUSTED_PLUGINS=picsearch,tarot
PLUGIN_TRUSTED_DIRS=bittorrents,girls_2d,gspanel,jinriyunshi,nonebot_plugin_rollpig_plus,petpet,picsearch,pixivrank_search,steam_judger,tarot
TOOL_HTTP_ALLOWLIST=
TOOL_MAX_CALLS_PER_TURN=6

# 本地子 agent
LOCAL_AGENT_URL=http://127.0.0.1:11434/v1
LOCAL_AGENT_MODEL=qwen2.5:3b
LOCAL_AGENT_TIMEOUT=2.5
```

---

## 22. 实施顺序（更新）

```text
P0  contracts.py                        已建
P1  OneBot11Adapter                     已建基础归一化；待接 chat 入口
P2  ToolManifest v2 + scanner + registry   已建；下一步接 ToolGateway 到旧 tools_for
P3  ComputeBackend: NodeBackend / LocalBackend   已建；待接主链路
P4  deploy/local 全套 + doctor   硬件推荐 / README / .env / Ollama compose / doctor 已建
P5  SnowLumaAdapter / CustomHTTPAdapter   SnowLuma 复用 OneBot11；CustomHTTP 已建
P6  核心可移植层（可选；默认仍 RUNTIME_MODE=nonebot）  已建 NoneBotBridge / runtime
P7  ReplySession 接入（含 WAITING_USER / ask_user）     已建；AGENT_FLOW_MODE=shadow 影子运行
P8  风格 / 梗 LLM 决策                                  已建；shadow 时只记录候选，不覆盖旧逻辑
P9  删除旧 top6 / 旧 marker / 重复块
```

---

## 23. 验收

```text
· 换一个聊天平台，只写 adapter，不改 core
· 新插件只写 plugin.toml + handler，自动可检索
· NODE_COMPUTE=0 时全套本地可跑
· NODE_COMPUTE=1 时走 node，行为不变
· node 掉线能降级到 local
· 工具结果统一 ToolResult
· 风格/梗选择有日志
```

---

## 24. 人工决策：WAITING_USER 不是新会话

### 24.1 结论

如果这一轮 pipeline 需要问用户（CodeBuddy 式确认 / 选人 / 补参数），  
**这一轮没有结束，只是进入 `WAITING_USER`，多了一次“用户决策”唤醒。**

```text
ReplySession
  OPEN
    → CONTEXT
    → PLAN
    → ACT
    → WAITING_USER
        ↑ 用户回复
    → ACT / FINAL
    → CLOSED
```

不是：

```text
结束旧会话 → 用户回复 → 开新会话
```

### 24.2 状态机

```mermaid
stateDiagram-v2
    [*] --> OPEN
    OPEN --> CONTEXT
    CONTEXT --> PLAN
    PLAN --> ACT
    ACT --> FINAL
    ACT --> WAITING_USER
    WAITING_USER --> ACT: DecisionResponse
    WAITING_USER --> CLOSED: timeout / cancel
    FINAL --> CLOSED
    CLOSED --> [*]
```

### 24.3 契约

```python
@dataclass
class DecisionRequest:
    decision_id: str
    session_id: str
    reply_session_id: str
    question: str
    kind: str              # approval / choice / input / confirm
    target_user_id: str
    options: list[DecisionOption]
    allow_free_text: bool
    default: str
    timeout_sec: float
    context_summary: str
    resume_token: str
    prompt_message_id: str
    created_at: float
```

```python
@dataclass
class DecisionResponse:
    decision_id: str
    session_id: str
    user_id: str
    selected: str
    text: str
    message_id: str
    timestamp: float
```

### 24.4 用 `ask_user` 协议工具

`ask_user` 不执行副作用，只让 ReplySession 暂停：

```json
{
  "name": "ask_user",
  "lane": "protocol",
  "kind": "protocol",
  "description": "需要用户确认/选择/补充信息时使用",
  "parameters": {
    "type": "object",
    "properties": {
      "question": {"type": "string"},
      "kind": {"type": "string"},
      "options": {"type": "array"},
      "allow_free_text": {"type": "boolean"}
    }
  }
}
```

流程：

```text
主模型 tool_call ask_user
  → Orchestrator 创建 DecisionRequest
  → 不返回 ToolResult，改为 WAITING_USER
  → Adapter 发问题
  → 用户回复 DecisionResponse
  → 作为 tool 结果回填同一轮 messages
  → 继续 ACT / FINAL
```

回填格式：

```json
{
  "role": "tool",
  "tool_call_id": "ask_1",
  "name": "ask_user",
  "content": "{\"status\":\"ok\",\"summary\":\"用户选择：允许\",\"data\":{\"selected\":\"allow\"}}"
}
```

### 24.5 各平台怎么问

| 平台 | 方式 |
|---|---|
| OneBot / NapCat | 发文字选项 `1. 允许 2. 拒绝`；等用户下一条/引用回复 |
| SnowLuma / Discord | 原生按钮 / select menu |
| 自定义 HTTP | `decision_id` + callback URL |
| 不支持交互 / portable / 直接 registry.call | **confirm 类工具直接拒绝**（`confirm_required`），不是静默降级；NoneBot 主链路由 `llm._tool_permission` 走 ask_user |

适配器协议：

```python
class InteractiveChatAdapter(Protocol):
    async def ask(self, request: DecisionRequest) -> DecisionResponse:
        ...
```

不支持 `ask` 的适配器只能走普通聊天轮；**portable 当前没有把 confirm 接到 ask_user**，
所以 `permission=confirm` 在 portable / 直接 `registry.call` 下会直接拒绝。

### 24.6 规则

```text
· WAITING_USER 不换 reply_session_id / turn_id
· 用户回复按 decision_id + session_id + user_id 匹配
· 不是这个 decision 的消息只入上下文，不消费
· 一次回复最多 3 次 WAITING_USER
· 超时用 default；没有 default 就取消并收尾
· 新 @ 插队可以取消 pending decision
· pending decision + ReplySession 快照落盘；portable 重启后可按 decision_id
  恢复同一轮；NoneBot 主链路重启后**不做完整 tool-loop 重放**，而是退化为
  新一轮，并附上「上一轮问了什么 + 用户回答」
```

### 24.7 典型场景

```text
approval  发图/发语音/危险操作前确认
choice    “回谁？” / “用哪个工具？”
input     “歌名是什么？” / “要查哪个人？”
confirm   “确定要发吗？”
```

### 24.8 和 Qoder 的对应

| Qoder | 本设计 |
|---|---|
| AskUserQuestion | `ask_user` 协议工具 |
| `requires_action` | `WAITING_USER` |
| 用户回复事件 | `DecisionResponse` |
| 恢复同一 session | 同一 `ReplySession.messages` 追加 tool 结果 |
| 权限确认 | `approval` 类型 |

---

## 25. 落地前审计：冲突与裁决

### 25.1 结论

整体流程可以落地，但有 8 个地方必须先定死，否则会边写边打架。

### 25.2 冲突表

| # | 冲突 | 裁决 |
|---|---|---|
| 1 | `ToolRegistry` 和 `llm.TOOLS_SPEC` 两套注册表 | 迁移期：`ToolRegistry` 是声明层，`llm.TOOLS_SPEC` 是运行时投影；第三方工具只走 manifest，不再手写 `register_tool` |
| 2 | Context Builder 预取 vs LLM 工具检索 | 默认只预取 state/profile/history/style/meme；memory/archive/library/web 由 LLM 工具调用；预取 memory 必须带 evidence id，后续去重 |
| 3 | 风格候选 vs `style_polish` | `style` 候选由主 LLM 选；`style_polish` 默认关闭，只有“没有 `[[STYLE]]` + 短回复 + 吐槽/接梗”才允许二次加工，不能覆盖模型选择 |
| 4 | 梗百科预注入 vs `meme_lookup` | 预注入只做“命中提示”；深查走 `meme_lookup`；不默认“命中就接梗” |
| 5 | 新 `ToolContext` vs 旧 `TOOL_CTX` | Gateway 调旧 handler 前同步 `TOOL_CTX`；新工具用 `ToolContext`，旧工具不改也能跑 |
| 6 | Node `/api/agent/run` 还没实现 | `NodeBackend` 明确返回 `endpoint_missing`；本地可用就降级；P5/P6 再补 node 端点 |
| 7 | Local `library` 到底查什么 | 本地没有外部图书馆时，`library` = `local_rag + archive`，标 `source=local`；不伪造“图书馆命中” |
| 8 | WAITING_USER 与 close 顺序 | `FINAL → SEND → POST_JUDGE → CLOSED`；`WAITING_USER` 不发最终消息、不 close |

### 25.3 额外修正

```text
· ToolManifest -> OpenAI spec 必须带 _alias/_keywords/_examples，否则 aliases 白写
· ask_user 必须在 Gateway 之前拦截，不能当普通工具执行
· ChatAdapter 只负责传输；parse_reply / 气泡 / 引用仍归核心
· NODE_COMPUTE 代码默认 1 是兼容旧部署；新装 bootstrap 写 0
· style_packs 的 scene/persona 过滤保留为安全边界，不再做“场景 -> 风格”硬选择
· memewiki 的 2 字/contains 规则保留为检索精度，不再决定“用不用梗”
```

### 25.4 落地顺序

```text
1. 先修 ToolManifest spec 元数据（已修）
2. 先修 Gateway -> TOOL_CTX 兼容（已修）
3. 再写 P5 CustomHTTPAdapter（SnowLuma 复用 OneBot11）
4. 再写 P6 核心可移植层（默认 NoneBot，不强制迁移）
5. 最后接 ReplySession / WAITING_USER / 风格梗决策
```

---

## 26. 落地状态（2026-12-04）

### 26.1 已落地

```text
contracts.py                  ChatEvent / ToolManifest / Decision / ContextSlice
adapters/                     OneBot11 / CustomHTTP / NoneBotBridge / runtime
tooling/                      manifest / scanner / registry / gateway
backends/                     NodeBackend / LocalBackend
hardware.py                   硬件探测 + 模型推荐
deploy/local/                 本地全栈 README / env / Ollama compose / bootstrap / doctor
reply_session.py              ReplySession / tool loop / WAITING_USER / close
context/style.py              风格候选 + [[STYLE|S2]]
context/meme.py               梗百科 + [[MEME|…|use]]
decisions.py                  pending decision 存储
agent_flow_shadow.py          AGENT_FLOW_MODE=shadow 影子运行
```

### 26.2 还没落地 / 未接线

| # | 缺口 | 影响 |
|---|---|---|
| 1 | `AGENT_FLOW_MODE=on` 已开 hybrid | 外层建 ReplySession / finalize / close / outcome；生成仍走 legacy，等 prompt 组装拆完再摘 |
| 2 | `ToolRegistry` 已接排序 + 执行入口 | 排序走 `rank_specs`；`TOOL_EXEC_MODE=registry` 时有 manifest 的插件走 `registry.call`/gateway，无 manifest 的内置工具仍走旧 handler |
| 3 | `WAITING_USER` 已接 OneBot 发送/回复 | `ask_user` 已能发问题、挂起 tool loop、由 `early_observe` 接回复并恢复同一轮；OneBot 原生按钮未接，CustomHTTP ask 已接 |
| 4 | `RetrievalRouter` 已接近期记忆 + 旧档 + 图书馆 + 网页 | `recall` 默认 memory→archive；`layer=library/web/all` 才查慢层 |
| 5 | `ContextBuilder` 已包一层适配器（取数待拆） | `services/context/builder.py` 把 prompt_builder 的 memory/mood/profiles/style 统一成 ContextSlice；portable 已复用，旧 chat 仍走 prompt_builder；真正的取数拆分仍是下一步 |
| 6 | Node `/api/agent/run` 还没实现 | NodeBackend 会明确 `endpoint_missing` |
| 7 | `RUNTIME_MODE=portable` 已有 HTTP 入口 | `portable_app.py` + `services/portable.py`；CustomHTTP 入站、ReplySession、ToolRegistry、WAITING_USER |
| 8 | 风格/梗已进主回复 | 候选带 S 编号；主回复可写 `[[STYLE|S1]]` / `[[MEME|梗名|use]]`，出站前剥掉并记日志 |
| 9 | `ChatAdapter.ask` 已接 OneBot 文字 + CustomHTTP 同步问 | OneBot 原生按钮还没接；CustomHTTP 由桥接层在 webhook 里返回选择 |
| 10 | 输出解析/发送仍在 `plugins/chat` | Adapter 只做了入站归一化，出站还没统一 |
| 11 | 插件安全第一批 + 第二批已落地 | 信任清单 / 静态扫描（eval/exec/os.system/pickle 默认 block）/ permission / HTTP 白名单 / 调用数上限 / 返回值硬截断；`sandbox=true` 的无状态工具走子进程，有状态 NoneBot 插件仍主进程。**扫描是可绕过的护栏，不是安全边界；sandbox 不隔离文件系统/网络，子进程 cwd 仍是项目根** |
| 12 | portable 只读状态，不跑判读 | portable 读 memory/mood/profiles 做上下文，但没有 `mood_judge` / `mood.observe`，不会更新心情/好感；`record=True` 只记 lorebook/query，不写 `memory_v2`。需要情感闭环请用 NoneBot 模式 |
| 13 | 子 agent trace 可开 | `AGENT_TRACE=1` 时 summary / intent / conv_state 的完整 prompt 落 `data/agent_trace/*.jsonl`；主 LLM 在 `data/llm_trace`，心情判读在 `data/mood_judge_trace.jsonl` |

### 26.3 本地联调结果

`scripts/simulate_agent_flow.py`：

```text
34 项 PASS / 0 FAIL
覆盖：
  final / tool / WAITING_USER / resume / max rounds
  ask_user 发问题 / 命中回复 / 恢复同一轮
  STYLE / MEME 标记
  ContextSlice 去重
  ToolRegistry 扫描 / 检索 / 排序入口
  RetrievalRouter 渲染 / 多源 / 描述
  portable WAITING_USER / resume / 出站
  CustomHTTP 入站 / ask
  NoneBotBridge 入站
  DecisionStore 匹配 / 不串人 / 过期
  硬件推荐
```

`scripts/audit_blocks.py` 块级报告：

```text
42 项｜PASS 37｜SKIP 4｜FAIL 1
FAIL：图书馆“塔罗”返回论文作者，未命中塔罗相关
SKIP：复读/档案库无数据、状态/白月光无确定性期望
```

### 26.4 结论

```text
地基和组件协作已跑通；
WAITING_USER -> OneBot 文字 + CustomHTTP ask 已接；
ToolRegistry 排序 + 执行入口已接（TOOL_EXEC_MODE=registry）；
style/meme 标记已进主回复并在出站前剥掉；
RetrievalRouter 已接近期记忆 + 旧档 + 图书馆 + 网页；
portable HTTP 入口已建；
AGENT_FLOW_MODE=on 已开 hybrid（ReplySession + outcome，生成仍 legacy）；
线上全流程还没切，不能直接说“全部落地”。
下一步先接：
  1) 把旧 prompt 组装拆成 ContextBuilder，替换 legacy 生成
  2) 原生按钮（OneBot keyboard）
  3) 线上 NoneBot 与 portable 共用同一套 ContextBuilder
  4) 执行入口统一到 ToolRegistry（内置工具也 manifest 化）
  5) 把 library/web 的门控从工具参数升级成模型策略
  6) 插件安全第二批：安装前静态扫描 + 进程/权限隔离 + data 截断
```

---

## 27. 一句话

```text
风格和梗都只给候选与知识，
用不用、怎么用由 LLM 结合人设/心情/好感/场景决定；
接入、工具、node/local 都走统一契约；
需要用户决策时，ReplySession 暂停而不是结束；
代码只负责检索、护栏、记录和离线评估。
```
