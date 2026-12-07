from typing import Optional, List
from datetime import datetime
from sqlalchemy import String, Integer, Float, Text, ForeignKey, Index, DateTime, Boolean
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.base import Base, TimestampMixin

class Account(Base, TimestampMixin):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, index=True)
    niche_id: Mapped[Optional[int]] = mapped_column(ForeignKey("niches.id", ondelete="SET NULL"), nullable=True)
    proxy_id: Mapped[Optional[int]] = mapped_column(ForeignKey("proxies.id", ondelete="SET NULL"), nullable=True)

    browser_engine: Mapped[str] = mapped_column(String(20), default="PATCHRIGHT")
    profile_dir_path: Mapped[str] = mapped_column(String(500), nullable=False)
    fingerprint_config_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    username: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, index=True)
    display_name: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    bio: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    avatar_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    dedicated_video_folder: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    credentials_encrypted: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    cookie_status: Mapped[str] = mapped_column(String(20), default="UNCHECKED", index=True)
    status: Mapped[str] = mapped_column(String(30), default="NEW", index=True)

    warmup_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    warmup_completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_active_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    followers_count: Mapped[int] = mapped_column(Integer, default=0)
    following_count: Mapped[int] = mapped_column(Integer, default=0)
    total_likes: Mapped[int] = mapped_column(Integer, default=0)
    total_videos: Mapped[int] = mapped_column(Integer, default=0)
    avg_recent_views: Mapped[float] = mapped_column(Float, default=0.0)
    consecutive_low_view_videos: Mapped[int] = mapped_column(Integer, default=0)
    readiness_group: Mapped[str] = mapped_column(String(20), default="WARMUP", index=True)
    readiness_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    slot_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
    has_avatar: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    has_bio: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    profile_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Relationships
    niche: Mapped[Optional["Niche"]] = relationship("Niche", back_populates="accounts")
    proxy: Mapped[Optional["Proxy"]] = relationship("Proxy", back_populates="accounts")
    published_posts: Mapped[List["PublishedPost"]] = relationship("PublishedPost", back_populates="account", cascade="all, delete-orphan")
    jobs: Mapped[List["Job"]] = relationship("Job", back_populates="account", cascade="all, delete-orphan")
    dedicated_videos: Mapped[List["Video"]] = relationship("Video", foreign_keys="[Video.account_id]", back_populates="dedicated_account")

    __table_args__ = (
        Index("idx_accounts_status_cookie", "status", "cookie_status"),
    )
