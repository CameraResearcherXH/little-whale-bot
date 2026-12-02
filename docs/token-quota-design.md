# token 额度：全局 / 按群 / 按人

> 状态：2026-12-02 已上线。用户原话：
> 「需要分成每个群和每个人单独的 token 每日分配，然后群额度到期了只通知主人。
>  每次已用量和每日分配额度都可以查询。比如 `/tokenadd 群号 1000000` 这样。」

---

## 1. 三层额度

| 层 | 存在哪 | 谁设 | 到顶行为 |
|---|---|---|---|
| **全局**（老逻辑） | `.env: LLM_DAILY_BUDGET`（**线上 0 = 不限制总量，只统计**）+ `data/budget_extra.json`（`/tokenadd N` 追加） | 主人 | 配了正数才会 soft/rest；0 = 永远不刹车 |
| **群** | 默认 `LLM_QUOTA_DEFAULT`（100w）；覆盖写 `data/budget_quota.json` → `groups{群号: tokens}` | 默认值 / 主人 | **群里一个字都不说**；只私聊主人一次 |
| **人** | 默认 `LLM_QUOTA_DEFAULT`（100w）；覆盖写 `data/budget_quota.json` → `users{QQ: tokens}` | 默认值 / 主人 | 这个人的消息不触发回复；只私聊主人一次 |
| **主人** | 不写额度文件 | —— | **永不限额**；用量照常记进 `llm_usage`（`qq` 列），`/token` 里显示「主人，不限」 |

**默认额度（2026-12-02 用户追加）**：「每天每个群和每个 env 白名单私聊人分配 100w，可以单独增加。」
`LLM_QUOTA_DEFAULT=1000000`；白名单（`ALLOWED_GROUPS` / `ALLOWED_PRIVATE`）内没单独设置的
群/人直接套这个默认值，不用逐个配。`/tokenadd` 只能给白名单内的目标设额度。

**总量不限制（2026-12-02 用户追加）**：「总量的 token add 可以不限制了」——
线上 `LLM_DAILY_BUDGET=0`：全局只统计、不刹车；额度只按群/人（各 100w）生效。

判定顺序（`budget_guard.scope_state`）：**主人直接 off** → 群 → 人 → 全局，取**最严重**的一档。
`rest` 才拦；`soft` 只记录，不拦（按群/人暂时没有 soft 话术，避免群里突然冒出"额度"字样）。

**通知主人**：群/人用尽时 `budget_guard.notify_quota()` 私聊主人一次（每 scope+key 每天一次），
群里不提示。2026-12-02 修了一个 bug：以前通知器从 `TOOL_CTX["bot"]` 取 bot，但那里从来没被赋值
→ 只打日志、主人收不到；现在用 `nonebot.get_bot()` 兜底。

`data/budget_quota.json` 的三种取值：

| 文件里的值 | 含义 |
|---|---|
| 键不存在 | 用默认 `LLM_QUOTA_DEFAULT`（100w） |
| `0` | 不限（永远不刹车） |
| 正数 | 这个群/人每天多少 |

对应命令：`/tokenadd 群号 0` = 回默认；`/tokenadd 群号 -1` = 不限。

## 2. 归因：token 算到谁头上

`services/llm_usage.py` 的 `usage` 表 2026-12-02 加了 `qq` 列，并按 `day+session`、`day+qq` 建索引。

| purpose | 记了 session（算进群额度） | 记了 qq（算进人额度） |
|---|---|---|
| `chat` / `tool_loop`（主对话） | ✅ | ✅ |
| `judge`（判读 / 摘要） | ✅（`summarize` 与 `judge()`；`_mind_only` 补心理活动除外） | ❌ |
| `atmosphere`（读气氛） | ✅ | ❌ |
| `audit` / `preflight` / `vision` / 其它 | ❌（只进全局） | ❌ |

**已知偏差**：按群额度 ≈ 主对话 + 判读 + 气氛（实测这三块占 ~85%）；
`audit`（4.5%）、`preflight`（2.3%）只进全局。按人额度只覆盖主对话——
一个人的"贵"主要是他触发的那次回复，判读/审核是系统自己花的，不该算到他头上。

## 3. 命令

```
/tokenadd 1000000               → 全局今天追加（老行为，需 LLM_DAILY_BUDGET>0）
/tokenadd 群号 1000000          → 设这个群每天多少（覆盖）
/tokenadd 群 100000016 1000000  → 同上（显式，避免群号和 QQ 撞号）
/tokenadd 人 100000012 200000   → 设这个人每天多少
/tokenadd 群号 0                → 恢复默认额度（LLM_QUOTA_DEFAULT，100w）
/tokenadd 群号 -1               → 不限（永远不刹车）

/token  （别名：/额度 /token用量）
```

`/token` 的输出：

```
▍token 额度（2026-12-02）
· 默认：每个群 / 每个人 1000000 tokens/天（可用 /tokenadd 单独调整）
· 全局：已用 2968447 / 3000000（99%）
· 本群 100000016：已用 1197414 / 2000000（60%）
· 你自己：已用 0 / 1000000（0%｜默认）
```

主人还会额外看到所有群 / 所有个人额度的明细和设置方法。

**群号 vs QQ 怎么判**（两参数形式）：先看是不是当前群号，再看 `data/state/group_<号>.json`
是否存在；都不是就当 QQ。拿不准就用显式写法 `/tokenadd 群 …` / `/tokenadd 人 …`。

### 3.1 `/用量` 的图表也按群拆（2026-12-02）

`services/usage_chart.py::group_items()` 从 `llm_usage.by_session()` 聚合，
`/用量` 现在发 **3 张图**：purpose 柱状、purpose 饼图、**按群饼图**（私聊合并成一项）。
群标签用「群 100000016」（群名要调 NapCat，图表里用群号够认）。
超过 6 项并成「其他」，避免切片标签叠在一起。

## 4. 到顶后的通知

- 只私聊 `OWNER_QQ`（`services/access.py`），**不在群里发任何字**——群友看到的只是"她没回"，
  不会看到"额度用完"这种破坏人设的话。
- 去重：每个 `scope+key` **每天一次**（`budget_guard.claim("quota_group", 群号)`，
  状态落在 `data/budget_notice.json`，跨重启有效）。
- 通知内容：谁、用了多少 / 额度多少、时间、以及"该范围内已停止回复（群里不会提示）"。

## 5. 已知限制 / 后续

1. **按人额度只算主对话**（见 §2）。要做全量归因，得把 `qq` 一路传到 judge/audit —— 改动面大，暂不做。
2. **群额度不拦辅助调用**：`call_llm` 是唯一闸门，`reply_pipeline` 的气氛/判读在它之前跑。
   群到顶后每来一条消息仍会花 1~2 次判读。要彻底停，得把闸门提前到流水线入口（会牺牲"读气氛"）。
3. `/tokenadd` 写的是**额度**（覆盖），`/tokenadd N` 写的是**追加**（当天）。两个语义不同，别混。
