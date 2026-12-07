from typing import Optional, List
from sqlalchemy import String, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.base import Base, TimestampMixin

class Niche(Base, TimestampMixin):
    __tablename__ = "niches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    keywords_json: Mapped[str] = mapped_column(Text, default="[]")  # e.g. ["nấu ăn ngon", "mẹo vặt nhà bếp"]
    hashtag_sets_json: Mapped[str] = mapped_column(Text, default="[]")  # e.g. [["#reviewanngon", "#ancungtiktok"]]
    caption_templates_json: Mapped[str] = mapped_column(Text, default="[]")  # Spintax templates
    bio_templates_json: Mapped[str] = mapped_column(Text, default="[]")  # Spintax bio templates
    avatar_folder_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    video_folder_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    accounts: Mapped[List["Account"]] = relationship("Account", back_populates="niche")
    videos: Mapped[List["Video"]] = relationship("Video", back_populates="niche")
