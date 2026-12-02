# 接话链路 / 心情阈值 / 标签 / 检索 现状审计（2026-12-01）

> ⚠️ **2026-12-02 更新**：本文写于卡尔曼停用之前。文中关于心情阈值「幅度乱」的根因
> 当时归到 `K/P` 的**权重**，现在已直接停用 `K`（`MOOD_FILTER=fixed`，档位 → 固定位移）；
> 本文其余结论（接话链路、标签、检索）仍然有效。

> 本文只做**代码现状核查 + 结论**，不含任何代码改动。
> 目的：解释「心情阈值驱动接话为什么一直没触发」，并把标签与检索的家底摊开，
> 供下一步排期用。所有结论都带 `文件:行号`，可逐条复核。

---

## 0. 四条结论（先看这里）

| # | 结论 | 关键证据 |
|---|---|---|
| 1 | **心情几乎不影响「要不要插话」**：它只以一个 `chatty` 乘子进入外部频率，实际值域约 `0.7~1.3`，被查看频率的衰减和随机抽签吞掉 | `services/mood.py:1809-1818`、`plugins/chat/__init__.py:7141-7144` |
| 2 | **「心情阈值」这条独立通路（mood_impulse）在数值上不可能触发**：门槛 `Δ≥17.0`（内部单位），而稳态单次步长只有 `≈1.2~2`，差 8~14 倍 | `services/mood_impulse.py:36,117`、`services/mood.py:341-347,530-545` |
| 3 | **接话的「相关度」用的是硬编码兴趣词表**，群里聊别的话题时恒为 0，等于这条加权也失效 | `plugins/chat/__init__.py:7152` + `services/aura_logic.py` 的 `DEFAULT_GROUP_POLICY.interests` |
| 4 | **标签只有「群昵称」一列**，没有档案称呼、没有重名检测；`名字(QQ号)` 的 QQ 只在「名字不等于 uid」时才带 | `services/segments.py:314-317` |

一句话：**现在真正决定「说不说」的只有「冷却 + 基础概率 × 亲密度 + 查看频率惯性 + 群日上限」，心情只贡献了其中 ±30% 的噪声。**

---

## 1. 接话链路现状（`_random_chat_loop`）

入口：`plugins/chat/__init__.py:6971`，每 tick 扫一遍 `ALLOWED_GROUPS`。

### 1.1 完整闸门序列（按执行顺序）

| # | 闸门 | 条件 | 位置 |
|---|---|---|---|
| 0 | 总开关 | `RANDOM_CHAT_ENABLED` / `GROUP_WATCH_MODE != lite` / `power_on("proactive")` / `skill_switch.is_enabled("proactive.interject")` | `:6979-6981` |
| 1 | 群活跃 | 300s 内无活动 → 清空并跳过 | `:6997-6999` |
| 2 | 冷却 | `now - last_random_chat < cooldownSec` | `:7000` |
| 3 | 刷屏 | 突发计数 ≥ `BURST_MSG_COUNT` 跳过 | `:7004` |
| 4 | 被嫌弃 | `_is_muted(gid)` | `:7007` |
| 5 | 安静 | 群安静，或**最后说话人**被 strict 安静 | `:7012-7018` |
| 6 | 私聊式对话 | 最新一句 `to_kind=person 且 to_conf≥0.5 且不是她` → 不插 | `:7026-7040` |
| 7 | 关注期 | 刚被 @ / 叫过名字的 3 句内不插（避免「正常回复 + 插话」双发） | `:7046-7057` |
| 8 | 忙 / 排队 / 刚回完 | `_WORKER_BUSY`、队列非空、10s 内回过 | `:7066-7075` |
| 9 | 最少条数 | 真人消息 < `minRecentMessages` | `:7089` |
| 10 | 同一段只看一次 | 最新人类消息 ≤ 已看过的时间 → 走「静默补一次」逻辑 | `:7096-7118` |
| 11 | **硬闸门**（`decide_group_reply`，`rand=0`） | 静默时段 / 每小时上限 / 冷却 / 最少条数 / 相关度 | `:7159-7183` |
| 12 | 意图闸门（**默认关**） | `atmo_intent.gate_on()` 且 `need_reply=="no"` → 不插 | `:7188-7201` |
| 13 | **查看频率抽签** | `_VIEW_FREQ[gid].decide(_ext, random())` | `:7213-7219` |
| 14 | 群日上限 | `proactive.group_count_today(gid) >= GROUP_MAX_PER_DAY` | `:7223-7229` |
| 15 | LLM 自己判 | prompt 里 A/B/C 三分类，C → 输出 `(不想回复)` | `:7276-7294` |

