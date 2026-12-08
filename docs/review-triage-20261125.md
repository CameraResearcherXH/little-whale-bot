# 评审逐条核实：哪些是真问题、哪些是理解偏差

日期：2026-11-25 21:30｜对象：外部智能体对「接线完成度 vs 设计语义」的 21 条评审
方法：逐条回到代码/文档核对，能复现的复现（Python 3.8 导入、预算数值、调用点 grep）

---

## 0. 结论

| 判定 | 条数 | 编号 |
|---|---|---|
| **真问题（代码与设计不符）** | **18** | P0-1~8、P1、P2-1/2/3/4/6/7、P3-1/3/5/6 |
| **部分真（事实对，结论要改）** | **2** | P2-5（文档契约不一致，但功能没被污染）、P3-2（字符串匹配是真的，但 `ADDR_MAYBE_MIN` 那条举错了） |
| **理解偏差** | **3 处** | 见 §6 |
| 前提核对 | **全部成立** | `UNWIRED=0`、418 键、`DEFAULTS=DOCS=FILES=418`；三套预算数值一致；`relationship` 有写入口；`ctx_budget` 15 键 |

一句话：**评审的骨架是对的** —— 接线 100%，但「按语义运行」不是 100%。
最要命的三条我按影响面排序：**P0-1（Q 恒 0）> P0-8（下游用名义 Δ）> P0-5/P0-6（other 无法归因）**。

---

## 1. 前提核对（先把已经修好的排除）

| 评审的前提 | 核对结果 |
|---|---|
| `tuning.UNWIRED` 已是 0，418 参数 / 120 设计键全部接线 | ✅ `UNWIRED=0`，`DEFAULTS=DOCS=FILES=418` |
| `mood.observe / anchor / fast_guard` 都在 | ✅ 都在，但 **`mood.anchor()` 全仓 0 调用点**（见 P0-4），`fast_guard` 也 0 调用（ADR-038 删了调用，只留函数） |
| 快速通道 P×1.5 与 DESIGN §3.1 一致 | ⚠️ **这句要反过来读**：不是代码符合文档，而是 **DESIGN §3.1:138 和 :384 没跟着 ADR-038 删干净**（文档还写着「强负面护栏」「步进+锚点+快速通道」）。代码是「函数留着、没人调」 |
| `_decay` 保留 P/judge_n/anchor_at/anchor_n/sens | ✅ 已保留（mood.py:657+） |
| `relationship.py` 有 trust/respect 写入口和 log | ✅ `note_judge` + `relationship_log.jsonl` |
| `ctx_budget.py` 有 15 个 CTX 键真实读点 | ✅ 有读点，但 `CTX_ENFORCE=0` → 只统计不裁剪（P1 已覆盖） |

> 所以「接线完成度 100%」成立；但 **`mood.anchor` 无调用点**这一条，比评审说的「静默锚点没有定时入口」更严重：
> 连手动/独立锚点都没人调，锚点只在 `observe` 里、且只在有 THINK 的窗口才可能触发。

---

## 2. P0 逐条（8 条全部成立）

| # | 判定 | 证据（文件:行） | 说明 |
|---|---|---|---|
| P0-1 Q 恒 0 | ✅ 真 | `mood.py:398` 先 `_decay(rec, now)`；`_decay` 在 `:641` 把 `updated_at` 设成 `now`；`:401` 再用 `now - updated_at` 算 `dt_h` → 恒 0 | Q_eff 永远 0，P 不随时间回升。**已在本地复现**（`dt_h=0`） |
| P0-2 baseline_v 缺失 | ✅ 真 | 文档 `emotion:133/174/191` 要求；代码 `persona_traits` 只有 5 个字段，`_anchor_rec(baseline=0.0)`，`observe` 不传 | 人设底色（−0.3~0.3）完全没实现；冷漠/热情都回落到 0 |
| P0-3 全局无锚点 | ✅ 真 | `mood.py:439-446` 只对 session 调 `_anchor_rec`；global 只有 `_one` | 与 `emotion §4.1`「锚点同样作用于全局」不符 |
| P0-4 静默锚点无入口 | ✅ 真（更严重） | `mood.anchor()` 全仓 0 调用；`observe` 只在 `judge` 里；`judge` 无 THINK 直接 return | 彻底安静的群永远不纠偏 |
| P0-5 other 无归因 | ✅ 真 | `resolve_target:547` `tgt_qq = speaker_qq`；cause=other 时返回 `("other", speaker_qq)` | 「第三个人骂她」记到说话人头上；`causal R2`（第三人也要动）必红 |
| P0-6 trust/respect 只写 speaker | ✅ 真 | `mood_judge:~1200` `relationship.note_judge(speaker_qq, ...)` | recipient/other 的信任不动 |
| P0-7 relevance gate 只拦 v | ✅ 真 | `_skip_update` 只包 `mood.observe`（1123-1155）；`log_mood_event`(1180+)/`patch_turn`/好感/`group_mood` 都在 gate 外 | 另：跳过时 `judge_n` 不 +1，与 ADR-037「跳过的窗口也计数」不符 |
| P0-8 下游用名义 Δ | ✅ 真 | `delta = ±0.10/0.22`（728-729）是名义步长；`_sal`(1054)、`_aff`、`group_mood.record`、`log_mood_event(dv=_delta)` 全用它；`_obs["dv"]` 从未被下游读 | 低置信/接近饱和时实际只动 0.02~0.03，好感仍按 0.10 记 |

