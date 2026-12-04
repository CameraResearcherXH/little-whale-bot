# 2026-12-04 线上验证：塔罗 / 总结 / Agent Flow shadow

> 来源：`ssh qqbot`，`docker logs --since 3h qq-grok-bot`、`napcat`  
> 部署：`/home/admin/qq-grok-bot`，容器 `qq-grok-bot`、`napcat`  
> 备份：`backups/20261204_pre_tarot_deploy/pre_tarot.tgz`

## 1. 塔罗调用

日志窗口内：

```text
tarot_draw 13 次
[SEND-TOOL] 5 次
```

帮别人抽的实际调用：

```text
15:14:09 tarot_draw({'qq': '2550800690'})
15:14:41 tarot_draw({'qq': '100000003'})
15:15:03 tarot_draw({'qq': '873832532'})
```

三次都解析到了完整 QQ，`send(pending=1, text=...)` 也带上了牌面。

结论：

```text
帮别人抽的主链路在日志里是通的；
没有出现“没认出”或把 4 位尾号当 QQ 的记录。
```

## 2. “塔罗总结”当时的问题

15:05:57 用户：

```text
@她 塔罗牌总结
```

当时工具挂载：

```text
15:05:59 group_100000016 挂 6/39 个
query=04 的消息（只作指代，回复时不要复述原文）：[
```

`tarot_today` 没有进 top6，模型没有工具可调。  
同时 15:05:48 触发了：

```text
[MUTE] 检测到群友不满（「怎么只讲了正位的（）」指向她）
→ 主动闭嘴 900s
```

这不是塔罗工具报错，是“被嫌弃”规则先把她静音了。

## 3. 修复

```text
· tarot_today 加入 _TOOL_CORE，不再被 top6/pin 挤掉
· today_summary(gid=...) 支持显式群号
· /塔罗总结 和 tarot_today 都传 gid
· _resolve_qq 支持 名字(4966) / @名字 / QQ4966 / 名字 4966
```

## 4. 部署后验证

容器重启后：

```text
15:27:58 Succeeded to load plugin "tarot_summary"
```

`data/pipeline_last.json`：

```text
group_100000016 tools= tarot_draw,tarot_today,send,stay_silent,web_fetch,profile_card
private_100000012 tools= tarot_draw,tarot_today,send,see_avatar,stay_silent,web_fetch
```

`tarot_today` 已经在真实工具列表里。

直接调用 `tarot_tool.today({})`（容器内、NoneBot 已初始化）：

```text
今天共 12 人抽了塔罗（2026-12-04）
1. 银月：逆位「皇后」
2. 下个纪元见ᅠ⁧~喵⁧：正位「隐士」
3. 林穗岁：正位「星辰」
...
12. 阿明：逆位「太阳」
```

卡片也渲染成功：

```text
SEND [CQ:image,file=file:///app/data/tarot/cards/tarot_2026-12-04_12.png]
```

## 5. Agent Flow shadow

线上 `.env`：

```env
AGENT_FLOW_MODE=shadow
```

日志：

```text
15:33:22 [AGENT-FLOW] private_100000012 shadow：5 msgs / 3789 字 / ctx=style / 202.1ms
15:33:40 [AGENT-FLOW] group_100000016 shadow：6 msgs / 4093 字 / ctx=style / 540.6ms
```

说明：

```text
· 影子 ReplySession 已在真实消息上构建
· style ContextSlice 已命中
· 主回复仍是旧 call_llm，没有被替换
```

## 6. ask_user 线上接线

已部署：

```text
services/ask_user.py
services/llm.py（ask_user 注册进核心工具）
plugins/chat（early_observe 接回复，chat 主入口防重复排队）
```

线上工具列表：

```text
private_100000012 ['ask_user', 'tarot_draw', 'tarot_today', 'send', 'stay_silent', 'web_fetch']
```

容器内走真实 `_run_tool_calls`：

```text
SENT 发吗 / 可选： / 1. 允许 / 2. 拒绝
HIT True
TOOL_RESULT 【工具结果｜ask_user】 ... 用户回复：yes
```

说明：

```text
· 问题真的发出去了；
· tool loop 挂起，没有结束这一轮；
· 用户回复被 early_observe 接住；
· 回复作为 ask_user 的 tool 结果回填；
· 同一轮继续生成最终回复。
```

## 7. 本轮追加接线