### 1.2 外部频率是怎么算出来的

```python
# :7134-7152
_imax = max(亲密度 of 最近 5 个说话人)              # 0~1
global_pol["interjectChance"] = min(1.0, _prob * factors["chatty"] * (0.6 + 0.8*_imax))
pol = policy_for(global_pol, {gid: _ov}, gid)
rel = topic_relevance(recent_texts, pol["interests"])   # 硬编码兴趣词表

# :7206-7212
_ext = pol["interjectChance"]
if pol["minRelevance"] > 0:
    _ext = min(0.8, _ext * (1 + 4*rel))
_ext = clamp(0, 1)
```

**关键点**：`decide_group_reply` 传的是 `rand=lambda: 0.0`（`:7162`），
所以它内部那句 `if rand() < chance` **恒为真**（只要 `chance > 0`），
`interjectChance` 在这里**只当硬闸门用**，不参与抽签。
真正的抽签在 `:7214` 的 `_VIEW_FREQ.decide()`。

### 1.3 查看频率（`services/view_frequency.py`）

| 参数 | 值 |
|---|---|
| `DECAY_STEP` | `1/16` |
| `RECOVERY_ROUNDS` | `16` |
| `decay` 期放行概率 | **恒为 1.0**（`probability()` 直接 `return 1.0`） |
| `recovery` 期 | `ext × rounds/16`，16 次回到 external |

也就是说：**一旦开始说话，接下来每轮都是「必放行」，直到跑满 `ceil(16×ext)` 轮才进 recovery。**
`ext=0.35` 时约连说 5~6 轮，`ext=1.0` 时能连说 16 轮。

---

## 2. 为什么心情阈值驱动接话一直不触发

### 2.1 心情对「插话」的唯一入口：`chatty`

```python
# services/mood.py:1809-1818
base = float(get_mood(session_key)["value"])       # 内部量纲 -100~100
"chatty": (1.0 + max(-0.8, base/100.0)) * _gf      # 理论 0.2 ~ 2.0
```

理论区间 `0.2~2.0`，但**实际 `value` 长期贴在 ±30 以内**（见 2.2 的步长），
所以真实 `chatty ≈ 0.7~1.3`。它乘在 `_prob` 上，再被 `_VIEW_FREQ`
（decay 期恒放行 / recovery 期按比例）和 `random()` 吞掉 ——
**±30% 的乘子作用在 0.15 量级的概率上，等于噪声。**

### 2.2 心情步长：卡尔曼滤波把波动压平了

```python
# services/mood.py:519-545（_one）
z  = clamp(v + d * STEP(impact) * sens)
dv = K * (z - v)                       # K = P/(P+R)
dv *= (1 - SATURATION * |v|)
dv = clamp(dv, ±HARD_CAP) * scale
```

| 场景 | K | 单次 dv（外口径） |
|---|---|---|
| 稳态（P 贴 `P_FLOOR`） | **≈0.04** | `impact=±1` → **≈0.012**（内部 1.2） |
| `impact=±3` 且 `event_p_boost` 生效 | 最高 ≈0.63 | **≈0.176**（内部 17.6） |

代码注释自己写了（`services/mood.py:343-345`）：

> 「稳态 P 长期贴 P_FLOOR，K≈0.04，±3 档 dv 只有 0.012 —— 心情「推不动」，所谓突发事件在数值上不存在。」

### 2.3 mood_impulse 的门槛与步长差一个数量级

```python
# services/mood_impulse.py:36
MIN_DELTA = 17.0          # 内部单位；外口径 0.17
# DOWN_V / UP_V           v ≤ -20 / v ≥ +25（内部）
```

| 量 | 值 |
|---|---|
| 触发要求 `|Δ|` | **≥ 17** |
| 日常单次步长 | **≈ 1.2**（impact=1） / **≈ 2.4**（impact=2） |
| 极端步长 | **≈ 17.6**（仅 impact=±3 + event boost） |

**要连续 8~14 次同向 impact=±1 才能摸到门槛**，而两次判读之间还有
`MOOD_IDLE_TICK` 的衰减把 v 往 0 拉 —— 这条通路实际上是死路。

> 这就是「心情阈值驱动接话感觉什么都没驱动」的数值根因：
> **不是模型不打分，是打分被滤波器和门槛一起吃掉了。**

