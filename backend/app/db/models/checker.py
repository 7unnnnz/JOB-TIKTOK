from typing import Optional
from datetime import datetime
from sqlalchemy import String, Integer, Float, Text, Boolean, ForeignKey, DateTime
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base, TimestampMixin


class CheckerAccount(Base, TimestampMixin):
    """
    Tài khoản Clone TikTok (5-7 năm tuổi) tách biệt hoàn toàn khỏi dàn 20 nick chính,
    chuyên dùng để kiểm tra trước video Reup (Vòng 1 Content Check Lite + Vòng 2 Đăng công khai & Xóa bài).
    """
    __tablename__ = "checker_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    label: Mapped[str] = mapped_column(String(120), nullable=False, default="Acc Clone CHECK")
    username: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, index=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    credentials_encrypted: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    profile_dir_path: Mapped[str] = mapped_column(String(500), nullable=False)
    fingerprint_config_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # DIRECT = dùng IP mạng máy tính (không đụng 10 proxy của dàn nick chính); CUSTOM = dùng proxy riêng
    proxy_mode: Mapped[str] = mapped_column(String(20), default="DIRECT", nullable=False)
    custom_proxy_display: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    custom_proxy_encrypted: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    cookie_status: Mapped[str] = mapped_column(String(20), default="EMPTY", nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="IDLE", nullable=False)
    total_checked_videos: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class VideoCheckRecord(Base, TimestampMixin):
    """
    Lịch sử kiểm tra từng video trên Acc Clone CHECK:
    - Kết quả Vòng 1 (Bản quyền nhạc + Kiểm tra nội dung nhanh)
    - Kết quả Vòng 2 (Đăng công khai -> chờ 10-15p -> đọc cảnh báo & view -> Xóa bài trên Clone)
    - Kết luận PASS/FAIL và đường dẫn sau khi tự di chuyển sang _PASSED/ hoặc _FAILED/.
    """
    __tablename__ = "video_check_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    checker_account_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("checker_accounts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    source_folder: Mapped[str] = mapped_column(String(500), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(300), nullable=False)
    original_path: Mapped[str] = mapped_column(String(600), nullable=False)
    final_path: Mapped[Optional[str]] = mapped_column(String(600), nullable=True)

    used_ffmpeg_render: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    stage1_music_status: Mapped[str] = mapped_column(String(30), default="PENDING", nullable=False)
    stage1_content_status: Mapped[str] = mapped_column(String(30), default="PENDING", nullable=False)
    stage1_detail: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    posted_public: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    post_caption_marker: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    wait_minutes: Mapped[float] = mapped_column(Float, default=12.0, nullable=False)
    min_views_required: Mapped[int] = mapped_column(Integer, default=5, nullable=False)

    stage2_views: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    stage2_violation_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    post_deleted_from_clone: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    verdict: Mapped[str] = mapped_column(String(20), default="PENDING", nullable=False, index=True)
    verdict_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
