from typing import Optional
from datetime import datetime
from sqlalchemy import String, Integer, Float, Boolean, Text, ForeignKey, Index, DateTime
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.base import Base, TimestampMixin

class PublishedPost(Base, TimestampMixin):
    __tablename__ = "published_posts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    video_id: Mapped[Optional[int]] = mapped_column(ForeignKey("videos.id", ondelete="SET NULL"), nullable=True, index=True)

    post_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    caption_used: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    visibility: Mapped[str] = mapped_column(String(20), default="PRIVATE")
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)

    # Chữ ký clip .mp4 lưu vĩnh viễn để chống đăng trùng kể cả khi Xóa Map / mất [POSTED]_
    mp4_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    original_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    original_md5: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    file_size_bytes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    duration_sec: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    source_channel: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    clip_date: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    views_24h: Mapped[int] = mapped_column(Integer, default=0)
    views_72h: Mapped[int] = mapped_column(Integer, default=0)
    likes_count: Mapped[int] = mapped_column(Integer, default=0)
    comments_count: Mapped[int] = mapped_column(Integer, default=0)
    last_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    is_zero_view_flagged: Mapped[bool] = mapped_column(Boolean, default=False, index=True)

    account: Mapped["Account"] = relationship("Account", back_populates="published_posts")
    video: Mapped["Video"] = relationship("Video")

    __table_args__ = (
        Index("idx_posts_acc_published", "account_id", "published_at"),
    )