### 2.4 相关度加权也失效

`topic_relevance()` 用的是**硬编码兴趣词表**，只有 **9 个词**
（`services/aura_logic.py:131`：白米饭 / 游戏 / 猫 / 狗 / 睡觉 / 熬夜 / 天气 / 表情包 / 奶茶）。
群里聊工作、聊剧情、聊别的事 → `rel = 0` → `_ext × (1+4×0) = _ext`，加权等于没有。

**更可惜的是**：这个函数的签名本来就留了口子——

```python
# services/aura_logic.py:137
def topic_relevance(recent_texts: list, interests: list, memory_score: float = 0) -> float:
    ...
    return min(1.0, hits * 0.3 + memory_score * 0.5)     # ← aurabot 原公式，已经在里面了
```

但调用处（`plugins/chat/__init__.py:7152`）只传了两个参数，`memory_score` 一直是默认 0。
**接口早就备好，只是没接线** —— 这也是 P1 第三条改动量最小的原因。

---

## 3. 标签系统现状

### 3.1 现在长这样

```python
# services/segments.py:314-317
_raw_name = clean_name(r.get("name") or r.get("uid") or "?")
name = render_name(_raw_name)                       # 只做「含代词的昵称加引号」
uid  = str(r.get("uid") or "")
who  = f"{name}({uid})" if uid and uid != _raw_name else name
...
lines.append(f"[{i}] {_star}{_tag}{who} {addressee_of(r)}{_qsuf}：{_txt}")
```

渲染结果：

```
[3] ⭐#759580387 口蜜腹剑鱼(123456789) → 大肥鱼 （引用了你的话）：今天吃啥
```

### 3.2 缺的三样

| 缺什么 | 后果 | 参考做法 |
|---|---|---|
| **档案称呼**（我们对他的固定称呼） | 只有群名片，换群/改名就认不出是同一人 | Aurabot 用 `about`(QQ) 做记忆索引键 |
| **重名检测** | 两个人都叫「小明」时，模型只能靠 QQ 号自己推 | Aurabot `sameNameNote()`：直接在 prompt 里写「这个名字不止一个人在用」 |
| **同名时强制带 QQ** | `who` 在 `uid == _raw_name` 时不带号 | 重名时无条件 `名字(QQ)` |

### 3.3 待确认设计（用户 2026-12-01 提出，本文只记录）

> 每人显示 **群昵称 / 档案称呼** 两列；若这一段 8 句里出现两个人
> **群昵称与档案称呼完全一致**，自动给两人都打上 QQ 号，
> 并允许 LLM 主动查档案来区分。

对应改动点（未实施）：
- `segments.format()` 增加第二列 + 重名扫描；
- `person_facts` / `profiles` 提供「档案称呼」查询；
- 提供一个 `profile_lookup` 工具给模型主动调用。

---

## 4. 检索现状：我们其实有五类

| 类别 | 模块 | 入口 | 特点 |
|---|---|---|---|
| **TOOL RAG** | `services/tool_index.py` | `search(items, query, kind)` `:188` | 别名×3 / 触发词×2 / 描述二元组×1 + 全库 IDF；不读用户内容、不落盘 |
| **记忆 RAG** | `services/memory_v2.py` | `recall(...)` `:627`、`recall_catalog` `:881`、`recall_detail` `:1032`、`recall_by_time` `:1121` | BM25 + 说话人加权 + 重要性 + **情绪刻痕** + 遗忘曲线；支持 `ts_range` / `valence_min/max` / `mood_dir` / `affinity_min/max` |
| **档案 RAG（好感区）** | `services/profile_zone.py` | `search(query, gid, affinity_min/max)` `:173` | 独立 IDF 与指纹；`search / catalog / detail` |
| **图书馆 RAG** | 算力机 `RAG_node` + `scripts/rag_keyword.py` | HTTP 8011 `/search` | 外部大库（20GB 语料）；关键词通道已接通；向量通道因中文 embedding 弱 + 80s 延迟被熔断 |
| **白月光 RAG** | `services/white_moon.py` | 两层统计（个人 / 群） | 统计「谁最常 @ 谁」→ 决定她用谁的说话方式，不是内容检索 |

另有 `services/person_facts.py`（人物事实：谁是谁、问过什么）与
`services/rag_labels.py`（近义词扩展 + 情绪意图 + 结果清洗），
属于**记忆/档案检索的横切层**，不是独立第 6 类。

### 4.1 我们的独有资产（对比三家）

