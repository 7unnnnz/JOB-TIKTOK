from typing import Optional
from datetime import datetime
from sqlalchemy import String, Integer, Text, ForeignKey, Index, DateTime
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.base import Base, TimestampMixin

class Job(Base, TimestampMixin):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)

    job_type: Mapped[str] = mapped_column(String(30), nullable=False)  # VERIFY_COOKIE | WARMUP | PROFILE_SETUP | UPLOAD_VIDEO | CHECK_STATS
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)  # PENDING | RUNNING | SUCCESS | FAILED | PAUSED_HUMAN | CANCELLED
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, default=3)

    payload_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    screenshot_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    account: Mapped["Account"] = relationship("Account", back_populates="jobs")

    __table_args__ = (
        Index("idx_jobs_status_scheduled", "status", "scheduled_at"),
    )
