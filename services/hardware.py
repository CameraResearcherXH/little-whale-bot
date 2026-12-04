# services/hardware.py
"""硬件探测 + 本地小模型推荐。

为什么不是固定 Qwen 2.5 7B：
  · 7B 4-bit 至少约 6~8GB 显存；很多人只有 4GB / 核显 / 纯 CPU。
  · 子 agent 只做意图、摘要、压缩，1.5B / 3B 就够用；
    主回复仍然走云端大模型。
  · 所以按显存 / 内存推荐，不按一个固定型号。

只读探测，不改任何配置。
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class GpuInfo:
    name: str
    vram_gb: float


@dataclass
class HardwareProfile:
    os: str
    arch: str
    cpu_count: int
    ram_gb: float
    gpus: list[GpuInfo] = field(default_factory=list)
    disk_free_gb: float = 0.0
    apple_silicon: bool = False

    @property
    def max_vram_gb(self) -> float:
        return max((g.vram_gb for g in self.gpus), default=0.0)

    def summary(self) -> str:
        gpu = "、".join(f"{g.name} {g.vram_gb:.0f}G" for g in self.gpus) or "无独显"
        return (f"{self.os}/{self.arch}｜CPU {self.cpu_count} 核｜"
                f"内存 {self.ram_gb:.0f}G｜{gpu}｜磁盘剩余 {self.disk_free_gb:.0f}G")


def detect(root: str | Path = ".") -> HardwareProfile:
    os_name = platform.system().lower()
    arch = platform.machine().lower()
    return HardwareProfile(
        os=os_name,
        arch=arch,
        cpu_count=max(1, os.cpu_count() or 1),
        ram_gb=_ram_gb(os_name),
        gpus=_gpus(),
        disk_free_gb=_disk_free(root),
        apple_silicon=(os_name == "darwin" and arch in ("arm64", "aarch64")),
    )


def recommend(profile: HardwareProfile | None = None) -> dict:
    """返回推荐模型和 env 行。

    原则：
      · 先看显存；显存不够再看内存；都不够就纯云端。
      · 子 agent 优先小模型，不追求 7B。
    """
    p = profile or detect()
    vram = p.max_vram_gb
    ram = p.ram_gb

    if vram >= 24:
        model, tier = "qwen2.5:14b", "gpu-24g"
        why = "显存 ≥24G，可跑 14B（7B 更快）"
    elif vram >= 12:
        model, tier = "qwen2.5:7b", "gpu-12g"
        why = "显存 12~23G，7B 4-bit 稳定"
    elif vram >= 8:
        model, tier = "qwen2.5:7b", "gpu-8g"
        why = "显存 8~11G，7B 4-bit 可跑，慢一点"
    elif vram >= 4:
        model, tier = "qwen2.5:3b", "gpu-4g"
        why = "显存 4~7G，3B 更稳；7B 可能 OOM"
    elif p.apple_silicon and ram >= 16:
        model, tier = "qwen2.5:7b", "apple-16g"
        why = "Apple Silicon 统一内存 ≥16G，7B 可用"
    elif ram >= 32:
        model, tier = "qwen2.5:7b", "cpu-32g"
        why = "纯 CPU 32G 内存，7B 能跑但慢；建议 3B 更快"
    elif ram >= 16:
        model, tier = "qwen2.5:3b", "cpu-16g"
        why = "纯 CPU 16G 内存，3B 更现实"
    elif ram >= 8:
        model, tier = "qwen2.5:1.5b", "cpu-8g"
        why = "内存 8~15G，1.5B 只做分类/摘要"
    else:
        model, tier = "", "cloud"
        why = "内存 <8G，不建议本地模型；子 agent 走云端"

    vector = bool(ram >= 8 and model)
    timeout = 2.5 if vram >= 8 or p.apple_silicon else 8.0
    return {
        "model": model,
        "tier": tier,
        "why": why,
        "vector": vector,
        "agent_timeout": timeout,
        "profile": p,
        "env": _env_lines(p, model, vector, timeout),
    }


def env_lines(p: HardwareProfile, model: str, vector: bool, timeout: float) -> list[str]:
    return _env_lines(p, model, vector, timeout)


def _env_lines(p: HardwareProfile, model: str, vector: bool, timeout: float) -> list[str]:
    lines = [
        "# ===== 本机推荐（scripts/recommend_model.py 生成）=====",
        "NODE_COMPUTE=0",
        "NODE_RAG=0",
        "NODE_LIBRARY=0",
        "NODE_REFLECT=0",
        "NODE_DRAW=0",
        "NODE_COVER=0",
        "NODE_TTS=0",
        "LOCAL_LLM_URL=http://127.0.0.1:11434/v1/chat/completions",
    ]
    if model:
        lines += [
            f"LOCAL_LLM_MODEL={model}",
            f"LOCAL_AGENT_MODEL={model}",
            f"LOCAL_AGENT_TIMEOUT={timeout:g}",
        ]
    else:
        lines += [
            "# 本机不建议跑本地模型：LOCAL_LLM_MODEL 留空",
            "# 子 agent 走云端（或改用 node）",
        ]
    lines += [
        f"LOCAL_RAG_VECTOR={1 if vector else 0}",
        "LOCAL_EMBED_MODEL=bge-m3",
        "LLM_QUOTA_DEFAULT=1000000",
    ]
    if not vector:
        lines.append("# 内存不足，向量索引关闭；检索走 BM25")
    return lines


def _ram_gb(os_name: str) -> float:
    try:
        if os_name == "linux":
            for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
                if line.startswith("MemTotal:"):
                    kb = float(line.split()[1])
                    return round(kb / 1024 / 1024, 1)
        if os_name == "darwin":
            out = _run(["sysctl", "-n", "hw.memsize"])
            if out:
                return round(float(out.strip()) / 1024 ** 3, 1)
        if os_name == "windows":
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return round(stat.ullTotalPhys / 1024 ** 3, 1)
    except Exception:
        pass
    return 0.0


def _gpus() -> list[GpuInfo]:
    out = _run([
        "nvidia-smi",
        "--query-gpu=name,memory.total",
        "--format=csv,noheader,nounits",
    ])
    if not out:
        return []
    gpus = []
    for line in out.splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) < 2:
            continue
        try:
            mb = float(parts[1])
        except Exception:
            continue
        gpus.append(GpuInfo(name=parts[0], vram_gb=round(mb / 1024, 1)))
    return gpus


def _disk_free(root: str | Path) -> float:
    try:
        return round(shutil.disk_usage(str(Path(root))).free / 1024 ** 3, 1)
    except Exception:
        return 0.0


def _run(cmd: list[str]) -> str:
    try:
        p = subprocess.run(
            cmd, capture_output=True, text=True, timeout=3,
            encoding="utf-8", errors="ignore",
        )
        return p.stdout.strip() if p.returncode == 0 else ""
    except Exception:
        return ""
