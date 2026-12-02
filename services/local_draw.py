# services/local_draw.py
"""本地画图：不接算力机 / `NODE_DRAW=0` 时，直接调本机 ComfyUI。

链路（和 node.py 的 process_draw_task 等价，但全在本机）：
  中文描述 →（服务器已翻好 tags）→ 填 comfy_workflows/<mode>.json 占位符
          → POST {LOCAL_COMFY_URL}/prompt → 轮询 /history → /view 下载 png

配置（.env）：
  LOCAL_COMFY_URL=http://127.0.0.1:8188   本机 ComfyUI 地址
  LOCAL_SD_MODEL=NoobAI-XL-v1.1.safetensors
  LOCAL_SD_WIDTH=1024 / LOCAL_SD_HEIGHT=1024
  LOCAL_SD_STEPS=28 / LOCAL_SD_CFG=5.5
  LOCAL_SD_SAMPLER=euler_ancestral / LOCAL_SD_SCHEDULER=normal
  LOCAL_SD_NEGATIVE=...
  LOCAL_SD_LORAS=name:0.8,name2:0.6       （留空 = 不用 LoRA）
  LOCAL_SD_UPSCALER=4x-UltraSharp.pth     （留空 = 跳过放大节点）
  LOCAL_SD_TIMEOUT=600
  LOCAL_COMFY_WORKFLOW_DIR=comfy_workflows

失败一律抛 RuntimeError（调用方显示原因），不吞异常。
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import time
from pathlib import Path

try:
    from nonebot import logger
except Exception:  # pragma: no cover
    import logging
    logger = logging.getLogger(__name__)

BASE = (os.getenv("LOCAL_COMFY_URL", "") or "").rstrip("/")
WORKFLOW_DIR = Path(os.getenv("LOCAL_COMFY_WORKFLOW_DIR", "comfy_workflows"))
OUT_DIR = Path(os.getenv("LOCAL_DRAW_DIR", "data/temp_draw"))
TIMEOUT = max(30.0, float(os.getenv("LOCAL_SD_TIMEOUT", "600") or 600))

MODEL = os.getenv("LOCAL_SD_MODEL", "NoobAI-XL-v1.1.safetensors")
WIDTH = int(float(os.getenv("LOCAL_SD_WIDTH", "1024") or 1024))
HEIGHT = int(float(os.getenv("LOCAL_SD_HEIGHT", "1024") or 1024))
STEPS = int(float(os.getenv("LOCAL_SD_STEPS", "28") or 28))
I2I_STEPS = int(float(os.getenv("LOCAL_SD_I2I_STEPS", "32") or 32))
CFG = float(os.getenv("LOCAL_SD_CFG", "5.5") or 5.5)
SAMPLER = os.getenv("LOCAL_SD_SAMPLER", "euler_ancestral")
SCHEDULER = os.getenv("LOCAL_SD_SCHEDULER", "normal")
QUALITY = os.getenv(
    "LOCAL_SD_QUALITY",
    "masterpiece, best quality, newest, absurdres, highres, safe")
NEGATIVE = os.getenv(
    "LOCAL_SD_NEGATIVE",
    "nsfw, nsfw content, explicit, worst quality, old, early, low quality, "
    "lowres, normal quality, jpeg artifacts, signature, username, watermark, "
    "logo, text, bad anatomy, bad hands, mutated hands, extra fingers, "
    "missing fingers, cropped, blurry, out of focus, rough sketch, messy lines")
IMG2IMG_DENOISE = float(os.getenv("LOCAL_SD_IMG2IMG_DENOISE", "0.62") or 0.62)
HI_SCALE = float(os.getenv("LOCAL_SD_HI_SCALE", "1.35") or 1.35)
HI_STEPS = int(float(os.getenv("LOCAL_SD_HI_STEPS", "14") or 14))
HI_DENOISE = float(os.getenv("LOCAL_SD_HI_DENOISE", "0.42") or 0.42)
UPSCALER = os.getenv("LOCAL_SD_UPSCALER", "")
LORAS = os.getenv("LOCAL_SD_LORAS", "")


def enabled() -> bool:
    return bool(BASE)


def _parse_loras(raw: str) -> list:
    out = []
    for part in str(raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        if ":" in part:
            n, w = part.rsplit(":", 1)
            try:
                out.append((n.strip(), float(w)))
                continue
            except Exception:
                pass
        out.append((part, 1.0))
    return out[:3]


def _load_workflow(mode: str) -> dict:
    """按模式加载模板；**不静默退回 txt2img**（否则用户以为画了图生图，其实是文生图）。"""
    p = WORKFLOW_DIR / f"{mode}.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:
            raise RuntimeError(f"workflow {p.name} 解析失败: {e}") from e
    if mode == "txt2img":
        raise RuntimeError(f"缺 {WORKFLOW_DIR}/txt2img.json（画图模板）")
    raise RuntimeError(
        f"本地没有 {mode}.json 模板（{WORKFLOW_DIR}/）。"
        f"先按 comfy_workflows/README.md 在 ComfyUI 里导出，或改用 /画图 文生图。")


def _fill(wf: dict, mode: str, prompt: str, image_name: str,
          width: int = 0, height: int = 0, negative: str = "") -> dict:
    w = int(width or WIDTH)
    h = int(height or HEIGHT)
    hi_w = int(round(w * HI_SCALE / 8) * 8)
    hi_h = int(round(h * HI_SCALE / 8) * 8)
    p = str(prompt or "").strip()
    if mode == "txt2img" and QUALITY and QUALITY not in p:
        p = f"{QUALITY}, {p}" if p else QUALITY
    neg = str(negative or NEGATIVE).strip() or NEGATIVE

    loras = _parse_loras(LORAS)
    values = {
        "__MODEL__": MODEL,
        "__PROMPT__": p,
        "__NEGATIVE__": neg,
        "__SEED__": random.randint(1, 2 ** 31 - 1),
        "__WIDTH__": w, "__HEIGHT__": h,
        "__STEPS__": STEPS if mode == "txt2img" else I2I_STEPS,
        "__CFG__": CFG,
        "__SAMPLER__": SAMPLER,
        "__SCHEDULER__": SCHEDULER,
        "__DENOISE__": IMG2IMG_DENOISE,
        "__HI_WIDTH__": hi_w, "__HI_HEIGHT__": hi_h,
        "__HI_STEPS__": HI_STEPS, "__HI_DENOISE__": HI_DENOISE,
        "__UPSCALER__": UPSCALER,
        "__CONTROL_STRENGTH__": 0.9,
        "__CONTROL_MODEL__": os.getenv("LOCAL_SD_CONTROL_MODEL", ""),
        "__IMAGE__": image_name or "",
    }
    for i in range(3):
        name, weight = loras[i] if i < len(loras) else ("None", 0.0)
        values[f"__LORA{i + 1}_NAME__"] = name
        values[f"__LORA{i + 1}_STRENGTH__"] = weight

    def walk(node):
        if isinstance(node, dict):
            for k, v in list(node.items()):
                if isinstance(v, str) and v in values:
                    node[k] = values[v]
                else:
                    walk(v)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(wf)
    _trim_lora_slots(wf, len(loras))
    if not UPSCALER:
        _drop_upscale(wf)
    if any(isinstance(n, dict) and n.get("class_type") == "ControlNetLoader"
           for n in wf.values()):
        if not values["__CONTROL_MODEL__"]:
            raise RuntimeError(
                f"{mode} 需要 ControlNet 模型：请在 .env 配 LOCAL_SD_CONTROL_MODEL"
                f"（ComfyUI 的 controlnet 文件名）")
    return wf


def _trim_lora_slots(wf: dict, n: int) -> None:
    slots = ["2", "3", "4"]
    keep = max(0, min(n, len(slots)))
    if keep == len(slots):
        return
    src = slots[keep - 1] if keep > 0 else "1"
    removed = set(slots[keep:])
    for nid in list(wf.keys()):
        if nid in removed:
            wf.pop(nid, None)
    for node in wf.values():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for k, v in list(inputs.items()):
            if isinstance(v, list) and len(v) == 2 and str(v[0]) in removed:
                inputs[k] = [src, v[1]]


def _drop_upscale(wf: dict) -> None:
    """没有放大模型时，跳过整条 HiRes 链，直接保存第一遍的 VAEDecode。

    不同模板节点编号不一样（txt2img 10/11/16、img2img 11/13/17、lineart 13/15/19），
    所以不能写死 id：找到 SaveImage 和 ImageUpscaleWithModel，把 SaveImage 的输入
    改到「放大节点上游的那个 VAEDecode」，再按可达性把孤儿节点全部删掉。
    """
    save_id = next((nid for nid, n in wf.items()
                    if isinstance(n, dict) and n.get("class_type") == "SaveImage"), "")
    ups_id = next((nid for nid, n in wf.items()
                   if isinstance(n, dict)
                   and n.get("class_type") == "ImageUpscaleWithModel"), "")
    if not save_id or not ups_id:
        return
    ups = wf.get(ups_id) or {}
    base = (ups.get("inputs") or {}).get("image")
    if not (isinstance(base, list) and len(base) == 2):
        return
    save = wf.get(save_id) or {}
    save.setdefault("inputs", {})["images"] = [str(base[0]), int(base[1])]

    # 从 SaveImage 往上走，只保留真正用得到的节点
    keep, stack = set(), [save_id]
    while stack:
        nid = str(stack.pop())
        if nid in keep or nid not in wf:
            continue
        keep.add(nid)
        node = wf.get(nid) or {}
        for v in (node.get("inputs") or {}).values():
            if isinstance(v, list) and len(v) == 2 and isinstance(v[0], (str, int)):
                stack.append(str(v[0]))
    for nid in list(wf.keys()):
        if str(nid) not in keep:
            wf.pop(nid, None)


async def _alive(client) -> bool:
    try:
        r = await client.get(f"{BASE}/system_stats", timeout=3)
        return r.status_code < 500
    except Exception:
        try:
            r = await client.get(f"{BASE}/", timeout=3)
            return r.status_code < 500
        except Exception:
            return False


async def _upload(client, path: Path) -> str:
    """把参考图传到 ComfyUI input 目录，返回它认识的 filename。"""
    name = f"qqbot_in_{int(time.time() * 1000)}{path.suffix or '.png'}"
    with open(path, "rb") as f:
        files = {"image": (name, f, "application/octet-stream")}
        data = {"overwrite": "true", "type": "input"}
        r = await client.post(f"{BASE}/upload/image", files=files, data=data, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"上传参考图失败 HTTP {r.status_code}: {r.text[:200]}")
    d = r.json() or {}
    return str(d.get("name") or d.get("filename") or name)


async def run(mode: str, prompt: str, *, image_path: str = "",
              width: int = 0, height: int = 0, negative: str = "") -> str:
    """画一张图，返回本地 png 路径。失败抛 RuntimeError。"""
    if not BASE:
        raise RuntimeError("没配 LOCAL_COMFY_URL（本地 ComfyUI 地址）")
    try:
        import httpx
    except Exception as e:
        raise RuntimeError(f"缺 httpx：{e}") from e

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(timeout=httpx.Timeout(TIMEOUT, connect=5)) as client:
        if not await _alive(client):
            raise RuntimeError(f"ComfyUI 没在听（{BASE}）")
        image_name = ""
        if mode != "txt2img" and image_path:
            p = Path(image_path)
            if not p.exists():
                raise RuntimeError(f"参考图不存在：{p}")
            image_name = await _upload(client, p)

        wf = _fill(_load_workflow(mode), mode, prompt, image_name, width, height, negative)
        payload = {"prompt": wf, "client_id": f"qqbot-local-{int(time.time() * 1000)}"}
        r = await client.post(f"{BASE}/prompt", json=payload, timeout=120)
        if r.status_code != 200:
            raise RuntimeError(f"ComfyUI /prompt HTTP {r.status_code}: {r.text[:300]}")
        prompt_id = (r.json() or {}).get("prompt_id")
        if not prompt_id:
            raise RuntimeError(f"ComfyUI 没返回 prompt_id: {r.text[:200]}")
        logger.info(f"[DRAW] 本地 ComfyUI 已提交 prompt_id={prompt_id}")

        deadline = time.time() + TIMEOUT
        while time.time() < deadline:
            await asyncio.sleep(2)
            try:
                h = (await client.get(f"{BASE}/history/{prompt_id}", timeout=15)).json()
            except Exception:
                continue
            item = h.get(prompt_id)
            if not item:
                continue
            status = item.get("status") or {}
            if status.get("status_str") == "error":
                msgs = []
                for m in status.get("messages") or []:
                    if isinstance(m, list) and len(m) >= 2 and isinstance(m[1], dict):
                        em = str(m[1].get("exception_message") or "").strip()
                        if em:
                            msgs.append(em)
                raise RuntimeError("ComfyUI 执行出错：" + ("; ".join(msgs)[:600] or "unknown"))
            if not status.get("completed"):
                continue
            for out in (item.get("outputs") or {}).values():
                for im in (out.get("images") or []):
                    fname = im.get("filename")
                    if not fname:
                        continue
                    dl = await client.get(f"{BASE}/view", params={
                        "filename": fname,
                        "subfolder": im.get("subfolder") or "",
                        "type": im.get("type") or "output",
                    }, timeout=120)
                    if dl.status_code != 200:
                        continue
                    dst = OUT_DIR / f"draw_{prompt_id}.png"
                    dst.write_bytes(dl.content)
                    if dst.stat().st_size > 1024:
                        return str(dst)
            raise RuntimeError("ComfyUI 执行完成但没找到输出图")
    raise RuntimeError(f"画图超时（>{int(TIMEOUT)}s），ComfyUI 可能卡住了")


def status_text() -> str:
    if not BASE:
        return "· 本地画图：未配置（LOCAL_COMFY_URL 为空）"
    return f"· 本地画图：{BASE}｜模型 {MODEL}｜{WIDTH}x{HEIGHT}"
