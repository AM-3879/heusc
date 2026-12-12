"""Detect the machine, then recommend settings that fit it.

This is what makes the defaults "changeable based on the laptop specs":
:func:`recommend` is recomputed every launch, so swap the RAM stick / move to
a new laptop and the suggested model, threads and context resize automatically.
Your explicit overrides still win (see ``store.py``).
"""
from __future__ import annotations

import platform
import re
import shutil
import subprocess
from dataclasses import dataclass, asdict

import psutil


@dataclass
class Hardware:
    os: str
    cpu: str
    physical_cores: int
    logical_cores: int
    ram_gb: float
    gpu: str
    vram_gb: float
    disk: str  # "usb" | "nvme" | "sata" | "unknown"

    def as_dict(self) -> dict:
        return asdict(self)


def _run(cmd: list[str]) -> str:
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, timeout=5
        ).stdout.strip()
    except Exception:
        return ""


def _cpu_name() -> str:
    if platform.system() == "Linux":
        try:
            with open("/proc/cpuinfo", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if "model name" in line:
                        return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or platform.machine() or "unknown"


def _ram_gb() -> float:
    try:
        return round(psutil.virtual_memory().total / (1024 ** 3), 1)
    except Exception:
        return 0.0


def _gpu() -> tuple[str, float]:
    # NVIDIA (Linux or Windows)
    if shutil.which("nvidia-smi"):
        out = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"])
        if out:
            name, _, mem = out.partition(",")
            match = re.search(r"([\d.]+)", mem)
            vram = round(float(match.group(1)) / 1024, 1) if match else 0.0
            return name.strip(), vram

    # Anything else on Linux via lspci
    if platform.system() == "Linux" and shutil.which("lspci"):
        for line in _run(["lspci"]).splitlines():
            low = line.lower()
            if any(k in low for k in ("vga", "3d controller", "display")):
                return line.split(":", 2)[-1].strip(), 0.0

    return "none", 0.0


def _disk() -> str:
    if platform.system() != "Linux":
        return "unknown"
    src = _run(["findmnt", "-no", "SOURCE", "/"])
    match = re.match(r"/dev/([A-Za-z]+)", src)
    if not match:
        return "unknown"
    dev = "/dev/" + match.group(1)
    tran = _run(["lsblk", "-no", "TRAN", dev]).split("\n")[0].strip().lower()
    if tran == "usb":
        return "usb"
    if tran == "nvme":
        return "nvme"
    if tran in ("sata", "ata"):
        return "sata"
    return tran or "unknown"


def detect() -> Hardware:
    gpu, vram = _gpu()
    return Hardware(
        os=f"{platform.system()} {platform.release()}",
        cpu=_cpu_name(),
        physical_cores=psutil.cpu_count(logical=False) or 1,
        logical_cores=psutil.cpu_count(logical=True) or 1,
        ram_gb=_ram_gb(),
        gpu=gpu,
        vram_gb=vram,
        disk=_disk(),
    )


def _local_model(ram: float) -> dict:
    """Pick a local model + context that fits the RAM budget."""
    if ram < 8:
        return {"enabled": True, "name": "qwen2.5:1.5b", "context": 2048, "gpu_layers": 0}
    if ram < 16:
        return {"enabled": True, "name": "qwen2.5:1.5b", "context": 4096, "gpu_layers": 0}
    if ram < 32:
        return {"enabled": True, "name": "qwen2.5:3b", "context": 4096, "gpu_layers": 0}
    return {"enabled": True, "name": "phi3.5:3.8b", "context": 8192, "gpu_layers": 0}


def recommend(hw: Hardware) -> dict:
    """Return setting-key -> recommended-value for this exact machine."""
    ram = hw.ram_gb or 0.0
    cores = max(1, hw.physical_cores or 4)
    vram = hw.vram_gb or 0.0

    local = _local_model(ram)
    rec: dict = {
        "model.local.enabled": local["enabled"],
        "model.local.name": local["name"],
        "model.local.context": local["context"],
        "model.local.gpu_layers": local["gpu_layers"],
        "model.local.threads": cores,
        "perf.max_tasks": 1,
        "perf.cache_mb": 256 if ram < 16 else 512,
        "model.cloud.enabled": True,
    }

    # A GPU changes the whole budget.
    if vram >= 12:
        rec.update({
            "model.local.name": "llama3.2:3b",
            "model.local.context": 8192,
            "model.local.gpu_layers": 128,
        })
    elif vram >= 6:
        rec.update({"model.local.context": 8192, "model.local.gpu_layers": 128})
    elif vram >= 3:
        rec.update({"model.local.gpu_layers": min(128, int(vram * 8))})

    return rec
