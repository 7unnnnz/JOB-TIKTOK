import asyncio
import subprocess
import shutil
import time
import psutil
from typing import Dict, Any, Optional, Tuple
from app.core.config import settings
from app.schemas.system import SystemMetricsResponse

_NVENC_CACHE: Optional[bool] = None
_GPU_CACHE: Tuple[float, Dict[str, Any]] = (0.0, {"name": None, "util": None, "mem_used": None, "mem_total": None})


def check_nvenc_available(force_refresh: bool = False) -> bool:
    """Checks whether FFmpeg with h264_nvenc is available (cached to avoid repeated subprocess spawns)."""
    global _NVENC_CACHE
    if _NVENC_CACHE is not None and not force_refresh:
        return _NVENC_CACHE
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        _NVENC_CACHE = False
        return False
    try:
        res = subprocess.run(
            [ffmpeg_bin, "-encoders"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=5
        )
        _NVENC_CACHE = "h264_nvenc" in res.stdout
        return _NVENC_CACHE
    except Exception:
        _NVENC_CACHE = False
        return False


def get_gpu_metrics() -> Dict[str, Any]:
    """Reads NVIDIA GPU statistics via nvidia-smi with 3s TTL cache."""
    global _GPU_CACHE
    now = time.time()
    if now - _GPU_CACHE[0] < 3.0:
        return _GPU_CACHE[1]

    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        res_empty = {"name": None, "util": None, "mem_used": None, "mem_total": None}
        _GPU_CACHE = (now, res_empty)
        return res_empty
    
    try:
        res = subprocess.run(
            [
                nvidia_smi,
                "--query-gpu=name,utilization.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits"
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=5
        )
        if res.returncode == 0 and res.stdout.strip():
            parts = [p.strip() for p in res.stdout.strip().split(",")]
            if len(parts) >= 4:
                data = {
                    "name": parts[0],
                    "util": float(parts[1]),
                    "mem_used": float(parts[2]),
                    "mem_total": float(parts[3])
                }
                _GPU_CACHE = (now, data)
                return data
    except Exception:
        pass
    res_empty = {"name": None, "util": None, "mem_used": None, "mem_total": None}
    _GPU_CACHE = (now, res_empty)
    return res_empty


async def get_system_metrics_async() -> SystemMetricsResponse:
    """Non-blocking wrapper so FastAPI polling routes never stall the event loop."""
    return await asyncio.to_thread(get_system_metrics)

def get_system_metrics() -> SystemMetricsResponse:
    cpu_pct = psutil.cpu_percent(interval=None)
    mem = psutil.virtual_memory()
    ram_pct = mem.percent
    ram_used_gb = round(mem.used / (1024 ** 3), 2)
    ram_total_gb = round(mem.total / (1024 ** 3), 2)

    gpu = get_gpu_metrics()
    nvenc = check_nvenc_available()
    is_throttled = (ram_pct > settings.RAM_LIMIT_PCT) or (cpu_pct > settings.CPU_LIMIT_PCT)

    return SystemMetricsResponse(
        cpu_percent=cpu_pct,
        ram_percent=ram_pct,
        ram_used_gb=ram_used_gb,
        ram_total_gb=ram_total_gb,
        gpu_name=gpu["name"],
        gpu_util_percent=gpu["util"],
        gpu_memory_used_mb=gpu["mem_used"],
        gpu_memory_total_mb=gpu["mem_total"],
        ffmpeg_nvenc_available=nvenc,
        is_resource_throttled=is_throttled
    )
