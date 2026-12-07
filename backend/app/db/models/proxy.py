from typing import Optional, List
from datetime import datetime
from sqlalchemy import String, Integer, Text, Index, DateTime
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.base import Base, TimestampMixin

class Proxy(Base, TimestampMixin):
    __tablename__ = "proxies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    protocol: Mapped[str] = mapped_column(String(10), default="HTTP")  # HTTP | SOCKS5
    host: Mapped[str] = mapped_column(String(255), nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False)
    username: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    password_encrypted: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    proxy_type: Mapped[str] = mapped_column(String(40), default="VN_STATIC_RESIDENTIAL")  # VN_STATIC_RESIDENTIAL | VN_ISP | VN_MOBILE_4G_ROTATING
    rotate_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    country_code: Mapped[str] = mapped_column(String(5), default="VN")  # Must be "VN"
    timezone: Mapped[str] = mapped_column(String(50), default="Asia/Ho_Chi_Minh")

    last_checked_ip: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    latency_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="UNCHECKED", index=True)  # ALIVE | DEAD | WRONG_REGION | DIRTY_IP | UNCHECKED
    max_accounts: Mapped[int] = mapped_column(Integer, default=1)

    last_fraud_score: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    last_trust_grade: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)  # CLEAN | MEDIUM | RISKY | SPAM
    last_ip_type: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    last_isp: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    trust_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    accounts: Mapped[List["Account"]] = relationship("Account", back_populates="proxy")

    __table_args__ = (
        Index("idx_proxies_status_country", "status", "country_code"),
    )
