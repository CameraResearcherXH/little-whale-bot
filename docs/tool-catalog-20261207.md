# 工具目录与签名表（2026-12-07）

> 目标：常驻 330 字目录 + 搜索返回 30 字/条，替掉现在 5,146 字的 function schema。
> 依据：`TOOL_CATALOG`（services/llm.py:1259）+ `[[TOOLS|搜:词]]` 协议。

---

## 一、常驻目录（贴进 prompt，330 字）

```
▍工具目录（要用法就搜：[[TOOLS|搜:词]]，比如 [[TOOLS|搜:视频]]）
记忆：remember recall MEMO MEMORY PROFILE ARCHIVE LIBRARY CALL lore_add
查：SEARCH WHO HISTORY SUMMARY web_fetch ASKGLM hash_decode
看：look_image see_avatar video_understand vision_source
画：draw_image draw_from_pixiv pixiv_search
唱：sing SING VOICE
QQ：send AT LIKE POKE NAPCAT napcat_help napcat_call
表情：sticker:标签 STICKER sticker_save
猪猪：rollpig
玩法：girls_2d daily_luck petpet steam_judge genshin_bind/panel/team
安静：stay_silent chat_switch
自造：self_tool_write self_tool_run self_tool_file mytool_*
其它：DEEP LATER FOCUS ||| (不想回复)
```

**这一屏解决“她不知道自己有什么”。** 48 个能力全在，330 字。

---

## 二、搜索结果格式（30 字/条）

### 规则

```
1. 名字(参数) — 干什么 例：一句话场景
```

- 每条 ≤ 30 字
- 最多 3 条
- 带一个“什么时候用”的例子，不带参数说明（参数靠签名猜得到）

### 示例

**搜「视频」**

```
搜到 2 个（直接调就行）：
1. video_understand(url) — 看视频画面 例：B站链接让你总结
2. open_link(url, mode?) — 看链接是什么 例：短链→BV号+标题
```

**搜「唱」**

```
搜到 2 个：
1. sing(song, mode?) — 翻唱/清唱 例：来首晴天
2. VOICE — 这条用语音说 例：他说「发语音」
```

**搜「记忆」**

```
搜到 3 个：
1. MEMORY(词|时间) — 查近期记忆 例：还记得昨天说啥吗
2. PROFILE(名字) — 查某人档案 例：你了解小明吗
3. remember(text) — 记一条 例：记住我叫阿明
```

**搜不到**

```
没搜到「xxx」。能搜的分类：记忆 / 查 / 看 / 画 / 唱 / QQ / 表情 / 猪猪 / 玩法 / 安静 / 自造
```

---

## 三、完整签名表（12 类，50 条）

> 存进 `TOOL_CATALOG`，搜索时按行返回。不是每轮注入。

### 1. 记忆与档案

| 签名 | 说明 | 案例 |
|---|---|---|
| `remember(text)` | 记一条记忆 | 他说“记住我叫阿明” |
| `recall(q, days?)` | 查她记得的事 | “还记得上次说的吗” |
| `[[MEMO\|emotion\|text]]` | 记记忆（带情绪） | 聊到值得记的事 |
| `[[MEMORY\|词\|翻页n]]` | 查近期记忆 | “你记得我生日吗” |
| `[[PROFILE\|名字]]` | 查某人档案 | “你了解我吗” |
| `[[ARCHIVE\|词]]` | 查 30 天前旧档 | “以前聊过的” |
| `[[LIBRARY\|词]]` | 查外部书库 | “书里怎么说的” |
| `[[CALL\|bot\|user]]` | 记称呼 | “以后叫我老大” |
| `lore_add(text)` | 写群设定/梗 | “记住这个梗” |
| `profile_card(name)` | 档案卡+图 | “给我看看我的档案” |
| `profile_update(name)` | 写回档案 | 确认了稳定信息 |

### 2. 查东西

