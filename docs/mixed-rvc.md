# 男女对唱 RVC（mixed_rvc）设计

2026-12-03 用户定稿。**只做轮流唱；同时唱的那段只走女声。**
单独一条路径，不改普通翻唱 / card_audio / video_understand。

## 1. 用户原话

> 「先人声分离，然后语音识别下是否为男女分饰唱的歌。如果不是走我们原来的翻唱，
> 如果是就女声走我们原来翻唱，bgm 跟女声调走，等于说这部分还是原来逻辑，
> 而男声需要跟着 bgm 的调对一下。往上走个几个对首调变完再补上男声轨。
> 我们只做轮流唱的，如果同时唱那段就只走女声。」

## 2. 流程

```text
原曲
→ split：人声 / 伴奏
→ 语音识别 + 性别分段：
   · 不是男女轮流唱 → 回退原来的单音色翻唱
   · 是男女轮流唱 → 继续
→ 女声段：
   · 走原来的翻唱逻辑（女声 RVC）
   · 测女声 F0/调性，BGM 跟女声调走
→ 男声段：
   · **也用 kiki 变，走男声→女声那条路**（不另配男声模型）
   · 先得到男声处理需要的原始半音数（通常 +6~+12）
   · **再拿 BGM 的调做基准**，在 `BGM shift + 12*n` 里选落点
   · 不是去对齐女声的旋律；是保证和 BGM 同时响时不出现四度/六度离调
→ 把女声轨 + 男声轨补回 BGM
→ 混音 / limiter
```

同时唱（重叠）段：

```text
不拆，直接只保留女声 RVC 轨；男声不硬拆。
```

## 3. 依赖

当前算力机能力：

```text
audio_separation / split / rvc / rvc_mix / probe
```

缺：

```text
逐段性别判断（F0 分段即可，不要求 speaker diarization）
```

不需要独立男声模型：男声段仍然用 `kikiv2`，只是 pitch 走
`pitch_from_f0(..., "male")`，把男声抬到女声区，听感是「两个女生对唱」。
同时唱的重叠段不拆，直接只走女声。

节点需要回传：

```json
{
  "segments": [
    {"start": 0.0, "end": 12.3, "gender": "female", "overlap": false},
    {"start": 12.3, "end": 25.0, "gender": "male", "overlap": false},
    {"start": 25.0, "end": 30.0, "gender": "mixed", "overlap": true}
  ]
}
```

## 4. 边界

- 不改普通 `/翻唱`、`card_audio`、`video_understand`；
- 只在 `mixed_cover` 任务里启用；
- 分段失败/重叠过多 → 回退单音色，并告诉用户；
- 男声 pitch 以 BGM/女声调为基准，不单独乱移调。

## 5. node 任务

```json
{
  "type": "mixed_cover",
  "input": "服务器上的歌曲路径",
  "source_url": "可选，优先直连源站",
  "with_inst": true,
  "f0_method": "rmvpe",
  "index_rate": 0.5,
  "rms_mix_rate": 0.25,
  "protect": 0.25
}
```

`mixed_cover` 复用 `cover` 的下载 / Demucs / 伴奏 / 混音 / 回传，
只把中间那一步 RVC 换成「逐段 RVC」。模型仍是 `kikiv2`，不需要
`RVC_MODEL_MALE`。

`cover` 和 `rvc` 现在都默认先判一次：

```text
单独男 / 单独女 → 原来的单音色处理
男女都唱        → mixed_cover
```

`cover` 传 `"mixed": false` 可以强制关闭自动判断；`rvc` 传
`"detect_mixed": false` 可以关闭（TTS 这类单人声建议关掉，省一次 F0）。

可调：

```bash
MIXED_MIN_SEG_SEC=0.8       # 短于它的段并进邻居
MIXED_MIN_TOTAL_SEC=2.0     # 男女任一声部少于它 → 回退单音色
MIXED_MAX_SEGMENTS=24       # 段太多 → 回退，避免 RVC 调用过多
```

日志里会看到：

```text
🎭 [MIXED] F0 分段：6 段｜男 3 段/12.0s｜女 3 段/12.0s
🎭 [MIXED] 女声段处理 → BGM +0 半音
🎭 [MIXED] 男声段处理原始 +12；跟 BGM +0 对调，取 +12（相对 BGM +12，同调八度）
   ·    0.0-  12.0s female p50=220Hz pitch=+0
   ·   12.0-  24.0s male   p50=120Hz pitch=+12
```
