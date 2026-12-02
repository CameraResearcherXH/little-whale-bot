#!/usr/bin/env bash
# scripts/local_cover_demucs_rvc.sh —— 本地翻唱参考实现（Linux/macOS）
#
# 被 services/local_cover.py 调用：
#   local_cover_demucs_rvc.sh <输入音频> <输出文件>
#   env: COVER_TITLE / COVER_GENDER / COVER_PITCH / COVER_WITH_INST
#
# 依赖：
#   pip install demucs
#   ffmpeg
#   RVC：https://github.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI
#        装好后把 RVC_INFER_CMD 指向 infer_cli.py，RVC_MODEL 指向 .pth
#
# 在 .env 里：
#   LOCAL_COVER_CMD=/绝对路径/scripts/local_cover_demucs_rvc.sh
#   RVC_INFER_CMD=/opt/RVC/infer_cli.py
#   RVC_MODEL=/opt/RVC/assets/weights/kiki.pth
#   RVC_INDEX=/opt/RVC/logs/kiki/added_IVF256_Flat_nprobe_1.index
#   RVC_PITCH=0
#
# 没装 RVC 时会明确失败（不会拿「只分离了人声」冒充翻唱）。
set -euo pipefail

IN="${1:?输入音频}"
OUT="${2:?输出文件}"
WITH_INST="${COVER_WITH_INST:-1}"
PITCH="${COVER_PITCH:-${RVC_PITCH:-0}}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

command -v ffmpeg >/dev/null || { echo "缺 ffmpeg" >&2; exit 3; }
command -v demucs >/dev/null || { echo "缺 demucs：pip install demucs" >&2; exit 3; }

echo "[local-cover] 分离人声/伴奏…" >&2
demucs -n htdemucs --two-stems=vocals -o "$TMP" "$IN" >/dev/null

VOCAL="$(find "$TMP" -name 'vocals.wav' | head -1)"
INST="$(find "$TMP" -name 'no_vocals.wav' | head -1)"
[ -n "$VOCAL" ] || { echo "Demucs 没产出 vocals.wav" >&2; exit 4; }

if [ -z "${RVC_INFER_CMD:-}" ] || [ -z "${RVC_MODEL:-}" ]; then
  echo "只做了人声分离，未配置 RVC（RVC_INFER_CMD / RVC_MODEL）。" >&2
  echo "装好 RVC 后再试；或把 NODE_COVER 改回 1 用算力机。" >&2
  exit 5
fi

echo "[local-cover] RVC 变声（pitch=$PITCH）…" >&2
python "$RVC_INFER_CMD" \
  --input "$VOCAL" \
  --output "$TMP/vocal_rvc.wav" \
  --model "$RVC_MODEL" \
  ${RVC_INDEX:+--index "$RVC_INDEX"} \
  --pitch "$PITCH" \
  ${RVC_F0_METHOD:+--f0-method "$RVC_F0_METHOD"}

if [ "$WITH_INST" = "1" ] && [ -n "$INST" ]; then
  echo "[local-cover] 混音…" >&2
  ffmpeg -y -i "$TMP/vocal_rvc.wav" -i "$INST" \
    -filter_complex "[0:a]volume=1.0[v];[1:a]volume=0.75[i];[v][i]amix=inputs=2:duration=longest" \
    -b:a 320k "$OUT" >/dev/null 2>&1
else
  cp "$TMP/vocal_rvc.wav" "$OUT"
fi

[ -s "$OUT" ] || { echo "没有产出成品" >&2; exit 6; }
echo "[local-cover] 完成：$OUT" >&2