| 签名 | 说明 | 案例 |
|---|---|---|
| `[[SEARCH\|词]]` | 联网搜 | “这个梗什么意思” |
| `[[WHO\|名字]]` | 查群里的人 | “小明在群里吗” |
| `[[HISTORY\|n]]` | 往上翻记录 | “刚才说啥了” |
| `[[SUMMARY\|n]]` | 翻更早的概要 | “上午聊了啥” |
| `web_fetch(url)` | 开链接读正文 | “帮我做这个题” |
| `[[ASKGLM\|问题]]` | 让 GLM 先答 | 需要第二意见 |
| `hash_decode(h)` | 解 MD5/SHA | “这串哈希原文是啥” |

### 3. 看图看视频

| 签名 | 说明 | 案例 |
|---|---|---|
| `look_image(qq?)` | 看图里是什么 | “你看这个” |
| `see_avatar(qq?)` | 看头像 | “我头像好看吗” |
| `video_understand(url)` | 看视频画面 | B站链接让你总结 |
| `vision_source(qq?)` | 查图片出处 | “这图出自哪部番” |
| `open_link(url)` | 看链接是什么 | b23 短链 → BV 号 |

### 4. 画图搜图

| 签名 | 说明 | 案例 |
|---|---|---|
| `draw_image(prompt)` | 文生图 | “画只猫” |
| `draw_from_pixiv(desc)` | 以图绘图 | “画个纳西妲” |
| `pixiv_search(kw)` | 搜 P 站图 | “来点初音” |

### 5. 唱歌语音

| 签名 | 说明 | 案例 |
|---|---|---|
| `sing(song, mode?)` | 翻唱/清唱 | “来首晴天” |
| `[[SING\|歌名\|清唱]]` | 只唱人声 | “清唱一个” |
| `[[VOICE]]` | 这条用语音说 | “发语音” |

### 6. 操作 QQ

| 签名 | 说明 | 案例 |
|---|---|---|
| `send(text, at?)` | 说话（可 @） | 所有回复 |
| `[[AT\|名字]]` | 真 @ 他 | “@他一下” |
| `[[LIKE\|名字\|n]]` | 名片点赞 | “帮我点赞” |
| `[[POKE\|名字]]` | 戳一戳 | “戳他” |
| `napcat_help(api)` | 查 API 说明 | 要禁言/改名片 |
| `napcat_call(api,args)` | 执行 API | 禁言某人 |
| `[[NAPCAT\|api\|json]]` | 任意 API 标记 | 同上 |

### 7. 表情

| 签名 | 说明 | 案例 |
|---|---|---|
| `<sticker:标签>` | 发一张表情 | “来张无语” |
| `[[STICKER\|列表]]` | 看暂存表情 | “有啥表情” |
| `[[STICKER\|收\|n\|心情]]` | 收下表情 | 觉得好玩 |
| `sticker_save(tag)` | 收进库 | 同上 |

### 8. 猪猪

| 签名 | 说明 | 案例 |
|---|---|---|
| `rollpig(action, kw?)` | 抽猪/烤猪/图鉴 | “今日小猪” |

> action: today/yesterday/tomorrow/random/find/sty/week/catalog/roast_self/roast_member

### 9. 群聊玩法

| 签名 | 说明 | 案例 |
|---|---|---|
| `girls_2d()` | 二次元图 | “来点美少女” |
| `daily_luck(qq?)` | 今日运势 | “抽个运势” |
| `petpet(action,target?)` | 头像表情包 | “摸摸 @小明” |
| `steam_judge(link)` | Steam 锐评 | “锐评这个游戏” |
| `genshin_bind(uid)` | 绑原神 | “绑定 123456789” |
| `genshin_panel(char?)` | 查面板 | “查我刻晴面板” |
| `genshin_team(chars?)` | 队伍伤害 | “这队伤害多少” |

### 10. 安静与地盘

| 签名 | 说明 | 案例 |
|---|---|---|
| `stay_silent()` | 这轮不说话 | 别人互聊/没心情 |
| `chat_switch(action,target?)` | 静音/开/看列表 | “别理他 30 分钟” |

### 11. 自造工具（自造工厂）

