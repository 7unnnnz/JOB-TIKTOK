from typing import Optional, Dict, Any
from pydantic import BaseModel

class SystemMetricsResponse(BaseModel):
    cpu_percent: float
    ram_percent: float
    ram_used_gb: float
    ram_total_gb: float
    gpu_name: Optional[str] = None
    gpu_util_percent: Optional[float] = None
    gpu_memory_used_mb: Optional[float] = None
    gpu_memory_total_mb: Optional[float] = None
    ffmpeg_nvenc_available: bool = False
    is_resource_throttled: bool = False

class DashboardOverviewResponse(BaseModel):
    total_accounts: int
    warming_accounts: int
    active_accounts: int
    need_human_accounts: int
    suspect_shadowban_accounts: int
    target_reached_accounts: int
    total_proxies: int
    alive_proxies: int
    system_metrics: SystemMetricsResponse
