from typing import Optional
from datetime import datetime
from sqlalchemy import String, Integer, Text, ForeignKey, Index, DateTime, func
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base

class ActivityLog(Base):
    __tablename__ = "activity_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[Optional[int]] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True, index=True)
    job_id: Mapped[Optional[int]] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True, index=True)

    level: Mapped[str] = mapped_column(String(10), default="INFO")  # INFO | WARN | ERROR
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)

    __table_args__ = (
        Index("idx_logs_acc_created", "account_id", "created_at"),
    )