> P0-1 与 P0-8 是「一对」：Q 不生效 → K 偏高 → 实际 dv 与名义 Δ 差得更大，
> 下游（好感/记忆/群心情）的偏差被放大。这两条必须先修。

---

## 3. P1（成立，数值全部核对过）

```
budget_total() = 2120      ← DESIGN §3.3 目标
ctx_total()    = 4620      ← 运行时单块上限（persona 700 / protocol 1500）
PROMPT_BUDGET  = 2200      ← live 总池
CTX_ENFORCE    = 0         ← 只统计不裁剪
style_total()  = 730  >  CTX["style_total"] = 650   ← 不变式已破
```

单位混用也成立：`ctx_budget.limit_chars()` 对 `CTX_*` **×1.5 转字符**（`ctx_budget:73`），
而 `prompt_builder.BLOCK_BUDGET` 把 `CTX_EVIDENCE/CTX_SUMMARY` **直接当字符**用。

补充两条评审没说的：

- `check_design_docs` 现在只比 `BUDGET`（文档目标），所以它的 PASS **只证明文档自洽**；
  这一点评审说对了（P3-3），但根因是**我上一轮改的口径**，不是脚本写错。
- `style_total()` 用 `CTX` 算出来 730 > 650，说明 `CTX_STYLE_TOTAL` 这个「上限」本身就自相矛盾
  （表达式 120 + style 250 + rhythm 180 + white_moon 180 = 730）。要么调小分项，要么把 650 提到 730。

---

## 4. P2 逐条

| # | 判定 | 证据 | 备注 |
|---|---|---|---|
| P2-1 20 字 vs 40 字 | ✅ 真 | `llm.py:2338` 用 `GROUP_MAX_HANZI=20`；DESIGN `:453` / ADR-034 是「单泡 ≤40」 | 40 只在发送层，生成层还按 20 写 |
| P2-2 `PRIVATE_MAX_HANZI` 绕过 tuning | ✅ 真 | `llm.py:2341` `os.getenv(...,"20")`；`chat:92` 用 `tuning.i(...)` | 默认同值，但改 tuning 只影响发送层 → 生成层不跟 |
| P2-3 超泡丢弃尾部 | ✅ 真 | `chat:5534-5537` 明确「丢弃尾部」；DESIGN `:453`「不截断」 | 非文字泡（表情/语音）合不进文字泡，属实现限制，但文档要写例外 |
| P2-4 两套气泡上限 | ✅ 真 | `MAX_BUBBLES`(aura_logic) vs `OUT_BUBBLES_MAX`(chat)；`selftest_all:5124` 只测前者 | 当前都 2，但改一个不会红 |
| P2-5 judge 仍输出 mind | 🟡 **部分真** | prompt 仍问 `mind`（`mood_judge:422`），但 `res["mind"]` 在 `:1003-1005` 被**她的 THINK 覆盖**，`guess` 另存 | **功能没被污染**；问题是三份文档三种说法（emotion 说已删、prompt 还在问、audit 还在展示）。属于契约/文档债 |
| P2-6 cause vs target、unexpected | ✅ 真 | prompt 问 `cause`（`:465`），`target` 由 `resolve_target` 派生，文档 §5.2 只写 `target`；`unexpected` 全仓 **0 引用**，但 DESIGN `:342` storage 公式有 `0.20×unexpected` | 下一个维护者按文档改 prompt 会把 `resolve_target` 全挂；`unexpected` 是死字段 |
| P2-7 收发件人阈值 | ✅ 真 | `segments.py:220` 硬编码 `conf>=0.5` 就断言「→ X」；DESIGN `:250` 是 0.8/0.5 三档；无信号 `to_kind=group` → `:222` 渲染「→ 大家」，而 `group_scene:462` 注释写「不是大家，是不知道对谁」 | 自相矛盾 |

