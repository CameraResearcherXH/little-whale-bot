# 更新日志

## 2026-12-08（prompt 唯一化 / 表情语义路由 / 模型降级链）

- **同一段群聊在 prompt 里出现两遍**（用户：「我们现在看看是否 prompt 唯一了，
  不再两套颠倒了」）：真机一轮 12,931 字里，`system ▍当前段` 和 `user` 是**同一段**，
  逐行重复 32 行。根因是最后一条是图片、`text` 为空时，
  调用方 `current_text = _seg_records[-1]["text"] or text` 退回整段，
  `build_prompt` 于是认为「当前段」和「当前消息」是两个东西，各渲染一遍。
  `prompt_builder` 加重合检测（`_cur` 覆盖 `_seg` 就不再渲染 `▍当前段`），省约 2,000 字。
- **图片规则说了三遍**：`llm.py` 的「⚠️【背景：群友发了图片】」、
  「▍当前这条带了图片」、识图报告尾注，三条 system 都在说「别复述画面」，
  措辞还不完全一致。合并成一处：**尾注保留**（贴着画面描述，位置最好），
  「▍当前这条带了图片」整块删除，前一块只留行为规则（手势不是指令 / 题目别念题干 /
  专名别猜 / 表情包只当气氛）并吸收原来那块独有的「手势不是对我的指令」。
- **「准备怎么回」把系统规则当成对方原话**（用户：「她回答的没有接上之前的消息」）：
  真机群 100000016「真的不要吗 @大肥鱼」，她回「要什么呀，话说一半，尾巴都被你绕晕了」。
  trace 里写着 `晗雨落刚说「（上面每一条都要照顾到；答不了就直说…）」` ——
  那是 `segments.py` 拼在段尾的**规则**，被 `_v3_target_line` 取成了「最后一行」。
  现在过滤 `（` / `·` / `【必须回应` / `⚠️` / `带「` 等提示行，只取真正的消息行。
  另加一条：去掉 `@某人(号)` 后 ≤10 字的短句，明确写「先看上面最近 2~3 条它在接什么，
  别反问『你要什么』」。
- **同一个人两个名字**：群聊现场写「来当新娘」，`准备怎么回` 写「林穗岁」（档案昵称），
  模型以为是两个人，@ 也 @ 串。回复对象 == 说话人时，一律用说话人那条消息上的群名片。
- **收件人明确是别人也照回**：`▍这条消息的收件人` 里已经写了「**不是你**」，
  但那段话在「人称」块里，驱动回复的「准备怎么回」看不到。
  `_v3_brief` 新增 `addr` 参数，收件人是别人时直接写进准备怎么回：
  「⚠️ 但这条**不是对你说的**，是 X 对 Y 说的 → 别当成在叫你；真要插一句，
  别用「你」，也别 @ 错人」。同时校验现场「最后一条」的说话人是否与这一轮一致，
  对不上就不用（别人插话时不会把别人的收件人安到这条上）。
- **表情：标签表退出 prompt，改成语义路由**（用户：「搜表情可以根据判读的心情名词
  或者短语，来语义搜索 sticker 语义最接近的标签名词发表情。收表情也可以对接判读的
  心情名词或短语来命名收藏」）：40 个标签不再进任何 prompt，她直接写
  `<sticker:心里发酸>`；新增 `services/sticker_semantic.py` 四级匹配
  （短语表 → 心情档位名词 → 2-gram → 向量），实测「心里发酸→委屈 0.645」
  「有点想被抱一下→撒娇 0.696」「气到发抖→生气」「困得眼睛睁不开→困」，
  闲聊词（「今天几号」「你真是个天才」）不硬凑。收表情走同一套（`coerce_tag` 语义优先，
  旧关键词表退为兜底，「哈哈哈」不再被「笑→开心」抢走）。
