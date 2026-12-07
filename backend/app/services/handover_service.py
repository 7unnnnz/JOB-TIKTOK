import json
from pathlib import Path
from typing import Dict, Any
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.models.account import Account
from app.db.models.published_post import PublishedPost
from app.core.security import decrypt_data, sanitize_filename_component
from app.core.config import DATA_DIR

class HandoverService:

    @staticmethod
    async def export_handover_pack(account: Account, db: AsyncSession) -> Dict[str, Any]:
        """
        Exports a complete Handover Pack for an account that reached the 1.000 followers target.
        """
        # Fetch post history
        posts_stmt = select(PublishedPost).where(PublishedPost.account_id == account.id).order_by(PublishedPost.id.desc())
        res = await db.execute(posts_stmt)
        posts = res.scalars().all()

        creds = decrypt_data(account.credentials_encrypted, as_json=True) or {}
        cookies = creds.get("cookie", [])
        fp = json.loads(account.fingerprint_config_json) if account.fingerprint_config_json else {}

        pack = {
            "exported_at": datetime.utcnow().isoformat(),
            "channel_summary": {
                "account_id": account.id,
                "username": account.username,
                "display_name": account.display_name,
                "bio": account.bio,
                "status": account.status,
                "followers_count": account.followers_count,
                "following_count": account.following_count,
                "total_likes": account.total_likes,
                "total_videos": account.total_videos,
                "avg_recent_views": account.avg_recent_views
            },
            "fixed_fingerprint": fp,
            "session_cookies": cookies,
            "published_posts_history": [
                {
                    "post_id": p.id,
                    "post_url": p.post_url,
                    "published_at": p.published_at.isoformat() if p.published_at else None,
                    "views_24h": p.views_24h,
                    "views_72h": p.views_72h,
                    "likes": p.likes_count
                }
                for p in posts
            ]
        }

        export_dir = (DATA_DIR / "handovers").resolve()
        export_dir.mkdir(parents=True, exist_ok=True)
        safe_user = sanitize_filename_component(account.username, fallback="channel")
        file_path = (export_dir / f"handover_acc_{account.id}_{safe_user}.json").resolve()
        if not file_path.is_relative_to(export_dir):
            raise ValueError("Invalid export filename")

        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(pack, f, ensure_ascii=False, indent=2)

        return {
            "success": True,
            "file_path": str(file_path.resolve()),
            "data": pack
        }