| 我们的 | 三家有没有 |
|---|---|
| 记忆写入时就带 **时间 + 心情阈值刻痕 + 事件目录标签** | 没有。Aurabot 只有 `importance` + 遗忘曲线；MaiBot 只有段落/关系/图 |
| 检索侧按 **valence 区间 + 时间窗 + 好感区间** 过滤（`recall` 的四个过滤参数） | 没有。他们的过滤基本只有 top_k |
| 检索结果再按「**和谁一起发生的**」做二次归属（`about` / `gid` / `affinity`） | MaiBot 有 person facts，但没把「和谁」当检索维度 |
| `rag_labels` 的近义词扩展 + **情绪意图短语 → valence 阈值** | 没有 |

**结论：检索的分层与清洗我们不落后，落后的是「检索出来的东西怎么影响接话」—— 也就是本文 §2 那条断掉的链路。**

---

## 5. 建议（不改代码，只列改动点与预期）

> 按「小改动 → 大改动」排序，前三条都不碰打分公式。

### P1：把心情接进接话（不动滤波器的前提下先接通）

| 改动 | 位置 | 预期 |
|---|---|---|
| 外部频率改用**峰值**而不是当前值：`chatty` 里叠加 `mood.peak_event(session)`（`:1059`，已有 `MOOD_PEAK_WINDOW_SEC` / `MOOD_PEAK_MIN_DELTA` 两档参数） | `plugins/chat/__init__.py:7141` | 大波动后 2 小时内插话概率明显上抬 |
| `_VIEW_FREQ.decide()` 前加一道「心情 override」：`peak_event` 的 `|Δ| ≥ 阈值` 时跳过抽签直接放行一次（仍受群日上限约束） | `:7213` | 阈值通路真正可触发 |
| 相关度接入**记忆命中强度**：`rel = min(1, 词表命中*0.3 + memory_hit*0.5)`（aurabot 原公式） | `:7152` | 聊到她记得的事会接话，而不是只认 24 个词 |

### P2：让波动有峰值感（要动心情数值，需单独评审）

三个可选方向，**建议只选一个**，避免叠加放大：

1. **降门槛**：`MIN_DELTA` 17 → 6~8（按 impact=±2 可达）；
2. **抬 K**：`P_EVENT_BOOST` 的触发条件从 `|impact|≥2` 放宽到 `≥1`，或提高 `P_EVENT_CAP`；
3. **改口径**：`dv` 用「事件强度」而非「与当前 v 的差」——即 `z = v + STEP` 而不是 `z = clamp(v + STEP)` 再乘 K。

> 推荐 1 + 2 组合：门槛降到「impact=±2 就能触发」，同时让 ±2 真的能推出 6~8 的步长。
> 3 会破坏卡尔曼的自稳性，不建议。

### P3：标签补两列（等 §3.3 设计确认）

- `segments.format()` 输出 `群昵称/档案称呼(QQ)`；
- 段内重名 → 强制带 QQ + 段首加一句「注意：X 不止一个人在用」；
- 新增 `profile_lookup` 工具。

---

## 6. 验证方法（不跑代码也能先看）

| 想验什么 | 怎么验 |
|---|---|
| 接话链路卡在哪一道闸门 | `diag.emit("view", ...)` 已落库；看 `gate=` 分布（`decide` / `intent` / `freq` / `cap` / `pass`） |
| 心情到底推没推动 | `/测函数 全链路`（`:7727`）里的心情段；或 `scripts/probe_mood_chain.py` 离线跑 |
| 心情冲动有没有触发过 | `mood_impulse` 的 state 文件 `fired` 字段；或看日志 `[IMPULSE]` |
| 相关度是不是恒为 0 | 在 `:7152` 后打一条 `rel=` 的 debug，观察一周 |
| 标签会不会撞名 | 对 `group_scene` 的历史做一次「同名不同 QQ」扫描（一次性脚本） |

---

## 7. 改动记录（2026-12-01 实施，对应 §5 的 P1/P2）

> 这一节是**改完之后**的对照表：原本是什么设计 → 现在是什么 → 动了哪些文件。

### 7.1 接话驱动：从「冷却 + 概率」换成「心情驱动」

