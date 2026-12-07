from __future__ import annotations

from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import SecretRedactFilter, logger
from app.db.models.activity_log import ActivityLog
from app.db.session import AsyncSessionLocal


async def log_activity(
    action: str,
    message: str,
    *,
    level: str = "INFO",
    account_id: Optional[int] = None,
    job_id: Optional[int] = None,
    db: Optional[AsyncSession] = None,
) -> None:
    """
    Persist a redacted operational audit event into `activity_logs`.
    Never raises to avoid disrupting core business flows if DB is busy.
    """
    clean_level = str(level or "INFO").upper()[:10]
    if clean_level not in ("INFO", "WARN", "ERROR"):
        clean_level = "INFO"
    clean_action = str(action or "SYSTEM_EVENT").upper()[:50]
    clean_message = SecretRedactFilter.redact_text(str(message or ""))[:2000]

    try:
        if db is not None:
            db.add(
                ActivityLog(
                    account_id=account_id,
                    job_id=job_id,
                    level=clean_level,
                    action=clean_action,
                    message=clean_message,
                )
            )
            return

        async with AsyncSessionLocal() as session:
            session.add(
                ActivityLog(
                    account_id=account_id,
                    job_id=job_id,
                    level=clean_level,
                    action=clean_action,
                    message=clean_message,
                )
            )
            await session.commit()
    except Exception as e:
        logger.debug(f"Không ghi được ActivityLog ({clean_action}): {type(e).__name__}")
