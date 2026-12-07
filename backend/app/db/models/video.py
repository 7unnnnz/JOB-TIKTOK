from typing import Optional
from datetime import datetime
from sqlalchemy import String, Integer, Float, Text, ForeignKey, Index, DateTime
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.base import Base, TimestampMixin

class Video(Base, TimestampMixin):
    __tablename__ = "videos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[Optional[int]] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    niche_id: Mapped[Optional[int]] = mapped_column(ForeignKey("niches.id", ondelete="SET NULL"), nullable=True)

    original_path: Mapped[str] = mapped_column(String(500), nullable=False)
    original_md5: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    file_size_bytes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    duration_sec: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    title_hint: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    caption_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    paired_txt_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    source_channel: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    clip_date: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)

    status: Mapped[str] = mapped_column(String(20), default="AVAILABLE", index=True)  # AVAILABLE | RESERVED | USED | ERROR
    used_by_account_id: Mapped[Optional[int]] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    processed_md5: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    dedicated_account: Mapped[Optional["Account"]] = relationship("Account", foreign_keys=[account_id], back_populates="dedicated_videos")
    niche: Mapped[Optional["Niche"]] = relationship("Niche", back_populates="videos")

    __table_args__ = (
        Index("idx_videos_acc_status", "account_id", "status"),
        Index("idx_videos_niche_status", "niche_id", "status"),
    )