| | 原本 | 现在 |
|---|---|---|
| 触发条件 | 冷却到点 + `概率 × 亲密度 × chatty` 抽签 + 查看频率惯性 + 群日上限 | **心情流水过阈值**：窗口（默认 60s）内 `|Δ|` 累加 × 好感 > `MOOD_DRIVE_PERSON_TH`（人驱动），或非归属某人的 `|Δ|` 累加 > `MOOD_DRIVE_EVENT_TH`（事件驱动） |
| 冷却 | `cooldownSec` 到点才能判 | 心情驱动命中时**绕过**冷却 |
| 查看频率 | 每次都要 `_VIEW_FREQ.decide()` | 心情驱动命中时**跳过** |
| 群日上限 | 一律生效 | 心情驱动命中时**跳过**（仍受 LLM 自己判「不想说」） |
| 说什么 | 交给模型按 A/B/C 自由发挥 | 提示里明确告诉她：**被谁 / 被什么事唤醒** + 这件事 + 这件事带来的心情；人驱动还要求引用那条消息 |
| 副作用 | 无 | 人驱动成功 → 好感 +0.02；事件驱动成功 → 记一条「感兴趣的事」 |

新增文件：**`services/mood_drive.py`**（纯判定，不发消息、不改心情）。

新增参数（`core/tuning.py`）：

| 键 | 默认 | 含义 |
|---|---|---|
| `MOOD_DRIVE_ENABLED` | 1 | 总开关 |
| `MOOD_DRIVE_WINDOW_SEC` | 60 | 时间系数（秒） |
| `MOOD_DRIVE_PERSON_TH` | 6.0 | 人驱动阈值（内部口径，≈ 外口径 0.06） |
| `MOOD_DRIVE_EVENT_TH` | 8.0 | 事件驱动阈值 |
| `MOOD_DRIVE_PERSON_TOP` | 3 | 人驱动候选上限 |

接入点：`plugins/chat/__init__.py` 的 `_random_chat_loop`，共 5 处小改：
① import；② 群活跃判定后扫一次 `mood_drive.scan()`；③ 冷却判定加 `not _drive_ok`；
④ 查看频率 + 群日上限加 `not _drive_ok`；⑤ prompt 前置 `render_prompt()`，发送前回写好感/兴趣。

### 7.2 逐句判读：去掉「她写了 THINK 也节流」

| | 原本 | 现在 |
|---|---|---|
| 节流 | `MIN_INTERVAL=60s`，到点前这一轮的 THINK 被塞进 `_PENDING_THINK` 攒着 | 带 THINK 的窗口**一律照判**；节流只作用于「她没写 THINK」的被动窗口 |
| `MOOD_JUDGE_MIN_INTERVAL` | 60 | **20** |
| `MOOD_JUDGE_MAX_PER_HOUR` | 30 | **60**（每句判会增加次数） |

### 7.3 Δ 噪音护栏：她写了心里话就不再当噪音

| | 原本 | 现在 |
|---|---|---|
| 噪音丢弃 | `|Δ| < 0.03` 一律置 0 | **`wrote=True` 时跳过噪音丢弃**；被动窗口门槛降到 `0.01` |
| `MOOD_NOISE_DELTA` | 0.03 | **0.01** |

理由（用户原话）：「不是因子导致阈值低，是 LLM 初始就打得低……让她按心里话给波动，
不要本末倒置被限制不敢打阈值和名词。」

### 7.4 没动的部分

- `mood.observe()` 的卡尔曼公式（`dv = K×(z−v)`）**一行没改** —— 按用户要求，先让 LLM 的真实打分流进来，
  再看 `MIN_DELTA` 是否需要从 17 降。**建议观察一周 `[MOOD-JUDGE]` 的 `delta_raw` 分布再定。**
- `mood_impulse`（心情冲动唤醒）保持原样，等 §7.2 生效后再评估它的门槛。
- 标签两列（§3.3）与 `profile_lookup` 工具**未实施**，等设计确认。

---

## 附：与三家的对照（一句话）

- **Aurabot**：接话是**纯函数打分**（`decideGroupReply` 四态 + `reason`），相关度 = 词表命中×0.3 + 记忆强度×0.5；
  身份靠 `名字(QQ)` + `sameNameNote()` + 「多人不猜」。
- **MaiBot**：接话是**查看频率状态机**（衰减 1/16、恢复 16 次、欠债），身份靠 XML 属性（`user` / `group_card` / `msg_id`）。
- **AstrBot**：接话是**唤醒制**（@ / 前缀），没有话题相关度；身份靠消息链对象。
- **我们**：闸门最多、最工程化，但**心情这条线断了**、**相关度词表太窄**、**标签少一列**。
  把这三处接上，接话质量就能追平；检索侧本来就不落后。
