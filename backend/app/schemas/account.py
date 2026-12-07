from typing import Optional, Dict, Any, List, Literal
from datetime import datetime
import json
from pydantic import BaseModel, Field, computed_field

class AccountBase(BaseModel):
    batch_name: Optional[str] = None
    niche_id: Optional[int] = None
    proxy_id: Optional[int] = None
    browser_engine: str = "PATCHRIGHT"
    email: Optional[str] = None
    username: Optional[str] = None
    display_name: Optional[str] = None
    bio: Optional[str] = None
    dedicated_video_folder: Optional[str] = None
    notes: Optional[str] = None

class AccountCreate(AccountBase):
    cookie_raw: Optional[str] = Field(None, description="Raw cookies (JSON, Netscape, or Header string)")
    password: Optional[str] = None
    two_factor_secret: Optional[str] = None
    target_slot: Optional[int] = Field(None, ge=1)

class AccountUpdate(BaseModel):
    batch_name: Optional[str] = None
    niche_id: Optional[int] = None
    proxy_id: Optional[int] = None
    browser_engine: Optional[str] = None
    username: Optional[str] = None
    display_name: Optional[str] = None
    bio: Optional[str] = None
    avatar_path: Optional[str] = None
    dedicated_video_folder: Optional[str] = None
    status: Optional[str] = None
    cookie_status: Optional[str] = None
    notes: Optional[str] = None
    cookie_raw: Optional[str] = None

class AccountResponse(AccountBase):
    id: int
    profile_dir_path: str
    fingerprint_config_json: Optional[str] = None
    cookie_status: str
    status: str
    avatar_path: Optional[str] = None
    warmup_started_at: Optional[datetime] = None
    warmup_completed_at: Optional[datetime] = None
    last_active_at: Optional[datetime] = None
    followers_count: int
    following_count: int
    total_likes: int
    total_videos: int
    avg_recent_views: float
    consecutive_low_view_videos: int
    readiness_group: Optional[str] = "WARMUP"
    readiness_reason: Optional[str] = None
    is_archived: bool = False
    slot_number: Optional[int] = None
    has_avatar: Optional[bool] = None
    has_bio: Optional[bool] = None
    profile_checked_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def debug_port(self) -> int:
        if self.fingerprint_config_json:
            try:
                p = json.loads(self.fingerprint_config_json).get("debug_port")
                if p:
                    return int(p)
            except Exception:
                pass
        return 9222 + self.id

    @computed_field
    @property
    def fingerprint_depth_ok(self) -> bool:
        if not self.fingerprint_config_json:
            return False
        try:
            fp = json.loads(self.fingerprint_config_json)
            needed = ("userAgent", "clientRectsNoiseSeed", "mediaDevices", "geolocation")
            return all(bool(fp.get(k)) for k in needed)
        except Exception:
            return False

    @computed_field
    @property
    def fingerprint_risk_score(self) -> int:
        if not self.fingerprint_config_json:
            return 35
        try:
            from app.services.fingerprint_generator import validate_hardware_fingerprint
            fp = json.loads(self.fingerprint_config_json)
            return int(validate_hardware_fingerprint(fp, has_proxy=bool(self.proxy_id)).get("risk_score", 0))
        except Exception:
            return 25

    model_config = {"from_attributes": True}

class CookieImportItem(BaseModel):
    username: Optional[str] = None
    cookie_raw: str
    batch_name: Optional[str] = "Batch_Import"
    proxy_id: Optional[int] = None
    niche_id: Optional[int] = None
    dedicated_video_folder: Optional[str] = None

class BulkCookieImportRequest(BaseModel):
    items: List[CookieImportItem]

class BulkAccountTextImportRequest(BaseModel):
    raw_text: str = Field(..., description="Văn bản danh sách tài khoản định dạng username|password|cookie|email|...")
    batch_name: Optional[str] = "Batch_01"
    niche_id: Optional[int] = None
    proxy_id: Optional[int] = None
    auto_assign_proxies: bool = True
    browser_engine: str = "PATCHRIGHT"
    target_slots: Optional[List[int]] = None


class BulkArchiveAccountsRequest(BaseModel):
    account_ids: List[int] = Field(..., min_length=1)
    archived: bool = True

class BulkManualTakeoverRequest(BaseModel):
    account_ids: Optional[List[int]] = None
    max_accounts: int = Field(10, ge=1, le=20)
    cols: int = Field(5, ge=1, le=10)
    rows: int = Field(2, ge=1, le=5)
    monitor: str = Field("primary", description="Monitor to display on: 'primary' or 'secondary'")

class BulkManualTakeoverCloseRequest(BaseModel):
    account_ids: Optional[List[int]] = None

class SetupProfileRequest(BaseModel):
    avatar_path: Optional[str] = None
    display_name: Optional[str] = None
    bio: Optional[str] = None
    username: Optional[str] = None
    headless: bool = True
    monitor: str = Field("primary", description="Monitor: 'primary' or 'secondary'")
    update_avatar: bool = True
    update_bio: bool = False
    only_missing: bool = False
    avatar_source_mode: Literal["folder", "ai"] = "folder"
    avatar_folder_path: Optional[str] = None
    ai_avatar_prompt: Optional[str] = None