---

## 5. P3 逐条

| # | 判定 | 证据 | 备注 |
|---|---|---|---|
| P3-1 本地 3.8 导入失败 | ✅ 真（已复现） | `python3 -c "import services.mood"` → `TypeError` at `mood.py:779`（`list[dict]`） | 仓库无 `pyproject.toml/requires-python`；Docker 3.11 才跑得动 |
| P3-2 check_tuning 只查字符串 | 🟡 **部分真** | 用 `USE` 正则 + `FILES` 字符串匹配（`check_tuning:57-75`），不是 AST | 但「`ADDR_MAYBE_MIN` 只有定义没使用」**举错了**：`group_scene.py:1028` 在用；真正没使用的是 `ADDR_RECENT_MENTION` |
| P3-3 check_design_docs 语义变窄 | ✅ 真 | 现在只比 `BUDGET`（我上一轮改的） | 建议改名 `check_doc_targets`，另加「文档 ↔ 运行时」检查 |
| P3-4 关系两套真相 | ✅ 真（但是死数据） | `memdb.upsert_profile` 支持 trust/respect 参数，但 `relationship.bump` 不调用；全仓也**没有读 sqlite trust/respect 的地方** | 影响面比评审说的小：sqlite 那两列目前没人读 |
| P3-5 负向用 14 天半衰期 | ✅ 真 | `relationship._decay_rec:105` `_hl = GRUDGE_HL_D(14) if cur < base` | 文档里 `grudge` 是独立变量，不该替代 trust/respect 的 45/90 天 |
| P3-6 审计文档还有 6 条 TODO | ✅ 真 | `mood-judge-audit-20261125.md §6` | 同意「已实现」与「已优化」要分开说 |

---

## 6. 三处理解偏差（要在结论里改口）

1. **`ADDR_MAYBE_MIN` 未使用** —— 错。`group_scene.py:1028` 有 `elif conf >= ADDR_MAYBE_MIN`；
   真正 0 引用的是 `ADDR_RECENT_MENTION`（`grep -rn` 只命中定义和调参表）。
   → 不影响 P2-7 的结论（`addressee_of` 确实没用这个键），但举例要换成 `ADDR_RECENT_MENTION`。
2. **「P0-5 会让 causal R2 必红」** —— R2 在 `causal-assertions.md:75` 确实是「第三人也要动」，这句对；
   但要注意 `verify_napcat_log.py` 里也有一个 **R2**（「trust/respect 写入口」），上一轮是 PASS。
   两个 R2 同名不同义，建议把 log 验证那条改名 `REL2`，否则看报告会误判。
3. **「fast_guard 与 DESIGN §3.1 一致」** —— 方向反了：代码里 `fast_guard` **已无调用**（ADR-038 删的），
   是 **DESIGN §3.1:138 和 :384 没删干净**。这不是代码 bug，是文档债。

---

## 7. 修复顺序（按影响面，不按编号）

| 顺序 | 项 | 为什么先做 |
|---|---|---|
| 1 | **P0-1 + P0-8** | Q 恒 0 会让 K 偏高，名义 Δ 又直接喂给好感/记忆/群心情 —— 这两条不改，后面调参全是噪声 |
| 2 | **P0-5 + P0-6** | other 归因是 ADR-021 的核心；修了 R2 才可能过 |
| 3 | **P0-2 + P0-3 + P0-4** | 人设底色 / 全局锚点 / 静默锚点 —— 一起做，都要碰 `_decay` 和 `observe` |
| 4 | **P0-7** | relevance gate 全链路 + `judge_n` 计数 |
| 5 | **P1 预算** | 先定职责（目标/上限/总池），再决定 `CTX_ENFORCE` 开不开；顺手修 `style_total 730 > 650` |
| 6 | **P2** | 20→40、mind 去留、cause/target 桥、addressee 三档 |
| 7 | **P3** | 锁 3.11、check_tuning AST、relationship 统一、负向半衰期 |

## 8. 建议补的一条测试（评审给的最有价值的一条）

写一个 **synthetic 序列测试**：固定 `reactivity`、`conf`，连续喂 5 次 `impact=+1`，断言

```text
v5 > v4 > v3 > v2 > v1   且每步 Δ>0        # M1 单调
间隔 6h 后 P 必须回升       # M5 Q 生效
两次同档 impact 的实际 dv 递减               # M10 K 递减
```

现在 `verify_napcat_log` 的 M1h/M10h 依赖真实数据，样本永远不够；
这条 synthetic 测试能立刻把 **P0-1（Q=0）** 抓红，且不依赖线上流量。
