# 鱼八股最终语义打分 / 返工（bagu_guard）

> 状态：2026-12-04 已接线。
> 代码：`services/bagu_guard.py` + `services/llm.py::_rewrite_bagu`。
> 定位：**最终回复的文风质检**，不参与工具选择，不改心情/好感。

---

## 1. 解决什么

用户 2026-12-04 私聊定的规矩：

```text
鱼八股高发区：答应别人的事
检测法：每句前面加「女人，」
如果加完像霸总命令 / 恩准 / 施舍 / 划清界限，就是八股
短句也算：
  女人，行，我闭嘴
  女人，行，我记下了
  女人，这锅我背，不怪你规则
```

目标：

```text
Qwen2.5-7B 做最终语义识别打分
识别到鱼八股 → 主 LLM 重新组织一遍
```

不是让 Qwen 改写，Qwen 只做检测器。

---

## 2. 流程

```text
主 LLM 生成
  → 剥标记
  → style_polish
  → Qwen 鱼八股打分
  → 高分？
      是 → 主 LLM 返工一次
      否 → 原样返回
  → add_memory / trace / send
```

位置：

```text
services/llm.py::_call_llm_legacy
  after _style_polish / _strip_agent_markers
  before add_memory
```

---

## 3. Qwen 输出

```json
{
  "score": 78,
  "boss": 86,
  "bagu": 70,
  "short": true,
  "probe": "女人，行，我记下了",
  "reason": "加女人后像霸总恩准"
}
```

| 字段 | 含义 |
|---|---|
| `score` | 综合鱼八股程度 0~100 |
| `boss` | 加「女人，」后的霸总味 |
| `bagu` | 承诺 / 排比 / 仪式感 |
| `short` | 是否 ≤12 个汉字 |
| `probe` | 加「女人，」后的读法 |
| `reason` | 一句话原因 |

判定：

```text
score >= BAGU_REWRITE_SCORE
且 max(boss, bagu) >= BAGU_REWRITE_SCORE
→ 返工
```

默认阈值 70。

---

## 4. 主 LLM 返工

`_rewrite_bagu()` 的要求：

```text
保留原意、事实、称呼、情绪
短、具体、平等
不要命令 / 恩准 / 施舍 / 划清界限
短句答应就「行」「好」「嗯」
不要「我记下了 / 我答应你 / 以后我」
不要提「八股 / 检测 / 重写」
只输出正文
```

保留：

```text
<sticker:...> 表情
[[THINK|...]] 心理活动
```

不返工：

```text
工具轮
图片/视频轮
多气泡 |||
协议标记 [[...]]
长回复 > BAGU_REWRITE_MAX_CHARS
```

原因：返工只改文风，不能把事实/结构改丢。

---

## 5. 配置

```ini
BAGU_SCORE_ENABLED=1
BAGU_SCORE_MODE=block
BAGU_SCORE_URL=http://127.0.0.1:11434/v1/chat/completions
BAGU_SCORE_MODEL=qwen2.5:7b
BAGU_SCORE_TIMEOUT=7
BAGU_SCORE_MAX_CHARS=500

BAGU_REWRITE=1
BAGU_REWRITE_SCORE=70
BAGU_REWRITE_MAX_CHARS=80
BAGU_REWRITE_TIMEOUT=10
```

模式：

| 模式 | 行为 |
|---|---|
| `block` | 等 Qwen 打分；高分等主 LLM 返工（默认） |
| `shadow` | 后台打分，不挡发送，不返工 |
| `off` | 关闭 |

延迟：

```text
Qwen 审核：约 2~5 秒
主 LLM 返工：约 2~4 秒
```

如果觉得群里慢：

```ini
BAGU_SCORE_MODE=shadow
```

先只记录。

---

## 6. Trace

```text
data/bagu_trace.jsonl
```

每行：

```json
{
  "at": 1796392020.3,
  "session": "private_100000003",
  "user": "在吗",
  "reply": "在啊，老大。",
  "score": 3,
  "boss": 5,
  "bagu": 2,
  "short": true,
  "probe": "女人，在啊，老大。",
  "reason": "普通应答，不端架子",
  "level": "low",
  "ok": true,
  "ms": 2051
}
```

诊断：

```text
diag.emit("bagu", ...)
diag.emit("bagu_rewrite", ...)
```

---

## 7. 实测样例

| 回复 | score | boss | bagu | 结果 |
|---|---:|---:|---:|---|
| `行，我记下了` | 78 | 86 | 70 | 返工 |
| `出题？行，你出，我答` | 72 | 80 | 64 | 返工 |
| `这锅我背，不怪你规则` | 85 | 90 | 78 | 返工 |
| `女人，行，我闭嘴` | 78 | 86 | 70 | 返工 |
| `在，老大` | 3 | 5 | 2 | 保留 |
| `行，这瓜扭得我尾巴都抽筋了` | 8 | 6 | 5 | 保留 |
| `那我多被你笑几次` | 12 | 8 | 6 | 保留 |

返工示例：

```text
行，我记下了
→ 好，知道了

这锅我背，不怪你规则
→ 行，怪我，规则没问题
```

---

## 8. 边界

```text
Qwen 7B 会误判，尤其是短句 + 具体画面 / 打趣。
所以默认先看 trace，不直接拿分数做硬拦截。
```

建议：

```text
先跑 shadow 或 block 观察
误判多 → 提高 BAGU_REWRITE_SCORE
长回复丢事实 → 保持 BAGU_REWRITE_MAX_CHARS=80
```

不负责：

```text
不改心情/好感
不选工具
不改事实
不替代主 LLM 的最终表达
```