class BulkSetupProfileRequest(BaseModel):
    account_ids: Optional[List[int]] = None
    max_accounts: int = Field(50, ge=1, le=200)
    headless: bool = True
    monitor: str = Field("primary", description="Monitor: 'primary' or 'secondary'")
    concurrency: int = Field(4, ge=1, le=10)
    rotate_group_batches: bool = Field(True, description="Xoay vòng từng đợt 3-4 nick ngẫu nhiên trong nhóm cho đến hết")
    min_minutes: float = Field(10.0, ge=0.5, le=120.0, description="Thời gian tối thiểu mỗi nick (phút)")
    max_minutes: float = Field(15.0, ge=0.5, le=120.0, description="Thời gian tối đa mỗi nick (phút)")
    update_avatar: bool = True
    update_bio: bool = False
    only_missing: bool = False
    avatar_source_mode: Literal["folder", "ai"] = "folder"
    avatar_folder_path: Optional[str] = None
    ai_avatar_prompt: Optional[str] = None


class CheckProfileAssetsRequest(BaseModel):
    account_ids: Optional[List[int]] = None
    headless: bool = True
    monitor: str = Field("secondary", description="Monitor: 'primary' or 'secondary'")
    concurrency: int = Field(3, ge=1, le=5)

class RunFypRequest(BaseModel):
    video_count: Optional[int] = Field(None, ge=1, le=500)
    continuous: bool = True
    headless: bool = True
    monitor: str = Field("primary", description="Monitor: 'primary' or 'secondary'")

class BulkRunFypRequest(BaseModel):
    account_ids: Optional[List[int]] = None
    max_accounts: int = Field(50, ge=1, le=200)
    video_count_per_account: Optional[int] = Field(None, ge=1, le=500)
    continuous: bool = True
    headless: bool = True
    monitor: str = Field("primary", description="Monitor: 'primary' or 'secondary'")
    concurrency: int = Field(4, ge=1, le=10)
    rotate_group_batches: bool = Field(True, description="Xoay vòng từng đợt 3-4 nick ngẫu nhiên trong nhóm cho đến hết")
    min_minutes: float = Field(10.0, ge=0.5, le=120.0, description="Thời gian tối thiểu mỗi nick (phút)")
    max_minutes: float = Field(15.0, ge=0.5, le=120.0, description="Thời gian tối đa mỗi nick (phút)")

class StopFypRequest(BaseModel):
    account_ids: Optional[List[int]] = None

class BulkCheckStatusRequest(BaseModel):
    account_ids: Optional[List[int]] = None
    headless: bool = True
    monitor: str = Field("primary", description="Monitor: 'primary' or 'secondary'")
    concurrency: int = Field(2, ge=1, le=5)

class AutoReloginRequest(BaseModel):
    account_ids: Optional[List[int]] = None
    headless: bool = False
    monitor: str = Field("primary", description="Monitor: 'primary' or 'secondary'")
    concurrency: int = Field(4, ge=1, le=10)
    rotate_group_batches: bool = Field(True, description="Xoay vòng từng đợt 3-4 nick ngẫu nhiên trong nhóm cho đến hết")
    min_minutes: float = Field(10.0, ge=0.5, le=120.0, description="Thời gian tối thiểu mỗi nick (phút)")
    max_minutes: float = Field(15.0, ge=0.5, le=120.0, description="Thời gian tối đa mỗi nick (phút)")

class RecreateProfilesDeepRequest(BaseModel):
    account_ids: Optional[List[int]] = None
    headless: bool = False
    monitor: str = Field("primary", description="Monitor: 'primary' or 'secondary'")
    concurrency: int = Field(4, ge=1, le=10)
    rotate_group_batches: bool = Field(True, description="Xoay vòng từng đợt 3-4 nick ngẫu nhiên trong nhóm cho đến hết")
    min_minutes: float = Field(10.0, ge=0.5, le=120.0, description="Thời gian tối thiểu mỗi nick (phút)")
    max_minutes: float = Field(15.0, ge=0.5, le=120.0, description="Thời gian tối đa mỗi nick (phút)")

class VaultUpdateRequest(BaseModel):
    sessionid: Optional[str] = None
    cookie_raw: Optional[str] = None
    password: Optional[str] = None
    email: Optional[str] = None
    email_pwd: Optional[str] = None
    two_factor_secret: Optional[str] = None


class ResetPasswordRequest(BaseModel):
    new_password: Optional[str] = Field(None, description="Bỏ trống để tự sinh mật khẩu mạnh ngẫu nhiên")
    monitor: str = Field("secondary", description="Monitor: 'primary' or 'secondary'")
    auto_relogin_after: bool = True


class BulkResetPasswordRequest(BaseModel):
    account_ids: List[int] = Field(..., min_length=1)
    new_password: Optional[str] = Field(None, description="Bỏ trống để tự sinh mật khẩu ngẫu nhiên riêng từng nick")
    monitor: str = Field("secondary", description="Monitor: 'primary' or 'secondary'")
    auto_relogin_after: bool = True
