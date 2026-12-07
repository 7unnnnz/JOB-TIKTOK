from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field


class CheckerAccountCreate(BaseModel):
    label: str = Field("Acc Clone CHECK", max_length=120)
    raw_account_line: Optional[str] = Field(
        None,
        description="Chuỗi nhanh dạng username|password|2fa hoặc username|password|email|email_pass|2fa",
    )
    username: Optional[str] = None
    password: Optional[str] = None
    email: Optional[str] = None
    email_password: Optional[str] = None
    two_factor_secret: Optional[str] = None
    cookie_raw: Optional[str] = None
    proxy_mode: str = Field("DIRECT", pattern="^(DIRECT|CUSTOM)$")
    custom_proxy_raw: Optional[str] = Field(
        None,
        description="Proxy riêng (host:port hoặc host:port:user:pass hoặc http://user:pass@host:port)",
    )
    notes: Optional[str] = None


class CheckerAccountUpdate(BaseModel):
    label: Optional[str] = None
    proxy_mode: Optional[str] = Field(None, pattern="^(DIRECT|CUSTOM)$")
    custom_proxy_raw: Optional[str] = None
    notes: Optional[str] = None


class CheckerAccountResponse(BaseModel):
    id: int
    label: str
    username: Optional[str] = None
    email: Optional[str] = None
    profile_dir_path: str
    proxy_mode: str
    custom_proxy_display: Optional[str] = None
    cookie_status: str
    status: str
    total_checked_videos: int
    last_checked_at: Optional[datetime] = None
    notes: Optional[str] = None
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class CheckerLoginRequest(BaseModel):
    headless: bool = False
    monitor: str = Field("secondary", pattern="^(primary|secondary)$")


class FolderScanRequest(BaseModel):
    folder_path: str = Field(..., min_length=1)


class StartVideoCheckRequest(BaseModel):
    checker_account_id: int
    source_folder: str = Field(..., min_length=1)
    selected_files: Optional[List[str]] = Field(
        None,
        description="Danh sách tên file cụ thể muốn check; để trống sẽ check toàn bộ file .mp4/.mov trong thư mục nguồn",
    )
    publish_only: bool = Field(
        True,
        description="Chế độ tối giản: đăng hết tất cả clip lên công khai (giãn cách 1-2 phút) và đánh dấu [POSTED]_",
    )
    interval_min_seconds: int = Field(60, ge=5, le=600)
    interval_max_seconds: int = Field(120, ge=5, le=900)
    use_ffmpeg_render: bool = Field(False, description="Mặc định TẮT để test file gốc trước")
    enable_stage1_checks: bool = Field(False, description="Bật Kiểm tra bản quyền nhạc & Kiểm tra nội dung nhanh trước khi đăng")
    wait_minutes: float = Field(12.0, ge=1.0, le=60.0, description="Số phút chờ TikTok Studio quét sâu sau khi đăng công khai")
    min_views: int = Field(5, ge=0, le=10000, description="Số view tối thiểu sau khi chờ để chấm PASS")
    auto_delete_after_check: bool = Field(False, description="Không tự xóa bài trên Acc Clone theo mặc định")
    move_files_to_folders: bool = Field(False, description="Tự động di chuyển sang _PASSED/ và _FAILED/")
    headless: bool = False
    monitor: str = Field("secondary", pattern="^(primary|secondary)$")


class VideoCheckRecordResponse(BaseModel):
    id: int
    checker_account_id: Optional[int] = None
    source_folder: str
    original_filename: str
    original_path: str
    final_path: Optional[str] = None
    used_ffmpeg_render: bool
    stage1_music_status: str
    stage1_content_status: str
    stage1_detail: Optional[str] = None
    posted_public: bool
    post_caption_marker: Optional[str] = None
    wait_minutes: float
    min_views_required: int
    stage2_views: int
    stage2_violation_text: Optional[str] = None
    post_deleted_from_clone: bool
    verdict: str
    verdict_reason: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)