```text
ToolRegistry -> tools_for
  插件 manifest 同步进 registry
  llm.tools_for 改走 registry.rank_specs()
  线上 registry：picsearch / tarot_draw / tarot_today

style/meme -> 主回复
  style_packs 候选带 S1..S5
  主回复可写 [[STYLE|S1]] / [[MEME|梗名|use]]
  llm.call_llm 在二次加工前后各剥一次
  只记 [STYLE-CHOICE] / [MEME-CHOICE]

RetrievalRouter
  recall 默认 memory -> archive
  layer=library -> agent_client.recall（约 4~5s）
  layer=web -> web_search.fetch_web_search
  合并去重后返回 source/status/hits/confidence/cost_ms
  线上 search("塔罗")：
    memory=ok:3 archive=ok:0
    返回 3 条近期记忆
  线上 layer=library：
    library=ok:3 / 4875ms
  线上 layer=web：
    web=ok / Tavily 摘要

portable
  portable_app.py + services/portable.py
  CustomHTTP 入站 -> ReplySession -> ToolRegistry -> 出站
  WAITING_USER / decision_id 恢复
  本地联调：waiting_user -> resume final -> 出站 2 条

ToolRegistry 执行入口
  TOOL_EXEC_MODE=registry
  tarot_today -> registry.call -> gateway -> handler
    hold 卡片仍进待发列表
  tarot_draw -> registry.call -> gateway -> handler
    正位星辰 + 牌义 + 待发卡片

CustomHTTP ask
  POST decision_request 到 webhook
  桥接层返回 selected/text
  本地联调：yes/允许

AGENT_FLOW_MODE=on
  llm.call_llm 外层建 ReplySession
  生成仍走 legacy
  finalize / close / outcomes.jsonl
  线上日志：on-hybrid session=r_xxx style=- meme=- chars=62
```

本地联调：

```text
34 项 PASS / 0 FAIL
```

shadow 性能修复：

```text
旧：style=query / 6639ms（同一轮重复查 style_packs）
新：style=reuse / 97ms（prompt_builder 已查过，shadow 直接复用）
```

## 7.1 P0 插件安全第一批

```text
PLUGIN_TRUSTED_DIRS
  bot.py 不再 load_plugins("plugins/third")
  默认只加载 10 个显式信任目录
  未信任目录不 import

TOOL_AUTO_DISCOVER=0
TOOL_TRUSTED_PLUGINS=picsearch,tarot
  function-calling 只注册信任项
  register_all: tools=3, 其余 not_trusted

permission
  ToolRegistry.call:
    safe   -> 执行
    owner  -> access.is_owner
    confirm-> 未确认拒绝
  实测 owner 工具 -> rejected/owner_only

TOOL_HTTP_ALLOWLIST
  空 -> rejected/http_allowlist_empty

TOOL_MAX_CALLS_PER_TURN=6
  _run_tool_calls 第 7 次 -> 工具未执行/次数上限
```

## 7.2 P0 插件安全第二批 + 行为修复

容器内自测（`scripts/test_hardening.py`）：

```text
TRUNCATE_OK 2023
AUDIT_OK ('[BLOCK] 使用 eval', 'x.py:2')
SANDBOX_OK 1765 timeout
OUTCOME_OK ['tarot_draw'] ['tarot:0']
PERSON_OK
WAIT_OK d_9aead76159 1
RESUME_OK 收到，按你选的来。
```

覆盖：

```text
工具 data 超大字符串 -> [truncated]
临时插件 eval -> [BLOCK]，audit_allowed=False
sandbox probe -> 子进程 pid 368，父进程不同；OPENAI_API_KEY/ONEBOT_TOKEN 不可见
sandbox 超时 -> status=timeout
「你养我 / 你管我饭」-> prompt 出现「这句话的主语（防答反）」
portable WAITING_USER -> 落盘 1 份；新 PortableBot 按 decision_id 恢复并 final
```

`check_tuning --strict`：

```text
550 个参数，PASS
数值阈值已全部收口到 core/tuning.py
文档参数总数与 DEFAULTS 一致
```

`check_design_docs --strict` / `check_docs_index.py`：

```text
PASS
docs/*.md 全部登记
```

线上启动：

```text
third 插件静态风险：只有 [WARN] 外联/subprocess
无 [BLOCK]
Bot 100000010 connected
```

## 7.3 块级报告

`docs/block-routing-report-20261204.md`：

```text
42 项｜PASS 37｜SKIP 4｜FAIL 1
FAIL：图书馆“塔罗”返回论文作者，未命中塔罗相关
SKIP：复读/档案库无数据、状态/白月光无确定性期望
```

## 8. 结论

```text
塔罗帮抽：日志通
塔罗总结：工具已常驻，函数级验证通过
Agent Flow：on-hybrid 已上线
ask_user：线上 OneBot 文字选项已通
插件安全：信任清单 / 静态扫描 / permission / HTTP 白名单 / 次数上限已生效
ContextBuilder / portable 共用记忆心情人格：已接
WAITING_USER 快照恢复：portable 已通；NoneBot 主链路仍是同进程 Future
```

下一步：

```text
1. 线上观察 tarot_today / ask_user 的真实调用
2. 观察「你养我」/ 图片静默回复 / 引用+@ 组合回复
3. 有状态 NoneBot 插件的进程隔离（当前只有 sandbox=true 的无状态工具）
4. 把 NoneBot ask_user 的跨重启恢复接到主链路
```
