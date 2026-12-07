import json
from datetime import datetime, timedelta
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.async_utils import now_utc_naive, now_vn
from app.core.config import settings
from app.db.models.account import Account
from app.db.models.app_setting import AppSetting
from app.db.models.job import Job
from app.db.models.proxy import Proxy
from app.db.models.published_post import PublishedPost
from app.db.session import get_db
from app.services.audit_service import log_activity
from app.workers.scheduler import schedule_shift_jobs_in_db, scheduler

router = APIRouter(prefix="/scheduler", tags=["Scheduler"])


class ScheduleShiftRequest(BaseModel):
    shift: str = Field("custom", description="'lunch' | 'evening' | 'custom' | 'immediate_test'")
    start_time: Optional[str] = Field(None, description="HH:MM")
    end_time: Optional[str] = Field(None, description="HH:MM")
    jitter_minutes: int = Field(15, ge=0, le=60)
    account_ids: Optional[List[int]] = None
    privacy_mode: str = Field("PUBLIC", description="Mặc định PUBLIC (Công khai) hoặc PRIVATE")
    skip_cooldown: bool = Field(False)
    only_ready: bool = Field(True, description="Mặc định chỉ lập lịch cho các kênh nhóm READY")
    stagger_proxy_groups_minutes: int = Field(90, ge=0, le=360, description="Khoảng cách lệch giữa các nhóm dùng chung Proxy (phút)")


class DailyAutoToggleRequest(BaseModel):
    enabled: bool
    privacy_mode: Optional[str] = Field(None, pattern="^(PUBLIC|PRIVATE)$")


@router.get("/status")
async def get_scheduler_status(db: AsyncSession = Depends(get_db)):
    daily_setting = await db.get(AppSetting, "auto_upload_daily_enabled")
    daily_enabled = bool(daily_setting and daily_setting.value.lower() == "true")
    priv_setting = await db.get(AppSetting, "auto_upload_privacy_mode")
    daily_privacy = (priv_setting.value.upper() if (priv_setting and priv_setting.value) else "PUBLIC")

    jobs_res = await db.execute(
        select(Job).where(Job.job_type == "UPLOAD_VIDEO").order_by(Job.id.desc()).limit(50)
    )
    db_jobs = list(jobs_res.scalars().all())

    posts_res = await db.execute(
        select(PublishedPost).order_by(PublishedPost.id.desc()).limit(30)
    )
    posts = list(posts_res.scalars().all())

    ap_jobs = []
    if scheduler.running:
        for aj in scheduler.get_jobs():
            ap_jobs.append({
                "id": aj.id,
                "next_run_time": aj.next_run_time.isoformat() if aj.next_run_time else None,
            })

    return {
        "scheduler_running": scheduler.running,
        "daily_auto_enabled": daily_enabled,
        "auto_upload_privacy_mode": daily_privacy,
        "default_shifts": {
            "lunch": f"{settings.SCHEDULE_LUNCH_START} - {settings.SCHEDULE_LUNCH_END}",
            "evening": f"{settings.SCHEDULE_EVENING_START} - {settings.SCHEDULE_EVENING_END}",
            "jitter_minutes": settings.SCHEDULE_JITTER_MINUTES,
        },
        "apscheduler_jobs": ap_jobs,
        "jobs": [{
            "id": j.id,
            "account_id": j.account_id,
            "job_type": j.job_type,
            "status": j.status,
            "scheduled_at": j.scheduled_at.isoformat() if j.scheduled_at else None,
            "started_at": j.started_at.isoformat() if j.started_at else None,
            "finished_at": j.finished_at.isoformat() if j.finished_at else None,
            "error_message": j.error_message,
            "payload": json.loads(j.payload_json) if j.payload_json else {},
        } for j in db_jobs],
        "published_posts": [{
            "id": p.id,
            "account_id": p.account_id,
            "video_id": p.video_id,
            "visibility": p.visibility,
            "caption_used": p.caption_used,
            "published_at": p.published_at.isoformat() if p.published_at else None,
        } for p in posts],
    }


