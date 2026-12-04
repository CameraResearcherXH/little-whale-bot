# 块级路由与处理报告（2026-12-04）

> 运行时间：2026-12-04 18:30:56
> 总计：42 项｜PASS 37｜SKIP 4｜FAIL 1

> 说明：PASS=断言通过；SKIP=没有数据/没有确定性期望；FAIL=行为不符合期望。

## 1. 汇总

| 块 | 项数 | PASS | SKIP | FAIL |
|---|---:|---:|---:|---:|
| 入口 | 15 | 15 | 0 | 0 |
| 总结 | 1 | 1 | 0 | 0 |
| 梗百科 | 2 | 2 | 0 | 0 |
| 风格 | 2 | 2 | 0 | 0 |
| 档案 | 2 | 2 | 0 | 0 |
| 称呼 | 1 | 1 | 0 | 0 |
| 人物 | 1 | 1 | 0 | 0 |
| 复读 | 1 | 0 | 1 | 0 |
| 这句的意思 | 1 | 1 | 0 | 0 |
| 白月光 | 1 | 0 | 1 | 0 |
| 状态 | 1 | 0 | 1 | 0 |
| 气氛 | 2 | 2 | 0 | 0 |
| 准备怎么回 | 1 | 1 | 0 | 0 |
| 记忆 | 1 | 1 | 0 | 0 |
| 档案库 | 1 | 0 | 1 | 0 |
| 图书馆 | 1 | 0 | 0 | 1 |
| 网页 | 1 | 1 | 0 | 0 |
| 检索路由 | 1 | 1 | 0 | 0 |
| ask_user | 1 | 1 | 0 | 0 |
| ToolRegistry | 1 | 1 | 0 | 0 |
| portable | 1 | 1 | 0 | 0 |
| DecisionStore | 2 | 2 | 0 | 0 |
| 已回 | 1 | 1 | 0 | 0 |

## 2. 明细

### 入口

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| @ 文本 | chat 接住 | True | PASS | True |
| 普通群聊文本 | chat 不接（没 @ / 没叫名字） | False | PASS | False |
| 已知命令 /今日运势 | 不抢命令 |  | PASS |  |
| 未知命令 /搜图151768172 | 当普通消息处理 | missing_space:搜图 | PASS | missing_space:搜图 |
| B 站链接 | video 块 | https://www.bilibili.com/video/BV1xx | PASS | https://www.bilibili.com/video/BV1xx |
| 原生视频 | video 块 | video | PASS | video |
| 语音 | media 占位 | [语音] | PASS | [语音] |
| 转发 | forward 块 | forward | PASS | forward |
| 引用消息 | 剥掉引用壳 |  你好 | PASS |  你好 |
| 要表情包 | sticker 块 | True | PASS | True |
| 收表情包 | 不进 sticker 请求 | False | PASS | False |
| 长答请求 | long_doc 块 | True | PASS | True |
| 普通短句 | 不进 long_doc | False | PASS | False |
| 戳一戳动作 | poke 块 | 揉了揉的小猫并说了句：好可爱 | PASS | 揉了揉的小猫并说了句：好可爱 |
| @ 图片 | vision 块 | True | PASS | vision_should_reply=True |

### 总结

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 摘要+检索词 | split_summary 拆开 | ('他在问塔罗牌', '塔罗') | PASS | ('他在问塔罗牌', '塔罗') |

### 梗百科

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| yyds | memewiki 命中 | [梗百科·本地] 先接梗、别科普；对方明确问出处才解释一两句。 / · 「YYDS」｜标签：文字梗、网络用语、主播梗、电竞梗、英雄联盟、缩写、表达喜爱 /   怎么接：“YYDS”… | PASS | enabled=True |
| [[MEME|补天|use]] | 解析并剥掉 | ('笑', {'title': '补天', 'action': 'use'}) | PASS | ('笑', {'title': '补天', 'action': 'use'}) |

### 风格

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 日常语气候选 | style_packs 带 S 编号 | ▍语气候选（按当前心情/场景选最贴的一条，改成你自己的话；别照抄、别解释） / · [S1·候选·可爱·软] 呜，今天有点不想动 / · [S2·候选·普通·自然] 这么一说，群里… | PASS | ▍语气候选（按当前心情/场景选最贴的一条，改成你自己的话；别照抄、别解释） / · [S1·候选·可爱·软] 呜，今天有点不想动 / · [S2·候选·普通·自然] 这么一说，群里… |
| [[STYLE|S2]] | 解析并剥掉 | ('好呀', 'S2') | PASS | ('好呀', 'S2') |