- **群聊现场只给「她看过」的图带内容**（用户：「不是每张图都要带，而是她关注的处理过的」）：
  新增 `services/media_focus.py` 登记簿（TTL 30 分钟），只有 `look_image` /
  `vision_source` 明确看的那条、`video_understand` 处理的当前这条才补
  「[图片#mid] 内容：…（20 字）」；其余图只显示占位符。
  另修：从对话日志补现场时 `mid` 是合成的 `log-…`，真实消息号只在文本里，
  两种都认，否则登记永远对不上；图片识图文本也不再被当成线程话题
  （以前会出现「话题：内容：[NSFW] 五位动漫…」）。
- **本地节点没起 → 整条静默失效**（用户：「可能是 node 没开，我们可以写一套降级逻辑」）：
  真机 `LOCAL_LLM_URL=http://127.0.0.1:11434/v1` 是 connection refused，
  而八股打分/向量都是**直连本地地址**，挂了只在 debug 里留一句。
  新增 `services/aux_llm.py` + `services/embed.py` + `providers.chain()`：
  `aux/bagu : local → roleplay（复用主对话那家）`、`embed : local → dashscope`，
  60 秒熔断、绝不抛异常、拿不到就退规则兜底；`bagu_guard` 回显**真正打分的那家**
  （以前永远写 qwen2.5:7b）。`/测函数 向量` 看链路/熔断/缓存。
- **`/心情` 两套词表**（用户：「心情有个当前心情值，不是有对应心情名词吗」）：
  `/心情` 以前有 label 就显示 label、没有就落到「（还没写）平平无奇 / 还行」这种
  **硬编码文案**，和状态块/「准备怎么回」的 10 档名词对不上。统一走 `mood.label_for`。
- **「今日运势」给了塔罗总结**（用户：「群友艾特她看今日运势，结果给了塔罗牌每日总结」）：
  `tarot_today` 的描述里带「运势如何」两个字，和 `daily_luck` 撞车。
  三处互斥说明：`tarot_draw` / `tarot_today` 都写「运势 / 运气 / 抽签 = daily_luck，
  只有句子里出现『塔罗』才用本工具」，`daily_luck` 侧写「运势 ≠ 塔罗」。
- **「帮别人抽塔罗」被当成叫她**：群友 A @ B「帮抽一张塔罗牌」，她当成在叫自己，
  还 @ 了 A、把 B 的牌安错人。塔罗工具描述补：用户让**别人**去抽时那不是叫她，
  别抢着抽；真抽了 qq 填被点名的那个人，别填 @ 你的人。
- **杂项**：`_length_rule` 的气泡上限从 LEGACY 的 `MAX_BUBBLES` 统一到 `OUT_BUBBLES_MAX`
  （原来两套配置）；`▍概要·当前` 改名 `▍这一句的判读`（和「▍概要」撞名，
  同一份 prompt 里两个「概要」说的不是一回事）；`CTX_TOOLS` 300 → 460
  （工具菜单成了唯一入口，450 字上限会把尾部的决策行静默切掉）。

## 2026-12-05（P 图门控 / data 临时文件清理）

- **不再主动 P 图**（用户：「她老是p图，只有我要求 p 再 p 才合适」）：
  真机是老大说「摸摸头」，她就调 `petpet` 现场做了一张摸头表情包。
  两道保险：① `tool_index` 去掉 petpet 的「摸/拍/揉/头/贴贴/亲/抱/戳」触发词与别名，
  只留「P图/表情包/做表情/头像表情」这类明确点单；`vent` 意图也不再给 petpet 加分；
  ② `_tool_petpet` 里加 `_asked_for_meme()` 硬门 —— 当前这句没有明确要做图的说法，
  直接返回「不用做图，正常回话」，一个字节都不生成。
- **图里的字进历史**（用户：「看下我发给他的内容，上下文记了，我记得有前文概要折叠和
  历史消息啊」）：截图在 `data/dialogue` 里是 `text="[图片]"` + `vision="图里文字：…"`，
  但所有历史出口只读 `text` → 她回「截图里那哥们儿说的链接我没看清」，反过来问用户要关键词。
  新增 `dialogue_log.media_text()`（占位符 + 识图内容），`group_scene.seed_from_log`、
  `[[HISTORY]]` 的日志兜底、私聊 `_db_history`、NapCat 私聊历史（同人 ±2 分钟补 vision）
  全部改走它；`_db_history` 对识图报告先取 `图里文字：` 再截断（110 → 240 字）。
- **图片消息带号 + 识图缓存复用**（用户：「图片消息 id 的内容写上……下一轮看到的历史消息
  就知道内容了，也不用重新识图」）：识图落盘时把 `mid` 一起写进 `dialogue_log`，
  历史里渲染成「[图片#1966xxx] 内容：…」，她能直接拿这个号再查；
  `look_image` 先按 mid 查 `dialogue_log.vision_of()`，命中就回旧结论，
  不再跑视觉模型（省一次调用 + 十几秒）；「按人找图」那条路同样先用缓存。
- **同人「图 + 文」合并**（用户：「图和文字一起发了，结果她不知道」）：图在识别中时，
  同一人后续文字并入识图轮（`（他接着说：「…」）`），chat 不再单独回；别人插话整轮作废；
  识图失败/只看不回由 `_merge_fallback` 补回（最多等 120s）；私聊 `DEBOUNCE_SAME` 1.2 → 3.0。
  新增 `services/media_merge.py`（纯状态机），设计见 DESIGN §3.8 / ADR-047。
  实测：合并后的文本发给模型，回「这猫也太惬意了吧 键盘都成它的床了」。
- **抽了塔罗牌却不解说 / 对着已撤回消息回话**（用户：「alpha 发塔罗牌后她没解说」）：
  真机 10:55:41 牌面已经发出，第二轮解说卡在 90s 主请求超时 → 只回了「等我缓一下」。
  ① 主请求超时**重试一次**（短超时 35s）；② 撤回的消息不再进段、不再引用（真机：
  alpha 空 @ 撤回后她还引用着回了）；③ 工具检索词不再被**别人的表情包占位**抢走
  （`query` 曾是「（图片/表情）」→ tarot_draw 挂不上），并去掉行首时间避免按冒号切错。
- **问「15 条之前说过什么」她答不上来**（用户：「是否能在这轮顺便伸手翻下 20 条文」）：
  模拟测试（`scripts/test_history_recall.py`，假群 25 条 + 事实埋在第 15 条）——
  改前 prompt 里**根本没有**那条事实（历史块只有 8 条），真模型回
  「这个我还真没听到」还编了一句；`_history_slice('20')` 本身翻得到。
  改后：`recall_score()` **加权打分**（「叫什么来着」5 分、「还记得」4 分、
  「刚才/之前/上次」2 分、「那个」1 分、疑问尾巴 +1、长段落 −2，
  阈值 `RECALL_SCORE_MIN=3`，用户：「别用正则硬匹配，搞个打分」）命中
  → **这一轮自动翻 20 条**塞进 prompt（离当前消息最近），
  并明令「翻到了就说、翻不到才说往前翻了 20 条也没有，不许说没听到/折叠了」。
  实测回复：「布丁呀，三岁的橘猫，你刚还嘴硬说它不胖，就是毛厚」。
- **复读/翻唱 BGM 乱、男女声没分离就变声**（用户 2026-12-05）：
  真机日志 `分段 30 超过上限 24 → 回退单音色` + `pitch=0` → 整首一套女声，
  男声段等于没变。`node.py`（算力机，用户自己合入）三处改动：
  ① F0 逐帧先做 5 帧中值平滑再判男女（假翻转少一半，30 段 → ~12 段）；
  ② 段数超上限时**合并到上限**，不再回退单音色（合并牺牲几个切换点，
     比整首错好）；
  ③ `process_rvc_task` 不再把 `with_inst` 硬写成 True —— 语音复读是纯人声，
     强制开伴奏会让 Demucs 从人声里榨出一轨伪伴奏当 BGM 混回去，就是「BGM 很乱」。
  回归：`scripts/test_mixed_segments.py`（合成 12 段对唱 → 判出 12 段；
  上限压到 8 → 合并成 8 段且时间轴连续；单一女声不误判）。
- **第二次看：混声结果像「走单音」**（用户 2026-12-05，`rvc_1796448586_80`）：
  Qwen 判 female、全曲 p50=184Hz，却切出 5 个「男声」段
  （p50 79/155/140/133/131Hz，时长 2.0/1.3/1.0/11.7/2.5s，合计 18.5s/227s=8%），
  被 +12 硬抬一个八度 → 一段正常一段跳调。这些是**同一位女声的低音区 + 八度误判**
  （女声段 p50 304Hz 也是 152Hz 翻倍）。`node.py` 再加两道闸：
  ① `MIXED_MIN_MALE_SEG_SEC=3s`：短于它的男声段并进邻居按女声处理；
  ② `MIXED_MIN_MALE_RATIO=12%` / `MIXED_MIN_MALE_SEC=10s`：男声占比不够就整首按单音色。
  实测该曲会走单音色（正确），真对唱（男 86.8s/227s=38%）不受影响。
- **对唱分段改用「耳朵」听**（用户 2026-12-05：「这种对唱不要用频率判断，
  要用语音识别去听，让她去分段」）：F0 在真人声上会八度跳（152Hz→304Hz、
  158Hz→79Hz），分段边界跟着乱。新增 `_segments_by_audio()`：
  整首按 `MIXED_ASR_WIN=15s` 切窗（最多 24 窗、4 路并发），每窗送
  Qwen-Audio 问「谁在唱」（male/female/both/none），按答案合并成段；
  **标签靠耳朵、音高仍用本地 F0 统计 p10/p50/p90**。
  有效标签不足一半或接口失败 → 自动退回 F0 分段（`MIXED_ASR_SEG=0` 可整体关掉）。
  实测（打桩）4 窗男/女/男/女 → 正确切 4 段并进 mixed。
- **男声段还是「没变掉」**（用户 2026-12-05，`rvc_1796451554_134`）：
  耳朵分段生效了（16 窗听出 3 个 male 段），但三段 p50 = 276/309/**152**Hz，
  median 276Hz（前两个是女声翻倍）→ 「已进女声区」判定通过 → 全给 pitch=+0，
  152Hz 那段原样进女声模型，听起来还是男声。
  改：**逐段**判而不是只看全局 median —— 每段算 `p50 * 2^(pitch/12)`，
  仍在男声区（< `F0_FEMALE_MIN`）就再抬一个八度，最多抬 3 次。
  实测该组：276/309Hz 保持 +0，152Hz 那段 +0 → **+12**。
- **用户 2026-12-05 的四条反馈**：
  ① **「整首」也是 90 秒**：加时长日志（`[MEDIA] 成品时长：语音版 90.0s｜完整版 ...`），
     并且「完整版不比语音版长/大」时不再登记整首（song_cover 按体积、media_skills 按时长）。
  ② **同一首正在加工时不重复唱，而不是长时间拒绝**：`_sing_dup_reason` 改成
     「还在跑 → 挡；跑完了只有 60 秒内还挡，之后允许再点」（原来 15 分钟都拒绝）。
  ③ **成品文件名**：新增 `_safe_name` / `_rename_cover`，有歌名就叫
     `歌名_cover.mp3` / `歌名_cover_full.mp3`，不再是 `out_rvc_xxx` / `cut`。
  ④ **群头衔她只嘴上答应、不真改**：群聊 43 个工具抢 8 个槽，加上 `_TOOL_PIN`
     钉住上一轮的选择，管理工具经常根本不在挂载列表里。现在
     `mute_member` / `unmute_member` / `set_member_title` **无条件常驻群聊**
     （必须放在 pin 之后追加，早加会被覆盖），群聊预算 6 → 8；
     另外 user 填「我 / 自己」会翻成说话人的 QQ，`给我个头衔` 能直接执行。
- **复读能跑、翻唱跑不了**（用户 2026-12-05：「明明这条链路跟复读完全一样」）：
  日志 `[SONG] 本地翻唱异常: ImportError: cannot import name 'capabilities'`。
  根因：服务器上**漏部署了 6 个 services 模块**
  （`capabilities` / `local_cover` / `local_draw` / `local_rag` / `local_reflect` /
  `local_tts`）—— 之前只按「改动过的文件」同步，从没全量比对过。
  翻唱第一步就要 `from services import capabilities`，直接炸；复读不走这段，所以只有翻唱坏。
  处理：① 补部署 6 个模块（都是标准库依赖，不会拖慢启动）；② 把这段改成
  **开关缺失就当走算力机**，不再 `return` 掉整条翻唱；③ 清单从 126 补到 132 条。
- **卡片音频复读「卡住了」**（`rvc_1796455915_289`，用户 2026-12-05）：
  算力机日志 `📥 [vocal] 下载中` → `❌ [inst] 服务器 404` → 任务失败。
  根因：`rvc_convert_file(with_inst=True)` 把任务类型写成 `rvc_mix`，
  那是**旧两段式** —— 要求服务器先分离好、再用 `extra_input` 传一条 inst 过去；
  这里没传 → 算力机下载 inst 直接 404。改成 `cover`
  （算力机自己 Demucs → RVC → 混音，一条到底）。
- **群管理能力**（用户 2026-12-05：「她成为管理了，应该能禁言/解禁/改头衔」）：
  新增三个固定工具 `mute_member` / `unmute_member` / `set_member_title`，
  直接转 `services/napcat_tools.execute`（沿用 ADMIN 级权限：主人或 ADMIN_QQS 才放行）。
  不走 `napcat_call` 是因为那条路要先 `napcat_help` 查 API 名，群里工具只挂 top-6，
  两个 meta 工具经常挤不进去 → 她「不会禁言」。实测三个工具在群聊都会被挂上。
- **混声改成「拆轨」流程**（用户 2026-12-05 定的方案）：
  「先人声分离 → qwen 听男女 → 男女拆成两套音频 → 女声走女声变声 →
   男声对标女声的调、跟着女声走避免离调 → 变完男女拼回 → 再合跟调后的 BGM」。
  新增 `_rvc_split_gender()`：按分段把「另一性别」的区间静音（`volume=enable`），
  得到两条互补音轨 → 各跑 **一次** RVC（不再 11 段 11 次，接缝不跳）→
  RVC 输出按同一掩码再擦一次边（防静音段吐杂音）→ 两条相加拼回 → 走原来的混音。
  `MIXED_RVC_MODE=split`（默认）/ `seg`（退回逐段）。
  兜底：男声段音高跨度 > 12 个半音（八度误判）时，一条轨一个 pitch 顾不过来，
  自动退回逐段。实测 8 组测试全过（拆轨后男/女区间各自静音、拼回两段都有声）。
- **「让她复读音频」不行**（用户 2026-12-05）：日志里 6 小时没有一条 `[MEDIA]`
  → 入口根本没触发（rvc 技能开关是 True，不是变声失败）。三个洞：
  ① 私聊完全不接（`_media_defer_ingress` 只认 `GroupMessageEvent`）；
  ② 「发一条语音 + 文字说复读」→ `_event_media_kind` 不认 `record`，直接 return；
  ③ 纯文字「把刚才那条语音复读一下」→ 没引用就不知道是哪条。
  改：入口接受 `PrivateMessageEvent`（`session_key=private_{uid}`）；
  `_event_media_kind` 认 `record`；新增 `_remember_voice()` 记每个会话最近一条语音
  （5 分钟内有效），没引用时按它复读；`_sing_card_ingress` 只在群聊走。
  回归：`scripts/test_voice_repeat.py`（群/私聊引用、语音本体、纯文字、普通聊天不误伤、
  没文件时有兜底话）6 组全过。
- **子 agent 没有降级 / 失败不汇报**（用户：「每个子 agent 都要有降级功能，
  处理失败或者卡住要对主 LLM 有个汇报，否则某些子 agent 没部署，任务过去永远阻塞」）：
  新增 `services/subagent.py` —— `run()`（硬超时 + 异常兜底 + 记账，永远有返回值）、
  `report()`/`render()`（本轮的失败单渲染成 prompt 段，由 `call_llm` 注入）、
  `watch_loop()`（跑超 `SUBAGENT_STALL_SEC=60s` 记「卡住」，只记账不杀任务；
  用 `on_startup` + 首次 `begin()` 懒启动 —— 真机验证容器重启后
  `on_bot_connect` 不一定再触发，只挂那个会永远不启动）。
  接入：`_run_tool_calls` 的裸 `await handler(args)` 改成 `subagent.run`
  （普通工具 `SUBAGENT_TIMEOUT=90s`，hold 工具 `SUBAGENT_HOLD_TIMEOUT=600s`，
  超时回【工具失败·超时】）；`reply_pipeline._step` / `fail` 的每个阶段
  超时和异常都写汇报单；registry 超时也记一笔。
  回归：`scripts/test_subagent_degrade.py`（sleep 60 的假工具 2s 被掐断、
  抛异常的变【工具失败】、汇报单含超时/失败不含成功、inflight 可见、
  「卡住」可写入、打分判定 8 条全对）。
- **`scripts/clean_data_temp.py`**：data 下的临时产物清理（`temp` / `temp_img` /
  `temp_audio` / `images` / `uploads` / `llm_trace` / `diag` 按目录 TTL，默认 dry-run，
  `--yes` 才删）。线上实测一次清掉 1900 个文件 / 576MB（temp_audio 546MB 是大头）。
  表情库、档案、记忆、三方资源目录一律不在扫描范围。

## 2026-12-04 深夜（图片发送 / 工具挂载 / 好感写入）

- **带图工具发不出去**（用户：「function 注册的发送带图片的工具可能都不太能发送」）：
  真机日志是 `ActionFailed(retcode=1200, Timeout: NTEvent ... sendMsg)`。
  两个根因：① 表情走 `base64://`，8MB 动图变成 11MB JSON 走 WS；② NapCat 的
  `sendMsg` 超时 = `baseTimeout + 体积/uploadSpeedKBps`（默认 10s + 256KB/s），
  8MB ≈ 42s，而 bot 侧 `API_TIMEOUT` 只有 30s。
  修法：`sticker_sender` 改走 `file://`（bot / napcat 共享 `./data`，绝对路径一致），
  超过 1.5MB 先 `_shrink()` 瘦身（静态图转 JPEG，动图降帧降分辨率），file:// 失败
  再退回 base64；部署侧 `API_TIMEOUT=120`、NapCat `baseTimeout=30000 /
  uploadSpeedKBps=48 / maxTimeout=600000`。实测 8MB 动图 1.3s 发出（retcode 0）。
- **「手枪图」不认 / 「抽个小猪」只嘴上说**：`petpet` 别名只有「摸摸/摸头」、
  触发词没有「手枪」，rollpig 只命中「猪」=2 分；而 `tools_for` 的 pin 逻辑
  要触发分 ≥4 才重选，于是继续沿用上一轮工具集 —— 两个工具根本没挂上。
  `tool_index` 补齐 petpet 的 15 个动作（含手枪/头像/表情/P图）和 rollpig 别名；
  pin 失效条件改为「最强触发命中的工具不在钉住集合里就重选」。
- **`/好感写入`（主人专用）**：`profiles.set_affinity()` 直接覆盖好感并清零当日额度，
  之后照常 `bump_affinity` 累计；支持 `@人` / QQ 号 / 群里能对上的名字，
  越界自动夹到 `-1 ~ 1`，`AFF_MODEL=v2` 时同步重置 `aff_traces` 锚点。

## 2026-12-04 晚（鱼八股返工 / 工具候选分 / 文档补齐）

- **鱼八股最终语义打分**：新增 `services/bagu_guard.py`，Qwen2.5-7B 用「女人，」
  探针给最终回复打分（score/boss/bagu/short/probe/reason）；高分由主 LLM 返工一次，
  保留 `<sticker>` / `[[THINK]]`。默认 `BAGU_SCORE_MODE=block`，可切 `shadow`。
  trace：`data/bagu_trace.jsonl`；详见 `docs/bagu-guard.md`。
- **工具候选分**：`tool_index.score_parts/search_scored` + `registry.rank_candidates`；
  `tools_for` 记录 top12 候选，`call_llm` 追加 `▍工具候选（只给分，不替你选）`；
  工具执行结果记 `TOOL_CTX["tool_outcomes"]`。
- **核心工具收缩**：`_TOOL_CORE` 从 6 个缩到 `send/stay_silent/ask_user`，
  修复 6 个 core 吃满 `RET_TOOLS_TOP=6`、动态检索挂不上的问题；
  `web_fetch/tarot_draw/tarot_today` 改为高分候选；零分工具不再填动态槽位。
- **上下文候选 trace**：`reply_pipeline.trace["candidates"]` 记录 anchor/memory/
  library/meme/intent；`memewiki.scan` 增加 `match/match_score`。
- **引用锚点**：`quote_candidate` 给 `anchor_score=0.90`，只作候选，不替主 LLM 选。
- **图书馆门控修复**：门控看原文/总结，不看 compact 后的 seed，避免「上次/之前」
  被 `_STOP` 删掉后图书馆整条路跳过。
- **部署文档**：新增 `docs/deployment-matrix.md`（NapCat/SnowLuma、本地 RAG、
  node RAG、功能矩阵、小模型脚本、部署脚本）；新增 `docs/releases/2026-12-04.md`；
  新增 `docs/bagu-guard.md`。
- **文档索引**：`docs/README.md` / 根 `README.md` 补部署总表、鱼八股、版本说明。
- **已知未落地**：心情/好感进工具选择仍未接（用户决定先不做）；Agent Flow v4
  仍是 hybrid，不是全量。

## 2026-12-04（塔罗帮抽 / 今日总结 / Agent Flow v4 地基）

- **帮别人抽认不出人**：模型常把群聊标签 `白饭团子(4966)`、`@白饭团子`、
  `QQ4966` 原样传给 `tarot_draw.qq`；`_resolve_qq` 现在先清洗再查名册，
  名册不可用时用 `group_scene.names_of` 缓存兜底；解析不出仍不猜。
- **今日总结不在工具里**：`tarot_today` 加入 `_TOOL_CORE`，不再被 top6/pin 挤掉；
  用户说「塔罗总结/今日塔罗」时模型能稳定拿到工具。
- **总结名字错**：`today_summary(gid=...)` 支持显式群号；
  `/塔罗总结` 命令和 `tarot_today` 工具都会传 `gid`，不再退回 QQ 昵称。
- 新增 `scripts/diag_tarot.py`：从 bot 日志和 `data/pipeline_last.json`
  看 tarot_draw / tarot_today 是否挂载、是否请求、是否补牌义。
- **Agent Flow v4 地基**：`contracts.py`、`adapters/`、`tooling/`、`backends/`、
  `reply_session.py`、`context/style.py`、`context/meme.py`；
  默认 `RUNTIME_MODE=nonebot`，现有 `plugins/chat` 行为不变。
- **影子运行**：`AGENT_FLOW_MODE=shadow` 时，主链路仍走旧逻辑，
  额外构建 `ReplySession` + 风格/梗候选并记 `[AGENT-FLOW]` 日志；
  默认 `off`，不影响回复。
- **本地联调**：新增 `scripts/simulate_agent_flow.py`，
  覆盖 final / tool / WAITING_USER / resume / STYLE / MEME / ToolRegistry /
  Adapter / DecisionStore / 硬件推荐，当前 23 项 PASS。
- **线上验证**：`docs/verification-report-20261204-tarot-shadow.md`。
  真实日志里 `tarot_draw` 13 次、帮别人抽 3 次成功解析完整 QQ；
  部署后 `tarot_today` 已在 tools 列表，`today()` 返回 12 人并成功渲染卡片；
  `AGENT_FLOW_MODE=shadow` 已在线上输出 `[AGENT-FLOW]` 日志。
- **ask_user 接线**：`services/ask_user.py`。
  `ask_user` 进 `_TOOL_CORE`；发问题后挂起当前 tool loop；
  `plugins/chat` 的 `early_observe` 捕获用户回复，作为 tool 结果回填同一轮；
  主入口用 `is_consumed` 防止同一条回复重复排队。
  本地联调 26 项 PASS；线上容器内 `_run_tool_calls` 验证通过。
- **ToolRegistry 接 tools_for**：插件 manifest 在 `plugin_registry.register_all`
  时同步进 `ToolRegistry`；`llm.tools_for` 的排序入口改为
  `registry.rank_specs()`，异常自动退回旧 `tool_index`。
  本地联调 27 项 PASS；线上 registry 已收 `picsearch/tarot_draw/tarot_today`。
- **style/meme 进主回复**：`style_packs.render_menu` 给候选加 `S1..S5`；
  `prompt_builder` 在语气候选/浅思考里说明可选标记；
  `llm.call_llm` 在二次加工前后各剥一次 `[[STYLE|S1]]` / `[[MEME|梗|use]]`，
  只记 `[STYLE-CHOICE]` / `[MEME-CHOICE]`，绝不发到群里。
- **RetrievalRouter**：`services/retrieval_router.py`。
  `recall` 默认走 memory（近 30 天）→ archive（30 天以前），
  合并去重后返回 `source/status/hits/confidence/cost_ms`；
  `recall` 新增 `layer=auto|memory|archive`。library/web 暂不塞进来。
  本地联调 29 项 PASS；线上 `search("塔罗")` 返回 3 条近期记忆。
- **portable 入口**：`services/portable.py` + `portable_app.py`。
  CustomHTTP 入站 → ReplySession → ToolRegistry → ChatAdapter 出站；
  支持 `WAITING_USER` 与 `decision_id` 恢复；不依赖 NoneBot。
  本地联调 32 项 PASS；`portable_app` 可导入，tools=4（send + 3 个插件）。
- **shadow 性能修复**：`prompt_builder` 把本轮风格候选写进 `TOOL_CTX`，
  `agent_flow_shadow` 直接复用，不再重复查 style_packs。
  线上日志从 `style=query / 6639ms` 降到 `style=reuse / 97ms`。
- **ToolRegistry 执行入口**：新增 `TOOL_EXEC_MODE=legacy|registry`。
  `registry` 模式下，有 manifest 的插件走 `ToolRegistry.call`/gateway；
  无 manifest 的内置工具仍走旧 handler。线上已设 `TOOL_EXEC_MODE=registry`，
  `tarot_draw` / `tarot_today` 容器内验证通过，hold 卡片仍进待发列表。
- **RetrievalRouter 四层**：`recall` 新增 `layer=library|web|all`。
  library 走 `agent_client.recall`（约 4~5s），web 走 `web_search.fetch_web_search`；
  `auto` 仍只查 memory+archive，慢层必须显式点名。
  本地联调 33 项 PASS；线上 library 返回 3 条、web 返回 Tavily 摘要。
- **CustomHTTP ask**：`CustomHTTPAdapter.ask()` 支持同步 decision_request；
  桥接层在 webhook 里返回 selected/text，不支持时仍降级成文字选项。
  本地联调 34 项 PASS。
- **AGENT_FLOW_MODE=on 线上 hybrid**：`call_llm` 外层建 ReplySession，
  生成仍走 `_call_llm_legacy`，但会 finalize/close 并落
  `data/agent_flow/outcomes.jsonl`；日志 `[AGENT-FLOW] ... on-hybrid`。
  线上已开 on；`AGENT_FLOW_MODE=shadow` 时仍只跑影子。
- **P0 插件安全第一批**：
  · `PLUGIN_TRUSTED_DIRS`：`bot.py` 不再 `load_plugins("plugins/third")` 全量 import；
    默认只加载当前 10 个显式信任目录，新目录必须手动加入。
  · `TOOL_AUTO_DISCOVER=0` + `TOOL_TRUSTED_PLUGINS=picsearch,tarot`：
    function-calling 插件默认只注册显式信任项。
  · `permission` 强制：`ToolRegistry.call` 已执行 safe/owner/confirm 兜底；
    `confirm` 未完成确认时拒绝，不静默执行。
  · `TOOL_HTTP_ALLOWLIST`：HTTP 工具默认拒绝，域名必须在白名单。
  · `TOOL_MAX_CALLS_PER_TURN`：进 `core/tuning.py`，`_run_tool_calls` 强制 6 次上限。
  · `ReplyOutcome.tools_used` 开始记录实际工具名。
- **P0 插件安全第二批（2026-12-04）**：
  · 安装/加载前静态扫描：`eval/exec/os.system/pickle.loads/marshal.loads`
    默认 `PLUGIN_AUDIT_MODE=block` 直接拒绝；`subprocess/外联` 只告警。
    `bot.py`、`plugin_registry.register_all`、`scripts/plugin_cli.py install` 三处都接。
  · 子进程隔离：`plugin.toml` 可写 `sandbox = true`，无状态 python 工具走
    `services/tooling/sandbox.py`；`PLUGIN_ISOLATE=0` 可回退主进程。
    有状态（要 bot/event/TOOL_CTX）的插件仍主进程，靠 permission + 审计兜底。
  · 工具返回值硬截断：`services/tooling/limits.py` 限制 depth/items/str/bytes；
    `gateway.normalize` 和 `ReplySession.append_tool_result` 都裁剪，防一条结果撑爆下一轮。
  · `AGENT_FLOW_MODE` / `TOOL_EXEC_MODE` / `PLUGIN_AUDIT_MODE` / `PLUGIN_ISOLATE`
    进 `core/tuning.py`；`check_tuning --strict` 现在 PASS（550 参数）。
  · `ContextBuilder`：`services/context/builder.py` 统一把
    memory/mood/profiles/style 转成 `ContextSlice`；portable 复用同一份记忆/心情/人格。
  · WAITING_USER 快照：`ReplySession.to_snapshot/from_snapshot` +
    `services/session_store.py`；portable 重启后可按 decision_id 恢复同一轮。
  · NoneBot `ask_user` 也落最小快照；重启后用户回复会带
    「上一轮问过什么 + 用户回答」进入普通聊天轮继续，不再静默丢掉。
  · `picsearch` manifest 标 `sandbox = true`，线上真实走子进程；
    无状态工具可照此开启。
- **回复人称 / 看图 / 引用 @（2026-12-04 真机）**：
  · 「你养我 / 你管我饭」被答反：`PERSONA_RULE` 增加主语规则；
    `build_prompt` 命中该句式时追加「这句话的主语（防答反）」块，
    明确「对方要你养他，回答是『我养你』」。
  · 图片/动图不再先发「这条图我正在看」：`MEDIA_ACK_IMAGE=0` 默认静默识图，
    处理完直接正式回复；视频/卡片等长任务仍保留 ack。
  · 引用图片 + @ 同一条消息：`media_tasks` 新增 `req_mid`，
    唤醒回答优先引用「请求消息」（含引用和 @），不再只引被处理的图片。
  · 识图 prompt 要求直接写「棺木/棺材」及数量，招牌商品名与画面冲突时
    写「文字与画面冲突」，避免把棺材描述成「长条状物体/腊肉」。
- **审计闭环（2026-12-04 晚）**：
  · `ReplySession` 自己累加 `tools_used/tool_evidence`，`close()` 不再写死空列表；
    portable 的 outcome 也有工具/证据，不再依赖 `llm` 事后补。
  · `reply_pipeline` 把「已回」判断提到三路检索之前；已回消息不再白跑记忆/图书馆/档案库。
  · `DESIGN.md` 补 §0.2 运行形态（legacy/hybrid/portable + lane + 安全边界）、
    §2 补 v4/块级报告/风格两池、§3.7 补新层口径；`MOOD_JUDGE_MAX_PER_HOUR` 改成代码实际的 60。
  · 文档参数总数统一为 550；`check_tuning` 新增「文档数字 == DEFAULTS」断言，
    防 418/543/550 继续漂。
  · `agent-flow-v4-design` 写准三处：confirm 在 portable 是拒绝、不是降级；
    重启恢复是 portable 完整/NoneBot 降级；sandbox 不隔离文件系统/网络，静态扫描不是安全边界。
  · 图书馆短查询召回进 `docs/backlog-20261202.md` P1。
- **错字/同音字纠偏（2026-12-04 晚）**：
  · 真机：她上一条说「高端私活」，老大打成「高端死活」；她把「死活」和旁边刷屏的
    「烧冥币」硬拼成「五百亿冥币」。
  · `PERSONA_RULE` 增加「错字/同音字先按引用/上一句/自己上一条纠正，不要把旁边梗硬拼」。
  · `build_prompt` 对「死活 ↔ 私活」增加确定性纠正块：
    按「高端私活」理解，不接死亡/冥币/阴间梗。
  · `atmosphere` 的 `asks/tip` 只写【要判断的这句】本身，不再把别人的
    「帮我点原味鸡」并进「这句要什么」；避免把当前话题和刷屏梗硬拼。
  · 新增 `services/context/anchor.py`：从〔引用…〕确定性提取引用锚点；
    summary / intent / `build_prompt` / `_v3_now_block` / `_v3_brief` 都优先用它，
    不再让窗口里别的线程抢当前句。
  · `AGENT_TRACE=1` 时把 summary / intent / conv_state 的完整 prompt 落到
    `data/agent_trace/*.jsonl`，和主 LLM `llm_trace`、mood_judge trace 对齐。
- **审计第二轮收口（2026-12-04 晚）**：
  · `pipeline-map.md` 删除快速通道三处反话：§3 改成“已删除（ADR-038）”，
    D13 标“已废弃”，P2 不再排 D13。
  · `DESIGN §0.2` 改成“代码默认 AGENT_FLOW_MODE=off；线上 .env 设为 on”。
  · `agent-flow-v4 §26.2` 明确 ContextBuilder 是适配器、取数待拆；
    新增 portable 状态边界：只读 memory/mood、不跑判读、record 不写 memory_v2。
  · `portable/session_store/decisions` 的关键 `except: pass` 改成 logger.warning，
    快照写/删失败、decision 落盘失败不再静默。
  · `docs/README` 补齐 36 篇历史/审计/验证文档；新增 `scripts/check_docs_index.py`
    并接入 `verify_all.py`。
- **块级路由报告**：`scripts/audit_blocks.py` 生成
  `docs/block-routing-report-20261204.md`，覆盖 15 类入口 + 14 个流水线块
  + 检索/工具/portable/decision。报告改为 PASS/SKIP/FAIL 语义：
  当前 37 PASS / 4 SKIP / 1 FAIL；图书馆“塔罗”返回论文作者，判 FAIL。

## 2026-12-03（心情单位对齐 / 锚点单次上限 0.2→0.1）

- **`peak_event` 单位错位**：`mood_history.delta` 是内口径 ×100（外口径 0.025 → 2.5），
  `MOOD_PEAK_MIN_DELTA=0.03` 是外口径，以前直接比较 → 门槛等于没开。
  现在先 `/100` 换回外口径再比；返回的 `delta` 也变回 ±1（下游只用正负）。
- **`MOOD_ANCHOR_MAX_MOVE` 0.2 → 0.1**：锚点单窗最多挪 10 点（原来 20 点）。
  线上 24h 锚点流水 max 20.0、7d 有 108 条 >15；改后 15min max 10.0、无 >10。
  5 分钟累计仍可能到 -35（锚点每窗都触发），下一步看 `MOOD_ANCHOR_WEIGHT`。
- **回复语料两池（`services/style_packs.py`，ADR-045）**：
  - 从 `data/dialogue/*.jsonl` 的 `kind="bot"` 挖她自己的回复，清洗/打标/去重后落
    `data/style_packs/bot.jsonl`（默认 400 条，14 天，24h 自动重挖）；
  - 两池：性格（可爱/傲娇/温柔/毒舌/普通，按人格白名单，2 条）+ 梗串子
    （始终摊开、最多 2 条；安慰/正经时 prompt 提示别选，不硬过滤）；
  - `prompt_builder` 产出 `▍语气候选`（≤340 字）候选菜单，由 API 按人设底色/
    心情/好感/场景自己选；不预选、不拼句子；明确「烦/被冒犯时阴阳/怼可以用，
    但别骂人」；
  - 新增 `data/style_packs/seed.jsonl`（37 条人工种子，补温柔/毒舌/阴阳/凡尔赛）；
  - 新增 `scripts/retag_style_packs.py`：用 LLM 给 400 条重打 scene/tone/style/quality
    （2026-12-03 已跑一遍）；
  - 新增 `▍这句怎么回（内部想，不要输出）` 浅思考块；
  - **修关键 bug**：`style_cand` 以前只产出、没注入（llm.py 注入清单漏了），
    现在和 `tone_think` 一起在 depth 区、当前消息前注入；
  - **向量补充**：`scripts/style_packs_index.py` 用 DashScope `text-embedding-v4`
    给语料建索引；`style_vec.scores()` 查询余弦，菜单额外塞一条
    `[语义·风格·语气]` 候选（梗不一定带梗词，BM25 不够）；
  - 记忆块每行加 `[记忆]` 标签；候选加 `[候选]` / `[语义]` 标签；
  - **草稿→向量检索→二次加工**：`STYLE_POLISH=1` 时，吐槽/接梗/心情低的草稿
    会拿去向量检索最贴的语气样本，再让模型改一遍；只改第一个气泡，
    `|||`/`<sticker>` 原样保留，失败/不贴保留草稿；
  - **本地梗百科**：`data/memewiki/memes.db`（6792 条，cnmeme.wiki 同源），
    流水线按标点切词扫梗，命中注入 1~2 条「怎么接 + 含义」；
    运行时只读不联网，更新用 `scripts/sync_memewiki.py`；
  - 表情包/动图没叫她时默认沉默，不点图里的具体角色/动物/动作
    （真机「青蛙这一下属于偷袭」：青蛙来自当前动图识图，不是历史串台）；
  - LLM 日志加 `🧾 无状态调用：n_msgs=… prompt≈… 字`，
    方便确认每次都是新建 messages，没有 conversation_id；
  - 「叫我宝宝吧 / 以后都叫宝宝就行了 / 你可以叫我X」由流水线确定性写入
    `callname`，不再只靠模型自觉写 `[[CALL]]`；解决下一轮又退回群名片；
  - `web_fetch` 升为核心工具（不再被 top6 工具选择挤掉），并在说明里明确
    「做题/自测链接必须自己拼提交 URL 调它，不许回『你自己拼』」；
  - 引用 B 站卡片说「复读音频」新增 `card_audio` 路径：下载视频 → ffmpeg 抽 mp3
    → 有 RVC 用她的声音，没有就发原音；引用原卡片发出；
    - 引用卡片说「复读」即走音频，不再要求句子里带「音频」二字；
    - trim 返回 tuple 被误当真值，导致 `cut.mp3` 不存在 → 已修；
    - 语音发送加 30s 超时，超时改发音频文件，避免任务永远不 wake；
    - 纯文本里的 B 站链接 + 「复读」也走 card_audio，不再只认引用卡片；
      普通看视频/视频卡片路径不变；
    - 音频超过 90 秒只发前 90 秒，并补一句
      「这段有 X，太长了，我先发一部分；要完整版再跟我说」；
      trim 不可用时用本地 ffmpeg 截，绝不把整段当「一部分」发；
  - 「V我50」被读成「五块」：post-rule 明确金额按原文读，并在输出层加
    `_fix_amount_misread` 兜底（仅当前句含 V我50 时生效）；
  - 视觉回复加护栏：图里没出现的游戏名/版本名/活动名/专有名词不要猜；
  - 冷启动回退 `style_vault` / 人设卡原文，不删底座。
- **RAG 短关键词（`services/rag_query.py`）**：记忆/图书馆/档案库 query 上限 60 字，
  意图层 `queries` 优先；不把整份 prompt/标签传给 RAG。否定词「不」保留。
- **搜索/入库内容带时间**（用户 2026-12-03：「火山爆发没记日子，一检索就当成现在」）：
  - `web_search.render_response()` 每条结果渲染「事件时间 / 抓取时间」；
    来源没给事件时间就明确写「来源未给，别当成现在发生」；
  - `scripts/library_sync.py` 文件头写 `# event_at / # fetched_at / # time_source`；
  - `llm._recall_header()` 给 RAG 参考块加时间警示；
  - 时间三件套写进 `docs/retrieval-design.md` §11。
- 文档同步：`docs/DESIGN.md`、`docs/tuning.md`、`docs/tuning-guide.md`、
  `docs/style-packs-design.md`（新）、`docs/style-white-moon-design.md`、
  `docs/retrieval-design.md`、`docs/rag-pipeline-redesign-20261201.md`。
- **新增 `/测函数 检索`**：一轮里各通道拆了什么词、召回了什么、API 收到什么结构。
  - `reply_pipeline.build()` 产出 `trace`：意图检索词、记忆 query/补充词/背景词/命中、
    图书馆 seed/命中、档案库 query/命中、各块字数；
  - `prompt_builder` 的 `_meta` 补 `style_n/style_top/lore_n/lore_ids`；
  - `llm.py` 的 `pipeline_last.json` 补 `trace/tool_query/packet/packet_meta/msg_roles`；
  - 全文仍用 `/测函数 模板`，块清单仍用 `/测函数 链路`。
- **工具/RAG 结果加「这件事」锚点**（用户 2026-12-03：结果上面要有概要，避免话题断裂）：
  - `_run_tool_calls()` 在每个 `role:"tool"` 结果前加 `【工具结果｜名】触发/调用/结论/用法`；
  - `_recall_block()` 在 RAG 前加 `【这次查的是｜query】触发/用法`；
  - `TOOL_CTX` 补 `text`（触发原话），群聊/私聊/戳一戳/主动/插话入口都已传；
  - 媒体任务本来就有 `media_tasks.wake_text()` 的完整头，不重复加。

## 2026-12-02（本地部署一条龙 / 能力开关 / 默认额度 100w）

- **塔罗今日总结（`/塔罗总结`）**（用户：「今天抽了多少张、谁抽到什么、运势怎么样，
  图片不用显示、一行一个人」→「改成 google 卡片渲染」→「加到 skill 里让她动态拉」）：
  - `services/tarot_tool.today_summary()` 读 `data/tarot/daily.json`，按抽牌时间排序，
    牌名只留中文，牌义压成 1~2 个短句；
  - `services/tarot_card.render_tarot_card()` 用 `html_to_pic` 渲染 Material 风格卡片
    （白底 / 16px 圆角 / 双层阴影 / 正位蓝、逆位红胶囊），渲染失败自动退回文字；
  - `plugins/tarot_summary`：命令 `/塔罗总结`（别名 `/今日塔罗` `/塔罗今日`），
    超过 20 人只列前 20；
  - `plugin.toml` 注册工具 `tarot_today`（hold=true，卡片进待发列表由她 send），
    她可以在聊天里被问「今天谁抽了塔罗」时自己调；`tool_index` / `skill_switch` 已挂。
- **额度规则定稿（2026-12-02 用户）**：「总量不限制、主人不限制、白名单群/人各 100w、用尽私聊主人」：
  - 线上 `LLM_DAILY_BUDGET=0`：全局只统计不刹车（`budget_guard.state()` 返回 off）；
  - `budget_guard.scope_state()` 开头判主人：`OWNER_QQ` 直接返回 off（**用量照常记进
    `llm_usage` 的 `qq` 列**，`/token` 显示「主人，不限」）；
  - `/tokenadd` 只能给 `ALLOWED_GROUPS` / `ALLOWED_PRIVATE` 白名单内的群/人设额度，
    不在名单直接拒绝（主人自己永远算在白名单）；
  - 修 `_quota_notify` 的 bot 获取：以前从 `TOOL_CTX["bot"]` 取，但那里从未赋值 →
    通知只打日志、主人收不到；现在 `nonebot.get_bot()` 兜底，群/人用尽能真私聊到主人。
- **主聊天 HTTP 超时 60s → 90s（可配 `LLM_HTTP_TIMEOUT`）**：
  2026-12-02 线上出现一次「网有点慢，我重新想想」兜底，查日志是
  `[LLM] ❌ 云端请求失败（timeout）` 正好卡在 60s（中转站偶发抖动，不是 NapCat 发送超时）。
  实测同一中转站（deepseek-v4-1-flash-1017）：
  - **24k tokens 输入 prefill = 1.1~1.4s**（24k 是 prompt 拼装的理论上限，实际很难到）；
  - **24k 输入 + 2008 tokens 输出 = 14.3s**（约 140 tok/s，折合 4000 tokens ≈ 30s）；
  - **2k 图片识别 = 1~3s**（1568px/2048px 都是；首次冷启动 19.9s，之后正常）。
  所以正常回复速度不变，90s 是「24k+4000 最坏 30s」的 3 倍余量，还能兜住工具轮
  和偶发抖动。`services/llm.py` 的主聊天与写歌请求都改成读
  `tuning.f("LLM_HTTP_TIMEOUT")`（默认 90）。图片识别本身不占主 LLM 超时，
  不需要额外加延时；VISION_TIMEOUT 保持 60（实测 1~3s，冷启动 20s）。
- **`.env.example` 不再「全部清空」**（用户：「全清空让用户怎么活，只清 qq 号和 api key 就好了」）：
  `scripts/make_dist.py` 改为以现有模板为骨架、用线上 `.env` 覆盖，**只清 QQ 号 / API key**；
  空值自动回填 `core/tuning.py` 的 `DEFAULTS` 或代码里 `os.getenv` 的字面量默认
  （415 键里只剩 29 个真正该留空的：凭据 / 白名单 / 本机地址）。同时：
  - 私有端点强制清空：`AGENT_*`、`PIXR_RSSHUB`、`NETEASE_API`、`TARGET_VOICE_*`；
    `*_BASE_URL` 不在公开白名单（deepseek/openai/xai/dashscope/glm）的一律清空，
    防止中转站 / 自建站跟着 `.env` 泄进发行仓；
  - `DEFAULT_PERSONA=我的角色`（对齐 `personality.example.txt` 的复制指引，避免开箱找不到人格）；
  - `MEMORY_BACKEND=json`（发行仓不带 `data/` 历史库，从 json 起最稳）；
  - `NAPCAT_ACCOUNT` / `SELF_ID` 补进「1. 框架」区，用 `123456789` 占位。
- **`core/tuning.py` 同步 11 个线上覆盖值**（`REPLY_INTERVAL=6`、`RANDOM_CHAT_PROB=0.08`、
  `CTX_ENFORCE=1`、`COVER_VOICE_MAX_SEC=100`、`RVC_PROTECT_*=0.45` 等），
  保证「删掉 .env 里那一行」和「留着」行为一致；`docs/tuning.md` 已重新生成（526 项）。
- **默认额度 100w**（用户：「每天每个群和人默认用量 100w，可以单独增加」）：
  `services/budget_guard.py` 新增 `LLM_QUOTA_DEFAULT`（默认 1000000）；
  群/人没单独设置时直接套默认值。`/tokenadd 群号 0` = 回默认，`-1` = 不限；
  `/token` 显示「默认」标记；`/自检` 新增「额度」项。文档：`token-quota-design.md` §1/§3。
- **能力开关**（`services/capabilities.py` 新增）：`NODE_COMPUTE` 总开关 +
  `NODE_RAG / LIBRARY / STYLE / TOOL / MEMORY / ARCHIVE / DRAW / COVER / TTS / VIDEO / REFLECT`
  逐项 1（算力机）/ 0（本地）；不写继承总开关，老部署行为不变。
- **本地检索**（`services/local_rag.py` 新增）：`NODE_RAG=0` 时用
  memory_v2 BM25 + archive FTS5 + lorebook，返回结构跟 `agent_client.recall` 一致；
  `agent_client.recall` 在本地模式直接走它，算力机掉线时可 `LOCAL_RAG_FALLBACK`
  兜底；可选 `LOCAL_RAG_VECTOR=1` + `scripts/local_rag_index.py`（Ollama bge-m3）。
- **本地复盘**（`services/local_reflect.py` 新增）：`NODE_REFLECT=0` 时用本机 provider
  跑同一份 `REFLECT_INSTRUCTION`，没配模型就诚实失败，不编日记。
- **本地画图 / 翻唱 / 语音**（`services/local_draw.py` / `local_cover.py` / `local_tts.py` 新增）：
  本机 ComfyUI（占位符模板同 `comfy_workflows/`）、`LOCAL_COVER_CMD` 外挂
  （附 Demucs+RVC 参考脚本 sh/bat）、edge-tts 或 `LOCAL_TTS_CMD`。
  `plugins/draw`、`plugins/song_cover`、`chat.speak_voice` 已接本地分支；
  `bot.py` 按「本地后端是否就绪」决定是否加载画图/翻唱插件。
- **工具可用性**：`llm.register_tool` / `chat._tool_available` 从「NODE_COMPUTE=0 一刀切」
  改成按能力判断——本地后端就绪时，画图/唱歌工具仍然注册。
- **一键部署**：`scripts/bootstrap.sh` / `.bat`（建 venv、装依赖、生成 .env、建目录、
  可选拉 Ollama、建索引、体检）；`scripts/deploy_check.py`（三种形态体检 + 推荐配置，
  支持 `--json` / `--write-env`）；`scripts/prepare_third_party.py`（pixiv cookie /
  Tavily / 网易云 API / 百炼 key 一条龙写 .env）。
- **文档**：新增 `docs/deploy-local.md`（三种形态 / 小模型与 RAG 选型 / 本地画图翻唱语音 /
  三方 cookie 表 / 排障）与 `docs/deploy-with-ide.md`（给 IDE 的部署提示词与验收清单）；
  `README.md` 快速开始、`.env.example` 顶部部署区、`core/tuning.py` 默认值已同步。
- 顺手修两条 stale selftest：`Agent 地址` 断言（host 模式应 127.0.0.1，旧断言要求
  host.docker.internal）、`要听整首吗`（2026-12-01 起话术交给模型，不再固定）；
  菜单补 `/token` `/tokenadd`。验证：`selftest_all --only menu,static` 292 项全过。
- **自己的 WebUI**（不再依赖 NapCat 的 WebUI）：`webui/server.py` 拆出
  `webui/ui.html`，新增概览（磁盘/记忆/表情/token/能力矩阵）、记忆搜索、档案搜索、
  表情库预览、按用途/会话用量、三方插件清单；后端新增 `/api/memory`、`/api/archive`、
  `/api/usage`、`/api/stickers`、`/api/plugins`、`/media`（只允许 data 下指定目录）。
  仍然只读 `.env`/`data/`，写操作走白名单 + `X-WebUI: 1` + HttpOnly Cookie。
- 部署文档扩写：`docs/deployment.md` 增加三条路线、一键脚本、自己的 WebUI（含 systemd）、
  本地画图/翻唱/语音/视频与 node 的选择；`docs/DESIGN.md` 新增 §2.1 部署形态与能力开关；
  `CONTRIBUTING.md` 补提交前检查、提交信息格式、脱敏与 `make_dist` 流程。
- 新增 `scripts/selftest_deploy.py`：不连外网/不调模型的本地部署自检
  （能力开关矩阵、本地检索、本地复盘失败路径、画图模板、翻唱/语音降级、
  默认额度、脚本文件、WebUI 登录/state/记忆/档案/用量/表情/插件/媒体/CSRF）。
- 发行仓 `nonebot2-qq-little-whale-bot-main` 由 `scripts/make_dist.py` 重新生成，
  `.env.example` 顶部固定「部署模式」块（`NODE_COMPUTE=0` + 默认额度 100w），
  并检查 `DIST_REPORT.md` 的脱敏命中。

## 2026-12-02（去掉心情卡尔曼 / 记忆标题改成事件概括 / 引用与图片收件人）

- **心情：去掉卡尔曼滤波**（`MOOD_FILTER=fixed`，默认）。
  线上 7 天 1219 次判读实测：同一个 `impact` 档位，`K` 在 0.05~0.63 之间飘，
  实际位移差 **23 倍**；同一个名词（「被夸得有点飘」）差 **21 倍**；
  而 LLM 给的档位本身很稳（`±1` 占 631/803）。结论：`K` 不是压噪，是放大噪。
  现在 `impact → 固定位移`（`MOOD_DV_1/2/3` = 0.025/0.12/0.22，按实测中位数定标），
  平均手感不变、方差归零。`K/P/Q/R` 只在 `MOOD_FILTER=kalman` 回滚时使用。
  锚点（绝对纠偏）保留。文档：`docs/emotion-dynamics-design.md` §1.3、`docs/DESIGN.md` §3.1。
- **记忆目录标题改成「一句事」**：`title` 不再兜底 `text[:30]`（原话），
  改用流水线第④步的事实摘要；顺手修掉「推理模型 reasoning 吃光 max_tokens →
  摘要永远为空」的根因（`providers.call_tokens` 给推理模型垫底 1024 token）。
  回填历史 5900+ 条（`scripts/backfill_memory_titles.py`）。
- **引用规则按「有没有 ⭐」分岔**：插话轮不再说「这一轮是 ⭐ 把你叫来的」，
  改成「要引就引你真正在评论的那一条，找不到就不引，别为了凑规则引段尾」。
- **图片收件人**：`group_scene.image_target()` 不再把「上一条是某人说的」当成
  「图是发给他的」（因果倒置）；只有上一条明确在要图才算 `person`，否则 `group`。
- **状态块改成「残留体」**：`mood.status_block()` 去掉数值刻度说明、
  不再并列两个状态、心理活动只给碎片、关系数值翻成人话（「已经很熟了」）。
- 删除 `▍06c 心情`（`[[MOOD]]` 协议）：心情名词改由判读模型从 `[[THINK]]` 取。

### 13:55 追加（识图「正常」/ 疑惑表情包）

- **GIF 识图把 NSFW 标记词当成画面描述**（用户：「她好几次说『正常』，我翻上下文没有这个词」）。
  `qwen3-vl-plus` 对动图抽帧网格经常丢掉「标记：」「类型：」前缀，输出第一行就是 `正常`；
  `parse_structured` 兜底取第一行 → `desc="正常"` → 上下文写成 `[图片] 正常` →
  她当成对方说的话，回复里反复提「正常」；判读模型还会写成「施发了一张图并说『正常』」。
  线上实测：247 个动图缓存里 **119 个（48%）** 是坏条目，14 天 256 条带图消息 `vision=正常`。
  修：兜底跳过标记词并把裸「表情包」救成类型、`compose` 拒绝标记词、GIF 发现标记词就再要
  一次一句话总结、忽略 `desc` 是标记词的旧缓存；上下文改成 `[图片]（画面：…）`
  （`vision_report.brief`），不再和「他说的话」同形。`scripts/purge_bad_vision_cache.py`
  清掉 125 条老缓存（备份 `data/vision_cache.bad.json`）。
  验证：同一张「小问号」GIF 复现 `desc="正常"` → 修后
  `蓝发女仆角色先是托腮思考，随后困惑挠头，最终被满屏问号包围而陷入彻底懵圈`。
- **「疑惑」表情包刷屏**：① 戳一戳模板写死「可以疑惑、无语、反问、撒娇」，等于把
  「疑惑」塞进她嘴里（近 8 天 45 次「疑惑」里 29 次是戳一戳）；② 「疑惑」标签桶里
  只有 1 张图，每次都同一张。修：模板改中性（只给方向、不点名情绪、要求换着用）；
  `sticker_sender.TAG_ALIAS`（疑惑→思考 / 嫌弃→无语 / 无辜可爱→撒娇）+ 单图桶自动换
  近义大桶；`sticker_library` 记最近发过的 12 张，桶里够多时避开连发。
- 顺手修 `scripts/selftest_all.py` 里 5 处 `VV.GLM_VISION`（11-27 已改成可配第二视觉源，
  旧断言让整个 vision 分组直接抛异常、动图测试静默跳过）。现在 vision 150 项全过。
- **图片回复不再当旁白解说**（用户：「她会以旁白解释视角来回复，最好直接针对内容回答」）。
  根因不是模型不听话，是我们让她讲：`media_tasks.wake_text` 原文
  「把上面的结果用你自己的话讲给对方」+ GIF 报告「评论时可以提『动图里…』」。
  真机样本：「猫耳朵、蝴蝶结，还眯着眼被人摸头，配字写着『摸摸笨蛋』」。
  现在按 kind 分岔：图片/动图 → 「就内容回应，不转述画面（发色/服装/姿势/构图）」；
  视频 → 「说结论或反应，不逐段复述」；语音/卡片/转发保持原样。
  `_post_rules` 再压一条「图/视频只是背景：回应内容或接梗，不当旁白解说」。
- 新增 `docs/understanding-layer-design.md`（理解层 Gloss 设计稿）：
  谐音/错字只在**内部**注解，喂给检索 / 她的理解 / 认人三个消费者，回复里永不出现；
  含分期（P0 旁白已上线，P1 Gloss 待做，P2 拼音索引先测再上）与验收指标。
  `DESIGN.md` 文档地图、`retrieval-design.md` §5/§10 已挂链接。

### 14:25 追加（理解层 P1 落地 / 心情写回静默失效修复）

- **理解层 Gloss 上线**（`services/gloss.py` 新增）：用户原话「拼装里也要跟她说这里的
  什么什么是谐音，让她明白原文和理解」。现在一层注解喂三处：
  · **检索**：`_recall_query` / `fetch_agent_recall` 追加规范词（原词不动）；
  · **理解**：流水线新增 `▍这句的意思｜谐音/错别字：只给你自己看，别复述、别纠正`
    ——「这条里的「蚌埠住了」＝「绷不住了」（按后者理解）」；
  · **认人**：`group_roster.find` 第 5 档同音（`小京鱼`→`小鲸鱼`，必须唯一才认）。
  `pypinyin` 懒加载（没装只退化到词表精确匹配，不影响启动）；`GLOSS=off` 可关。
  LLM 那一路复用流水线第④步摘要：同一次调用多给「｜检索词：X」，**零额外成本**。
- **修 P0 回归：心情写回整条链路静默失效**。`mood_judge.judge_and_store()` 里
  `_word_conflict(..., impact)` 的 `impact` 只存在于 `judge()` 作用域 → `NameError`，
  被外层 `except` 用 **debug** 吞掉：判读日志看着正常，但心情值/好感/刻痕/群心情
  全都没写。已改为 `int(res.get("impact") or 0)`，写回失败日志升到 **warning**。
  修后 `moodjudge` 30/30 通过、`v` 恢复步进（复现：impact +2 → v 0 → +0.226）。
### 14:41 追加（识图分级 / 引用图补画面）

- **识图分级**：用户「不必每一条图片消息都去调用看下」。实测近 1 小时：带图 14 条 →
  `[VISION] 触发` 18 次 → 只有 2 条回复（另有 87 条空文本是 **mface 表情包**，
  段类型不是 image，本来就不进识图链路；只有 image 型表情会进）。
  贵的不是「交给 LLM 决策」，是识图本身，所以闸门前移到识图之前：
  `VISION_STICKER=engaged`（表情包只在被 @/引用她/正在对话时看）、
  `VISION_SAMPLE=0.35`（非对话中的普通图按概率抽样）、
  `VISION_HOUR_MAX=10`（每会话每小时上限）、`VISION_ENGAGED_SEC=180`。
  跳过的图写 `名字: [图片]` 占位、**不占** 5 分钟冷却额度。
  上线 75 秒后线上就出现 `表情包且没在对话 → 不识别，只记占位`。
- **引用图补画面**：以前被引用的图只剩 `[图]`（真机：`〔引用 …：[图]〕神了`）。
  识图时按 `message_id` 存 `mid → desc`（`vision_agent.note_desc`，上限 300），
  拼引用时补成 `[图]（画面：…）`。
### 15:13 追加（token 三层额度 / `/tokenadd` 按群按人 / `/token`）

- **按群、按人的每日 token 额度**：`usage` 表加 `qq` 列（老库自动 ALTER），
  按 `day+session` / `day+qq` 建索引；额度存 `data/budget_quota.json`。
  判定顺序「群 → 人 → 全局」，取最严重一档（`budget_guard.scope_state`）。
- **到顶只通知主人**：群里一个字都不说（避免"额度用完"破坏人设），只私聊
  `OWNER_QQ`；每个 scope+key 每天一次（`claim("quota_group", …)`，落 `budget_notice.json`）。
- **命令**：`/tokenadd 群号 1000000`（设群额度，覆盖）｜`/tokenadd 人 QQ 200000`｜
  `/tokenadd 群 …`（显式，防撞号）｜`/tokenadd 1000000`（全局追加，老行为）｜
  `/token`（别名 `/额度`）查「已用 / 额度」，主人额外看到所有群/人明细。
- **归因**：主对话记 `session`+`qq`；判读、气氛记 `session`（覆盖 ~85% 消耗）；
  `audit`/`preflight` 仍只进全局 —— 口径写在 `docs/token-quota-design.md` §2。
- 验证：`usage 表补 qq 列` 自动完成；按人/按群查询、`rest` 判定、`quota_text` 均实测通过；
  selftest `timing/moodjudge/memory` 200 项 0 失败。
- **`/用量` 图表加「按群用量」饼图**（用户要求）：`llm_usage.by_session()` +
  `usage_chart.group_items()`，`/用量` 现在发 3 张图（purpose 柱状 / purpose 饼 / 按群饼），
  私聊合并成一项，超过 6 项并「其他」。实测：群100000016 58.1%｜私聊 27.6%｜群100000017 11.2%｜群100000013 3.1%。
  顺手给 purpose 中文表补了 `atmosphere → 读气氛`（之前显示英文）。

### 15:03 追加（前文摘要接线 / 工具冻结与唤醒）

- **判读摘要被上下文带跑**（14:33 真机：当前句是「哎，鱼八股（。）」，`▍总结` 却写成
  「他在接免费 DeepSeek 中转站的话题」）。根因不是 8 句截断，而是**每段已经加工好的结论
  从来没人读**：`segments.add_processed(brief=流水线总结｜她回：…)` 存了，但唯一读点是
  「补检索词」，既没喂给摘要、也没出现在翻历史里。三处接线：
  1. `reply_pipeline` 给 `mood_judge.summarize` 的 ctx 最前面拼最近 3 段 `brief`；
  2. `segments.processed_text()` 渲染 `brief`（翻历史/调试都是「标签 + 结论」的上帝视角）；
  3. `llm._history_slice()` 开头加〔前文摘要〕——她 `[[HISTORY|20]]` 拉上来就看到结论。
- **工具「冻结 + 唤醒」**：调工具那一轮只算「我要去看」，**正文作废**（查资料类：
  HISTORY/SEARCH/MEMORY/PROFILE/WHO/LIBRARY/TOOLS/STICKER/ARCHIVE），半成品换成
  「（我调用了 [[KIND|arg]]，等结果）」——否则模型会顺着半句话往下写，等于没综合。
  唤醒语按 kind 分岔：HISTORY 用「先把前后文合起来看，再决定这句怎么接；别只接最后一句、
  别复述历史」。
- **HISTORY 不占普通轮数**：快速档只有 2 轮，翻一次历史就用掉一半。现在
  `HISTORY_ROUNDS=2` 单独计数，不占 `MAX_REQ_ROUNDS_FAST`。
- 验证：`processed_text` 渲染出 `（这段：…）`；`_history_slice` 输出〔前文摘要〕；
  14:33 那段原文 + 前文摘要 → 摘要「…接上文调侃其说话八股」含「八股」
  （不带前文摘要时是概率性的：3 次里 1 次飘、1 次空、1 次对）。

### 14:52 追加（复读 / tease / 表情防连发 / 「疑惑」改名）

- **复读检测**：`group_scene.repeat_of()`（去标点完全相同、≥2 个不同的人、≥3 条），
  `reply_pipeline` 在气氛块后插 `▍复读`：「被 N 条消息重复 —— 这是复读刷屏，
  **不是多少人一起这么说**；别跟着复述、别顺着里面的话骂人」。
  起因：真机同一句「群里就有个玩gal玩傻的脑残黑武玩家」3 分钟内被 4 个人复读。
- **意图 kind 加 `tease` / `praise`**：以前「哎，鱼八股（。）」这种调侃都落到 `meme`，
  她只能自己猜该不该回嘴。现在渲染成「这句是：tease（可以回嘴，但轻一点）」/
  「praise（接住夸，别自夸过头）」。
- **同一张表情 30 分钟内不重复发**：`STICKER_REPEAT_SEC=1800`。用户原话
  「感觉每句话都发这张」——小桶会反复挑中同一张，光靠「最近 12 张」挡不住半小时后又来。
- **「疑惑」那张图改名 `小鱼疑惑`**：`index.json` 里 tag 与目录一起改
  （`data/stickers/小鱼疑惑/`），备份 `index.json.bak_20261202`。
  `<sticker:疑惑>` 仍走别名 → `思考`（28 张），不会因为改名变成发不出去。
- **`scripts/eval_gloss.py`**（新增）：A 正例 / B 负例（她真实回复 + 手写）/ C 词法缺口
  （同一文档，变体 query 的 BM25 分），外加 `--mine` 统计候选词在本群 dialogue 的出现次数。
  实测：**A 10/10=100%、B 有效误注解 0/65=0%、C 10/10 提升平均 +32%，PASS**。
  据此把词表从 24 条砍到 10 条（7 簇）：谐音是长尾，规则层只留高频高置信，
  长尾交给 LLM 那行「检索词」。被否掉的典型：`芜湖` 在本群 91 次全是 @ 昵称叫
  「芜湖」的群友（QQ 1162706792），注解成「呜呼」会把她对群友的称呼搞错。

## 2026-11-30（人格串味修复 / 部署与迁移方案 / WebUI）

- 修人格串味：`services/llm.py` 通信协议里每轮都会出现的例句「…别答成『我叫小鲸鱼』」
  改成「别答成自我介绍」。用户换成人格卡后偶尔冒小鲸鱼语录，这是已知来源之一。
- `services/persona.py`：显式指定的人格名找不到时，会回落到默认人格；现在会打
  warning（`人格 'xxx' 没有对应文件，本轮回落到默认…`），不再静默串味。行为不变。
- 新增 `HARNESS.md`：给 AI 部署助手的边界（允许改 `.env` / 人格 / `data`；禁止改
  `core/` `services/` `plugins/` 等），以及必须跑的自检命令。回应「90% 框架损坏来自
  让 GLM/Gemini 大段重写代码」。
- 新增 `docs/onboarding-and-migration.md`：三种部署形态（含 `NODE_COMPUTE=0` 纯本地）、
  三方插件资源包、AstrBot/MaiBot 迁移、人格卡字数与内容边界、模型分配（主对话与判读
  分开、推理档位）、WebUI 用法。
- 新增 `webui/server.py`：标准库单文件控制台，默认只监听 127.0.0.1 + token；
  可编辑人格卡、分配八个角色的模型、切换运行开关、上传三方资源 zip。写 `.env`
  前自动备份，解包带路径逃逸检查。不碰 bot 本体。
- 新增 `scripts/pack_assets.py` / `scripts/fetch_assets.py`：把 `data/` 里的**公共**
  三方资源（petpet / OCR / …）打成分发包并带 sha256 校验；用户侧一条命令安装。
  隐私目录（memes / stickers / memory / dialogue …）默认排除。
- 新增 `scripts/import_foreign_chat.py`：把 AstrBot / MaiBot 等导出的聊天记录
  （jsonl / json / txt）转成本项目的 `data/dialogue/*.jsonl`，默认 dry-run。
- `docs/persona-card.md` 补「字数与内容边界」：建议 800–4000 字，系统提示已拼好规则，
  人格卡只写自我认知 / 外貌 / 问答样例。
- `docs/deployment.md` 顶部加新文档指针。

## 2026-11-30（心情冲动唤醒 / 链路探针）

- 新增 `services/mood_impulse.py`：扫 `mood_history` 里真正的大波动（单次 |Δ|≥0.17，
  且 v≤-0.20 / v≥+0.25），同一会话 3 小时最多递一次、每天最多 3 次。
  低心情先尝试私聊找熟人说说，其次在群里唤醒；高心情先在群里分享，其次私聊。
  安静 / 倾诉 / 说不说仍由模型自己定，不按阈值硬判。
- `plugins/chat` 新增 `_mood_impulse_loop`：群唤醒借最后一条真人消息构造一轮，
  不把系统提示写进记忆的「对方原话」、不触发心情判读，避免反过来推动心情；
  不打扰时段、技能开关、群安静 / 刷屏 / 冷却、`_WORKER_BUSY` 全部沿用原闸门。
- 私聊冲动仍走 `proactive.pick` + `_send_proactive`，因此 `PROACTIVE_DRY_RUN=true`
  时只生成日志；演练模式下 `_try_group_impulse` 也直接返回，不会「私聊演练、群里真发」。
  `_send_proactive` 会把 `stay_silent` 标回候选，冲动不会再换到群里喊她。
- 冲动私聊用 `pick(impulse=True)`：可跳过常规 6h 冷却，「刚聊完」门槛降到 0.5h，
  分数门槛降到 0.6；每日上限 / 安静 / 亲密度 / 最后一句是她 这些防骚扰闸门不变。
- `/测函数 全链路` 增加「心情冲动」状态。
- 新增 `scripts/probe_mood_chain.py`：临时 mood/history/think 文件离线跑
  「话 → impact/conf → v/dv/K/P → 好感步进 → status_block/mood_prompt →
  mood_factors → 主动私聊分数 → 冲动扫描」，方便对照。
- `services/proactive.score_math` 抽成纯函数（`score_of` 与探针共用同一份公式）。
- 修引用兜底：识图轮的 `_vision_mid` 不再无条件把回复挂到那张图上，和「图引用只在
  正文真说图/表情/画面时用」同一条规矩。真机案例：她在回 galgame 话题，引用却被
  兜到前一张 GIF（消息号 759580387）；正文没提图时现在宁可不引，交给她自己写
  `<reply:消息号>`。

## 2026-11-30（引用语义 / 人物事实 / 工具 RAG / 记忆好感分区 / 前情背景）

详见 [feature-notes-20261130.md](feature-notes-20261130.md)。

**1. 引用语义：引用 ≠ 收件人**

- 收件人优先级固定为 **@ > 呼唤 > 名字 > 引用 > 相邻**；引用只作为话题来源。
- `group_scene` 记录 `quote_qq/quote_name/quote_text/quote_kind`；引用行必须过审核，
  eco 模式只审引用行（`only_quote`）。
- `segments` 行内标注（引用了你的话）/（借了 X 的话头），表头写明「引用 ≠ 收件人」，
  删掉会诱导「引用下一条」的 `<reply:…>` 示例。
- 验证：28 条纯逻辑断言 + 4 个场景回放（引用他人 + @ / 引用他人 + 名字 /
  引用她 + 附和 / 引用她 + 问时间）。
- 媒体任务唤醒 / 识图回复默认引用原消息：唤醒轮直接引任务 `mid`，识图轮记
  `_vision_mid` 兜底；这两类长回复不切合并转发，保住真引用。语音复读已引用过
  原消息（`sent=True`）时补话不再重复引。验证：`scripts/probe_wake_quote.py`。
- 引用音乐卡片点歌：引用/发送网易云 / QQ音乐 / 酷狗 分享卡片说「唱」，
  解析歌曲后走原翻唱流程并引用原卡片。酷狗免费歌免登录拿直链；QQ音乐 2026 起
  整平台要登录态，拿不到直链时用卡片里的歌名 + 歌手改搜网易云。
  新增 `services/music_links.py`、`run_cover(direct_url=…)` 旁路、
  `scripts/probe_music_links.py`。
- 点歌去重不再拿直链当 key（酷狗直链每次签名都变）：卡片 URL 先占坑，
  再按归一化歌名与 `sing` 工具共用去重表，同一首 15 分钟只跑一次。
- 翻唱完成不再固定回「哼，唱完了 / 要听整首吗」：`chat.song_wake` 入唤醒轮，
  由模型按上下文决定怎么接、要不要问整首；用户回「要整首」仍直接发文件，
  发完也由模型补话；模型沉默时有兜底短句。
- 恢复依赖闸门：`media_skills` 的识图/变声/裁剪改为 provider 注册表，
  `song_cover` 完成回调改为 `media_tasks.set_song_waker` 由 `chat` 注册，服务层不再 import 插件。
- 媒体入口不再接她自己发的图/语音/视频/卡片：被引用消息带上发送者 QQ，
  落在登录号里就直接跳过，交回正常对话。

**2. 人物事实：谁是谁**

- `person_facts._question_parts()` 从段落行里抽问题正文，不再因整段 >120 字放弃；
  纯数字名按 QQ、昵称做不可见字符归一化、带空格昵称唯一后缀回退。
- 自动引用只在「这一段恰好一条被叫且是最后一行」时触发，不再用 `ev.is_tome()`；
  行号→mid 改用模型可见的 `segments.shown()`。
- 验证：24 题档案问答修复前 3/24 → 修复后 24/24。

**3. 工具 RAG + 自工具协议 + 唤醒**

- 新增 `services/tool_index.py`：工具文档独立索引（别名 ×3 / 触发词 ×2 /
  描述二元组 ×1 + 全库 IDF），不读用户内容、不落盘，异常退回词面序。
- `llm.tools_for` 按 scope / 黑名单 / 可用性过滤后取 `RET_TOOLS_TOP`（默认 6），
  协议工具常挂；每轮记 `diag tools`。
- 自工具：写工具必须带 `keywords` 并进工具 RAG；写之前查重
  （`SELF_TOOL_DUP_SCORE`），命中就拒写并点名现有工具。
- 唤醒：工具可在 `TOOL_CTX["wake_text"]` 留下一步，`WAKE_MAX`（默认 3）
  与 `MAX_TOOL_TURNS` 共用预算。新增 `plugins/toolkit`（doc_read / code_analyze / calc）。
- 验证：`probe_toolkit / probe_wake / probe_dynamic_tools` 全通过。

**4. 记忆区 / 好感区双检索**

- 记忆区：`daypart` 时间标签（回填 11,635 条）、`recall_planned` 时间/情绪
  WHERE 过滤、标签 + 近义词扩展（bm 仍按原句）、`clean_hits` 清洗；
  `memory_v2.recall` 自动推时间窗与情绪阈值。
- 好感区：新增 `services/profile_zone.py`，独立 IDF 与指纹，
  `search / catalog / detail`，支持 affinity / gid；主人专用 `profile_search`。
- 验证：`probe_zones.py` 本地 13/13、离线容器 14/14；线上只读抽查通过。

**5. 段压缩前情背景（brief）**

- 每段存 ≤240 字 brief（总结 + 她回复前 50 字，不新增模型调用）。
- 主路真命中 < 2 时用上一段 brief 补一路召回，最多 2 条，标 `bg`；
  prompt 明说「旧背景，不要主动提起，对方提起再接」。
- `recall` 结果新增 `matched / fallback`，兜底与说话人匹配不算真命中。
- 验证：`probe_brief.py` 5/5（20 天前旧事能被 brief 捞回，且带「别主动提」）。

**6. 输入体积实测**

- 群聊一轮中位 10,847 字（≈7.2k token），p95 12,548；
  固定成本（规矩 + 人格 + 工具 schema）约 56%，动态流水线约 3%（有流水线时约 8%）。

## 2026-11-28（第五十轮：GLM-5.x 强制思考补丁 —— 用 reasoning_effort 而不是 disabled）

**用户指出**：「GLM-5.3-flash 是强制思考模型，无法关闭，但是也有 low 档位，你看看有没有照顾到。」

**确认**：官方文档 / ModelScope 说明 GLM-5.3-Flash
`thinking.type` **只支持 enabled，不能关闭**；但支持 `reasoning_effort: low|high|max`
（默认 `max`，实测 900 token 要 ~23s）。上一轮对 GLM 传 `thinking:{type:disabled}` 是错的。

**修复**

| 模型 | 注入 |
|---|---|
| GLM-5.x（5.2 / 5.3） | `thinking:{type:enabled}` + `reasoning_effort: low`（medium→high，high→max，off→low） |
| GLM-4.x | `thinking:{type:disabled}`（能关就关，最快） |
| Qwen3 | `enable_thinking: false`（qwen2.5 不认这个参数，不注入） |
| OpenAI / DeepSeek 系 | `reasoning_effort: low|medium|high` |

- `services/glm.py`（参考1 通道）同步：GLM-5.x 显式传 `reasoning_effort`
  （`GLM_REASONING_EFFORT`，默认 low），不再吃默认 max 的 23s；
- 补 `qwen3` 到推理模型识别列表（之前 `qwen3-max` 被判成普通模型，没注入）。

**验证（容器内真 payload）**

```text
glm-5.3-flash {'thinking': {'type': 'enabled'}, 'reasoning_effort': 'low'}
glm-4-flash   {'thinking': {'type': 'disabled'}}
qwen3-max     {'enable_thinking': False}
deepseek-flash {'reasoning_effort': 'low'}
auto          {}
```

## 2026-11-28（第四十九轮：推理模型默认 low 思考 + 主人 /tokenadd 加额度）

**1. 推理型模型聊天默认 low 思考（防超时）**

用户：「心理活动并非完全的深度思考，用户如果用强制深度思考的模型就会超时，
建议对这类模型聊天默认 low，用户可以在 `.env` 改等级。」

- 新增 `REASONING_EFFORT`（默认 `low`），只对**推理型模型**注入：
  - OpenAI / DeepSeek 系 → `reasoning_effort: low|medium|high`；
  - GLM → `thinking: {type: disabled}`（没有 low 档，直接关）；
  - Qwen → `enable_thinking: false`；
  - `auto` = 不注入（老行为）。
- 判定看模型名：`reasoner / r1 / qwq / o1 / o3 / o4 / thinking / flash / deepseek-v4`。
- 日志：`[LLM] ☁️ 使用角色扮演模型 deepseek-flash 生成最终回复（思考=low，推理模型已注入）`。

**实测**（容器内真调用）：

```text
MODEL deepseek-flash EFFORT low
PAYLOAD {'reasoning_effort': 'low'}
[LLM] ☁️ 使用角色扮演模型 deepseek-flash 生成最终回复（思考=low，推理模型已注入）
REPLY 你好呀～今天怎么样？ |||<sticker:打招呼> [[THINK|平平常常的问候，心里却有点暖。]]
```

> 当前主模型就是 `deepseek-flash`（属于会思考的一类），所以这次是真的生效，不是空转。

**2. 主人 `/tokenadd N` 追加当日额度**

- `services/budget_guard.py`：`limit()` = 基础 `LLM_DAILY_BUDGET` + 当日追加；
  追加值落 `data/budget_extra.json`（按自然日，跨重启有效，次日自动失效）；
- `plugins/chat`：新增 `/tokenadd`（别名 `/加额度`、`/token加`），仅主人可用；
- `/用量` / `/测函数 用量` 显示「其中追加 N」。

**实测**：

```text
base 2000000.0 extra 0.0 limit 2000000.0
[BUDGET] /tokenadd +1000000 → 今日追加额度 1000000（总预算 3000000）
· 日预算：1153500 / 3000000（38%）｜其中追加 1000000｜档位 ok
[BUDGET] /tokenadd -1000000 → 今日追加额度 0（总预算 2000000）
```

**3. 验证**

- 部署后 0 Traceback；`check_tuning` PASS；`check_runtime_wiring` 69 PASS / 0 FAIL；
- napcat 收发正常；`[LLM]` 日志带思考等级，便于 ssh 对账。

## 2026-11-28（第四十八轮：修「一条消息回两次」—— 工具发送 + 主流程正文双发）

**用户反馈**：「标签已经指向了她，艾特和引用后不仅会指向回复一次，我们的硬逻辑又回复一次。」

**真机证据（08:57:02-08:57:14，群 100000016）**

```text
08:57:02 [AT] 100000006 @她：鱼宝今日运势
08:57:02 [SEGMENT] 这一段 1 条，一起处理
08:57:06 [PIPE] 960 字
08:57:07 [TOOL] 第 1 轮，模型请求 1 个工具
08:57:08 [TOOL] daily_luck(...) → 中正（平衡之境）
08:57:13 [TOOL] send({'pending': 1}) → 发出去了        ← 第 1 次发送（卡片）
08:57:14 [CHAT] 引用回复 759619828                      ← 第 2 次发送（主流程正文）
```

同一条消息 → 卡片 + 两句正文 = 3 条发送。

**修复**

- 新增 `TOOL_SEND_SUPPRESS=1`（默认开）：`call_llm` 前把 `_TOOL_SENT_TURN` 清零，
  `send` 工具成功发送时打标；主流程解析 `items` 后若发现「本轮已用工具发过」，
  **不再发正文**，只把正文记进上下文（`_append_self_line`，避免她「忘了自己说过」）；
- 日志：`[DUP] <session> 本轮已用 send 工具发过 → 正文不再重复发（…）`。

**排查过但不是问题的**

- `_already_replied` 防重投在生效（08:55:34 有 `[DEDUP] 消息 … 已经处理过 → 跳过`）；
- 一条消息回 2 泡（第一泡带引用、第二泡不带）是模型输出的多气泡，不是两次生成；
- `引用 + @` 同时出现多数是「被引用消息本身的内容里带了 @大肥鱼」，不是重复指向。

## 2026-11-27（第四十七轮：L0 规则自检落地 + 戳一戳 1 次）

**1. 戳一戳限流：2 小时 3 次 → 1 次（用户拍板）**

- `POKE_MAX_PER_WINDOW` 默认 3→1：窗口内只回 1 次，第 2 次起不回也不戳回；
- 实测 `note()` 第 1 次 `(True,1)`、第 2 次 `(False,2)`。

**2. L0 规则自检（docs/addressing-design.md §7.7.1，之前只写在文档里）**

| 检查 | 判据 | 动作 |
|---|---|---|
| 整条复读 | 与最近 3 条自己消息（10 分钟内）3-gram Jaccard ≥0.8 | **这条不发** |
| 长度异常 | 群聊文字泡 >40 汉字 | 只标记（上游已合并转发，不截断） |
| 问句未答 | 对方有「？」且回复只有「嗯/哈哈/草/？」 | 只标记 `unanswered` |
| 数字/专名缺失 | 对方有数字/英文专名，回复一个都没有 | 只标记 `missing_ref` |
| vent 禁方案词 | `kind=vent` 且含「建议你/你可以/首先/其次/不妨/你应该/试试看」 | **机械删掉含禁词的句子**；删完不足 4 汉字则保留原文（fail-open） |

- 新增 `services/selfcheck.py`（纯规则，<10ms，任何异常返回原回复）；
- `plugins/chat`：send 前钩子（dedup 之前）；`reply_pipeline.build` 返回值新增 `intent`，
  复用 atmosphere 已算好的 `kind`，不额外调模型；
- 新增 tuning：`REPLY_SELFCHECK=1`、`SELFCHECK_RECENT_N=3`、`SELFCHECK_WINDOW_SEC=600`、
  `SELFCHECK_SIM=0.8`、`SELFCHECK_LONG_HANZI=40`；
- badcase 落 `data/selfcheck.jsonl`（离线看命中率）。

**3. 顺手修的真 bug：dedup 一直在跟「对方原话」比**

`last_text_map[session_key] = text` 存的是**对方原话**，而 dedup 拿它跟「她的新回复」比 →
几乎永远不命中。改成存她实际发出去的 `said`，并同步写 `recent_self_texts` 给 L0 复读用。

**4. 外部智能体 4 条复核（2 真 / 1 半 / 1 错）**

- 真：kind 只是提示不是路由（L0 先补硬约束，kind 分叉暂不做）；
- 真：自检层没接上（本轮已落 L0；文档 §7.7 状态同步更正）；
- 半：VLM 仍写「关键 1 句」是**故意兜底**，OCR 有结果时它不进 report，不会冲突；
- 错：`ATMO_TIMEOUT` 是 5s 且**并行**跑（`create_task`），不阻塞主链路。

**5. 验证**

- `check_runtime_wiring` **69 PASS / 0 FAIL**（新增 7 条 L0 断言）；
- `check_tuning` PASS、`audit_coverage --strict` 0 硬伤；
- 真机：`[SELFCHECK] flags=missing_ref` 落盘；修复「ask 误用整段 prompt」后新记录 `flags=[]`；
- napcat 发送正常，0 Traceback。

## 2026-11-27（第四十六轮：P1 RapidOCR 落地 + 视觉默认 qwen）

**1. 用户问「轻量服务器带得动 OCR 吗」→ 先实测再决定**

服务器 2 vCPU / 3.5GB，实测 RapidOCR（PP-OCRv4 mobile）：

| 指标 | 实测 |
|---|---|
| 首次加载 | 0.5s（懒加载，第一张有字的图才吃内存） |
| 常驻 / 峰值内存 | ≈350MB / ≈490MB |
| 单图（长边 1024） | 0.7~2.7s（群截图 2.0s） |
| 磁盘 | 依赖 + 模型 ≈400MB |
| 准确率 | 群截图 4/4 块全对（测试图里 `OCR_TEST_MARKER_42` 被原样读出，确认不是幻觉） |

结论：带得动，装了。

**2. OCR 接入（不增加主链路延迟）**

| 改动 | 文件 | 说明 |
|---|---|---|
| 新增 OCR 模块 | `services/ocr_rapid.py` | 单例懒加载；线程池 + 串行锁（上一张没完就跳过）+ 8s 超时；置信度<0.5 丢弃；任何失败返回 `[]`（fail-open） |
| OCR 与视觉并行 | `services/vision_verify.py` | OpenCV 判「有字」才起 OCR 任务，和 qwen 调用同时跑；文字合并 **OCR > VLM**；`rec["ocr_blocks"]` 进 report/缓存 |
| 视觉 prompt 减负 | `services/vision_verify.py` | 文字行从「逐字照抄 150 字」→「只抄最关键 1 句（≤30 字）」；`VISION_OCR=0` 自动退回旧 prompt |
| report 标来源 | `services/vision_report.py` | `text_blocks[].source=ocr/vlm`；prompt 行写「（OCR）」或「（识图模型读的，可能不准）」 |
| 依赖 | `requirements.txt` / `Dockerfile` | `onnxruntime==1.18.1`（1.32 会强拉 numpy>=2，imageutils 要 <2）；rapidocr 本体 `--no-deps` 装，避免它把 opencv-headless 换成带 GUI 的 opencv-python |

**3. 视觉默认改 qwen，第二家变成「可选」**

- 用户拍板：GLM 额度用完，先靠 qwen；但保留可选视觉模型的能力。
- `services/providers.py`：`vision` 默认 glm→**qwen**；新增 `vision_second`（默认空 = 关闭，
  不拿 `LLM_PROVIDER` 兜底）；`vision_fallback` 默认 qwen→glm。
- 新增 `services/vlm.py`：任意 role 的通用视觉调用（OpenAI 兼容）；第二视觉源不再写死 `glm.py`。
- `VISION_GLM_MODE` → `VISION_SECOND_MODE`（旧名保留兼容）；日志/报告里的「GLM识图」改成实际 provider 名。
- `.env` 新增：`VISION_OCR=1`、`OCR_RAPID_MAX_SIDE=1024`、`OCR_RAPID_MIN_CONF=0.5`、`OCR_RAPID_TIMEOUT=8`、`OCR_RAPID_THREADS=2`、`VISION_SECOND_MODE=on_miss`。
- ⚠️ 新增的是 `services/ocr_rapid.py`：`services/ocr.py` 已存在（ocr_lite 旁路工具），没有覆盖它。

**4. 验证**

- `check_tuning` PASS、`audit_coverage --strict` 0 硬伤、`check_runtime_wiring` **62 PASS / 0 FAIL**；
- 端到端（真图 + 真 qwen）：`text_source=ocr`、4 块、report 出现「图里文字（OCR 原文）」；
- 启动 0 Traceback；`[OCR] RapidOCR 已加载（threads=2 max_side=1024）`。

## 2026-11-27（第四十五轮：收发件人 v2 设计定稿 + P0 落地）

**1. 设计先行（用户要求「先落文档，检查没问题再写代码」）**

- `docs/addressing-design.md` 新增 **§7 v2**（v1 原样保留）：大纲 + 4 张图 +
  收件人四级/动作矩阵、话题漂移、意图类型、ImageReport、自检、预算、开关、验收；
- 写完后做了一次**锐评**，初稿 10 处想当然的地方全部改掉（§7.12.1 有表），其中三条最关键：
  1. `level` **只作用于「主动插话」**——正常回复时消息已入队，拦不了（`need_reply` 是流水线内算的）；
  2. 初稿 L0 里「自动补一句回答 / 换个开头重说」不是规则能做的 → L0 只做机械修正；
  3. 「P0 就删视觉 prompt 的逐字抄」会让截图类消息**变瞎子**（服务器还没 OCR）→ 推迟到 P1；
- `docs/vision-pipeline.md` 顶部加一行指向 §7.6（不新增文档）。

**2. P0 代码（等价重构 + 只加一行，默认不改变现有行为）**

| 改动 | 文件 | 说明 |
|---|---|---|
| 新增 `ImageReport` | `services/vision_report.py` | OpenCV 算清晰度/文字区域占比；`build/render_line/brief/should_audit`；不调模型、不写盘 |
| 识图接入 | `plugins/vision_agent/__init__.py` | 一次产出 report，三处复用：`fake_text`（加「画面质量」一行）/ 群聊上下文摘要 / 缓存；审核只在「有字 + 字里有 @/称呼」时才送 |
| 第二家视觉按需 | `services/vision_verify.py` | `VISION_GLM_MODE=on_miss`：trace 命中或 qwen 已给专名就不再问 GLM（`always` 可回退） |
| 意图类型 | `services/atmosphere.py` | 同一次调用多出 `kind`（ask/vent/meme/statement/comfort/command），渲染成一行「这句是：…」；白名单校验 |
| 参数 | `core/tuning.py` | `VISION_REPORT=1`、`VISION_GLM_MODE=on_miss`、`VISION_TEXT_MAX=60`、`ATMO_KIND=1` |
| 校验 | `scripts/check_runtime_wiring.py` | 新增 9 条断言（report 字段/文字来源/brief/审核门槛/kind 白名单与渲染） |

**3. 真机验证（21:18 上线，21:26 取样）**

```text
[VISION] report sha=2dff6ee668c9cc73 sharp=7940(clear) text=无 glm=on_miss cost=11126ms
[ATMO] 100000016 气氛=日常｜类型=ask｜意图=yes（带⭐且在直接问她）｜直接回应她的问话，别绕开
[ATMO] 100000016 气氛=日常｜类型=statement｜意图=no（最后两条都不是对她说的）
prompt 里：· 这句是：ask（正面答，别绕）
```

- `check_tuning` PASS、`check_runtime_wiring` **62 PASS**、清单 **126/126**、0 Traceback；
- **实测基线：单张图识图 11.1s**（trace + 视觉 + 搜图）→ 这正是 §7.8 里「先量基线再定目标」的原因，
  P1 要把「文字」从视觉模型挪到 RapidOCR、并把 GLM 调用次数压到 0~1。

**4. 本轮没做（按设计文档的 P1/P2）**

L0 机械自检、L2 观望、话题漂移（要先用 trace 标定阈值）、RapidOCR、异步自检回填。

## 2026-11-27（第四十四轮：输出上限 4000 / 仓库与服务器对账 / 脱敏后首次提交）

**1. 主聊天输出上限 1200 → 4000（用户：「不要 think 占满输出」）**

- `ROLEPLAY_MAX_TOKENS` 默认 4000（`core/tuning.py`），`.env` / `.env.example` 同步写死 4000；
- 长答模式 `LONG_DOC_MAX_TOKENS` 2000 → 4000（同一个模型、同一个 thinking 问题）；
- `services/env_guard.py` 启动体检：阈值 2048 → 4000，且不再只看 `GLM_THINKING` ——
  `model` 里带 `reason/think/flash` 的推理型模型也会提示；
- 实测容器内 `providers.resolve('roleplay')['max_tokens'] = 4000`，启动日志
  `[ENV] 启动配置体检通过`（不再告警）。

**2. 仓库 ↔ 服务器对账（`rsync -c` 全量比对）**

48 处差异，逐条看过：

| 类别 | 数量 | 处理 |
|---|---|---|
| 只在本机（`comfy_workflows/` `config/` `node_config/` `setup_*.ps1` `subscribe.txt` `.xray_runtime/xray.exe`） | 12 | 属算力机/本地资源，服务器不需要，保持只在本机（`xray.exe` 已 gitignore） |
| 只差文件末尾空行（`plugins/third/*` 15 个 + `pixivrank_search` 3 个 + `UPSTREAM.md` 7 个） | 35 | 用**仓库版**对齐服务器（纯空白，无行为变化）；`UPSTREAM.md` 仓库版还更准（补了 girls_2d 的上游地址） |
| 真实差异：`plugins/nonebot_plugin_tavily_search` | 1 | 仓库版多了 `/技能 关 搜索` 的 `skill_switch.gate(...)`，服务器是旧版 → **已补上服务器** |

对账后 `verify_deploy` 125/125、`verify_all --full` 11/11。

**3. 脱敏（首次提交前）**

- 真实服务器 IP（文档 3 处、`node.py`、`scripts/xray_proxy.py` 示例、`patches/all.patch` 3 处）
  → `YOUR_SERVER_IP` / `127.0.0.1`；
- `node.py` 的 `SERVER_IP` / `API_SECRET` 不再有硬编码默认值（旧的弱默认密钥已删），
  缺配置时启动会打印明确提示 → 算力机在 `node.env` 里配；
- `scripts/make_dist.py` 的 `PRIVATE_HOSTS` 改为 `DIST_PRIVATE_HOSTS` 环境变量；
- `test.py` 的 `API_SECRET` 改为读环境变量；
- `.env` / `.env.working` / `data/` / `node.env` 继续 gitignore（只提交 `.env.example`，其中全部为空值）；
- `.gitignore` 新增根目录噪音清单（`3a_zh.txt` `d3.txt` `e1.txt` `v1.txt` `jy.tex` `help.txt`
  `t_*_zh.txt` `test.py`）和 `patches/*.tar.gz`；
- ⚠️ **发行前扫描发现 `scripts/subscribe.txt`（68KB，base64 里是真实 vmess/ss 节点 + UUID）
  在上一版发行仓里就已经存在**。本次已从发行仓删除，并加进 `make_dist` 排除清单 +
  `.gitignore`；**那批节点凭据建议尽快轮换**（历史 commit 里仍能看到）。

## 2026-11-27（第四十三轮：send 工具把 `<sticker:吃瓜>` 当话发出去）

**证据（NapCat + bot 双份日志，不是猜）**

```text
napcat 18:03:58  大肥鱼 | 发送 -> 群聊 [闲聊的书友群(100000016)]
                 这群已经变成图片展览馆了 |||<sticker:吃瓜>
bot    18:03:59  [TOOL] send({'text': '这群已经变成图片展览馆了 |||<sticker:吃瓜>'}) → 发出去了
```

第四十一轮的 `clean_outgoing()` 只剥了方括号协议（`[[TOOLS|…]]` / 裸标记 / 动作括号），
**没管 `<sticker:…>` 和 `|||`** —— 这两样只有 `parse_reply`（正文路径）会处理，
send 工具的 text 参数直接进 `MessageSegment.text()`，于是原样进群。

**修复**

1. `aura_logic.clean_outgoing()` 补三类发送标签：`<sticker:…>`、`<reply:…>`/`<at:…>`/`<poke/>`、
   `<voice>…</voice>`（保留里面的话），并把 `|||` 换成换行（气泡分隔符不能外发）；
2. 新增 `aura_logic.extract_stickers()`：send 工具先把 `<sticker:吃瓜>` 摘出来，
   **真发一张表情**（`send_sticker_by_tag`，精确→近义→静默跳过）；
3. 只有表情标签（洗完是空）时不再被当成「协议标记」拦掉；表情库没有该 tag 时
   回模型「库里没有，别跟对方说你发了表情」，避免「说了没做」。

**校验**：`check_runtime_wiring` 新增 4 条（`<sticker:>`/`|||` 不外发、标签能摘出、
只含表情不被拦、`<voice>` 保留正文）；表情库实测有 9 张「吃瓜」，会真的发出去。

## 2026-11-27（第四十二轮：意图理解层「只加不减」+ 离线评测脚本）

用户拍板「两个同时做，一起测」：把 11-26 的「读气氛」升级成「读气氛 + 判意图」，
同时把「到底准不准」做成可复现的离线评测 —— 不靠手感开闸门。

**1. 意图层（`services/atmosphere.py`，同一次调用，不增加一次请求）**

- 输出从 5 个字段扩到 `mood/who/feel/others/tip` + `topic/asks/need_reply/why/replied/keywords/queries{memory,library,web}`；
- **只加不减**：老四行照样在，新四行追加（`ATMO_INTENT=1`；设 0 退回 11-26 的块）；
- `ATMO_MAX_CHARS` 240 → 400（不截掉最后两行）；
- `read()` 新增 `text=`（当前这句）和 `replied_mids=`（8 行历史补〔已回〕）；
  以前只读历史、不含当前这句 → `need_reply` 判的不是她要回的那条；
- `/测函数 气氛` 兼 `/测函数 意图`，状态里带意图/检索词/闸门开关。

**2. 检索词真的驱动取数（`services/reply_pipeline.py`）**

- `queries.memory` 优先当记忆/档案库检索词；`queries.library` 非空 → 也查图书馆；
- `queries.web` 只渲染一行「可能要现查：X（要就自己搜，别编）」，不替她发请求；
- `/测函数 流水线` 多一行「意图：need_reply=…｜在问：…｜检索词 …」；
- 顺手修掉真机 17:54 抓到的重复标题：`称呼` 块不再出现「▍称呼｜…」+「▍你俩的称呼」两个标题。

**3. 插话闸门（默认关）**

- `ATMO_GATE=0`（tuning 默认）：打开后主动插话时 `need_reply=no` → 这一轮不开口；
  只挡插话，不影响 @ 她的正常回复；缓存超过 TTL 就不挡。
- 代码已接（`plugins/chat` 插话循环），但**没有评测达标前不许开** —— 见 DESIGN §8.1。

**4. 离线评测（`scripts/eval_intent.py`）**

- 用 `data/llm_trace` 重放，**和线上同一条 prompt**（`atmosphere.build_prompt`）；
- 弱标签：正例=她当时回了的那条（优先 ⭐），负例=同窗口里她当时没接的历史行；
- 输出准确率 / 严格准确率 / 正例召回 / 精确率 / F1 / 混淆矩阵 + 判错样本；
- `--mock` 不花钱（验证解析/打分）；真跑：`--trace data/llm_trace/2026-11-27.jsonl --limit 204`；
- 门槛：准确率 ≥85% 且正例召回 ≥85% 才建议开闸门。

**首轮实测（2026-11-27 上午 192 条样本 / 110 正例，真模型）**

```text
准确率 96.9%｜正例召回 100.0%｜精确率 94.8%｜F1 97.3%（TP=110 FP=6 TN=76 FN=0）
```

评测过程中修掉两个真 bug（不是调参）：

1. 一段 20 条时 ⭐ 常在第 3~5 条，`text[:800]` 把它截掉 → 新增
   `atmosphere.compact_segment()`：只留「在叫她的 + 最后 2 条」，段头写「其中 N 条在叫你」；
2. `"→ 你" in line` 会把昵称「你已被管理员…禁言6小时」误判成「在叫她」→ 改
   `_ADDR_RE = →\s*你(?=[：:]|$)`（eval 里同一份正则）。

6 条误报里 4 条是弱标签噪音（正文点名「鱼宝/大肥鱼」但那一轮她没回），真错约 2 条。
**闸门仍保持 0，等用户拍板。**

**校验**：`check_runtime_wiring` 新增 10 条（向后兼容 / 归一化 / queries 过滤 /
只加不减 / 闸门默认关 / replied_mids 下传 / 评测 1 正 2 负 / 打分）；
`check_design_docs` 新增第 ⑧ 条叙述断言（`ATMO_GATE` 默认 0 + 文档必须写评测门槛）。

## 2026-11-27（第四十一轮：工具调用降级 —— 不许把调用写法当话发出去）

**根因（有日志，不是猜）**

```
11-27 16:16:34 [TOOL] send({'text': '[[TOOLS|画图与搜图]]'}) → 发出去了
（你刚才已经通过工具把这些内容发出去了：[[TOOLS|画图与搜图]]）
```

模型把「工具目录标记」当成话交给了 `send` 工具。`[[TOOLS|…]]` 只由
`_fulfill_requests`（处理**正文**）展开，**send 的参数没走这条清洗** → 标记原样进群。
工具不可用/超时时，模型更容易乱抓一个标记当「解释」发出去。

**四层修复**

1. **出站清洗收口**：新增 `aura_logic.clean_outgoing()` —— 剥协议标记
   （`[[X|…]]` / `[[X]]`）、**裸标记**（`TOOLS|画图`）、动作括号（`（笑）`）。
   `send` 的参数和「发送前最后一道」都用它。
2. **只收到标记就不发**：`_tool_send` 清洗后为空 → 拦下，回模型
   「这是给你自己看的协议标记，不是要发的话；要说话直接写」。
3. **调用前预检（降级）**：`llm.set_availability(fn)` 由 chat 注入 ——
   检查 `/技能` 开关 + 算力机心跳 + `caps`。不可用的工具**不挂**，
   并在 prompt 里加一句「这些工具现在用不了：X（原因），别调用、别假装做到了」。
   算力机能力映射：`draw/tts/cover/rvc/split/video_understand`。
4. **运行期失败**：handler 抛异常 → 回 `【工具失败】…这一轮不要再调它；也不要跟对方说已经做好了`，
   并记进本回合失败集合，**再调直接拒绝**（避免「越失败越重试」）。

**实测**

- 单测（容器内）：预检过滤 ✅、失败文案 ✅、二次拒绝 ✅、清洗 3 例 ✅
- 真机 17:32:36：`[TOOLS] 本轮不挂 1 个：video_understand(算力机没上报 video_understand)`
  → 摘掉后正常回复（11.9s，0 报错）
- `verify_all --full` **11/11**；清单 **124/124**

**回滚**：服务器上留了 `services/llm.py.bak_1729`、`services/aura_logic.py.bak_1729`、
`plugins/chat/__init__.py.bak_1729`。

## 2026-11-27（第四十轮：私聊 20 拍板 + 引用串线修复 + 图片文字插件）

**1. 私聊保持 20（用户拍板）**

- 不改 40。文档写清：`PRIVATE_MAX_HANZI` / `OUT_BUBBLE_CHARS` 都是
  **「超过就发合并转发」的阈值，不是字数上限**（`plugins/chat` 里
  `>阈值 → _send_long_as_forward`，转发失败才 `limit_hanzi` 砍字）。
  所以「私聊 20」= 私聊超过 20 加权字就走卡片，话不会被砍短。

**2. 引用串线（真 bug，已修）**

- 现象（用户）：「我说了一句话，之前有个人 @ 她，她接了我的话，
  却引用了上次 @ 那个人的消息」。
- 根因：`plugins/chat` 自动引用兜底无条件取「段内最后一条 @ 她的」
  （`_mens[-1]`），哪怕那之后别人又说了话、她实际回的是后面那句。
- 修：只有「@ 她的那条**就是段内最后一条**」才自动引用；
  最后一条是「引用她」→ 落到 `ev.is_tome()` 引最后一条；
  最后一条是别人普通插话 → **不自动引用**（让模型自己写 `<reply:>`）。

**3. 图片文字：`services/ocr.py` + `plugins/ocr_lite`（新）**

- 服务器只有 OpenCV（无 tesseract/paddleocr），而瓶颈是「小字/低对比度送进视觉模型糊了」。
  所以做的是：**宽度不足 1400 就放大 → CLAHE + 锐化 → 形态学找文字块 → 逐块裁剪再放大**，
  再交给现有视觉 provider（主 provider 429/5xx 自动换 `vision_fallback`）。
- 注册成工具 `ocr_image`（scope=private+group）：不传参数就读**当前消息里的图**，
  也可以传路径/URL；归到 `skill_switch` 的 `vision` 组（`/技能 关 视觉` 能关）。
- 实测（容器内，一张 900×420、字号 0.35~0.7、灰字的测试图）：
  `ok=True blocks=4`，四行全读对（含最低对比度那行 `OCR_TEST_MARKER_42`）。
- 新 tuning 键：`OCR_MAX_SIDE=2200` / `OCR_UPSCALE_MIN_W=1400` /
  `OCR_MAX_CROPS=3` / `OCR_TIMEOUT=45`。

**校验**：`verify_all --full` **11/11**（含「设计文档」闸门）；清单 **124/124**；
`audit_coverage` 开关未覆盖 0。

## 2026-11-27（第三十九轮：第二轮外部审计 12 条复核 —— 全是文档滞后，9 处已改）

完整逐条判定见 [design-audit-response-20261127b.md](design-audit-response-20261127b.md)。
**结论：7 条真（文档滞后）、3 条部分真、2 条理解问题；没有一条是代码行为错。**

**真问题（已改文档）**

1. §0.1「`tuning.UNWIRED` 已清空」→ 实际还剩 `AFFINITY_GAIN`（设计先行键）；
2. §8「`mood_judge._step` 是待收口双真相」→ 2026-11-26 就改成 `tuning.f()` 了；
3. §3.3「15 token + 3 字符」→ 实际 **13 + 5**（`long_doc_*` 11-27 从 ×1.5 改 ×1.0）；
4. §3.3「风格 ≤730 字符（token 约 487）」→ 单位说反：**730 是 token 值，字符上限 1095**；
5. §3.2 v1 公式 `×trust_speed` → 代码是 `×T(ts)`，`T=0.6+0.8×ts`；
6. §3.1 全局锚点少写 `×GLOBAL_SHARE(0.35)`；
7. §9 红线「单泡 ≤40 字」→ **私聊生成侧仍 `PRIVATE_MAX_HANZI=20`**，已标注「群聊 40 / 私聊 20」。

**自查额外修 2 处**：§3.1 静默锚点「30min」→ 实际 35min（2100s）；§3.3 第 320 行仍写
「2200 = live 总池」，与同节 261-268 行的警告矛盾 → 改「动态块池」。

**部分真（结论过强，已补说明）**

- 「卡尔曼沦为残差」：`P` 管的是**脱敏**（连续判读 → K↓ → 同样的话影响递减），
  且 `dv` 喂好感尾部（一见钟情/心碎）—— 复杂度高但每块有读点。已补进 §3.1。
- 「情绪自指环正反馈」：文档确实只写了「防回声」，没讨论失控风险 → 已进 §8.1 已知债
  （靠半衰期/P 衰减/锚点被动限速，**没有主动刹车**）。
- 「预算名存实亡」：261-268 行早写了警告，是 320 行旧措辞自相矛盾（已改）；
  「默认 CTX_ENFORCE=0」是 tuning 默认，**线上 .env=1**。

**理解问题**

- 「五六条写入口」：`bump_by_emotion` 默认**只写 label 不动数值**、`judge_message_mood`
  只在回滚模式用、`fast_guard` 线上无调用（文档已注明只被 test 用）→ 默认确实只有一条数值链路。
- 「v2 默认关却背 30+ 参数」：实际 51 个键，属实，但 DESIGN 55/238 行已写明「默认 v1、实验特性」
  → 是设计债，已进 §8.1。

**新增 §8.1「已知债」**：v2 参数 / `fast_guard` / 回滚分支 / 预算 enforcement 边界 /
正反馈风险，每条写清「现在的真实状态 + 还债前提」，避免下次再被当成「文档撒谎」。

**`check_design_docs` 新增「叙述型事实」断言（7 条，默认模式就跑）**：

`tuning.UNWIRED` 的数量/键名、`mood_judge` 是否还有硬编码步长、`ctx_budget` 的
13 token / 5 字符分类、`style_total` 字符上限 1095、全局锚点 `GLOBAL_SHARE`、
静默锚点 35min、私聊 `PRIVATE_MAX_HANZI`。
负向测试：把文档里这 4 处改错 → 直接 4 个 FAIL（以前永远绿）。

**没改业务代码**；`check_design_docs --strict` PASS。
唯一待产品决定：**#12 私聊 20 字要不要也改成 40**（数据见下）。

> 补充数据（决定 #12 用）：今天 93 个私聊气泡里 **48 个（52%）加权字数 >20**，
> 而发送侧 `>PRIVATE_MAX_HANZI(20)` 会**走合并转发卡片**（转发失败才砍字）。
> 也就是说私聊有一半回复是「聊天记录卡片」，不是普通消息。群聊 50% >20 但阈值是 40（p90=35）。

## 2026-11-27（第三十八轮：按上帝视角复盘落 5 项「接歪/人称」修复）

复盘见 [reply-audit-20261127.md](reply-audit-20261127.md)（204 条群回复，人工看 30 条）。
这一轮把里面「便宜且低风险」的全做了。

**prompt 层（4 句，`services/segments.py` 段头）**

1. `<reply:>` **只能引本段里的消息号**；更早的消息用名字提，别引用
   （引了会被系统丢掉，还容易答成旧话题 —— 真机 11:02 就是拿窗口外的 mid 答旧问题）。
2. **没有 ⭐ 就是你在插话**：只接最后 2 条里的话题；最后两条是图片/表情就当话题断了，别翻旧账。
3. **插话时不要用「你」**，用「他/她/名字」。
4. `[[PROFILE|我]]`（或名字留空）= 查**说话人自己** —— 群友打「查看档案/我的档案」不会说查谁。

**代码层（3 处）**

5. **插话段裁短**：`segments.format()` 检测到整段没有 ⭐ 时，只给最后
   `SEG_INSERT_WINDOW=5` 条（新 tuning 键）。以前给 13 条，她容易捡起前面早就翻篇的话题。
6. **昵称含人称代词 → 加「」**：`services/text.render_name()`。
   `我的床会长猫`、`请给我很多很多token`、`你已被管理员…禁言6小时` 这类昵称
   直接写成 `名字 → 大家: …` 会被模型当成句子（人称直接错）。
   `clean_name` 也一起收口到 `services/text.py`（group_scene 保留同名导出）。
7. **`[[PROFILE|]]` 不再空转**：`_pname` 为空/「我/自己/本人」时直接取 `TOOL_CTX["speaker_qq"]`，
   群友说「查看档案」能真的出卡片，而不是只写一句 `[[THINK|又是查档案]]` 然后沉默。

**校验**

`check_runtime_wiring` 新增 4 条断言（插话段裁到 5 条 / 有 ⭐ 不裁 / 昵称加引号 / 普通名字不加），
共 **34 PASS**；`check_names` / `check_tuning` / `audit_coverage` / `check_design_docs` 全 PASS；
容器内 `verify_all --full` 10/10。

**没做（等产品决定）**：`查看档案/看档案` 加进 `/档案` 的 aliases ——
加了这些词就不再进聊天，她就不能拿它们开玩笑了。

## 2026-11-27（第三十七轮：日预算刹车 + 24h 标签审核修两处误导）

**1. 日预算刹车（用户要求：200w token / 天）**

- 新增 `services/budget_guard.py`，四档：
  `off`（预算 0）→ `ok` → **`soft`（90%，她照常回，但 prompt 加一句「这轮说完就说要休息」）**
  → **`rest`（100%，主聊天不调模型；每个会话当天第一次回一句固定话术，之后静默）**。
- 硬停不只拦主聊天：`mood_judge`（占 ~24%）和 `scene_auditor`（~7%）在 `rest` 档也直接跳过，
  心情/标签停在原地，明天恢复 —— 这样「后续不消耗」是真的，而不是只省掉 55%。
- 每会话每天只通知一次（`data/budget_notice.json`，跨重启有效），避免刷屏。
- 生效日期 `LLM_BUDGET_START_DATE=YYYY-MM-DD`：设成明天 = 今天不刹车
  （避免「当天已经用超了、一上线就闭嘴」）。
- `/测函数 用量` 多一行：`日预算 x / y（z%）｜档位 soft｜生效日 …`。

**2. 24h 标签审核（`docs/tag-audit-20261127.md`，抽样 475 行）**

- **真 bug（已修）**：`event.is_tome()` 在 NapCat 上不只为「@ 她」为真（引用她也真、实测 @ 别人也出现过），
  旧代码只要 `is_tome` 就把她插到 @ 名单最前 → 「萌萌香 @冬眠耗子」被记成 **`→ 你`**，
  她会以为整段都在跟自己说。改成「@ 名单里真有她才排第一；@ 别人就保留别人；没 @ 才兜底」。
- **零宽字符（已修）**：17% 的行发言者名字带 U+2067 之类不可见字符（`下个路口见⁧⁧喵⁧⁧`），
  新增 `group_scene.clean_name()` 在**入库 + 渲染**两处清掉，正常中文/emoji 不动。
- 其余记录在案：同一 QQ 多昵称（18 个）、纯命令词标 `→ 你`（合理）、
  `→ 你` 里 67% 没有 @（玩梗软命中，观察）。
- 〔已回〕标记正常（今天 trace 里 278 次），`→ 大概X` / `→ X?` 在样本里 0 次。

**3. 校验**

`check_runtime_wiring` 新增 8 条行为断言（预算 4 档 / 通知每会话一次 / 话术非空 / 昵称清洗），
共 30 PASS；`check_names` / `check_tuning` / `audit_coverage` / `check_design_docs` 全 PASS。

## 2026-11-27（第三十六轮：清 5 个死函数 + 接 3 个「文档承诺了没实现」）

`audit_wiring.py` 的 9 个零引用公开函数逐个查了「当初为谁写的」，按结论处理，
不留「写了没人用」也不留「删了才发现有人要」。

**删（5 个，都有更准的替代 / 是冗余包装）**

| 函数 | 当初目的 | 为什么删 |
|---|---|---|
| `group_scene.qq_of_name()` | 白月光统计「她 **@** 的是谁」：显示名 → QQ | 后来走 `find_by_mid()`（引用消息号 → 现场记录，不怕改名重名）；取名走反向 `profiles.call_of(qq)` |
| `memdb.style_samples_of()` | 从 sqlite 影子表取 N 句做 MMR | MMR 真实现在 `style_vault.samples(diverse=True)`（数据源 jsonl），这是**第二份实现** |
| `memdb._style_sim()` + `STYLE_MMR_*` 在 memdb 的读点 | 上面那个函数的相似度 | 随上面一起删（`STYLE_MMR_*` 仍由 style_vault 读） |
| `memdb.threads_of()` | 线程镜像 `upsert_thread()` 的读端 | 现场线程一直在内存 `group_scene._THREADS`，重启靠 `seed_from_log()`，没人查 sqlite |
| `mood.state_word()` | v → 心情名词 | `label_for()` 在 decay/observe 时已把名词写进 `rec["label"]`，`/测函数 心情` 直接读它 |
| `reply_pipeline.last_text()` | 「给 `/看模板 流水线` 用」 | 那条命令用的是 `dump_text()`（已含全文） |

**接（3 个，都是「文档/注释承诺了、代码没做」）**

1. **`llm_usage.budget_exceeded()` → 真的日预算告警**：以前只有 `report_text()` 里
   显示「今日预算 x/y」，而 `help_menu/topics.py` 写着「超了会在日志告警」——
   承诺是空的。现在 `record()` 记完账顺手检查（**每 5 分钟最多一条**，
   新增 `today_used()` 复用），超了打 `[USAGE] 今日 token 预算已超：…（只告警不拦请求）`。
   拦请求会让聊天突然不吭声，所以只告警。
2. **`mood.set_sensitivity()` → `/测函数 心情 敏感度 [1.3]`**：以前 `sensitivity()`
   有真实调用（`mood_judge`），但**没有任何写入口** → 永远 1.0，旋钮是死的。
   现在可以看/设（夹在 `SENS_MIN~SENS_MAX`，默认 1.0）。
3. **`relationship.audit_text()` → `/测函数 关系 [QQ号]`**：docstring 一直写着
   「给 `/测函数 关系` 用」，但这条命令从来没存在过。现在能看最近 10 条
   信任/尊重/好感事件流水 + 当前四量。

**保留 1 个**：`memdb.profile_of()` —— 检索二期读 sqlite 档案镜像时用，写端
（`upsert_profile`，2 个调用点）已经在跑。

**验证**：`check_names` / `check_tuning` / `audit_coverage --strict` /
`check_design_docs --strict` 全 PASS；`audit_wiring` 纯死代码 9 → 1（只剩
`profile_of`）；真机 `verify_all --full` 10/10。

## 2026-11-27（第三十五轮：把第三十四轮剩下的设计缺口全部落到代码）

第三十四轮把 3 条设计缺口「只写清、不改行为」，这一轮全部接线，并用
**直接 import 运行时的行为断言**兜底（不再只比「文档 ↔ 常量」）。

**1. long_doc 证据 6000 / 图书馆 3000 真正接线**

- 新增 `services/long_doc.py`：`ENABLED / MAX_TOKENS / EVIDENCE / PIECES=3 /
  PIECE_CHARS=1900 / query_of() / is_long_doc()`。判定逻辑从 `llm.py` 抽出，
  `llm.py` 保留同名别名，`reply_pipeline`（线上真正的取数入口）读同一份，
  不再有第二份真相。
- `prompt_builder.build_packet(long_doc=True)`：`memory_index` 上限从
  `CTX_EVIDENCE=500` 放开到 `CTX_LONG_DOC_EVIDENCE=6000`，`library` 放到
  `CTX_LONG_DOC_LIBRARY=3000`（都是**字符**口径，`ctx_budget` 倍率 1.5→1.0），
  并按 3 篇 × ≤1900 渲染**正文**，不再只给 40 字目录。
- `reply_pipeline` 的记忆 / 图书馆两个阶段同样按 `long_doc` 取预算。
- 新参数 `LONG_DOC_PIECES` / `LONG_DOC_PIECE_CHARS` 进 `core/tuning.py`。

**2. `±3 一天最多一次` 从 prompt 纪律变成代码计数**

- `mood.cap_daily_impact(session_key, impact)`：按**会话 × 自然日**计数，
  超 `MOOD_IMPACT3_DAILY_MAX=1` 后降到 `MOOD_IMPACT3_OVER_TO=2`（**降档，不丢弃**）。
- `mood_judge` 调用它，trace 里同时留 `impact_raw`（原判）与 `impact`（实际用），
  日计数 `impact3_day / impact3_n` 随衰减保留。
- 设为 0 可回滚成「不限」。

**3. 锚点硬死区 → 软死区（smoothstep）**

- `mood._anchor_rec` 用 `r²(3−2r)` 平滑权重：`|diff|→0` 权重→0、`→0.15` 权重→1，
  边界处与全速连续；不再是「差一点点就完全不动」的 bang-bang。
- 新增 `_anchor_diff()` 供诊断（`/测函数 心情` 与单测用），DESIGN 注明
  「仍是每窗 EMA，不是一次性对齐」。

**4. 新增 `scripts/check_runtime_wiring.py`（22 项行为断言）**

直接 `import` 运行时模块断言行为，补上「文档↔常量自证」的盲区：

- long_doc 两个预算 = 6000/3000 字符、`3×1900 ≤ 6000`、记忆块 **>500 且 ≤6000**、
  块里真有正文；常态块仍是 ≤500 的目录；
- `±3` 第一次生效、同日第二次降 `±2`（正负都测）、计数按会话隔离、`±2` 不受日限；
- 锚点软死区内仍会挪、0.149/0.151 两侧连续（差 <0.005）、小抖动位移 <0.002；
- `P` 回补只补不降、能从地板抬起；
- `mood.observe` 有真实调用点、且不被 `_skip_update` 整条挡住；
- 整份 prompt 有 `prompt_total` 记账、超 `soft_cap` 会记超限。

**5. 文档对齐**

- DESIGN §0 的 long_doc 从【半接线】改【已接线】，写明 `services/long_doc.py`
  与字符口径；§3.3 与 ADR-039 同步。

**6. 上线时 `verify_all` 抓到的两处红（已修）**

- **`llm.py` 引用了未定义的 `_prompt_chars`**：外层 `except` 把它吞成
  `[WIRE] 接线快照写入失败`（debug 级），结果 `data/pipeline_last.json`
  **从加上 `prompt_chars` 那天起就没写成功过**，`/测函数 链路` 一直是旧数据。
  现在按「所有 message + 工具 schema」真实计算，并顺手接上
  `ctx_budget.observe_prompt_total()`（之前只有单测在调它）；
  `/测函数 链路` 也补上这一行（`整份 prompt N 字（软上限 2700，超了只告警不裁）`），
  以前只落了盘、没人显示，等于还是看不见。
- **`audit_wiring` 把 `dep_trace` 误报成孤儿模块**：它唯一调用点在 `bot.py`，
  而脚本不扫 `bot.py` → 补上扫描。同时校准口径：**孤儿模块/工具链断 = 阻塞；
  零引用公开函数 = 提示不阻塞**（死代码≠接线断裂，删或接线是产品决定），
  但仍在输出里逐个列出，不许当「已接线」自证。
- **`audit_coverage` 把 LEGACY 键当「参数空转」**：`MAX_BUBBLES` 11-26 已合并进
  `OUT_BUBBLES_MAX` 并进 `tuning.LEGACY`，本来就该 0 读点，但闸门只排除了
  `UNWIRED` → 接线闸门一直红。现在 `LEGACY` 也排除（`UNWIRED`=未接线的设计键、
  `LEGACY`=已退休的键，两者都不该有读点）。

**仍记录在案**：9 个零引用公开函数 —— 已在同一天的**第三十六轮**逐个处理
（删 5 / 接 3 / 留 1），见上面那一节。

## 2026-11-27（第三十四轮：外部审计 16 条复核，12 真 8 修）

完整逐条判定见 [design-audit-response-20261127.md](design-audit-response-20261127.md)。

**真 bug（已修）**

1. `P_EVENT_CAP(0.20) < P0(0.25)`：旧写法 `min(max(floor,cap), p+boost)` 会把 P
   **调低**；改成 `mood.event_p_boost()`「只补不降」，加 2 条单测。
2. `relation_relevance < 0.25` 以前**连心情都不步进**，而 prompt 教模型 world/self 填 0 →
   她自己的情绪永远写不进 v。现在只挡好感/记忆/群心情，**心情与锚点照常步进**。
3. 全局锚点没乘 `GLOBAL_SHARE`（事件乘了、锚点没乘）→ 统一乘 0.35。
4. 静默锚点 `THINK_AGE=1800s` 与 `IDLE_MIN=30min` 完全相等 + tick 5min → 几乎死分支；
   改成 **2100s**。
5. `/测函数 心情` 读 `t["value"]` 但 trace 存的是 `v` → 永远 +0.00；已改。

**文档/常量错（已修）**

6. `ctx_total()=4620` 是 **token 值之和**，不是字符；新增 `ctx_total_chars()`
   （6540 / 7170），`check_design_docs` 用 `ctx_budget.limit_chars` 反算交叉校验。
7. long_doc 证据 6000 / 图书馆 3000 **没接线**（`observe` 返回值被丢、块上限 500、staged 4 条）
   → §0.1 改【半接线】，§3.3 注明「设计口径，未接线」。
8. `PROMPT_BUDGET=2200` 只约束动态块；persona/protocol 等 `CTX_ENFORCE=0` 不裁
   → §3.3 加显式警告。
9. §3.1 首条/稳态数字改成实测：conf=0.9 → 0.0906、conf=0.6 → 0.0683、稳态 0.0148。
10. 候选池「8000→400」实际是 **48**（`max(48, min(400, limit×8))`）→ 文档改。
11. §0「好感只吃 dv」与 §3.2「吃 Δ+dv」矛盾；§3.2 ±0.10 → **±0.15（AFF_V1_CAP）**。
12. `MOOD_HARD_CAP`「不触发」、`MOOD_MAX_DELTA` 假 LEGACY、`AFFINITY_GAIN` 只有赋值
    → 描述修正；`MOOD_MAX_DELTA` 移出 LEGACY；`AFFINITY_GAIN` 进 `UNWIRED`。

**设计缺口（先写清，不改行为）**

- `±3 一天最多一次`只靠 prompt 纪律，代码无计数 → DESIGN 标「已知缺口」；
- 锚点死区 0.15 让 EMA 变分段混入（稳态锯齿）→ 文档补说明，不改参数。

> 这 3 条缺口已在同一天的**第三十五轮**全部接线（`long_doc` 证据 6000/图书馆 3000、
> `±3` 日计数、锚点软死区），并加 `scripts/check_runtime_wiring.py` 做行为断言。

**理解问题（1 条）**

- 「锚点不是绝对测量」：判读看不到当前 v 是**反回声**的故意设计（ADR-029），
  不是 bug；改的是文档措辞。

## 2026-11-27（第三十三轮：输出 token 修复 + 识图切 qwen + 校验脚本按新设计校准）

**1. 主聊天输出 token 被写死 800（严重逻辑问题，已修）**

- 根因：`services/llm.py` 主循环 `"max_tokens": 800`、`_fulfill_requests` 重新生成也写死 800
  —— 改 `.env` 的 `GLM_MAX_TOKENS` / 任何输出配置都不生效；GLM 当主模型时 thinking 吃光 token，
  正文为空、无法回复。
- 修：输出上限进 `providers.resolve(role)`：
  - 优先级 `<ROLE>_MAX_TOKENS` > `LLM_MAX_TOKENS` > `GLM_MAX_TOKENS(provider=glm)` > 默认
    （主聊天 `ROLEPLAY_MAX_TOKENS=1200`，其它 `LLM_DEFAULT_MAX_TOKENS=800`）；
  - 按 provider 上限 clamp（GLM 4096 / DeepSeek 8192 / Qwen 8192 / OpenAI 16384）；
  - OpenAI 推理模型（o1/o3/o4/gpt-5）自动用 `max_completion_tokens`；
  - `config.ROLEPLAY_MAX_TOKENS/_FIELD` 暴露给 `llm.py`，主循环 / 补资料 / 写歌都用它；
  - `env_guard` 启动时提醒「GLM + thinking 但上限 <2048」和「超过 provider 上限会被 clamp」；
  - 辅助角色（判读/审核/会话状态/表达/档案挖掘/气氛）也改走
    `providers.call_tokens(role, wanted)`：GLM 开 thinking 时自动抬到 `GLM_MAX_TOKENS`，
    OpenAI 推理模型自动换字段，避免「返回空 JSON」。

**2. 识图暂时切到 qwen**

- 线上 `.env`：`VISION_PROVIDER=qwen`、`VISION_MODEL=qwen3-vl-plus`（GLM 余额仍不足）。
- ⚠️ `.env` 改动必须 `docker compose up -d --force-recreate bot`；`docker restart` **不会**重读
  `env_file`（第一次就是这么没生效的）。

**3. `verify_napcat_log.py` 按新设计校准（5 个 FAIL → 口径修正）**

- P4：窗口大小读 `MOOD_JUDGE_CTX`，并排除「预算只够 N 窗」的截断（P4b 已覆盖）；
- O5：允许 `OUT_BUBBLES_MAX + 1`（DESIGN §9.1 表情/语音例外）；
- S4b：50ms 是目标不是红线 → 改为性能观测项，不判 FAIL；
- M1h：过滤 `mood_history` 里旧格式（-100~100）行，避免量纲混算误报反向；
- M10h：`|impact|≥2` 回补 P 会让步长回升（用户拍板），跳过这类对比；
- 默认报告名改 `docs/napcat-log-check-YYYYMMDD.md`，不再覆盖手写 `verification-report-*.md`。

**验证**：`test_new_features` 本地 256/1（BILI 依赖）；容器内待跑；
`check_tuning` PASS；`verify_deploy` 119/119。

## 2026-11-26（第三十二轮：接话前读气氛 + 引用互刷修复 + 识图自动降级）

**1. 接话前「读气氛」**（用户：群友气氛很压抑、有人在哭，她忽然进来哈哈哈）

- 新增 `services/atmosphere.py`：读最近 **8 句标签语**（`group_scene.history_lines`，带 `谁 → 谁` / ⭐），
  由标签 LLM（`providers.resolve("audit")`，temperature=0）输出
  `mood / who / feel / others / tip`（整体氛围 / 谁在难过 / 其他人状态 / 接话注意）；
- `reply_pipeline` 新增第 **⓪ 步「气氛」**（与 ①②③ 并行，块放最前），`/测函数 气氛 [刷新]` 可看；
- **只作提示，不改心情/好感**；有人哭/说难受/告别时 prompt 强制 `mood` 落低落类；
- 缓存 `ATMO_TTL=90s`、超时 `ATMO_TIMEOUT=5s`、失败 60s 内不重试；5 个 `ATMO_*` 键进 `tuning`。

**2. 两个 AI 互相引用回复（17:08:49~17:09:13 月下橘引用她 4 次）**

- 根因：NapCat 的 `event.reply.sender` 经常是空的，`_quote_me()` 只读它 →
  引用她永远判 False → `_at_me()` 退回 `is_tome()`（它同时含「引用」）→ 引用被当成 @ 必回；
- 修：`_quote_me()` 改成三级判定（get_msg 记下的被引用者 QQ → `reply.sender` →
  被引用 mid 在群现场里 `is_bot`）；`_reply_quote` 顺手把 `_quote_qq` 记在 event 上；
- 护栏加强：同一对 120s 内引用 ≥3 次 → **冷却 5 分钟**（`[LOOP]` 日志带剩余秒数），
  冷却期内「引用她」一律不接（真 @ 仍必回）。
- **2026-11-27 真机复查补刀（更隐蔽的根因）**：`_at_me()` 第一行
  `if event.to_me: return True` 提前返回，而 `to_me` **同样包含引用她** →
  `_quote_me` 永远走不到。16h 日志：64 次引用她、软通道 0 次、`[LOOP]` 0 次。
  已改成「① 先看消息里有没有真 `at` 段指向她 → ② 再判 `_quote_me` → ③ 最后 `to_me` 兜底」；
  假事件验证：引用她 `_at_me=False`、真 @ `_at_me=True`。

**3. 识图「老是说看不到」**

- 根因：GLM 返回 `HTTP 429 / 1113 余额不足或无可用资源包`；旧代码遇到 429 直接 `return ""`，
  **备用模型和备用 provider 一次都没试过**；
- 修：429/5xx 改为「换下一个模型」，额度用尽/key 无权限把整家 provider 拉黑；
  新增 `vision_fallback` 角色（默认 qwen / `DASHSCOPE_API_KEY`，可用 `VISION_FALLBACK_*` 覆盖）；
- 去重修复：旧代码在**识别前**就写 `_seen`，失败后同一张图 24h 都判「已处理过，但没有缓存描述」
  → 现在**成功才写**，失败只清 pending（2 分钟内不重复触发），同一张图失败后可重试。
- **2026-11-27 真机复查补刀**：上次成功的 `qwen3-vl-plus` 被 `insert(0)` 进**主 provider**
  列表 → 拿 GLM 的 endpoint 去打 qwen 模型名（404）→ 再吃 GLM 429，每张图白烧 2 次。
  现在「cached 属于备用 provider 时，备用整体排前」；并去掉本账号 403 的
  `qwen2.5-vl-72b-instruct`（失败时白等 40s）。

**4. 图书馆（RAG）客户端：加 `rag_search` 第一兜底**

- 实测：重建索引后 `/api/agent/smart-query` 卡 **>70s**（LLM 规划层），
  而 `POST /api/agent/execute-tool?tool_name=rag_search` 1~9s 就返回、还带来源；
- `agent_client._recall_impl` 顺序改为：`recall`（404 跳过）→ **`rag_search`** → `smart-query`；
- `_rag_tool_facts()` 会把 RAG 转义的中文 `\\uXXXX` 还原、按「片段」切分、
  过滤掉整段是宋词/结构化文档的 JSON（`paragraphs + author`），每条截 160 字；
- 「通了但没命中」不再判「图书馆不可用 10 分钟」；只有两个端点都失败才暂停。
- 新键 `AGENT_RAG_TOOL_TIMEOUT=12s`。

**5. 图书馆边界：不把记忆搬进 RAG（用户 2026-11-26 纠正）**

- 记忆 = 本地 sqlite（`memdb`，按人/时间/情绪/标签）；图书馆 = **可选**外部语料/久远归档。
  两者不是一套库，也不该每天把 `data/dialogue` 同步过去（会重复、会顶掉真正久远的事、
  没搭 RAG 的部署行为不一致）。
- `scripts/library_sync.py` 加闸门：`--dir` 必须显式给；`data/dialogue`/`memory`
  默认**拒绝**，要放 >30 天归档必须 `--allow-memory --min-age-days 30`；
  分区默认从 `dialogue` 改成 `archive`。
- `docs/retrieval-design.md §10` 写清「RAG 可选、记忆不搬」；没 RAG 时 `agent_client`
  返回空并暂停 10 分钟，聊天/记忆/心情不受影响。

**6. C 方案：个人档案库（本地，独立于 RAG）**

- 新增 `services/archive.py` + `data/archive.db`（sqlite + FTS5）：
  只存 `ARCHIVE_MIN_AGE_DAYS=30` 天以前的旧对话/旧记忆，毫秒级，**不依赖 RAG**；
- 迁移 `scripts/archive_migrate.py`（幂等，按 `hash(gid|qq|ts|text)` 去重，不删源文件/源表）；
  `/测函数 档案库 [迁移]` 可看/手动搬；
- `reply_pipeline` 新增「档案库」块（和「记忆」并行，块里写明“只你自己能查”）；
- 新增 `[[ARCHIVE|关键词]]` 标记：查 30 天以前的旧事；`[[LIBRARY|词]]` 只查外部图书馆；
- 新键 `ARCHIVE_ENABLED/MIN_AGE_DAYS/TOP/MAX_CHARS`；
- 这样没有 RAG 的部署也有「近期记忆 + 个人档案库」，只是没有外部图书馆。

**未做**：算力机 `node.py` 本轮未改（用户手动拷贝合入验证）；RAG 索引构建仍在算力机后台跑。

## 2026-11-26（第三十一轮：文档一致性 + 图书馆客户端增强 + 工具收权限）

完整清单见 [design-consistency-audit-20261126.md](design-consistency-audit-20261126.md)。

**文档冲突（6 处，全修）**

| # | 冲突 | 处置 |
|---|---|---|
| 1 | `proactive-design` 说「`AROUSAL_*` 在 `UNWIRED` 里」 | `UNWIRED` 早空、`AROUSAL_LEVEL_*` 已接线 → 改成「已接线，但不进 `chatty`」 |
| 2 | `affect-and-response` 图里 `impact -2~+2` | 改 7 档 `-3~+3` |
| 3 | `affinity §2.12`「只有 5 档、尾部永不触发」 | 加注「那是 11-25 的现状；现在 7 档 + 回补 P 能到 0.135」 |
| 4 | `emotion-annotation-spec`「五档锚点」vs 线上 7 档 | 加警示：**人工标注集仍 5 档**（已标完别改），线上 7 档 |
| 5/6 | 锚点「每 20 轮」、`FTS5 + BM25` | 上一轮已修，本轮复核一致 |

**图书馆（RAG）客户端 3 处增强**（RAG 本体在算力机，没动）

1. `_RECALL_PROMPT` 从 `"{q}"` 改成注入**日期 + 说话人**（RAG 才知道「上周」「他」指谁）；
2. 新增 `clean_facts()`：**去重 + 丢掉「没有找到」行 + 每条截 160 字**；
3. 触发词补**明确时间回溯词**（上周/上个月/去年/前天/大前天/昨天/那次/当年/小时候）。

**`self_tool_run` 群聊只读（audit 待办 #4）**

`self_tool_write` / `self_tool_run` / 自造工具 `mytool_*` 全部改成 `scope=EXEC_SCOPE`（默认只私聊）；
`self_tool_file` 仍群聊可用。想放开：`SELF_TOOL_EXEC_SCOPE=private,group`。

**仍未做（已写清原因）**：工具收敛（36→20）、`proactive`×`stay_silent` 互斥、
语义标注跑完 200 条、图书馆评测补到 50 题。

---

## 2026-11-26（第三十轮：三个检索拍板落地 + 突发事件回补 P + 引用回复交给模型）

**三个拍板（按建议方案做）**

| # | 做法 |
|---|---|
| T1 时间窗 | `salience>=0.5` → **0.8**（只有极强刻痕才可能绕过），且绕过的候选打分 **×`MEM_OLD_FACTOR`(0.5)**。普通情绪记忆不再无视 30 天窗 |
| K2 关键词 | 查询侧**只用 bigram**（有 bigram 就丢掉单字），单字只在整条查询没有 bigram 时兜底。索引侧暂留单字（重建 FTS 要停写，留维护窗口） |
| K3 BM25 | 键名 `RET_W_BM25` 保留（改键名会让线上 `.env` 失效），DOCS + `retrieval-design` 正名为「token 覆盖率，没有 idf」 |

**突发事件回补 P（用户拍板，带刹车）**

稳态 `P` 长期贴 `P_floor≈0.005` → `K≈0.04` → `±3` 只挪 **0.012**，等于「突发事件不存在」。
现在 `|impact|≥2` 时 `P⁻ = min(0.20, P⁻+0.05)`：

| 稳态下 | 改之前 | 改之后 |
|---|---|---|
| `±1` | 0.007 | **0.007（不变）** |
| `±2` | ≈0.012 | **0.074** |
| `±3` | ≈0.012 | **0.135** |

封顶 0.20 是刹车：连刷 `±3` 时 `K≤0.63`、`±3` 最多 0.176，不会吃满 `HARD_CAP`。

**引用回复从硬逻辑交给模型（用户拍板）**

真机：两个角色扮演 AI 互相引用 → 无限对轰。根因是 nonebot 的 `event.is_tome()`
**同时包含「@她」和「引用回复她」**，而所有「必回」判定都用它。

- 拆成 `_at_me()`（纯 @，仍然必回）和 `_quote_me()`（引用她，**软信号**）；
- 引用她不再绕过冷却 / 纯问候 / 收尾语 / `GROUP_NEED_AT`，改为**进队列让她自己决定**
  （她有 `send` / `stay_silent`）；
- 新增结构化反循环护栏：同一对人在 120s 内互相引用 ≥3 次 → `[LOOP]` 不再硬接；
- `send` 工具加 `quote` 参数 —— 引用回复成了她自己的 function call；
- 协议 `▍02 接话` 加一句：「引用回复你 → 通常回一句；发现对方也是 AI 在互刷就停」。

**文档待办清理**：`mood-judge-audit-20261125.md` 的 6 条待办逐条核过状态
（2 条已做 / 1 条半做 / 3 条未做），`retrieval-memory-audit-20261126.md` 的
T1/K2/K3 标 ✅、C2 标「已知限制并说明为什么故意不改」。

---

## 2026-11-26（第二十九轮：记忆/检索全链路审计 + 清过期测试）

完整报告见 [retrieval-memory-audit-20261126.md](retrieval-memory-audit-20261126.md)。

**修掉的真 bug（4 个）**

| # | 问题 | 影响 |
|---|---|---|
| 1 | `recall_planned` 的 FTS 查询词 `sorted(qset)[:24]` 按**码点**截断 | 单字（的/了/我）挤掉 bigram → 中文关键词检索退化成「最近 N 条」 |
| 2 | `impression` 不在 `TAU_KIND` | 「印象最深的一件事」落到 `TAU_DEFAULT=30`，和一次性事件同寿命（补 `MEM_TAU_IMPRESSION=180`） |
| 3 | 目录 `total` 用全库 count | 看某个群/某个人的目录时「共 N 条」和 `has_more` 全错 |
| 4 | `dynamic=True` 时协议超预算从尾部裁 | `▍12 引用回复` 这类每轮规矩被静默裁掉 |

**顺手补的日志缺口**：`log_mood_event` 没传 `impact` → 库里全是 0，
「按档位分布」永远看不到 ±1/±2/±3。

**清掉的过期测试（6 条）**

- `t_memory` 3 条：memory 后端早已默认 sqlite，测试还在读 `index.json`
  → 现在显式 `MV.BACKEND="json"` 测**回滚路径**（sqlite 由 `check_memory_dual` 覆盖）；
- `t_protocol` 2 条：协议小节早已从「▍00~▍11 全都要有」改成「编号+名字，02b/02c/02d/07 已删」
  → 改成断言「必须有的 9 节 + 群聊 04 + 不含 07/12/13」；
- `selftest_all` 2 条：7 档扩档后 `|value|=0.4567` 落到 ±3（旧断言写 -2）、
  `AFF_V1_CAP` 从 0.10 提到 0.15。

**与 dsh 的对比**（详见报告 §5）：两者目标不同（我们解决跨月跨群「记不记得住谁」，
dsh 解决单次会话上下文过长），只抄了它的 `digest-guard` 与 `checkup` 两个点；
它的排序公式我没有源码，报告里已标明哪些是推断。

**验证**：`selftest_all` **1797/0/4 跳过**；`test_regressions` **99/0**；
`check_tuning` / `check_design_docs` / `check_names` PASS；容器内 `verify_deploy` 115/115。

---

## 2026-11-26（第二十八轮：上线 + 节流不再丢 THINK + 体检脚本）

**上线（15:29-15:40）**：`core / services / plugins / scripts / docs / deploy_manifest` 全量上传，
`docker compose up -d --no-deps bot` 重建 + 重启；容器内 `verify_deploy` **115/115 一致**；
启动无 Traceback；QQ 已连上。线上现在是 `AFF_MODEL=v1` + `AFF_V1_CAP=0.15` + `MOOD_ANCHOR_WEIGHT=0.45`。

**上线前发现的两件事**

| # | 发现 | 处置 |
|---|---|---|
| 1 | 容器里跑的是 11-25 22:03 的旧代码（今天两轮 ADR 都没上线） | 全量上传后 115/115 |
| 2 | `deploy_manifest.txt` **不在挂载里**，容器读的是镜像里那份 52 条的旧清单 → `verify_deploy` 一直报「52 文件 / 一致 0」，误导排查两次 | compose 增加 `./deploy_manifest.txt:/app/deploy_manifest.txt:ro`；`docs/deployment.md §5.3` 加「单文件挂载必须 `cp` 不能 `install`」的坑 |

**节流不再丢 THINK（用户实测：她每句都写，是 cd 隔离了）**

线上 6h：`无 THINK → 跳过判读` 94 次、`她没写 THINK` 54 次、真正写好感 14 次。
根因不是她不写，而是**链路把 THINK 丢了**：

- ① `MIN_INTERVAL=60s` 内又来一条 → 直接 return，THINK 丢；下一窗没新话 → 整窗不判；
- ② 判读预算触顶 → 同上；
- ③ 有的调用路径只落盘、没把 `think=` 传进来。

修法（**不动 8 句一窗、不动 60s 节流**，避免 cd 变长）：
- 节流/预算用完时把 THINK 推进 `_PENDING_THINK`（上限 8 条，>10min 丢弃）；
- 下次真判读合并进 `think`（`"；".join(队列 + 本次)`），判完清空；
- `wrote` 为假时兜底用 `mood_think.json` 里 `at > 上次判读时间` 的新 THINK（≤3 条，不含 auto）；
- `/测函数 心情` 显示「攒着的 THINK：N 条」。

**体检脚本（用户要求「每天打印一次」）**

- `scripts/daily_report.py`（容器内，只读）：心情/好感/判读链路/今日事件/成本 +
  13 条「期望 vs 实测」；会**模拟 full 与 eco 两个档位**看 4 个段开关；`--json`/`--no-save`；
  有 ⚠️ 退出码 1；落 `data/reports/daily/YYYY-MM-DD.txt`。
- `scripts/check_live.sh`（部署机宿主）：容器状态 / verify_deploy / bot 日志关键行 + 报错计数 /
  napcat 日志 / 数值体检 / 回滚备忘。用法见 `docs/deployment.md §5.2b`。

**验证**：`check_tuning` / `check_design_docs` / `check_names` PASS；`test_new_features` 新增 4 条
（节流不丢 THINK、下次合并判、已判过不重复、落盘兜底）。

---

## 2026-11-26（第二十七轮：外部审计 —— 2 个真 bug + 1 个死护栏）

> 触发：外部评审指出「ADR-042 与 ADR-043 在算术上不成立，AFF_V1_CAP=0.36 永远不可达，
> 两个校验脚本依然全绿」。逐条核验：**4 条真、2 条半真、3 条评审看错了版本**。

**真问题（已修）**

| # | 问题 | 修法 |
|---|---|---|
| 1 | `AFF_V1_CAP=0.36` **不可达**：dv 项天花板 `0.30×AFF_W_MAX(0.42)=0.126`，事件项 ≈0.010 → 实测最大 **0.136**。这是 ADR-028 刚批评过的「恒不触发的死护栏」，而且被 ADR-043 当证据用 | `AFF_V1_CAP` 改 **0.15**（= 日上限）；ADR-043 补「数值验算」段；测试改成断言「尾部 ≈ `DV_K×AFF_W_MAX`」+「CAP ≤ 可达值×1.3」 |
| 2 | **日上限在当天第一件事上失效**：`if _used * d > 0`，`_used==0` 时 `0*d==0` 不成立 → 第一件事完全不受限，可一次写满单次上限；之后 `_room` 变负数，当天同向全部 `return`。真实语义变成「当天第一句话决定全天额度」 | 改 `if _used * d >= 0`，`_room = max(0.0, CAP-abs(_used))`。新增 2 条回归 |
| 3 | `observe` 里的「静默 30min 回补 P」是**死分支**：`_anchor_rec` 每窗写 `anchor_at=now`，`_one` 每窗写 `updated_at=now` → 只要模型每窗都给 `anchor_level`，条件恒 False | 删掉 `or idle`；静默回补只由 `anchor_tick` 负责。§3.1/§1.6 写明 |
| 4 | 文档把事件项写成 `0.25×\|Δ\|`，**漏了 `gain`(≈0.10)**，把事件项夸大约 12 倍——而这正是用来论证「日常变慢」的量 | ADR-043 / §0 / §2.4b 补全 `×gain(≈0.10)`，并给出 `\|Δ\|=0.22 → 0.0044` |

**取向问题（采纳，已改）**

- **回声**：`anchor_level` 成主项后，prompt 仍写「当前心情 +0.35」→ 模型最省力就是照抄（ADR-029 明确警告过）。已**删掉当前数值**，只留上一轮的词。
- **prompt 自相矛盾**：`±3 要大胆` vs `anchor 宁可填 0`。改成「照心理活动填真实档位，只有真看不出才填 0；别一律填 0（会每窗往基线拽）」。
- **主项绕过滤波器**：§3.1 加一条「谁在管事」的说明——`v` 的主项是 `W×conf×(z_abs−v)`，`P/Q/R/K` 只决定残差（稳态 `K≈0.15~0.2`，±3 只挪 0.04~0.05）。避免读者以为卡尔曼在主导。

**评审看错了版本（不改，留证据）**

- `_skip_update` **不是** `not wrote and …`：2026-11-26 已改成 `_relevance < mood.RELEVANCE_GATE`（`mood_judge.py:1215`）。
- `_step` **没有**硬编码 0.40/0.22/0.10：已读 `tuning.MOOD_STEP_*`（`mood_judge.py:854`）。
- 「`dv` 不含 `anchored` → 两个 ADR 断开 → 必须把 anchored 加进 dv」：**事实对、结论错**。
  `dv` 只含事件步进是**有意**的：锚点是「对她水平的重新估计」，不是这个人造成的事件；
  加进好感就变成「她今天心情好，顺手记到旁边人头上」，违反唯一原则。
  已补 `dv_total`（诊断字段）+ 在 §0/§2.4b/§1.6 写明边界。
  另外评审自己的表里 `dv=0.35` 已经 ≥0.30，尾部本来就可达——「跳不起来」不成立。

**小账（已修）**：§5 术语表删「400→50 预过滤」；§3.5 `bot` 行注明「仅当 cause=speaker」；
§0.1「8 条 / 5min」改成「8 条，5min 不可达」；ADR-041「位置排在最后」改成「排在 040 之后」。

**验证**：`check_tuning` / `check_design_docs` / `check_names` / `verify_deploy` PASS；
`test_new_features` 该段新增 4 条（尾部≈天花板、CAP 非死护栏、日上限管第一件事、额度用完不再涨）。

---

## 2026-11-26（第二十六轮：v1 双吃 Δ+dv；anchor_level 必填且占大头）

> 用户拍板两句：
> ① 「v1 可以吃个 `_delta` 和 `dv` 的系数，不就都吃上，好感也不会那么快了，也能拟合上；
>    当然还有一见钟情那几种突变性事件。」
> ② 「锚点要不要强制模型填 `anchor_level`；可以做个权重，`anchor_level` 也占一大部分。」

**ADR-043：v1 同时吃 `Δ` 和 `dv`**

- `profiles.affinity_v1_step(delta, dv, a, …)`：
  `Δaff = clamp(0.25×|Δ|×gain×trust_speed×novelty×k_eff×(1−|a|) + 0.30×三段式(dv), ±0.36)`。
- 旧 v1 只吃名义步长 `Δ`（等效系数 1.0），事件一重就按满格走 → 好感比心情实际位移快得多。
  现在 `Δ` 项压到 0.25（日常变慢），`dv` 项走三段式，`|dv|≥0.30` 的**尾部（一见钟情/心碎）
  仍能一次跳 ±0.11~0.13**（旧 `±0.10` 单次夹会把它削平）。⚠️ 这里当时写 `AFF_V1_CAP=0.36` 是错的：
  `0.30×AFF_W_MAX(0.42)=0.126`，0.36 永远不可达，已在第二十七轮改成 0.15。
- `bump_affinity` 的单次夹从 `±0.10` 改为 `±AFF_V1_CAP`。
- `mood_judge` v1 分支改调 `affinity_v1_step`，日志 `好感v1 …（Δ…/dv…/cause/target）`。

**ADR-042：`anchor_level` 必填 + 每窗按权重混入**

- prompt：`anchor_level` 从「有把握才填、每 20 轮一次」改为**必填**，并明确
  「它占最终心情的大头，不是这件事的影响（那是 desirability）」。
- `mood.observe`：每窗把 `v` 向 `clamp(baseline + map(level))` 拉 `MOOD_ANCHOR_WEIGHT(0.45)×conf`，
  单次仍 `≤ MOOD_ANCHOR_MAX_MOVE(0.20)`；`P` 只在「每 20 窗 / 静默 30min」回补
  （每窗都补会让 `P` 永不降、滤波器失效）。
- `MOOD_ANCHOR_GAIN(0.25)` 现在只给**独立锚点**（静默定时器 / 手动）。
- 合规可见：新增 `ANCHOR_STAT` + `anchor_stat_text()`，`/测函数 心情` 能看到
  「anchor_level 命中 N/M（必填）」；缺失时 INFO 提示且本窗不锚。

**验证**：`check_tuning` / `check_design_docs` / `check_names` PASS；
`test_new_features` 新增 7 条（v1 双吃 5 条 + 锚点权重 2 条 + prompt 必填 1 条）。
`profiles.py` 补 `from __future__ import annotations`，本地 3.8 也能 import 验证。

---

## 2026-11-26（第二十五轮：外部审计修复 —— 假绿 + 5 个真 bug）

> 触发：外部评审指出「文档宣称唯一准，但模型中午已被代码替换；check_design_docs
> 依然 ✅ PASS，因为它校验的是文档↔design_constants，而 impact_max 硬编码 2」。
> 逐条核实后：**假绿属实，5 个真 bug 属实**。

**假绿（已修，最关键）**

- `core/design_constants.py`：`impact_max` 从硬编码 2 改为读 `MOOD_IMPACT_MAX`；
  `step_3` / `impact_max` 进 `KEYS["MOOD"]`（120 → 122 键）。
- `scripts/check_design_docs.py`：`check_mood` 新增「观测档位 -3/+3」和 `step_3` 校验。
  以后文档写回 ±2 会红。
- `docs/DESIGN.md §3.1/§3.2`：5 档 → 7 档、`±3 → 0.40`、`0.35 会被触发`；
  §3.2 加 v2 段落（痕迹求和/三段式/门槛），注明 ±0.10 / 7 天半衰只描述 v1。

**真 bug（已修）**

| # | 问题 | 修法 |
|---|---|---|
| 1 | `_ctx_of` 只要群里有历史就返回「最后 8 条」，把 `split_windows` 的窗口丢掉 → 5 窗判同一份输入 | `ctx_lines` 非空必须用它，现场只兜底 |
| 2 | `_post_rules` 用 `GROUP_MAX_HANZI=20`，覆盖生成侧的 `OUT_BUBBLE_CHARS=40` | 改用 `OUT_BUBBLE_CHARS`，与发送层一致 |
| 3 | passive 窗 `await judge_and_store(passive=True)`：一次 LLM + 一次预算，最后 `if passive: return` 全丢 → 40 条段 5 次调用 4 次白烧 | passive 窗只 `note_window` 记账，不调模型（省 ~80% 判读调用） |
| 4 | `anchor_tick` 只扫 `group_`，私聊永不静默锚 | 加 `private_` |
| 5 | `anchor_tick` 的 `recent_think` 不判时效，拿几个月前的心里话永远锚 | 新增 `MOOD_ANCHOR_THINK_AGE_SEC=1800`，只认 30 分钟内的 THINK |
| 6 | `anchor_tick` 直接调 `judge()`，绕过 `_calls_left`，§3.3 预算对它无效 | 调前查预算并记 `_CALLS` |
| 7 | `mood._load` 裸 `except: pass`，mood.json 损坏 → 全员心情静默归零 | `logger.error` + 备份成 `.corrupt-<ts>.json` |

**验证**：`check_tuning` / `check_design_docs` PASS；`test_new_features` 203 PASS / 5 FAIL
（5 个均为裸镜像缺 httpx，与本次无关）。

**文档治理（G1~G10 + D/E 组，本轮全改）**

| # | 问题 | 修法 |
|---|---|---|
| G1 | 两个 ADR-038 重号 | 证据选法那条改 **ADR-041**，注明原编号 |
| G2 | §3.6 G7 仍写「✅ 护栏 v=min(v,−0.45)」 | 改「⚠️ 已删除（ADR-038）」 |
| G3 | §7.1 「步进 + 快速通道（先不含锚点）」是化石 | 改「步进 + 锚点」，注明两句以前写反 |
| G4 | §1 图注「写回下一轮（ADR-013）」 | 改 ADR-038，注明快速通道已删 |
| G5 | §0.1 「15 个块级 CTX_*」 | 改 **18 个**（15 token + 3 字符） |
| G6 | §6 层→代码漏 8 个模块 | 补 relationship/persona_traits/ctx_budget/style_vault/white_moon/mmr/proactive/reply_pipeline |
| G7 | §2 地图缺 4 篇 | 补 mood-judge-audit / affinity-quantification / verification-runbook / tuning |
| G8 | §8.1「数字只在 tuning」但 mood_judge 硬编码 0.40/0.22/0.10 | 标注为**已知双真相**，待收口 |
| G9 | §9.10「不许 except: pass」但多处裸奔 | 标注现状：`mood._load` 已修，其余待收口 |
| G10 | ADR-008 只覆盖 mood | 注明 `relationship._save` 无 flock 的已知缺口 |
| D | §3.3 三层预算混用（2120/2200/4620/5290） | 加三层对照表；persona 400 注明运行时上限；风格 450→**730 字符** |
| E | §3.4 检索 4 组矛盾 | 候选配额 4/3/2 注明「不是最终条数」；补 8000→400→50→5 换算；选法顺序固定 ①~⑤；`RET_MAX_PER_PERSON` 注明独立键；图书馆 14s 注明降级 |
| 3.5 | `resolve_target` 低置信默认说话人 | 文档改为「低置信退回 speaker（安全默认）」，与代码一致 |

**第二轮（同日，剩余 3 项也改完）**

| 项 | 改法 |
|---|---|
| 4620 vs 5290 | `ctx_total(all_blocks=True)` 新增全量口径：常态 **4620** / 全量 **5770**（含 tools/multitarget/style_total；long_doc 是替代不叠加）。文档 §3.3 写明「都不是 live 总池，总池是 2200」 |
| `neg_weight` 跨量污染 | `relationship.bump` **删掉**对 trust/respect 负向乘 `neg_weight(affinity)`：宽容只作用于好感，信任被骗就是被骗 |
| `REL_DAILY_CAP` 一键两义 | DOCS 改「信任+尊重每日净变化上限（不是好感）」；`AFFINITY_DAILY_CAP` 从 `LEGACY` 移出（它仍在 `profiles.bump_affinity` 跑，是 v1 好感的日上限） |

验证：`check_design_docs` / `check_tuning` / `check_names` PASS；`test_new_features` 203/5（同前，5 个缺 httpx）。

**第三轮（自审：又挖出 3 个自己埋的 bug + 4 个结构问题）**

| # | 问题 | 证据 | 修法 |
|---|---|---|---|
| 1 | **迁移腰斩** | `_aff_ensure` 用 `affinity_at` 当痕迹时间：0.90（30 天前）→ **0.45**；0.60（90 天前）→ **0.19** | 痕迹时间改 `now`；实测 0.90/0.60/0.30 不变 |
| 2 | **陪伴绕过门槛** | `add_affinity_comp` 无 tier cap，新号每天 6 条闲聊一年到 **0.66** | 补 cap；实测卡 **0.12** |
| 3 | **conf 重复乘** | `_aff_w_from_dv` 又乘 `confidence`，但 `dv` 已含 K（K 含 conf）——文档写「不能乘」，代码又乘 | 删掉；参数保留只为兼容 |
| 4 | 旧高好感用户切 v2「冻住」 | 迁移后 `aff_peaks=0`，门槛按 peaks 算 → 30 天老用户 cap 0.32 | 迁移时按 `|a|×10` 反推 peaks/hurts/warm_days |
| 5 | `_COVERAGE` 还是「看到过」 | passive 窗不判，但 coverage 记了全部窗的 msg_id | 只记最后一窗（判过的） |
| 6 | `MAX_BUBBLES` / `OUT_BUBBLES_MAX` 两键同义 | aura_logic + llm 各读一个，靠测试断言同步 | 两处都改读 `OUT_BUBBLES_MAX`；`MAX_BUBBLES` 进 LEGACY |
| 7 | `AFF_W_MAX=0.42` 像死护栏 | `dv≤0.35` → 实际最大 0.362 | **保留 0.42**（降 0.36 会让心碎 −0.41→−0.36、0.9→0.54），文档注明「为 ±4/放宽预留，不是死护栏」 |
| 8 | `tuning.md` 缺 37 个新键 | 调参文档里 AFF_*/MOOD_STEP_3 一个都没有 | `dump_tuning.py --write` 重新生成（455 params） |

**新增自动化验收（9 条，`test_new_features.py`）**：迁移不跳变 ×3、一见钟情 w≈0.362、心碎 w≈−0.410、
新号门槛 0.12、陪伴不绕门槛、a=0.90 心碎 Δ≈−0.41、dv=0 不写。
`test_new_features` 从 203 涨到 **212 PASS / 5 FAIL**（仍是缺 httpx）。

**术语统一（同日，用户要求）**：股市名词全部换成心情语言——

| 原 | 新 |
|---|---|
| 黑天鹅 | **心碎**（负向剧变：被背叛/被羞辱） |
| 涨停 / 跌停 | **骤暖 / 骤冷**（显著事件） |
| 起飞 | **心动**（正向剧变） |
| 跌停板 | **单次上限**（`AFF_W_MAX`） |
| 股票式走势 | **起伏式走势** |

「涨跌幅」这个概念保留（只取涨跌、不取当前值），但不再出现金融名词。
涉及 `affinity-quantification-design.md` / `DESIGN.md` / `tuning.py` / `simulate_affinity.py` /
`test_new_features.py` / 本文件；`tuning.md` 已重新生成。

**示例去金融化（同日，用户提醒）**

`group_scene` / `scene_auditor` / `chat` / `audit_pipeline` / `selftest_all` 里曾用
「A：英伟达跌了吗 → 10 分钟后 B：都是老黄的锅」做「**跨 10 分钟话题承接**」的示例。
它只是示例（说明窗口要按条数不按时间），**不是事件→心情的映射**，但容易被误读。
已全部换成中性「新番」示例（`新番看了吗 → 都是原作的锅`），断言同步。

同时核实全链路：**心情/好感的唯一输入是她的 `[[THINK]]` → `impact` → `dv`**；
`judge_message_mood` 的关键词只用于两处——① 记忆显著性 `strong_emotion`；
② `MOOD_FROM_JUDGE=false` 的回滚模式。默认（`true`）**不改心情、不改好感**。

**示例改成「心理活动起点」（同日，用户指出）**

判定类示例以前写的是「A 说了一句话 → 好感 +0.1」——**这是反例**，
等于用对方的话猜她的心情。已改：

- `affinity-quantification-design.md §2.11`：正例改成
  `【群聊】→【她的 THINK】→【判读】→【心情 dv】→【好感】` 五段；
  并新增**反例**：直接按「这句话是安慰 → 好感 +0.1」是错的。
  理由写清楚：同一个 A 说同一句话，她心里可能是「鼻子有点酸」（+0.18），
  也可能是「又来这套」（−0.06）——**只有 THINK 知道是哪一个**。
- `group_scene` / `scene_auditor` / `chat` / `selftest_all` 的对话示例**保留**
  （它们测的是「上下文窗口」，不是判定），但各加一行：
  「这只是判读的上下文；心情/好感仍只来自她的 `[[THINK]]`，对话本身不直接改数值」。

**因果链定死（同日，用户强调「不要乱捞值」）**

`DESIGN.md` 新增三条硬约束，并在 §1 图里画出来：

```
收发件人（外部信息，只帮她理解「谁对谁说」）
    ↓
她的 [[THINK]]（她理解后的第一人称心理活动）  ← 心情的唯一来源
    ↓
判读 → impact → mood.observe → dv
    ↓
好感（只吃 dv，不读对话 / 关键词 / 事件类型）
```

- §0 新增第 0 条（原来三句话变四句话）；
- §1 图重画：`IN（外部）→ G（生成）→ THINK → JUDGE（只读 THINK）→ KAL（impact→dv）→ ST / REL`；
- §3.1 加「输入只有 `[[THINK]]`」行；§3.2 加「好感只吃 dv，不读对话」。

**代码全检结论**：心情写入口只有 `mood.observe`（判读）、`bump_by_emotion`（被
`MOOD_FROM_JUDGE=true` 挡住）、`bump_mood`（关键词，仅回滚模式）；
好感写入口只有 `add_affinity_event(dv)` / `bump_affinity(delta)`，都在 `mood_judge`。
`plugins/chat` 只读 affinity，`group_mood` 不写个人好感，`profile_update` 不能写 affinity/mood。
**没有旁路。**

**判读 prompt 的判分依据改成心理活动（同日）**

`mood_judge` 的 `desirability` 档位表原来用事件举例（「被夸、被逗笑」「被冒犯、被无视」），
容易被读成「看到'被夸'就 +1」。已改成**她心里会怎么写**：

| 档位 | 原来（事件） | 现在（心理活动） |
|---|---|---|
| +2 | 被认真夸、被记住细节、被哄好 | 心里写「被戳到了」「鼻子有点酸」 |
| +1 | 被接话、被逗笑、被轻轻调侃 | 心里写「嘴上不认，其实挺受用」 |
| −1 | 被忽略一句、被轻慢 | 心里写「算了」「有点膈应」 |
| −2 | 被冒犯、被当众下不来台、被敷衍 | 心里写「下不来台」「这人怎么这样」 |

并加了一句总纲：

> ⚠️ **判分依据只有她的【心理活动】**：同一件事，她心里写「受用」就是 +，
> 写「烦」就是 −。**不要按「这件事通常算好事/坏事」直接给分**——她理解错了也按她的理解评。

**第四轮（同日，修「论证层」：文档迁就代码/迁就结论的 6 处）**

| # | 问题 | 改法 |
|---|---|---|
| 1 | §0 宪法写「好感只吃 dv」，但默认 v1 吃 `_delta` | §0/§3.2 改成「v2 吃 dv；**v1（默认）吃档位名义步长**」，并写明「切 v2 前本条后半句不成立」 |
| 2 | §3.1 用 v2 的 0.362 为 0.35 上限辩护 | 改成「v1 下 ±3 只比 ±2 多约 1.8 倍，**没有尾部通道**；±3 被削平 31% 且无补偿，是已知取舍」 |
| 3 | §3.4 说 `RET_MAX_PER_PERSON` 是独立键 | 改成代码真实公式 `cap = max(1, min(MAX_PER_PERSON, round(limit×RATIO)))`——**联合约束** |
| 4 | §3.4 反向保底「插到第 1 位」 | 改成「**替换 `picked[-1]` 末位**」；代码里没有插位逻辑 |
| 5 | §3.3 全量 5770 = 聚合量重复相加 | `ctx_total(all_blocks=True)` 不再加 `style_total`（已含分项）→ **5040**；文档同步 |
| 6 | §3.4「预过滤 50」是幽灵阶段 | 删掉；全库只有 `RET_PLAN_CAND=400` |
| 7 | §3.5 `group → world` 与代码不符 | 改成「实际是 `speaker`」；`resolve_target` 只认 `to_kind=="person"` |
| 8 | ADR-041 插在 038/039 之间 | 移到 ADR-040 之后 |
| 9 | 注释里「评价者 B/C/F/G9」无出处 | 改成「（2026-11-26 审计修复）」 |
| 10 | `_step = 0.40/0.22/0.10` 硬编码 | 改读 `tuning.MOOD_STEP_3/2/1`——`MOOD_STEP_2` 现在同时管心情/好感/刻痕 |
| 11 | `_skip_update` 恒 False（`not wrote` 已提前 return） | 改成 `_relevance < RELEVANCE_GATE`——闸门真正生效 |

**顺带把「文档比代码乐观」的 5 处数字改成真实值**

| 位置 | 旧 | 新 |
|---|---|---|
| ADR-007 | 全局是「独立慢变量」 ✅ | ⚠️ 半实现：全局 = 会话位移 ×35% 累加，最吵的群主导 |
| 判读窗口 | 「8 条或 5min」 | 段 ≤30s，「5min」永远到不了 |
| 首条位移 | ≈0.085 | conf=0.9 时 0.085；**conf=0.6 时只有 0.004** |
| 单窗 token | ≤1.2k | **实际 ≈2k**（规则段 ~1.1k 字 + 8×160） |
| §3.3 单位 | 同一节 token/字符混用 | 明确 `CTX_*` 是 token ×1.5，profile/evidence/summary 是字符 ×1.0 |

验证：check_design_docs / check_tuning / check_names PASS；test_new_features **212/5**。

## 2026-11-26（好感量化 v2 设计稿：先出公式和数字，不动线上）

- 现状实测：好朋友一个月不聊天，好感 **−0.37**；挚友 **−0.44**；三个月 **−0.78**。
  根因是指数衰减（7 天半衰期）**一路衰减到 0**，不是 0.15/天那个事件上限。
- 新模型（设计稿，开关 `AFF_MODEL` 默认仍 v1）：
  **两分量** `bond`（投入决定的底子，不衰减）+ `heat`（幂律衰减），
  事件步长 `(1−|a|)^γ` 两头饱和，负面事件 ×1.7。
- 参考：Ebbinghaus 遗忘曲线 / Wixted & Ebbesen (1991) 幂律优于指数 /
  Anderson & Schooler (1991) 与 ACT-R / Roberts & Dunbar (2011) 关系维持成本 /
  Rusbult 投资模型 / Baumeister (2001) 负面偏差 / Gottman 5:1 /
  Altman & Taylor 社会渗透理论 / OCC。
- 数值：好朋友 1 月 −0.17、3 月 −0.24、1 年 −0.29；挚友 1 月 −0.18 但下限 0.60；
  讨厌的人 1 月只回血 0.18。单次事件：挚友 +2 → +0.018、−2 → −0.068。
- 产物：`docs/affinity-quantification-design.md` + `scripts/simulate_affinity.py`
  （可改参数直接看曲线）。**没有改线上逻辑**，等拍板 3 个参数再接线。
- **v2.1 追加**（同日）：改成 **ACT-R 式痕迹求和** `a = bond + Σ w·(1+Δt/10)^-0.5`，
  天生解决「幂律不能增量叠加」；给出**事件映射表**（impact ±1/±2 在 a=−0.8~0.9 各推多少）、
  **道歉破冰通道**（−0.60 连续 3 次道歉 → −0.17）、**陪伴抵消系数**
  （稳住 0.3 约 1.2 句/天，稳住 0.5 约 3.7 句/天，光靠陪伴天花板 0.63~0.75）。
- **v2.2 追加**（参数拍板：`AFF_TRACE_T=10`、`AFF_COMP_CAP=0.80`、`AFF_REPAIR_BASE=0.16`）：
  解决「0.8 之后怎么继续涨到 0.9 / 0.99」——
  **巩固**（`κ` 从 a=0.75 的 0% 线性升到 a=0.95 的 60%，正向事件的一部分直接沉淀进
  不衰减的 `bond`）、**深层投入**（`I_deep`，把 `bond_max` 从 0.60 抬到 0.90）、
  **分层门槛**（只封上涨不回溯）。硬上限 `AFF_MAX=0.99`。
- **v2.3 修正（最重要的一条）**：**好感 = 寄存在每个人那里的心情涨落历史**。
  - 痕迹权重从 `impact` 档位换成 `mood.observe` 的实际位移 **`dv`**：
    `w = 0.60·|dv|·(1-|a|)^0.70`（正向）/ `×1.6·(1-|a|)^0.35`（负向），单次夹 ±0.20；
  - **删掉所有名词判读**（不再有 `milestone=help/together/vulnerable/repair`）：
    `peaks`（`|dv|≥0.15`）、`repairs`（负 peak 后 7 天暖回来）、`warm_days` 全部从 dv 序列自动统计；
  - 巩固的 `κ` 加了 **`warmth7` 闸门**（最近 7 天正向 dv 之和）：光好感高、最近没暖过 → 不沉淀；
  - 门槛改成 `peaks≥3`（挚友）/ `peaks≥8 且 repairs≥1`（知己）；
  - 模拟：一年都到 0.92 的两条路，**停聊一年后巩固的剩 0.78、没巩固的只剩 0.69**；
    `repairs=0` 时哪怕 bond 0.90 也卡在 0.92（进不了知己）。
- **v2.4 追加（起伏化）**：好感取的是**涨跌幅**不是当前值，且像心情起伏一样有骤暖/骤冷/心碎。
  三段式 `w_from_dv`：
  - 日常 `|dv|<0.15`：`0.60·|dv|·(1-|a|)^0.70`（线性 + 强饱和，高好感推不动）；
  - 显著 `0.15~0.30`：`1.6·|dv|^1.5·(1-|a|)^0.35`（凸性放大，骤暖/骤冷）；
  - 尾部 `|dv|≥0.30`：`(0.06+2.0·|dv|^1.8)·(1-|a|)^0.15`（心碎/一见钟情，几乎不饱和）；
  - 单次夹 ±0.42（单次上限）；`a<0` 时正向跳变 ×0.70（有防备）。
  - 关键数字：a=0.90 时 `dv=+0.35` → **+0.256**（一次到 0.99），`dv=−0.35` → **−0.410**
    （一次到 0.49）；`dv` 从 0.22→0.30 只多 36%，w 却多 75%（凸性）。
  - 模拟 24 个月：单月跳变 +0.39 / −0.39，其余月份缓慢爬——不再是平滑曲线。
- **v2.5 追加（回到原设计：判读档位 + 刻度重标定）**：
  - 原设计 `emotion-dynamics-design.md` §1 是「LLM 给位移档位 → 查表」，方向对；
    但只有 5 档（−2~+2），`dv` 最大 ~0.16，**触发不了好感尾部 0.30**——
    「一见钟情」在数学上不存在。改成 **7 档 −3~+3**（`MOOD_STEP_3=0.40`），
    ±3 = 「她今天只会想这一件」（一见钟情 / 被背叛），一天最多一次。
  - 落地原审计 §4 的**两段式**：判读给 `desirability(-3~+3) × cared(0/1/2) × about`，
    代码合成 `impact`——`cared=0`（看戏）显式不扣分。
    下游群心情/刻痕用 `min(|impact|,2)`，行为不变。
  - **好感刻度重标定**（用户提的）：0.60~0.75 = 很好/喜欢（旧 0.85~0.9），
    **0.75~0.85 = 暧昧（旧 0.90）**，0.85+ = 爱，0.95+ = 唯一的爱；
    负值：−0.60~−0.75 反感/记恨（旧 −0.8）、−0.75~−0.90 仇视（旧 −1.0）、
    −0.90~−1.0 决裂。门槛表同步改成 眼熟0.15/熟人0.30/朋友0.45/很好0.60/
    暧昧0.75(peaks3)/爱0.85(peaks5)/唯一的爱0.95(peaks8+repairs1)。
  - 新模拟：只陪伴 1 年 0.62（很好）；每周被夸 0.70；每 30 天心动 0.87（爱）；
    **只有「吵过又暖回来」才到 0.99**（repairs≥1）。
- **v2.5 已接线（2026-11-26，默认 AFF_MODEL=v1 可回滚）**：
  - `core/tuning.py`：新增 `MOOD_STEP_3=0.40`、`MOOD_IMPACT_MAX=3`、35 个 `AFF_*` 键；
  - `services/mood.py`：`observe()` 接受 ±3，`_step_of` 三档；
  - `services/mood_judge.py`：prompt 改 7 档 + `cared` 两段式；
    好感写入分 v1/v2，v2 吃 `_dv_actual`（不再乘 K/gain/tsf 重复因子），
    删掉 `_cause=="speaker"` 限制（只看 target）；
  - `services/profiles.py`：新增 `affinity_now()` / `add_affinity_event(dv)` /
    `add_affinity_comp()`，痕迹求和 + 三段式 + 巩固 + 门槛 + 旧档案迁移；
  - 容器 3.11 验证：a=0.90 时 dv=−0.35 → **−0.410**（0.90→0.49）；
    新号连刷被门槛卡 0.12；巩固只在 dv>0 且 warmth7 够时沉淀。
  - 切 v2：`.env` 写 `AFF_MODEL=v2` 重启；观察 `[AFFv2]` / `[MOOD-JUDGE] 好感v2`。

## 2026-11-26（第二十三轮：@ 后续被冷却吞 / 亲近突降 / B站短链 / 部署侧三类问题）

**我们服务器上发现的**

- **@ 她之后下一句不理**：`GROUP_REPLY_COOLDOWN`（45s）在「关注窗口」判断**之前**执行，
  被 @ 后开启的 3 条关注全被 `[COOLDOWN] 刚回过 Ns，这条没点她` 吞掉。
  现在关注窗口内的人不再受这条冷却限制（真机日志已复现，修完有断言防回归）。
- **「好感 3 小时掉 0.5」**：不是好感衰减，是 11-25 把 `intimacy` 改成饱和曲线
  `score/(score+3)`，15 个群友的亲近从 1.00 一夜掉到 0.50（实测最大正好 −0.50）。
  回退成「线性 + 软上限 0.98」：只把恰好 1.00 压到 0.98，其余不变。
  好感本身：7 天半衰期 × 深度系数、单次 ≤±0.10、每日净变化 ≤0.15，逐条核对无异常
  （近 36h 最大 3 小时跌幅 −0.033）。
- **B 站测试题被导向视频**：`b23.tv` 短链展开时，如果最终页不是视频，会去 HTML 里抓
  「任意 BV」再改写成 `/video/BVxxx` —— 活动页/测试题/专栏里常嵌着推荐视频的 BV。
  现在只要 302 落在 `bilibili.com` 就原样返回，只有真正的 JS 跳转页才抠 BV。
- **红包**：查证 NapCat 全包没有任何红包 action，OneBot 也没有；结论与方案见
  [red-packet-feasibility.md](red-packet-feasibility.md)（发红包不可行，收需要 NapCat 原生插件 + owner 授权）。

**别人部署我们的 code 后发现的**

- **20 字 vs 1000 字才转合并转发**：代码默认 `OUT_BUBBLE_CHARS=40` / `GROUP_MAX_HANZI=20` /
  `LONG_FORWARD_MIN=120`，线上被写成 1000 才会整段刷屏。现在启动时体检，
  超过合理范围直接 `[ENV] ⚠️` 告警（`services/env_guard.py`）。
- **时不时不理人（私聊 @ 也不理）**：`ALLOWED_GROUPS` / `ALLOWED_PRIVATE` 为空时，
  消息在准入层就被丢掉，表现就是「完全不回」。`.env.example` 不再把白名单清成空，
  改成 `123456789` 占位并注释「必须改成你自己的」；启动也会告警。
- **每次回复卡 4 分钟**：补资料轮次只在「轮与轮之间」检查预算，单个慢工具
  （网页/视频/图书馆/算力机）就能把一次回复拖到几分钟。现在每轮补资料都受整轮预算约束
  （`asyncio.wait_for`，最多 30s 且不超过剩余预算），超时直接开口。
- **脱敏把配置一起脱掉**：以前「键名里含 KEY/TOKEN/PASS」就清空，
  `GLM_MAX_TOKENS=800`、`VIDEO_MAX_KEY_FRAMES=12` 这种普通参数被误清。
  现在只有「值看起来真是密钥」才清空；数字/布尔/短枚举保留。

## 2026-11-25（第二十二轮：三项工程债闭环 + 8 个「假接线」键收口）

- **`check_tuning` 改 AST**：不再用「文件里出现键名字符串」判断接线——
  注释/docstring 不再算数；新增规则「模块级常量读了必须真被用到」。
  一次就抓出 8 个旧版全漏的键（见下）。宿主 py3.8 解析不了的文件自动降级正则。
- **`check_design_docs --runtime`**：默认仍只查「文档 ↔ 设计常量」；
  加 `--runtime` 后用 AST 证明 120 个设计键都有真实读点，并核对
  `.env` 覆盖后的不变式（`PROMPT_BUDGET ≥ 2120`、`CTX_STYLE_TOTAL×1.5 ≥ 730`、
  每块 `CTX_* ≥ 设计目标`）。容器内 PASS。
- **8 个假接线/死键收口**：
  - `ADDR_RECENT_MENTION` → 短句冲人推断（两处硬编码 0.55/0.5 改用键值）；
  - `LORE_SCAN_DEPTH` → `lorebook.scan()` 只匹配最近 N 行（depth 语义）；
  - `LLM_USAGE_KEEP_DAYS` → `llm_usage.init()` 启动清理超期明细；
  - `REL_INTIMACY_HALF_LIFE_DAYS` → `profiles.intimacy()` 的 30 天半衰期；
  - `RET_MEMORY_TOP` → `build_packet` 记忆块默认条数（4 条）；
  - 删除 `MOOD_PASSIVE_MAX_DELTA`（ADR-038 已删被动通道）、
    `MAX_REPLY_CHARS`（从来没有读点）、`SHORT_QUERY_WINDOW_SEC`（从未实现）。
  调参键 420 → **418**。
- **宿主 py3.8 兼容**：`chat` 的两处 `@get_driver().on_bot_connect` 改成
  `@_driver.on_bot_connect`；`check_names` 的 `ast.MatchAs` 加 `getattr` 兜底。
  现在本地也能跑完整 AST 检查（容器 3.11 行为不变）。
- **测试同步**：`test_new_features` / `audit_features G16` 的「被动观察 Δ 上限」
  断言改成「旁观窗口早退、不写状态」，与 ADR-038 一致。
- **全链路自检从 22 项失败修到 0**（`verify_all --full` 现在 10/10）。
  其中 3 条是**真 bug**（不是测试问题）：
  ① `memdb.recall_catalog` 缺目录编号 `no`（sqlite 与 json 行为不一致）；
  ② `memdb.remember` 丢掉调用方显式传的 `tags`（`weekly_apply` 的
     `weekly_check` 全丢）；
  ③ `journal_agent` / 周报直接读 `index.json`，sqlite 后端永远「0 条记忆」
     → 新增 `memory_v2.list_items()` / `memdb.list_memories()` 统一读接口。
  其余为设计变更后的测试漂移（ADR-038 的 THINK/旁观、kind τ 遗忘曲线、
  40 字铁律、top-N 工具、impact 步进），以及 `recall` 缓存导致的用例互相污染。
- **验证**：容器内 `verify_all` 9/9、`verify_rollbacks` 19/0、
  `test_new_features` 222/0、`audit_features` 52/0、
  `check_tuning`/`check_design_docs --runtime` PASS、
  部署后日志回滚 6 PASS / 0 FAIL / 13 SKIP、`deploy_manifest` 112 文件 md5 全绿。
  详见 `docs/verification-report-20261125-debt.md`。

## 2026-11-25（第二十一轮：最后 3 个 RET 键接线，UNWIRED 清零）

- `RET_LIB_LATENCY_MS`：`agent_client.recall` 记录整次图书馆调用耗时，
  超目标只打 warning，不阻断。
- `RET_WORLD_TOP`：RAG 回来的 facts 只留最靠前的 N 条再进 prompt（默认 3）。
- `RET_STYLE_TOP`：白月光 `_raw_examples` 默认取几句原话（默认 3），
  不再在各调用点写死 `3`。
- `tuning.UNWIRED` **清空**；`check_tuning` / `audit_coverage` 全部 PASS。

## 2026-11-25（第二十轮：CTX 预算校准 + RRF 框架）

- **CTX_* 校准**：按线上真实块长（字符/1.5，留 ~20% 余量）调整
  `CTX_PERSONA=700 / CTX_PROTOCOL=1500 / CTX_STATE=240 / CTX_POST_RULES=320 /
  CTX_RHYTHM=180 / CTX_WHITE_MOON=180 / CTX_STYLE=250 / CTX_STYLE_TOTAL=650 /
  CTX_ANCHOR=200 / CTX_MULTITARGET=120`。
  这样 `CTX_ENFORCE=1` 只裁异常膨胀，不会把正常块裁成残句。
- **RRF 框架**：`memdb.recall_planned` 支持 `RET_FUSION_RRF=1`：
  按 struct/bm25/tag/strength/recency/salience 六路排名做
  `weight/(RET_RRF_K+rank)` 融合，再 ×100 保持阈值量级。
  默认 `0`（加权求和）；200 条记忆自检索：加权 R@1 0.300 / R@5 0.405，
  RRF R@1 0.240 / R@5 0.430 —— **R@5 更好、R@1 更差**，暂不默认开，
  等向量路接上或线上 A/B 确认「多一条证据」比「第一条更准」更重要。
- `tuning.UNWIRED` 从 4 降到 **3**（只剩 `RET_LIB_LATENCY_MS/RET_STYLE_TOP/RET_WORLD_TOP`）。

## 2026-11-25（第十九轮：CTX_* 15 个块级预算接线）

- 新增 `services/ctx_budget.py`：统一读 15 个块级 `CTX_*`，按
  `chars ≈ token × 1.5` 统计每个块实际字数 vs 预算。
- **默认 `CTX_ENFORCE=0`：只统计/告警，不裁剪**。因为线上协议块 2089 字
  vs `CTX_PROTOCOL=180`（774%）、节奏块 228 vs 60（380%）——直接硬裁会残句。
  确认某个块该裁，再把 `CTX_ENFORCE=1`。
- 接线点：persona / protocol / tools / anchor / multitarget / state / history /
  post_rules / expression / rhythm / white_moon / style / style_total /
  long_doc_evidence / long_doc_library。
- 新增 `/测函数 上下文`：看每块 `实际/预算`、超限次数、峰值。
- `tuning.UNWIRED` 从 19 降到 **4**（只剩检索分路键）。

## 2026-11-25（第十八轮：服务器侧二期——ADR-008 单状态源 / P6 评分工具）

- **ADR-008 单一状态源**：`mood` 所有写入口加 `@_serialized`（RLock 串行
  `load → 改 → save`），`_save` 用 `flock` 保护 `tmp → os.replace`（跨进程）。
  读接口不抢锁（原子替换保证读到完整旧/新文件）。
  验证：`scripts/verify_state_lock.py`，8 线程 × 5 次 × 1.0 = 40 内部点，
  线上/本地都得到 **40.00**，不丢更新。
- **P6 情绪标注评分**：新增 `scripts/eval_emotion_labels.py`，支持
  单人 vs `auto_suggest`、双人 A/B 重叠集；算 impact QWK、完全一致率、
  ±1 一致率、target 准确率、arousal kappa、relation MAE、confidence ECE。
  200 条 label 目前仍为空，脚本会明确提示「先标注」。
- **R3 服务器侧前置**：`scripts/library_sync.py` 增加
  ① sha256 增量（未变跳过，`--force` 全量）；② 行级去重（同一文件内重复/近重复）；
  ③ 正文头 `# partition: dialogue` 分区标记；④ `--dry-run` 统计。
  服务器 dry-run：17 文件 3.1MB，去重 **4271/35922 行（12%）**。
  真正的分区索引仍要在算力机 RAG 侧做。
- **二期归属澄清**：R3 图书馆分区/去重/增量、R4 向量+RRF、ADR-025 本地识图库
  **需要算力机**（服务器侧可先做上传前增量/去重/分区标记）；ADR-004 事件研究
  需要先定「预期」口径；ADR-008 / P6 / CTX_* 是服务器侧。

## 2026-11-25（第十七轮：检索二期 / 位置指标 / p95 周报 / 切 sqlite）

### 检索二期（倒 U / τ_kind / MMR）
- **显著性倒 U**：`memdb.salience_weight(u)` —— 小冲击几乎不记、中等最显著、
  极端回落到 0.6（`MEM_SAL_*`）。`storage_strength` 改按
  `0.15 + 0.45w + 0.20×unexpected + 0.20×relation_relevance`，负性 ×1.15。
- **τ_kind**：提取强度按 kind 衰减（event 30 / bond 90 / fact 365 /
  preference 180 / style 365 天）；json 与 sqlite 两个后端同口径。
- **MMR**：新增 `services/mmr.py`；证据先多取 `limit×MEM_MMR_CAND` 条，
  再按 `λ×相关性 − (1−λ)×最大相似度` 选（`MEM_MMR_LAMBDA=0.7`），
  同一件事被记多遍不再占满 5 条证据。风格样本同样走 MMR（`STYLE_MMR_*`）。
- 修：sqlite 路径以前 `memdb` 只返回 `limit` 条，`_diversify` 没有替换空间；
  现在多取候选（`mark_hit=False`），最终选中的才 `note_hits()` 回补提取强度。

### 注意力位置指标
- `eval_gold.py` 新增 `gold_position`（0 前 / 1 后，生产最相关在最后）。
- `--stage position` 导出 gold 放头/中/尾的三份回放集；
  `scripts/position_report.py` 算 `lost_in_middle`（中 vs 尾差 <10% 才 PASS）。

### p95 周报
- `reply_pipeline` 每轮把各步耗时写 `data/metrics/pipeline_stages.jsonl`
  （`PIPE_METRICS=1`），内存保留 `PIPE_STAGE_SAMPLES` 个样本；
  `/测函数 流水线` 直接显示 p50/p95 并标「最慢」。
- 新增 `services/perf_stats.py` + `scripts/p95_report.py`；
  `weekly_export.py` 周报增加「七、性能 p95」，只优化最慢一块。

### 记忆后端
- `.env.example` 增加 `MEMORY_BACKEND=json|sqlite` 与切换/回滚说明；
  切前跑 `python scripts/check_memory_dual.py --strict`。

## 2026-11-25

### 实现（第十六轮：把 92 个「设计键」接上线，剩 22 个明确挂账）

- **心情 P2（唯一更新链路）**：`mood.observe()` —— 判读只报 `impact ∈ -2..+2`，
  代码查表得步长，经伪观测 `z = clamp(v + dir×step×sens)`、`K=P/(P+R)`、
  饱和 `×(1−0.6|v|)`、硬上限 0.35 更新 `v`；`P` 随观测下降、按 `Q` 随时间回升。
  半衰期按作用域：群 30min / 私聊 2h / 全局 6h。回滚：`MOOD_UPDATE=delta`。
- **锚点**：每 20 个窗口或静默 30min，用 `anchor_level(-2..+2)` 做一次绝对纠偏，
  带死区 0.15、单次上限 0.20、`P` 回补 0.02（`MOOD_ANCHOR_*`）。
- **快速通道护栏**：@她/引用她 + 强负面词 → `v=min(v,−0.45)`（轻负面 −0.25），
  **只降不升**，并把 `P×1.5`（让下一轮判读能拉回）。不写好感。
- **关系四量 P3**：新增 `services/relationship.py`（trust/respect 写入口 + 半衰期 +
  记仇半衰期 + 日上限 + 审计流水）；`profiles.decay_affinity()` 按深度系数衰减好感；
  intimacy 仍是派生量。判读新增 `relation{trust,respect}` / `relation_relevance` / `target`。
- **输出气泡**：`OUT_BUBBLE_CHARS=40` / `OUT_BUBBLES_MAX=2`；超过 2 泡把尾部合并后走
  合并转发，**不截断**（旧行为是 20 字硬切/转发）。
- **收发件人**：`ADDR_*` 全部接进 `group_scene._infer_addressee`，展示分三档
  （确定 / 像在回 / 信号太弱）。
- **检索**：`RET_EVIDENCE_MAX/MEMORY_TOP/MAX_PER_PERSON/SAME_PERSON_RATIO/NEUTRAL_QUOTA`
  接进 `memory_v2.recall`（按人分组 + 反向保底）；`RET_CHAR_LATENCY_MS` 超时告警。
- **上下文**：`CTX_PROFILE/EVIDENCE/SUMMARY/SOFT_CAP` 接进 `prompt_builder`；
  其余 17 个块级键 live 没有装配点，仍在 `tuning.UNWIRED`。
- **运行档位**：新增 `POWER_MODE=full|eco`（`config.power_on`），和 `GROUP_WATCH_MODE`
  正交：lite 管「回不回」，eco 管「算不算」（审核/图书馆/主动/表达蒸馏）。
- **修 bug**：`GROUP_WATCH_MODE=lite` 的分支以前被缩进在 `except` 里，
  只有安静查询抛异常才生效 —— 正常路径下 lite 完全等于 full。
- **线上验证**：新增 `scripts/verify_napcat_log.py` + [verification-runbook.md](verification-runbook.md)：
  扫码登录后拉 `docker logs`，按 M1/M3/M4/M8/M10/P4/O4/O5/R*/G36 对账并生成报告。

## 2026-11-24

### 修复（第十五轮：同一首歌被重复翻唱 / 整首文件误报失败）

- 现象：群里连着出现 3 条《喜帖街》语音 + 每条约 2 条提示（「哼，唱完了」「要听整首吗」）。
  用户问「是超时重复发送吗？」——**不是**，是三个独立翻唱任务。
- 根因：
  1. `sing` 去重 key 是「会话#人」：三个人分别点同一首 → 各跑一次，成品完全一样；
  2. 「要听整首」的待定请求 `PENDING_FULL` 按**点歌人 user_id** 存，
     但提示发在群里：别人回「要」匹配不上 → 落到聊天 → 又调一次 `sing` → 重唱；
  3. 整首文件发送遇到 `retcode=1200 Timeout` 一律当失败，还补一句「整首太大发不出去」，
     其实文件已经进队列（NapCat 里看得到「文件发送中」）。
- 修法：
  - `sing` 去重改成群里按「群#歌名」（私聊仍按人），同一首 15 分钟只跑一次；
  - `PENDING_FULL` 改按会话（`group_<gid>` / `private_<uid>`），群里任何人回「要」都能命中；
    群里只认明确词（要/整首/要整首/要听），不拦日常的「好/行/1」；
  - 整首文件 `_is_ack_timeout` 按成功处理，不再误报「发不出去」；
  - 重启恢复任务时**跳过已完成**的，避免把刚发过的语音再补一遍。

### 补充（第十四轮：harness 桌面版能不能接）

- 用户提问：「用户用的 harness 是桌面版，拿不到 token 或我们要的内容吧？」
- 结论：**对，桌面版大概率接不上本桥**。本桥只认两种非交互入口：
  - `cli`：PATH 里能跑 `dsh run --cwd … --prompt …`（桌面版一般不装 CLI）；
  - `http`：DSH 暴露 HTTP 接口 + Bearer token（桌面版 token 存在自己配置里，不导出）。
- 新增 `/h 自检`（`harness.probe()`）：逐项检查 CLI 命令在不在、`--help` 能不能跑、
  HTTP 地址通不通、token 配没配，并直接给结论（换 cli / 换 http / 走 MCP）。
- `_call_cli` 遇到 `FileNotFoundError` 不再只说「启动失败」，而是指出「桌面版一般不带 CLI」。
- 文档 `docs/harness-bridge.md` 新增 §9「桌面版怎么接」：
  1. 不用 harness，保持 `CODE_AGENT=self_tool`（默认，推荐给普通用户）；
  2. 桌面版直接打开仓库 + `AGENTS.md`/MCP（推荐给要改代码的人）；
  3. 桌面版开了本地 API/CLI 才用本桥。
- 说明：本桥只带 ≤800 字上下文（人格/心情/好感/白月光/3 条记忆），不传聊天记录；
  token 只是 DSH 给的，桌面版不给就没有可填的。

### 修复（第十三轮：画图/翻唱重启后不丢结果）

- **现象**：19:12 / 19:25 / 19:29 / 19:37 下发的翻唱、19:23-19:40 的画图，成品都没出来。
- **根因**：算力机任务表 `STATUS["tasks"]` 只在内存里。机器人一重启：
  1. 算力机算完回传 `/api/tasks/complete` → `task not found` → **成品直接丢**；
  2. 等待协程被取消，就算文件还在也没人发到群里。
  （19:21 / 19:23 / 19:40 的几次部署重启正好打断了在跑的任务。）
- **修法**：
  - `tool_dispatcher` 把任务表落盘 `data/node_tasks.json`（5s 一次 + 拉取/回传时），
    启动时恢复（6 小时内）；
  - 画图/翻唱任务写入 `deliver={gid,uid,label}`；OneBot 连上后启动恢复协程：
    继续等结果，完成后**补发到原会话**；超时/失败则发一句说明；
  - `_tool_sing._on_done` 不再把取消（重启）当异常打一屏 `Exception in callback`。
- 注意：重启**之前**已经丢的任务没有 `deliver`，补不回来；这次之后重启可续。

### 修复（第十二轮：图书馆真能查 / 群聊工具放开 / 引用别挂错图）

- **图书馆一直 0 条（真 bug）**：
  - `AGENT_RECALL_TIMEOUT` 之外新增 `AGENT_LIBRARY_TIMEOUT`（默认 14s）；
    以前 `smart-query` 写死 2.5s，而 RAG 实测 5~14s → 每条消息都超时、
    然后「图书馆不可用 10 分钟」，所以永远 0 条；
  - `reply_pipeline` 把图书馆查询**提前到总结之前并行发起**，不再串行叠加；
  - 只对「像在问事/提旧事」的消息查（问号/记得/上次/谁/什么/怎么…），
    纯插科打诨不花这 5~14s；
  - 同一问题 10 分钟内复用缓存（空结果 2 分钟）；
  - `is_no_answer()` 过滤 RAG 的「没有/无法回答/问题不完整」，不再把「没有」当事实；
  - `_looks_like_chat()` 不再因为来源是 `/app/documents/*.json` 就全丢
    （以前把 `documents/xiaoming.txt` 这类归档也误杀），只排除诗词语料 + 百科式定义；
  - 新增 `/测函数 图书馆 <问题>`：直接在 QQ 里看 RAG 命中什么、耗时多少。
- **群聊里找不到翻唱工具**：`sing` / `remember` / `recall` 之前只挂私聊
  （`register_tool` 默认 `scope=("private",)`）。现在三个都挂 `("private","group")`，
  群里点歌、记承诺、查记忆都能用。
- **引用回复又挂错（第二次）**：这一轮在回「在开会」，系统却把最后那张表情包自动引上了。
  - 自动引用图/视频时，只有这个气泡正文真在说图（图/猫/这张/表情/照片/画面…）才引，
    否则先不引；
  - post_rules 明确：不同人/不同事分气泡（`|||`），每个气泡 `#消息号` 引自己回的那条，
    别把两件事塞进一个引用里；
  - **第三个根因（19:36 取名）**：模型给第 1 个气泡写了 `<reply:ヽ>`，
    第 2 个气泡（该给猫）却被系统自动引用又挂回 ヽ ——
    因为显式引用没有消耗掉 `_quote_left`。现在显式引用也会 `_quote_left=False`，
    后面气泡不再自动引；
  - `_reply_protocol` 增加：给人取名/点评某人/答应某人请求时，
    最新一条不是他发的就 `<reply:他最后那句>` 或写清「@谁」。
- **发行仓补齐**：`docs/agent-pipeline.md`、`scripts/pixiv_get_*.py`、
  `plugins/third/**/patches/*.patch` 不再被误排除；`roll.py` 与服务器版本对齐。

### 补充（第十一轮补：流水线按人查看 / 档案白月光占位）

- `/看模板 流水线` 支持可选 `@人` / `QQ号`：
  - 不带人：打印上一次真实回复的流水线；
  - 带人：用这个人在当前群的最近一句话**现跑一遍** `reply_pipeline.build`，
    排查“这个人的档案为什么不对”。
- `/看模板 流水线` 顶部增加「这次是回：谁（QQ）｜会话」+「要回的原话」，
  避免把“上一条群消息的取数”误当成 `/档案`。
- 档案卡「白月光」块不再直接消失：没统计出来也显示
  「还没统计出来（他 @/引用谁最多就会记）」；reply_pipeline 档案块同样保留占位。
- `mood_judge.summarize` 遇到 `[图片]/[表情]/[视频]` 时总结「他在接哪件事/群里在聊什么」，
  不再输出「内容未显示完整」这类元评论。
- **图片/视频不再走 pipeline 的「总结」步**：`reply_pipeline` 检测到
  `[图片识别结果]/[视频解析结果]/[图片]/[表情]/[视频]` 时直接跳过总结，
  检索词改用「某人 图片」——避免把视觉报告重新压回 prompt 让她先描述图。
  视觉分支自己的「不要复述画面」规则保留不动（`llm.py` + `vision_agent`）。
- **表情描述过滤**：`aura_logic.strip_sticker_description()` 清掉
  `（发个嘲笑表情）` / `给你一个嘲笑表情` / `嘲笑表情 |||<sticker:嘲笑>` 里的文字描述，
  只发图；正常聊「这个表情好可爱」不误伤。
- **〔已回〕误判（真 bug）**：worker 防重投的 `_REPLIED_MIDS` 在进流水线**之前**
  就登记了当前 mid，导致每条新消息都被判「已回=是」，模型只敢补一句。
  现在拆成两个集合：
  - `_REPLIED_MIDS` = 见过/处理过（只用于 DEDUP）；
  - `_DONE_MIDS` = **真的发出去过回复**（历史块和 pipeline 的〔已回〕只认它）。
  发送成功后由 `_mark_replied_done()` 写入；沉默不写。
- NapCat 看门狗：日志出现「需要验证码 / proofWaterUrl / sms-verify」时只记日志、
  **不自动重启**，等人工在 WebUI 完成验证；无密码模式不会反复作废二维码。

### 修复（第十一轮：上下文总结 / 档案联动 / 心里话 / 表情静默 / 流水线可看）

- **总结把「身高 192」理解成「192 关」**：
  - `mood_judge.summarize()` 现在带最近 10 条上下文，先判断「这句在接哪句」；
  - 硬性要求数字/单位按字面保留，不自己补成关卡/等级/分数；
  - `reply_pipeline` ④ 把 `group_scene.history_lines` 一起传进去；
  - `scene_auditor` 的滚动总结也加了同一条数字纪律。
- **档案卡和称呼/白月光不联动**：
  - `profile_card._blocks` 的称呼改读 `callname`（`user_call_of` / `bot_call_of`），
    新增「称呼」「白月光」两块；不再把历史 aliases 当称呼展示；
  - `/档案 文字` 同样读 callname + `white_moon.profile_note`；
  - `profiles.call_of()` 统一先问 callname 索引，history/审核/工具不再各叫一个名；
  - `set_call_names()` 换称呼时自动摘掉旧 call_name 的 aliases；
  - `/删称呼 QQ 阿明` 支持**点名删一个别名**（`callname.clear_name` + `profiles.remove_alias`）。
- **又说心里话**：`aura_logic.strip_inner_thought()` 清正文里的
  `（心里话：…）` / `内心：…` / `（内心 OS：…）` / `【心里话】…`；
  `THINK_PROTOCOL` 同步禁止正文出现这些字样。
- **表情标签不存在时的提示词**：`sticker_sender` 不再发
  「没有「X」这个标签的表情哦」，只在日志留痕；宁愿不发，也不发提示。
- **流水线可看**：`reply_pipeline` 产出加 `▍PIPELINE｜…` 头；
  新增 `/看模板 流水线`（只打流水线，不混人格/规矩/历史）、
  `/测函数 流水线 全`；`prompt_report` 认识该块；`PIPELINE_BUDGET` 7s → 12s。
- **关键规矩补进 post_rules**：不认错昵称、不引错话、带〔已回〕的消息不再回。
- **NapCat 掉线看门狗**：`scripts/napcat_watchdog.sh` + cron 每 2 分钟；
  容器挂了自动 start；登录失效且 `.env` 配了 `NAPCAT_QUICK_PASSWORD(_MD5)` 才 restart
  （10 分钟冷却）；没配密码只记日志，不反复作废二维码。详见 `docs/deployment.md` 3.1。

### 修复 + 精简（第九轮：称呼第三人称 / 删称呼 / 规矩块压缩）

- **称呼记错人（真 bug）**：
  - `[[CALL]]` 新增 `target`：给第三个人定称呼必须写 `target:名字/QQ`，不写默认当前说话人；
  - 模型没写 target、但正文有「叫他/喊他/管他叫」等第三人称线索 → 先按名字解析；
    解析不到或解析回说话人 → **直接跳过，绝不写回说话人**；
  - 新增 `/删称呼 [@人]`：两个方向 + `aliases` + 名册缓存一起清，解决「删不掉」；
  - `set_call` 工具支持 `who=both`、`name=删`（留空也当删除）；
  - `profiles.clear_call_names()` 会移除旧 call_name 的 aliases，避免名册又把错名字找回来。
- **固定区规矩大砍（-83%）**：`_behaviour_protocol` 8398 → 1429 字，
  `_post_rules` 1010 → 202 字。
  - **整节删除**：02b 沟通、02c 接不上、02d 注意力、07 关注谁；
    分别交给 post_rules / 历史块 / 硬逻辑 / `focus_sessions`。
  - 保留的只有**协议**：工具目录、长度一句、接话一句、查询一句、`[[CALL]]`、
    `[[MEMO]]`、`[[THINK]]`、`[[MOOD]]`、`<sticker>`、底线一句、人称、NapCat。
  - 工具菜单改动态分类 + 先 `[[TOOLS|分类]]` / `搜:词`；NapCat 参数按需 `napcat_help`。
  - 哈希/网页提交从 post_rules 移回工具 description，不再每轮重复。
- 被删掉的人设卡规则仍保留在系统协议里（括号/称呼/被纠正/红线），selftest 已同步。

### 新增（第八轮：说话语料库 / 自定义风格上传 / 人设卡再瘦身）

- **说话语料库 `services/style_vault.py`**：每个人的原话按群存进
  `data/style_corpus/<gid>/<qq>.jsonl`（默认每人最近 200 条）。
  **省流模式也会记**（只写文本、不调模型），学风格不再依赖短期窗口。
- **白月光风格改成「摘要 + 原话」**：`render_style_only()` 除了风格摘要，
  再带 2~3 句这个人的原话，模型才能真正学到句长/标点/口头禅。
- **自定义风格上传 → 主人特批**：
  - `/白月光样本 @某人`：本人上传自己的说话样本（一段话 / 多行 Q&A / 引用消息）；
  - `/白月光特批 @某人`：仅主人，通过后才进 prompt；
  - `/白月光驳回 @某人`、`/白月光特批 列表`、`/白月光样本 查看`。
  存储 `data/style_vault.json`，只有 `approved` 的会生效。
- **人设卡再去掉「底线」和「说话案例」**：只剩「你是谁（含外貌）/ 性格」；
  红线（不碰政治/敏感、不越界、不装懂）移进固定区 `▍09 别学坏`。
- 调参新增：`STYLE_VAULT_ENABLED / STYLE_VAULT_MAX_SAMPLES /
  STYLE_VAULT_SAMPLE_CHARS / STYLE_VAULT_MAX_UPLOAD_CHARS`。

### 修复（第八轮补：人设卡瘦身后的回归）

- **人设卡删掉的规则没有丢**：
  - 「不要用括号」在 `THINK_PROTOCOL`；
  - 「别人纠正你先重新理解、被纠正不丢人」+「问的是你对 X 的称呼，不是你的名字」
    移进 `COMM_PROTOCOL`（七条 → 九条）。
  `selftest_all` 的 4 条旧断言改成检查 `services/llm.py`，不再要求人设卡里必须有。
- **新命令进菜单**：`/白月光样本`、`/白月光特批`、`/白月光驳回`
  补进 `plugins/help_menu` 的称呼区块和 `/帮助` 全量清单。
- **`audit_pipeline [8]` 过时断言**：`MOOD_FROM_JUDGE=true` 时她自报 emotion
  只写心情原话、不动数值；测试改成断言 `label`，不再误报「心情没变化」。

### 调整（第七轮：流水线可核对 / 白月光进档案 / 人设卡瘦身）

- **流水线每块加 ≤30 字小标题**：`▍状态｜心情值 · 当前状态 · 那件事的心理`、
  `▍档案｜称呼 · 身份 · 好感 · 印象最深的事` 等，`/测函数 模板` 一眼能对上顺序。
  完整对照表见 [reply-pipeline.md](archive/reply-pipeline.md)。
- **每一步都留状态**：`stages` 记 `✓ / 数字 / 0 / — / ×异常名`，
  `/测函数 流水线` 直接显示上一次哪一步没拿到；失败不再静默消失。
- **心情块改用 `mood.status_block`**：一次给全 心情词+数值 / 刚才那下 / 心里话 /
  峰值事件+当时心理 / 群聊总结 / 对他的好感走势；拿不到时兜底成「心情值 ±N」一行，
  **保证「此刻状态」永远在**。
- **白月光写进档案块**：`white_moon.profile_note` 现在同时给「是谁 + 分数 + 风格摘要」；
  回复前的风格块改用 `render_style_only`，只给「怎么借」，不再重复「是谁」。
- **人设卡瘦身**：`小鲸鱼proplus.txt` 只保留「你是谁（含外貌）/ 性格」，
  原卡备份为 `小鲸鱼proplus.txt.bak`（不会被 `*.txt` 扫描）。
  长度/分条/记忆/表情/心里话/心情/人称/工具目录全部交给固定区协议。

### 重构（第六轮：称呼唯一入口 / 回复前动态取数流水线）

- **称呼统一入口 `services/callname.py`**：`他叫她` / `她叫他` 两个方向各一个字段，
  群级索引（`data/callname.json`）+ 档案双写，永不再互相覆盖。
  - `/叫你 X` = 他叫她 X（喊这个名字 = 在叫她，**群内硬匹配**）；
  - `/叫我 Y` = 她叫他 Y；`/叫他 @某人 Z` = 她叫他 Z；
  - `[[CALL]]` 会做方向纠错（模型把两个方向写反时自动换回来）；
  - `profile_update` 里带「叫我/叫你/称呼」的内容不再写进「注意」，自动救回 callname；
  - 新工具 `set_call(who=user|bot, name)`，方向显式，不靠模型分你我。
- **回复前动态取数流水线 `services/reply_pipeline.py`**：
  固定上下文只留 人设卡 + 工具 + 标签处理过的上下文 + 称呼；
  拿到要回的那句之后按顺序取：心情值/当前状态 → 对方档案+好感+印象最深的一件事 →
  判读模型对这句话的总结 → 用总结查记忆 → 用总结查图书馆（标注人称不是现在的你我他）→
  这条消息是否已回过 → 白月光风格 → 综合回复。
  每一步独立降级、总预算 `PIPELINE_BUDGET=7s`（记忆与图书馆并行），
  `/测函数 流水线` 看每步耗时、`/测函数 称呼` 看称呼索引。
- 有流水线时，主 prompt 不再重复注入 心情/好感/记忆目录/图书馆/白月光（省 token、避免说两遍）。
- 白月光/表达学习在学风格前先洗掉协议残留（`〔引`、`引用`、`<reply:>`、`⭐`），
  之前把「引用」当成了某人的口头禅。

### 修复（第五轮：识图原图 / 图书馆路由 / 调用可见）

- **识图还是糊**：QQ 消息段里的 `url` 常是预览图。现在先问 NapCat `get_image`
  拿原图地址和本地缓存，再把所有候选都下一遍**取字节数最大**的那份；
  如果消息段自报 `file_size` 比拿到的大 15% 以上，日志直接警告「可能还是压缩图」。
- **图书馆（算力机 RAG）根本没在工作**：实测 8001 是 Agentic RAG v3，
  路由是 `/api/agent/query`、`/api/agent/smart-query`，**没有** `/api/agent/recall`、
  `/api/agent/reflection` —— 我们一直在打 404，所以图书馆永远空。
  现在按「结构化 → smart-query → query」三级降级，404 只试一次；
  发现库里语料不是聊天记录（实测是 `poet.song.rank.*` 宋词）→ 自动暂停 6 小时并告警。
- **回忆超时**：`AGENT_RECALL_TIMEOUT` 6 → 3 秒（它在回复关键路径上）。
- **兜底命中不算「本地搜到」**：`recent_about` 的兜底结果不再阻止图书馆查询。
- **调用可见**：新增 `/测函数 记忆` —— 记忆库条数、召回次数/命中率/兜底次数、
  图书馆调用/成功/暂停状态。
- **新增 `scripts/library_sync.py`**：把 `data/dialogue/*.jsonl` 转纯文本上传到 RAG
  并建索引，图书馆要真的能回忆旧聊天，得先跑它。

### 修复（第四轮：记忆回想 / 艾特插队 / 唱歌重复）

- **记忆回想变少**：召回用的 query 从「整段带行号/⭐/名字前缀的文本」改成
  「最近 3 句正文」（`_recall_query`），关键词没命中时再补「关于这个人的最近几条」
  （`memory_v2.recent_about`）；上下文里已回过的消息打 `〔已回〕`；
  规矩新增「提到上次/之前/相似的事 → 先 [[MEMORY|关键词]] 翻一遍」。
- **艾特插队**：分段 buffer 里出现 @ 她 / 引用她 → `_URGENT` 标记，worker 只留 0.35s
  合并窗口就处理，并且跳过 `REPLY_INTERVAL`（以前要排队等安静窗口）。
- **一次点三首歌**：`sing` 工具加在途/近期去重（同会话上一首没唱完、同一首歌 15 分钟内
  → 不重复点），对应真机「让她随便唱首歌，结果发了三次歌」。
- **协议残留**：`〔引〕` / 半个 `〔` 一律清掉（上一轮已修 `〔引用…〕`）。

### 体检

- 新增 `docs/review-2026-11-24.md`（内部，不进发行仓）：DSH 桥 vs Aurabot 能力对照、
  重复调用清单、死代码、两处设计注意点。

### 新增（第三轮：模型自由搭配 / 省流模式 / 引用修正）

- **模型自由搭配**（`services/providers.py`）：主聊天 / 心情判读 / 收发件人审核 / 识图 /
  风格学习 / 对话状态 / 档案挖掘，每个角色单独配 provider + 模型 + base_url + key，
  支持 deepseek / glm / qwen / xai / openai / 自己的中转站；`/测函数 模型` 查看。
  详见 [model-providers.md](model-providers.md)。
- **群聊「全局 / 省流」模式**（`GROUP_WATCH_MODE`）：`lite` 下消息照常记录
  （现场 / 白月光 / 心情都不受影响），只有 @她 / 引用她 / 喊名字 / 收件人是她 才入队回复；
  不主动插话、不做表达学习；私聊不受影响。
- **引用精确到消息号**：`<reply:#消息号>`；发送前校验真实 mid，行号自动映射，非法就不引用，
  修「引用回复回错人（回成上面/下面那条）」。
- **同一件事不回两遍**：`GROUP_REPLY_COOLDOWN`（默认 45s），刚回过这个群时非点名消息只进上下文。
- **协议残留清理**：`〔引用…〕` / `〔引〕` / 半个 `〔` 不再出现在气泡里。

### 调整（第二轮：响应速度 / 识图 / 心情）

- **回复更快**：群聊分段等待 6s → 3.5s；@ 她 / 喊名字时只等 1.2s（`SEGMENT_WAIT_FAST`）；
  同一会话回复间隔 `.env` `REPLY_INTERVAL` 20 → 6；多气泡停顿上限 4.5s → 1.6s。
  新增 `[LAT]` 日志（段等待 / 审核 / 模型 / 发送 / 总计），方便继续定位。
- **识图更清楚**：默认改为「自己下载 → 压到 1568 长边（quality 90）→ base64 传」，
  不再把 QQ 链接丢给模型；`VISION_PROVIDER=glm` 走智谱，默认 `glm-4v-plus`
  （实测 3~4s；`glm-5.3-flash` 能读图但「始终思考」要 23s）。
  Qwen 兜底候选改成实测可用的 `qwen3-vl-plus` 等（`Qwen3.5-Flash` 会 404 / 30~50s）。
- **心情真的参与决策**：关注期新增 `MOOD_FOLLOW_MIN=-35` —— 心情低于它就不再追着接话，
  只回明确 @ / 喊名字的（以前关注期完全不看心情）。

### 新增

- **算力机开关 `NODE_COMPUTE`**
  - `1`（默认）= 走 `node.py`：画图 / 翻唱 / 语音 / 视频理解排任务给算力机；
  - `0` = 不加载本项目 `draw` / `song_cover`，不注册 `draw_image` / `draw_from_pixiv` /
    `pixiv_search` / `sing` / `video_understand`，画图/唱歌交给 `plugins/third` 的本机插件；
  - 工具目录会切成「本机模式」，提示模型先 `[[TOOLS|搜:画图]]` 找三方工具。
- **DeepSeek Harness 改代码桥 `CODE_AGENT=harness`**
  - QQ（主人）`/h <需求>` 或 `/改代码 <需求>` → 本机 DSH → 结果原样回 QQ；
  - 支持 `HARNESS_BACKEND=cli|http`，`{prompt}/{cwd}/{session}` 占位；
  - 带上人格/心情/好感/白月光/相关记忆（`HARNESS_CONTEXT=1`）；
  - 与 `self_tool` 互斥：harness 模式不加载 `plugins/self_tools`，也不注册 `self_tool_*`/`mytool_*`；
  - 只有主人能用，输出脱敏、超时 kill、分段发送。

### 修复

- **其他人格卡仍出现「鲸鱼尾巴 / 呆毛」**：prompt 里写死的人格专属词已清掉：
  - `[[MEMO]]` 示例的「尾巴都摇起来了」→ 通用描述；
  - `[[CALL]]` 示例的「小鲸鱼」→ 通用名字；
  - 人称规则、每日总结、表情管理员、档案卡页脚、`_bot_name` 兜底、切人格文案等；
  - 「被讨厌就闭嘴」的强信号不再写死「鱼/鲸鱼」，改用「机器人/bot/AI + 当前人格名」。
- **`/测函数 prompt` 换人格卡后认不出角色卡**：改为「第一条 system 消息 = 角色卡」，
  不再靠 `DeepSeek 小鲸鱼` 前缀匹配（自定义人设卡也能正确统计）。
- **发行仓清理**：移除误入的 34MB `scripts/.xray_runtime/xray.exe`；
  `.env.example` 里私人基础设施地址（阿里云专属 workspace、自建站点）改为公开默认值；
  `services/tts.py` 的兜底 host 改为公共域名。

### 文档

- 新增 `docs/harness-bridge.md`（DSH 桥：配置、后端、安全、与 Aurabot 的区别）；
- `docs/deployment.md` 增加 `NODE_COMPUTE` / `CODE_AGENT` 两节；
- `docs/features.md` 增加第 17/18 节。

## 2026-11-23

### 新增

- **白月光模式**（`services/white_moon.py`）
  - 统计**群友之间**「谁最常 @ / 引用 / 接谁的话」，两层：每个人的白月光 + 群白月光；
  - 她回某个人时借那个人的句式/口头禅，回大家时用群白月光；
  - `/测函数 白月光 [群号]` 查看；详见 [whitemoon.md](whitemoon.md)。
- **详细用量与 prompt 体检**
  - `/用量` 按用途拆分 token、缓存命中率、Top/Bottom，并出横向柱状 + 扇形图；
  - `/测函数 prompt` 给出角色卡/规矩/历史/心情/好感等分段占比、块内位置、缓存报告；
  - 图表从已下线的 Google Image Charts 切到 `image-charts.com`（可用 `USAGE_CHART_BASE` 自建）；
  - 详见 [usage-report.md](usage-report.md)。
- **以图搜源插件**（`plugins/third/picsearch` + `vendor/PicImageSearch`）
  - 聚合 TraceMoe / SauceNAO / Ascii2D / IQDB；
  - 通过 `plugin.toml` 暴露 `picsearch` function 工具（`hold=true`）；
  - 详见 [third-party-integration.md](third-party-integration.md)。
- **人格 ID 与登录 QQ 解耦**（`services/identity.py`）
  - `SELF_ID` 固定人格，`NAPCAT_ACCOUNT` 是当前登录号，`SELF_ALIASES` 是历史号；
  - 换号后旧号说过的话、@ 旧号的记录仍算「她」；记忆/好感/白月光不随 QQ 走。
- **戳一戳次数屏蔽**（`services/poke_guard.py`）
  - 同一个人 2 小时内戳超过 3 次 → 第 4 次起不回、也不戳回，只记上下文；
  - 滑动窗口，2 小时后自动恢复；阈值可调（`POKE_MAX_PER_WINDOW` / `POKE_WINDOW_HOURS`）。
- **部署文档 / 三方插件接入文档 / 记忆档案设计文档**
  - [deployment.md](deployment.md)、[third-party-integration.md](third-party-integration.md)、
    [memory-profile-design.md](memory-profile-design.md)。

### 优化

- **角色卡 + 规矩去重**：22,751 → 14,586 字（-35.9%），角色卡单项 12,378 → 6,343（-48.8%）；
  - 删掉与规矩块逐条重复的「说话铁律」17 条、「沟通策略」整节、「人格重申」重复段；
  - 合并「说话方式 / 节奏」两节；工具目录保留分类，只删重复的用法说明；
  - 规矩块合并「该不该接话」「接不上怎么办」里的重复段落。
- **收发件人贯通**：分段、判读、主模型上下文统一用 `group_scene.history_lines`
  （带「谁 → 谁」）；被截断时**保留所有 @ 她的行**，并列出「必须回应」清单。
- **多条 @ 一条答完**：一段里多人 @ 时，要求用一条消息全部答到，最多 2 条气泡，
  不再「只挑最后一条」。
- **关注期不乱接**：收件人明确是别人（`to_kind=person`、置信度 ≥0.5）→ 不回；
  判读模型「不确定 / 失败」→ 不回。
- **旁白剥离**：`strip_meta_talk()` 丢掉「串线」「不是跟我说的」「我插不上话」这类旁白；
  全丢=沉默。
- **模型分工**：角色扮演 `deepseek-flash`；心情判读/收发件人 `deepseek-chat`；
  GLM 只做视觉。
- **长回复不截断**：带 @ / 显式 `<reply:>` 的回复整段发完，不再按字数硬切。

### 修复

- **好感从未进 prompt**：`build_packet` 产出了 `relation`，但注入清单漏了 —— 补上并前移。
- **群聊分段永不执行**：`if not _seg_records` 缩进错位，群聊没有分段上下文 —— 修缩进。
- **重启后现场只剩最后一句**：现场只在内存，重启即空 —— `seed_from_log()` 按条数补回。
- **白月光写丢数据**：`_group()` 的 `setdefault` 写法会覆盖已有统计 —— 改为正确合并。
- **旧号被当群友**：身份判断用 `event.self_id`，换号后旧号变成陌生人 —— 改用别名表。
- **@ 了却不回**：prompt 里「只接一个线程 / 默认回最后一条」+ 截断丢掉 @ —— 已重写。
- **识别结果被念出来**：视觉标记/画面描述漏进正文 —— 提示词 + `strip_media_echo` 双保险。
- **NapCat 掉线收不到消息**：`.env` 缺 `NAPCAT_ACCOUNT` + 新号没有反向 WS 配置 —— 已补。
- **`/测函数 用量` 报 FinishedException**：`finish()` 放在 `try/except` 里被二次捕获 —— 已移出。
- **`/用量` 图表 404**：Google Image Charts 下线 —— 切 `image-charts.com`。

### 三方插件

- 新增 `picsearch`（以图搜源）；
- `girls_2d`：去硬编码路径、修 `UnboundLocalError`、同步改异步、uuid 临时文件；
- `petpet`：pydantic schema、异常兜底、大文件超时不重发、emoji 昵称、临时文件 `file://`；
- `pixivrank_search`：图片压缩、超时处理、串行闸门、随机抽取、尺寸前缀、`/搜图`；
- `steam_judger`：出图链路自检、可选 Chrome、`retcode=1200`、`task_done` 修正；
- `gspanel`：独立 `/绑定`、`KeyError: 'Costumes'`、图片发送、注册成工具；
- `rollpig_plus`：`CommandArg()` None 兼容、LLM 直调、身份别名感知；
- `bittorrents`：跟随重定向、隐私、卡片套层；
- `jinriyunshi`：共享每日重置、统一 `/` 前缀；
- 完整清单见 [third-party-integration.md](third-party-integration.md#4-我们对上游插件改了什么)。

### 部署 / 兼容

- 新增 `docs/deployment.md`：Docker + NapCat + `.env` + 验证 + 排错；
- `.env` 新增 `SELF_ID` / `SELF_ALIASES` / `POKE_MAX_PER_WINDOW` / `POKE_WINDOW_HOURS`；
- 改 `.env` 后必须 `docker compose up -d --force-recreate bot`（`restart` 不重读 env_file）；
- 代码闸门：`audit_features` 43 项、`test_new_features` 135 项、`selftest_all` 1781 项、
  `verify_all` 9 道、`verify_deploy` 94 个文件。
