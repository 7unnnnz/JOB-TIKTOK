from typing import Optional
from datetime import datetime
from pydantic import BaseModel, Field

class ProxyBase(BaseModel):
    name: str
    protocol: str = "HTTP"
    host: str
    port: int
    username: Optional[str] = None
    proxy_type: str = "VN_STATIC_RESIDENTIAL"
    rotate_url: Optional[str] = None
    country_code: str = "VN"
    timezone: str = "Asia/Ho_Chi_Minh"
    max_accounts: int = 1

class ProxyCreate(ProxyBase):
    password: Optional[str] = None

class ProxyUpdate(BaseModel):
    name: Optional[str] = None
    protocol: Optional[str] = None
    host: Optional[str] = None
    port: Optional[int] = None
    username: Optional[str] = None
    password: Optional[str] = None
    proxy_type: Optional[str] = None
    rotate_url: Optional[str] = None
    country_code: Optional[str] = None
    status: Optional[str] = None
    max_accounts: Optional[int] = None

class ProxyResponse(ProxyBase):
    id: int
    last_checked_ip: Optional[str] = None
    latency_ms: Optional[int] = None
    status: str
    last_fraud_score: Optional[int] = None
    last_trust_grade: Optional[str] = None
    last_ip_type: Optional[str] = None
    last_isp: Optional[str] = None
    trust_checked_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}

class ProxyCheckResult(BaseModel):
    proxy_id: int
    is_alive: bool
    public_ip: Optional[str] = None
    country_code: Optional[str] = None
    is_vn: bool
    latency_ms: Optional[int] = None
    detected_protocol: Optional[str] = None
    message: str

class BulkProxyImportRequest(BaseModel):
    raw_text: str = Field(..., description="Mỗi dòng 1 proxy: ip:port, ip:port:user:pass, user:pass@ip:port, v.v.")
    default_protocol: str = "HTTP"
    proxy_type: str = "VN_STATIC_RESIDENTIAL"
    name_prefix: Optional[str] = "Proxy_VN"
    auto_check: bool = False