@router.post("/schedule-shift")
async def create_shift_schedule(req: ScheduleShiftRequest, db: AsyncSession = Depends(get_db)):
    from app.db.session import not_archived_clause
    stmt = select(Account).where(not_archived_clause(), Account.status != "SHADOWBAN_SUSPECT").order_by(Account.id.asc())
    if req.account_ids:
        stmt = stmt.where(Account.id.in_(req.account_ids))
    else:
        stmt = stmt.where(Account.dedicated_video_folder.is_not(None))
        if req.only_ready:
            stmt = stmt.where(Account.readiness_group == "READY")

    accounts = list((await db.execute(stmt)).scalars().all())
    if not accounts:
        raise HTTPException(
            status_code=400,
            detail="Không tìm thấy tài khoản phù hợp (đã gán thư mục video, không shadowban) để lên lịch!",
        )

    now = now_vn().replace(tzinfo=None)
    if req.shift == "lunch":
        start_str, end_str = settings.SCHEDULE_LUNCH_START, settings.SCHEDULE_LUNCH_END
    elif req.shift == "evening":
        start_str, end_str = settings.SCHEDULE_EVENING_START, settings.SCHEDULE_EVENING_END
    elif req.shift == "immediate_test":
        s_dt = now + timedelta(seconds=15)
        e_dt = now + timedelta(minutes=2)
        start_str, end_str = s_dt.strftime("%H:%M"), e_dt.strftime("%H:%M")
    else:
        start_str = req.start_time or settings.SCHEDULE_LUNCH_START
        end_str = req.end_time or settings.SCHEDULE_LUNCH_END

    created = await schedule_shift_jobs_in_db(
        db=db,
        account_ids=[a.id for a in accounts],
        start_str=start_str,
        end_str=end_str,
        jitter_minutes=0 if req.shift == "immediate_test" else req.jitter_minutes,
        privacy_mode=req.privacy_mode,
        skip_cooldown=req.skip_cooldown,
        stagger_proxy_groups_minutes=0 if req.shift == "immediate_test" else req.stagger_proxy_groups_minutes,
    )

    await log_activity(
        "SCHEDULE_CREATE",
        f"Lập lịch ca {start_str}-{end_str} ({req.privacy_mode}) cho {len(created)} kênh.",
    )

    return {
        "success": True,
        "scheduled_count": len(created),
        "privacy_mode": req.privacy_mode,
        "window": f"{start_str} - {end_str}",
        "jobs": created,
    }


@router.post("/daily-auto/toggle")
async def toggle_daily_auto_schedule(req: DailyAutoToggleRequest, db: AsyncSession = Depends(get_db)):
    setting = await db.get(AppSetting, "auto_upload_daily_enabled")
    val_str = "true" if req.enabled else "false"
    if setting:
        setting.value = val_str
    else:
        db.add(AppSetting(key="auto_upload_daily_enabled", value=val_str))
    if req.privacy_mode:
        p_set = await db.get(AppSetting, "auto_upload_privacy_mode")
        if p_set:
            p_set.value = req.privacy_mode.upper()
        else:
            db.add(AppSetting(key="auto_upload_privacy_mode", value=req.privacy_mode.upper()))
    await db.commit()
    return {"success": True, "daily_auto_enabled": req.enabled, "privacy_mode": req.privacy_mode}


@router.delete("/jobs/{job_id}")
async def cancel_scheduled_job(job_id: int, db: AsyncSession = Depends(get_db)):
    job = await db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    if job.status in ("PENDING",):
        job.status = "CANCELLED"
        job.finished_at = now_utc_naive()
        await log_activity("SCHEDULE_CANCEL", f"Hủy lịch đăng Job #{job_id} (Acc #{job.account_id})", account_id=job.account_id, job_id=job_id, db=db)
        await db.commit()

    ap_job_id = f"upload_job_{job_id}"
    try:
        if scheduler.get_job(ap_job_id):
            scheduler.remove_job(ap_job_id)
    except Exception:
        pass

    return {
        "success": True,
        "job_id": job_id,
        "status": job.status,
    }


@router.get("/proxy-rhythm")
async def get_proxy_rhythm_status(db: AsyncSession = Depends(get_db)):
    """Trạng thái realtime bộ điều phối chống trùng nhịp Proxy (active, waiting & cooldown kèm metadata Proxy)."""
    from app.services.proxy_coordinator import proxy_coordinator

    snap = proxy_coordinator.get_snapshot()
    proxies = (await db.execute(select(Proxy).order_by(Proxy.id.asc()))).scalars().all()
    proxy_meta = {
        str(p.id): {
            "id": p.id,
            "name": p.name,
            "host_port": f"{p.host}:{p.port}",
            "exit_ip": p.last_checked_ip,
            "status": p.status,
            "trust_grade": p.last_trust_grade,
        }
        for p in proxies
    }
    return {**snap, "proxies": proxy_meta}