### 档案

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 档案目录 | profile_zone.catalog 可调用 | [{'qq': '100000006', 'name': '银月', 'stage': '眼熟', 'affinity': 0.241, 'summary': '银月（眼熟）｜被… | PASS | [{'qq': '100000006', 'name': '银月', 'stage': '眼熟', 'affinity': 0.241, 'summary': '银月（眼熟）｜被… |
| 按语义查档案 | profile_zone.search 可调用 | [{'qq': '100000006', 'name': '银月', 'score': 3.666, 'affinity': 0.241, 'stage': '眼熟', 'sum… | PASS | [{'qq': '100000006', 'name': '银月', 'score': 3.666, 'affinity': 0.241, 'stage': '眼熟', 'sum… |

### 称呼

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 群名片解析 | profiles.call_of 可调用 | 测试群友 | PASS | 测试群友 |

### 人物

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 人物卡 | profiles.render_card 有内容 | 𠠀 𤠀（QQ 100000009）｜QQ群活跃成员｜最近：💛开心 祝群友生日快乐并带喵语气 | PASS | 𠠀 𤠀（QQ 100000009）｜QQ群活跃成员｜最近：💛开心 祝群友生日快乐并带喵语气 |

### 复读

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 同句刷屏 | group_scene.repeat_of 有复读 | ('', 0) | SKIP | 当前群没有复读数据 |

### 这句的意思

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 谐音/错别字 | gloss.gloss_of 可调用 | {'raw': '绷不住了', 'gloss': '', 'pairs': [], 'terms': [], 'conf': 0.0, 'source': 'none'} | PASS | {'raw': '绷不住了', 'gloss': '', 'pairs': [], 'terms': [], 'conf': 0.0, 'source': 'none'} |

### 白月光

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 群白月光 | white_moon.group_moon 可调用 | {'qq': '100000010', 'name': '100000010', 'score': 1498, 'style': '', 'src': 'edges'} | SKIP | 只验证可调用；没有给定输入→期望风格 |

### 状态

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 心情值 | mood.get_mood 可调用 | {'value': 22.134512175081678, 'label': '有点高兴', 'label_at': 1796379940.6497903, 'judge': {'… | SKIP | 只验证可调用；没有给定输入→期望心情 |

### 气氛

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 群现场总结 | group_scene.get_summary 可调用 | {} | PASS | {} |
| 气氛数据渲染 | atmosphere.render 出块 | ▍群里的气氛（最近 8 句，标签 LLM 读的；只作提示，不改心情） / · 整体：日常 / · 最需要被照顾：林穗岁，有点累 / · 接话注意：接住她 | PASS | ▍群里的气氛（最近 8 句，标签 LLM 读的；只作提示，不改心情） / · 整体：日常 / · 最需要被照顾：林穗岁，有点累 / · 接话注意：接住她 |

### 准备怎么回

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 意图=该接 | atmosphere.render 出「该不该接」 | ▍群里的气氛（最近 8 句，标签 LLM 读的；只作提示，不改心情） / · 整体：日常 / · 在聊：塔罗 / · 要回的那句：谁去 / · 该不该接：该接（只作提示） | PASS | ▍群里的气氛（最近 8 句，标签 LLM 读的；只作提示，不改心情） / · 整体：日常 / · 在聊：塔罗 / · 要回的那句：谁去 / · 该不该接：该接（只作提示） |

### 记忆

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 近期记忆 | memory_v2.recall 可调用 | [{'id': 'de61bad7cc9a', 'summary': '林穗岁在接小菌子说“真好呢”后问对方怎么了', 'text': '林穗岁：塔罗牌\n这是你之前的回复：塔罗牌… | PASS | [{'id': 'de61bad7cc9a', 'summary': '林穗岁在接小菌子说“真好呢”后问对方怎么了', 'text': '林穗岁：塔罗牌\n这是你之前的回复：塔罗牌… |

### 档案库

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 旧档 | archive.recall 有命中 | [] | SKIP | 当前档案库没有命中 |

### 图书馆

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 塔罗 | agent_client.recall 命中塔罗相关 | {'facts': ['Romero, Michael Lappert, Francesco De Toni, Bernardo García del Río, Qian Liu,… | FAIL | {'facts': ['Romero, Michael Lappert, Francesco De Toni, Bernardo García del Río, Qian Liu,… |

### 网页

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 塔罗牌是什么 | web_search 返回结果 | 【搜索时间】抓取：2026-12-04 18:30；事件时间以每条来源为准；来源没写事件时间的，不要当成「今天/最近发生」。 / 综合摘要（时间以来源为准）：塔罗牌是一种古老的占卜… | PASS | 【搜索时间】抓取：2026-12-04 18:30；事件时间以每条来源为准；来源没写事件时间的，不要当成「今天/最近发生」。 / 综合摘要（时间以来源为准）：塔罗牌是一种古老的占卜… |

### 检索路由

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 四层全查 | memory/archive/library/web 都进 | {'query': '测试', 'layers': [{'source': 'memory', 'status': 'ok', 'n': 1, 'cost_ms': 1.0}, {… | PASS | {'query': '测试', 'layers': [{'source': 'memory', 'status': 'ok', 'n': 1, 'cost_ms': 1.0}, {… |

### ask_user

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 发问题→用户回复 | 恢复同一轮 | (True, '用户回复：yes') | PASS | (True, '用户回复：yes') |

### ToolRegistry

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 插件 manifest | 扫描 + 排序 | ([(1, {'type': 'function', 'function': {'name': 'tarot_draw', 'description': '抽一张塔罗牌（22 张大… | PASS | ([(1, {'type': 'function', 'function': {'name': 'tarot_draw', 'description': '抽一张塔罗牌（22 张大… |

### portable

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| CustomHTTP 文本 | final + 出站 | {'status': 'final', 'reply_session_id': 'r_bf6b13503878', 'text': '好', 'style_used': '', '… | PASS | {'status': 'final', 'reply_session_id': 'r_bf6b13503878', 'text': '好', 'style_used': '', '… |

### DecisionStore

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 同会话同人 | 匹配 | DecisionRequest(decision_id='d1', session_id='group_1', reply_session_id='r1', question='?… | PASS | DecisionRequest(decision_id='d1', session_id='group_1', reply_session_id='r1', question='?… |
| 不串人 | 不匹配 | None | PASS | None |

### 已回

| 模拟输入 | 期望 | 实测 | 结果 | 证据 |
|---|---|---|---|---|
| 同一 mid 第二次 | 第二次判已回 | (False, True) | PASS | (False, True) |