| 签名 | 说明 | 案例 |
|---|---|---|
| `self_tool_write(name,code,desc)` | 写一个新工具 | 现有工具都干不了 |
| `self_tool_run(name,args)` | 跑自造工具 | 写完测试 |
| `self_tool_file(op,path)` | 看代码/log/存数据 | 报错了看日志 |
| `mytool_<名字>(...)` | 自造工具（自动挂载） | 写完立刻可调 |

**自造工具怎么进目录**

```
▍自造工具（你自己写的，数量不固定）
· 看有哪些：self_tool_file(op="list")
· 用法和普通工具一样，写坏了用 write 重写
· 别为已有工具能做的事重复造轮子
```

**关键：自造工具的 schema 永不常驻。** 数量会无限增长，只走目录 + `self_tool_file` 查列表。这正好是“目录 + 搜索”最适合的场景。

### 12. 其它

| 签名 | 说明 | 案例 |
|---|---|---|
| `[[DEEP\|理由]]` | 深想（几秒→60秒） | 复杂问题 |
| `[[LATER\|秒]]` | 等 N 秒再看 | 群里正在刷 |
| `[[FOCUS\|编号]]` | 标注在回哪条 | 多条 @ 你 |
| `\|\|\|` | 分条气泡（最多2条） | 想说两句 |
| `(不想回复)` | 不想接 | 同 stay_silent |

---

## 四、成本对比（实测）

### 搜索返回（18 个查询实测）

| | 旧（整行原文） | 新（签名） |
|---|---:|---:|
| 合计 | 3,658 字 | 1,771 字 |
| 每次平均 | 203 字 | 98 字 |
| 省 | — | **52%** |

### 每轮工具成本

| | 现在 | 只留 3 个协议工具 | 再精简 schema |
|---|---:|---:|---:|
| 常驻目录（▍00 工具） | 338 | 338 | 330 |
| 常驻 schema | 5,146（7.7 个） | ~2,000（send/stay_silent/ask_user） | ~500 |
| 搜索返回 | 203 | 98 | 98 |
| **合计** | **5,484** | **2,338** | **~928** |
| 能力覆盖 | 8 / 48 | 48 / 48 | 48 / 48 |

> 单个 schema 平均 668 字（5,146 ÷ 7.7）。`send` / `stay_silent` 的 description
> 现在各 600~900 字，其实 100 字就够——这是下一刀。

### 打分映射（同一套 tool_index，7/7 命中）

| 查询 | 命中 |
|---|---|
| 看视频 | video_understand 11.5 |
| 翻唱 | sing 6.4 |
| 查记忆 | recall 6.4 |
| 禁言 | mute_member 6.8 |
| 画图 | draw_image 5.1 |
| 运势 | daily_luck 10.1 |
| 找链接 | web_fetch 11.0 / open_link 9.0 |

**结论：签名表可以直接被现有的 IDF 打分器检索，不需要重写检索层。**

---

## 五、迁移对照：旧的 20 个块里跟工具有关的

| 旧块 | 字数 | 去哪 |
|---|---:|---|
| ▍00 工具 | 338 | → 常驻目录（330） |
| ▍03 查 | 351 | → 目录里 `SEARCH web_fetch` + 搜索返回 |
| ▍04 叫人 | 436 | → `send.at` 参数 |
| ▍05 称呼 | 310 | → `CALL` 签名 |
| ▍06 记忆 | 125 | → `MEMORY/PROFILE` 签名 |
| ▍11 QQ操作 | ~200 | → `NAPCAT` 签名 |
| ▍00c 我的地盘 | 312 | → `chat_switch(list)` |
| **合计** | **2,072** | **→ 330** |

---

## 六、验收

| 指标 | 现在 | 目标 |
|---|---:|---:|
| 工具相关字数 | 5,146 | ≤420 |
| 带链接轮次 open_link 调用率 | 0/2 | ≥90% |
| 「她不知道有没有 X」的回复 | 有（B站那轮） | 0 |
| 自造工具是否可见 | 只挂当前 8 个 | 目录里恒有入口 |
