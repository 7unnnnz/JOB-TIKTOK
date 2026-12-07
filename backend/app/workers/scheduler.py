import asyncio
import json
import os
import random
import time
from datetime import datetime, timedelta
from typing import List, Optional
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select, or_, update

from app.automation.flows.fyp_flow import FypAutomationFlow
from app.automation.flows.upload_flow import UploadFlow
from app.core.async_utils import DynamicConcurrencyGate, now_utc_naive, now_vn
from app.core.config import DATA_DIR, settings
from app.core.logging import logger
from app.db.models.account import Account
from app.db.models.app_setting import AppSetting
from app.db.models.job import Job
from app.db.models.niche import Niche
from app.db.models.proxy import Proxy
from app.db.models.video import Video
from app.db.session import AsyncSessionLocal, sync_engine
from app.services.audit_service import log_activity
from app.services.content_service import ContentService

# Dynamic concurrency limiter (updates live when user changes max_concurrency in Settings)
WORKER_SEMAPHORE = DynamicConcurrencyGate(settings.MAX_CONCURRENCY)

jobstores = {
    "default": SQLAlchemyJobStore(engine=sync_engine),
}

scheduler = AsyncIOScheduler(jobstores=jobstores, timezone="Asia/Ho_Chi_Minh")


async def recover_orphaned_running_jobs():
    """
    Crash Recovery on startup:
    - Transitions stranded RUNNING Jobs -> FAILED (with finished_at)
    - Releases stranded Video.status == 'RESERVED' -> 'AVAILABLE'
    - Resets stranded CheckerAccount ('CHECKING', 'MANUAL_OPEN', 'RUNNING_LOGIN') -> 'IDLE'
    - Resets stranded VideoCheckRecord ('RUNNING') -> 'FAILED'
    - Prunes orphaned temp_render files older than 2 hours.
    """
    from app.db.models.checker import CheckerAccount, VideoCheckRecord
    now_u = now_utc_naive()

    async with AsyncSessionLocal() as db:
        res = await db.execute(
            update(Job)
            .where(Job.status == "RUNNING")
            .values(
                status="FAILED",
                finished_at=now_u,
                error_message="Job bị gián đoạn do hệ thống khởi động lại (Crash Recovery).",
            )
        )
        vid_res = await db.execute(
            update(Video)
            .where(Video.status == "RESERVED")
            .values(status="AVAILABLE")
        )
        chk_res = await db.execute(
            update(CheckerAccount)
            .where(CheckerAccount.status.in_(["CHECKING", "MANUAL_OPEN", "RUNNING_LOGIN"]))
            .values(status="IDLE")
        )
        rec_res = await db.execute(
            update(VideoCheckRecord)
            .where(VideoCheckRecord.verdict == "RUNNING")
            .values(verdict="FAILED", verdict_reason="Bị gián đoạn do khởi động lại hệ thống.")
        )
        await db.commit()

        if res.rowcount > 0:
            logger.warning(f"Crash Recovery: Đã phục hồi {res.rowcount} jobs bị kẹt ở RUNNING.")
        if vid_res.rowcount > 0:
            logger.warning(f"Crash Recovery: Đã giải phóng {vid_res.rowcount} video bị kẹt ở RESERVED.")
        if chk_res.rowcount > 0:
            logger.warning(f"Crash Recovery: Đã đặt lại IDLE cho {chk_res.rowcount} Acc Clone CHECK bị kẹt.")
        if rec_res.rowcount > 0:
            logger.warning(f"Crash Recovery: Đã đóng {rec_res.rowcount} bản ghi CHECK bị kẹt RUNNING.")

    # Dọn file render mồ côi > 2 giờ trong data/temp_render
    def _prune_stale_renders() -> int:
        temp_dir = DATA_DIR / "temp_render"
        if not temp_dir.exists():
            return 0
        cutoff = time.time() - 7200
        removed = 0
        for p in temp_dir.glob("*.mp4"):
            try:
                if p.is_file() and p.stat().st_mtime < cutoff:
                    p.unlink(missing_ok=True)
                    removed += 1
            except Exception:
                pass
        return removed

    pruned = await asyncio.to_thread(_prune_stale_renders)
    if pruned:
        logger.info(f"Crash Recovery: Đã dọn {pruned} file render tạm mồ côi trong data/temp_render.")


def calculate_schedule_times_for_shift(
    account_ids: List[int],
    start_str: str,
    end_str: str,
    jitter_minutes: int = 20,
    target_date: Optional[datetime] = None,
) -> List[tuple[int, datetime]]:
    """Distributes accounts evenly across a time window with added Random Jitter."""
    if not account_ids:
        return []

    now = target_date or now_vn().replace(tzinfo=None)
    start_h, start_m = map(int, start_str.split(":"))
    end_h, end_m = map(int, end_str.split(":"))

    window_start = datetime(now.year, now.month, now.day, start_h, start_m)
    window_end = datetime(now.year, now.month, now.day, end_h, end_m)
    if window_end <= window_start:
        window_end = window_start + timedelta(minutes=30)

    total_duration_sec = (window_end - window_start).total_seconds()
    step_sec = total_duration_sec / max(1, len(account_ids))
    scheduled_tasks = []

    shuffled_accs = account_ids.copy()
    random.shuffle(shuffled_accs)

    for i, acc_id in enumerate(shuffled_accs):
        base_time = window_start + timedelta(seconds=(i * step_sec))
        jitter_sec = random.uniform(-jitter_minutes * 60, jitter_minutes * 60)
        task_time = base_time + timedelta(seconds=jitter_sec)
        task_time = max(window_start, min(task_time, window_end))
        scheduled_tasks.append((acc_id, task_time))

    return scheduled_tasks


async def _wait_for_resource_headroom(max_wait_sec: float = 25.0) -> None:
    """Wait briefly if system RAM/CPU exceeds configured threshold before launching a browser."""
    from app.services.resource_guard import is_resource_throttled
    deadline = time.monotonic() + max_wait_sec
    while time.monotonic() < deadline:
        try:
            throttled = await asyncio.to_thread(is_resource_throttled)
        except Exception:
            return
        if not throttled:
            return
        await asyncio.sleep(3.0)


async def execute_account_upload_job(
    account_id: int,
    privacy_mode: str = "PUBLIC",
    job_db_id: Optional[int] = None,
    skip_cooldown: bool = False,
    headless: bool = False,
    monitor: str = "secondary",
    manual_post: bool = False,
    enable_cooldown: bool = True,
    cooldown_min_minutes: float = 3.0,
    cooldown_max_minutes: float = 5.0,
    close_browser_after: bool = True,
    slot_index: Optional[int] = None,
    slot_total: int = 1,
):
    """
    Worker task thực thi đăng clip từ thư mục riêng của kênh đúng giờ hẹn.
    - Kiểm tra CANCELLED / SHADOWBAN_SUSPECT / cookie / video trước khi đốt cooldown Proxy.
    - Đi qua ProxyRhythmCoordinator TRƯỚC WORKER_SEMAPHORE, re-validate CANCELLED & proxy_id sau khi vào slot.
    """
    from app.services.proxy_coordinator import proxy_coordinator
    from app.services.status_service import AccountStatusManager

    # Pre-check trạng thái tài khoản, job hủy & proxy_id
    async with AsyncSessionLocal() as pre_db:
        if job_db_id:
            pre_job = await pre_db.get(Job, job_db_id)
            if pre_job and pre_job.status == "CANCELLED":
                logger.info(f"[WORKER] Job #{job_db_id} (Acc #{account_id}) đã bị hủy trước khi chạy -> bỏ qua.")
                return {"success": False, "account_id": account_id, "cancelled": True, "error": "Job đã bị hủy."}

        acc_meta = await pre_db.get(Account, account_id)
        if not acc_meta or acc_meta.is_archived:
            if job_db_id:
                j = await pre_db.get(Job, job_db_id)
                if j and j.status != "CANCELLED":
                    j.status = "FAILED"
                    j.error_message = "Tài khoản không tồn tại hoặc đã lưu trữ"
                    j.finished_at = now_utc_naive()
                    await pre_db.commit()
            return {"success": False, "account_id": account_id, "error": "Tài khoản không tồn tại hoặc đã lưu trữ"}

        if acc_meta.status == "SHADOWBAN_SUSPECT":
            msg = f"Acc #{account_id} đang gắn cờ SHADOWBAN_SUSPECT -> tạm dừng đăng để bảo vệ kênh."
            logger.warning(msg)
            if job_db_id:
                j = await pre_db.get(Job, job_db_id)
                if j and j.status != "CANCELLED":
                    j.status = "FAILED"
                    j.error_message = msg
                    j.finished_at = now_utc_naive()
                    await pre_db.commit()
            return {"success": False, "account_id": account_id, "error": msg}

        target_proxy_id = acc_meta.proxy_id
        px_meta = await pre_db.get(Proxy, target_proxy_id) if target_proxy_id else None
        target_exit_ip = px_meta.last_checked_ip if px_meta else None

    def _on_proxy_wait(rem_sec: float, last_acc: Optional[int]) -> None:
        if rem_sec > 0:
            mins = max(1, int((rem_sec + 59) // 60))
            msg = f"Chờ giãn nhịp Proxy #{target_proxy_id} (~{mins}p, tránh trùng IP Acc #{last_acc})"
        else:
            msg = f"Đang chờ Proxy #{target_proxy_id} rảnh (Acc #{last_acc} đang dùng)"
        AccountStatusManager.set_status(account_id, "RUNNING_UPLOAD", msg, 5)

    async with proxy_coordinator.acquire_proxy_slot(
        proxy_id=target_proxy_id,
        account_id=account_id,
        task_type="PUBLISH",
        on_wait=_on_proxy_wait,
        exit_ip=target_exit_ip,
    ) as slot_lease:
        await _wait_for_resource_headroom()
        async with WORKER_SEMAPHORE:
            logger.info(f"[WORKER] Bắt đầu thực thi upload job cho Acc #{account_id} (privacy={privacy_mode}, proxy={target_proxy_id})")
            async with AsyncSessionLocal() as db:
                job = await db.get(Job, job_db_id) if job_db_id else None
                if job and job.status == "CANCELLED":
                    slot_lease.record_cooldown = False
                    logger.info(f"[WORKER] Job #{job_db_id} (Acc #{account_id}) đã bị hủy trong lúc chờ cooldown -> dừng an toàn.")
                    return {"success": False, "account_id": account_id, "cancelled": True, "error": "Job đã bị hủy."}

                account = await db.get(Account, account_id)
                if not account or account.is_archived or account.status == "SHADOWBAN_SUSPECT":
                    slot_lease.record_cooldown = False
                    err_msg = (
                        f"Acc #{account_id} đang SHADOWBAN_SUSPECT -> dừng đăng."
                        if (account and account.status == "SHADOWBAN_SUSPECT")
                        else "Tài khoản không tồn tại hoặc đã lưu trữ"
                    )
                    if job:
                        job.status = "FAILED"
                        job.error_message = err_msg
                        job.finished_at = now_utc_naive()
                        await db.commit()
                    return {"success": False, "account_id": account_id, "error": err_msg}

                # Re-validate proxy_id nếu người dùng đổi proxy trong lúc chờ cooldown
                if account.proxy_id != target_proxy_id:
                    slot_lease.record_cooldown = False
                    logger.info(f"[WORKER] Proxy của Acc #{account_id} đã thay đổi ({target_proxy_id} -> {account.proxy_id}) trong lúc chờ.")

                if account.cookie_status not in ["LIVE", "VALID"] and account.status not in ["ACTIVE", "SETUP_DONE", "TARGET_REACHED", "MANUAL_TAKEOVER"]:
                    slot_lease.record_cooldown = False
                    msg = f"Acc #{account_id} chưa sẵn sàng đăng (status={account.status}, cookie={account.cookie_status})"
                    logger.warning(msg)
                    if job:
                        job.status = "FAILED"
                        job.error_message = msg
                        job.finished_at = now_utc_naive()
                        await db.commit()
                    return {"success": False, "account_id": account_id, "error": msg}

                video = await ContentService.get_next_available_video(account, db)
                if not video:
                    slot_lease.record_cooldown = False
                    msg = f"Acc #{account_id} không còn video khả dụng trong thư mục!"
                    logger.warning(msg)
                    if job:
                        job.status = "FAILED"
                        job.error_message = msg
                        job.finished_at = now_utc_naive()
                        await db.commit()
                    return {"success": False, "account_id": account_id, "error": msg}

                niche = await db.get(Niche, account.niche_id) if account.niche_id else None
                proxy = await db.get(Proxy, account.proxy_id) if account.proxy_id else None
                if proxy and proxy.last_checked_ip:
                    slot_lease.exit_ip = proxy.last_checked_ip

                now_u = now_utc_naive()
                if not job:
                    job = Job(
                        account_id=account.id,
                        job_type="UPLOAD_VIDEO",
                        scheduled_at=now_vn().replace(tzinfo=None),
                        started_at=now_u,
                        status="RUNNING",
                        payload_json=json.dumps({"privacy_mode": privacy_mode}),
                    )
                    db.add(job)
                    await db.commit()
                    await db.refresh(job)
                else:
                    job.status = "RUNNING"
                    job.started_at = now_u
                    await db.commit()

                try:
                    from app.services.window_tiler import get_screen_work_area
                    if not headless:
                        left, top, screen_w, screen_h = get_screen_work_area(monitor=monitor)
                        if slot_total == 2 and slot_index in (0, 1):
                            half_w = screen_w // 2
                            bounds = {
                                "x": left + (half_w if slot_index == 1 else 0),
                                "y": top,
                                "width": screen_w - half_w if slot_index == 1 else half_w,
                                "height": screen_h,
                                "maximize": False,
                            }
                        else:
                            bounds = {"x": left, "y": top, "width": screen_w, "height": screen_h, "maximize": True}
                    else:
                        bounds = None

                    result = await UploadFlow.publish_video(
                        account=account,
                        video=video,
                        niche=niche,
                        proxy=proxy,
                        privacy_mode=privacy_mode,
                        skip_cooldown=skip_cooldown,
                        headless=headless,
                        window_bounds=bounds,
                        db_session=db,
                        manual_post=manual_post,
                        enable_cooldown=enable_cooldown,
                        cooldown_min_minutes=cooldown_min_minutes,
                        cooldown_max_minutes=cooldown_max_minutes,
                        close_browser_after=close_browser_after,
                    )
                    job.status = "SUCCESS"
                    job.finished_at = now_utc_naive()
                    job.payload_json = json.dumps({
                        "privacy_mode": privacy_mode,
                        "caption_used": result.get("caption_used", "")[:200],
                        "source_channel": result.get("source_channel"),
                        "clip_date": result.get("clip_date"),
                        "marked_files": result.get("marked_files"),
                    }, ensure_ascii=False)
                    await log_activity(
                        "PUBLISH_OK",
                        f"Đăng thành công ({privacy_mode}) cho Acc #{account_id} (@{account.username or ''})",
                        account_id=account_id,
                        job_id=job.id,
                        db=db,
                    )
                    await db.commit()
                    logger.info(f"[WORKER] Upload ({privacy_mode}) thành công cho Acc #{account_id}!")
                    return {
                        "success": True,
                        "account_id": account_id,
                        "video_id": video.id,
                        "visibility": privacy_mode,
                        "manual_post": result.get("manual_post", manual_post),
                        "cooldown_seconds": result.get("cooldown_seconds", 0),
                        "caption_used": result.get("caption_used", ""),
                        "source_channel": result.get("source_channel"),
                        "clip_date": result.get("clip_date"),
                        "marked_files": result.get("marked_files"),
                    }
                except Exception as e:
                    try:
                        await db.rollback()
                    except Exception:
                        pass
                    job_ref = await db.get(Job, job.id)
                    vid_ref = await db.get(Video, video.id)
                    if job_ref:
                        job_ref.status = "FAILED"
                        job_ref.error_message = str(e)[:1000]
                        job_ref.finished_at = now_utc_naive()
                    if vid_ref and vid_ref.status != "USED":
                        vid_ref.status = "AVAILABLE"
                    await log_activity(
                        "PUBLISH_FAIL",
                        f"Lỗi upload Acc #{account_id}: {str(e)[:400]}",
                        level="ERROR",
                        account_id=account_id,
                        job_id=job.id,
                        db=db,
                    )
                    await db.commit()
                    logger.error(f"[WORKER] Lỗi upload cho Acc #{account_id}: {str(e)}")
                    return {
                        "success": False,
                        "account_id": account_id,
                        "error": str(e),
                    }


async def execute_account_fyp_job(account_id: int, video_count: int = 15):
    """Worker task for automated natural FYP engagement session (protected by ProxyRhythmCoordinator)."""
    from app.services.proxy_coordinator import proxy_coordinator

    async with AsyncSessionLocal() as pre_db:
        acc_meta = await pre_db.get(Account, account_id)
        if not acc_meta or acc_meta.is_archived or acc_meta.cookie_status not in ["VALID", "LIVE"]:
            logger.warning(f"Account #{account_id} không hợp lệ để chạy FYP")
            return
        target_proxy_id = acc_meta.proxy_id
        px_meta = await pre_db.get(Proxy, target_proxy_id) if target_proxy_id else None
        target_exit_ip = px_meta.last_checked_ip if px_meta else None

    async with proxy_coordinator.acquire_proxy_slot(
        proxy_id=target_proxy_id,
        account_id=account_id,
        task_type="FYP",
        exit_ip=target_exit_ip,
    ) as slot_lease:
        await _wait_for_resource_headroom()
        async with WORKER_SEMAPHORE:
            logger.info(f"[WORKER] Bắt đầu phiên tương tác FYP cho account #{account_id}")
            async with AsyncSessionLocal() as db:
                account = await db.get(Account, account_id)
                if not account or account.is_archived or account.cookie_status not in ["VALID", "LIVE"]:
                    slot_lease.record_cooldown = False
                    logger.warning(f"Account #{account_id} không hợp lệ để chạy FYP")
                    return

                proxy = await db.get(Proxy, account.proxy_id) if account.proxy_id else None
                now_u = now_utc_naive()
                job = Job(
                    account_id=account.id,
                    job_type="FYP_ENGAGEMENT",
                    scheduled_at=now_vn().replace(tzinfo=None),
                    started_at=now_u,
                    status="RUNNING",
                )
                db.add(job)
                await db.commit()
                await db.refresh(job)

                try:
                    await FypAutomationFlow.run_fyp_session(account, proxy, video_count=video_count, headless=True)
                    job.status = "SUCCESS"
                    job.finished_at = now_utc_naive()
                    await db.commit()
                except Exception as e:
                    try:
                        await db.rollback()
                    except Exception:
                        pass
                    job_ref = await db.get(Job, job.id)
                    if job_ref:
                        job_ref.status = "FAILED"
                        job_ref.error_message = str(e)[:1000]
                        job_ref.finished_at = now_utc_naive()
                        await db.commit()


async def schedule_shift_jobs_in_db(
    db,
    account_ids: List[int],
    start_str: str,
    end_str: str,
    jitter_minutes: int = 15,
    privacy_mode: str = "PUBLIC",
    skip_cooldown: bool = False,
    target_date: Optional[datetime] = None,
    stagger_proxy_groups_minutes: int = 90,
) -> List[dict]:
    """
    Tính thời điểm chạy rải đều + Random Jitter, lưu DB Job TRƯỚC khi nạp APScheduler
    (chống deadlock SQLite dual-engine async/sync!) và chống tạo job trùng trong cùng ca/ngày.
    """
    from app.db.session import not_archived_clause
    from app.services.proxy_coordinator import build_proxy_safe_shift_schedule

    now = now_vn().replace(tzinfo=None)
    base_date = target_date or now
    shift_key = f"{start_str}-{end_str}"
    day_key = base_date.strftime("%Y-%m-%d")

    accs_res = await db.execute(
        select(Account)
        .where(
            Account.id.in_(account_ids),
            not_archived_clause(),
            Account.status != "SHADOWBAN_SUSPECT",
        )
        .order_by(Account.id.asc())
    )
    active_accs = list(accs_res.scalars().all())
    proxy_by_acc = {a.id: a.proxy_id for a in active_accs}

    # Chống trùng lịch (idempotency): bỏ qua acc đã có job PENDING/RUNNING cho cùng (shift, ngày)
    existing_jobs = list(
        (
            await db.execute(
                select(Job).where(
                    Job.job_type == "UPLOAD_VIDEO",
                    Job.status.in_(["PENDING", "RUNNING"]),
                    Job.account_id.in_([a.id for a in active_accs]),
                )
            )
        ).scalars().all()
    )
    already_scheduled_accs: set[int] = set()
    for ej in existing_jobs:
        if ej.scheduled_at and ej.scheduled_at.strftime("%Y-%m-%d") == day_key:
            try:
                ep = json.loads(ej.payload_json or "{}")
            except Exception:
                ep = {}
            if ep.get("shift") == shift_key:
                already_scheduled_accs.add(ej.account_id)

    valid_ids = [a.id for a in active_accs if a.id not in already_scheduled_accs]
    if not valid_ids:
        return []

    scheduled_triples = build_proxy_safe_shift_schedule(
        account_ids=valid_ids,
        proxy_by_acc=proxy_by_acc,
        start_str=start_str,
        end_str=end_str,
        jitter_minutes=jitter_minutes,
        min_proxy_gap_minutes=stagger_proxy_groups_minutes,
        target_date=base_date,
    )

    last_pushed_by_proxy: dict[int, datetime] = {}
    pending_ap_registrations: List[tuple[Job, datetime, int]] = []

    for acc_id, raw_run_dt, wave_num in scheduled_triples:
        pid = proxy_by_acc.get(acc_id)
        run_dt = raw_run_dt
        if run_dt < now and target_date is None:
            run_dt = now + timedelta(seconds=random.randint(15, 90))
        if pid is not None and pid in last_pushed_by_proxy and stagger_proxy_groups_minutes > 0:
            min_allowed = last_pushed_by_proxy[pid] + timedelta(minutes=stagger_proxy_groups_minutes)
            if run_dt < min_allowed:
                run_dt = min_allowed + timedelta(seconds=random.randint(30, 300))
        if pid is not None:
            last_pushed_by_proxy[pid] = run_dt

        job = Job(
            account_id=acc_id,
            job_type="UPLOAD_VIDEO",
            scheduled_at=run_dt,
            status="PENDING",
            payload_json=json.dumps({
                "privacy_mode": privacy_mode,
                "skip_cooldown": skip_cooldown,
                "manual_post": False,
                "proxy_wave": wave_num,
                "shift": shift_key,
            }),
        )
        db.add(job)
        pending_ap_registrations.append((job, run_dt, wave_num))

    # COMMIT xong toàn bộ write transaction trên async_engine TRƯỚC khi APScheduler ghi qua sync_engine (fix SQLite deadlock!)
    await db.commit()

    created = []
    for job, run_dt, wave_num in pending_ap_registrations:
        ap_job_id = f"upload_job_{job.id}"
        scheduler.add_job(
            execute_account_upload_job,
            trigger="date",
            run_date=run_dt,
            id=ap_job_id,
            replace_existing=True,
            kwargs={
                "account_id": job.account_id,
                "privacy_mode": privacy_mode,
                "job_db_id": job.id,
                "skip_cooldown": skip_cooldown,
                "manual_post": False,
                "enable_cooldown": not skip_cooldown,
                "close_browser_after": True,
            },
        )
        created.append({
            "job_id": job.id,
            "apscheduler_id": ap_job_id,
            "account_id": job.account_id,
            "proxy_wave": wave_num,
            "scheduled_at": run_dt.isoformat(),
            "privacy_mode": privacy_mode,
        })

    return created


async def restore_pending_jobs_into_scheduler() -> int:
    """
    Khôi phục các job UPLOAD_VIDEO đang ở trạng thái PENDING từ SQLite vào APScheduler sau restart.
    Giữ nguyên giãn cách tầng Proxy cho các job quá hạn < 3h (không dồn tất cả về 20..60s)
    và commit DB trước khi gọi scheduler.add_job() để tránh SQLite deadlock.
    """
    restored = 0
    now = now_vn().replace(tzinfo=None)
    to_register: List[tuple[int, int, datetime, str, bool]] = []

    async with AsyncSessionLocal() as db:
        res = await db.execute(
            select(Job).where(Job.job_type == "UPLOAD_VIDEO", Job.status == "PENDING").order_by(Job.scheduled_at.asc())
        )
        pending_jobs = list(res.scalars().all())

        acc_ids = list({j.account_id for j in pending_jobs})
        proxy_by_acc: dict[int, Optional[int]] = {}
        if acc_ids:
            acc_rows = (await db.execute(select(Account.id, Account.proxy_id).where(Account.id.in_(acc_ids)))).all()
            proxy_by_acc = {int(r[0]): r[1] for r in acc_rows}

        last_overdue_by_proxy: dict[int, datetime] = {}
        for job in pending_jobs:
            if not job.scheduled_at:
                continue
            run_dt = job.scheduled_at.replace(tzinfo=None) if job.scheduled_at.tzinfo else job.scheduled_at
            if run_dt < now - timedelta(hours=3):
                job.status = "FAILED"
                job.error_message = "Quá thời gian dự kiến do hệ thống tắt quá 3 giờ."
                job.finished_at = now_utc_naive()
                continue

            pid = proxy_by_acc.get(job.account_id)
            if run_dt <= now:
                run_dt = now + timedelta(seconds=random.randint(25, 90))
                if pid is not None and pid in last_overdue_by_proxy:
                    # Giữ tối thiểu 25 phút giãn nhịp giữa 2 acc cùng proxy khi phục hồi job quá hạn
                    min_next = last_overdue_by_proxy[pid] + timedelta(minutes=25, seconds=random.randint(30, 180))
                    if run_dt < min_next:
                        run_dt = min_next
            if pid is not None:
                last_overdue_by_proxy[pid] = max(last_overdue_by_proxy.get(pid, run_dt), run_dt)

            payload = {}
            if job.payload_json:
                try:
                    payload = json.loads(job.payload_json)
                except Exception:
                    payload = {}
            privacy_mode = payload.get("privacy_mode", "PUBLIC")
            skip_cooldown = bool(payload.get("skip_cooldown", False))
            to_register.append((job.id, job.account_id, run_dt, privacy_mode, skip_cooldown))

        await db.commit()

    for jid, aid, run_dt, privacy_mode, skip_cooldown in to_register:
        ap_job_id = f"upload_job_{jid}"
        scheduler.add_job(
            execute_account_upload_job,
            trigger="date",
            run_date=run_dt,
            id=ap_job_id,
            replace_existing=True,
            kwargs={
                "account_id": aid,
                "privacy_mode": privacy_mode,
                "job_db_id": jid,
                "skip_cooldown": skip_cooldown,
                "manual_post": False,
                "enable_cooldown": not skip_cooldown,
                "close_browser_after": True,
            },
        )
        restored += 1

    if restored:
        logger.info(f"[SCHEDULER] Đã khôi phục {restored} lịch đăng PENDING vào APScheduler sau khi khởi động lại.")
    return restored


async def daily_auto_plan_runner():
    """Tác vụ cron chạy lúc 00:05 hằng ngày: tự lên lịch Ca Trưa + Ca Tối (tách Proxy 90p) cho các kênh READY."""
    async with AsyncSessionLocal() as db:
        setting = await db.get(AppSetting, "auto_upload_daily_enabled")
        if not setting or setting.value.lower() != "true":
            return

        accs_res = await db.execute(
            select(Account)
            .where(
                Account.dedicated_video_folder.is_not(None),
                Account.readiness_group == "READY",
                Account.status != "SHADOWBAN_SUSPECT",
                or_(Account.is_archived == False, Account.is_archived.is_(None)),
            )
            .order_by(Account.id.asc())
        )
        acc_ids = [a.id for a in accs_res.scalars().all()]
        if not acc_ids:
            logger.info("[DAILY CRON] Không có kênh READY nào đã gán thư mục video để lập lịch.")
            return

        lunch_start = await db.get(AppSetting, "schedule_lunch_start")
        lunch_end = await db.get(AppSetting, "schedule_lunch_end")
        eve_start = await db.get(AppSetting, "schedule_evening_start")
        eve_end = await db.get(AppSetting, "schedule_evening_end")
        jitter = await db.get(AppSetting, "schedule_jitter_minutes")
        priv_set = await db.get(AppSetting, "auto_upload_privacy_mode")

        l_s = lunch_start.value if lunch_start else settings.SCHEDULE_LUNCH_START
        l_e = lunch_end.value if lunch_end else settings.SCHEDULE_LUNCH_END
        e_s = eve_start.value if eve_start else settings.SCHEDULE_EVENING_START
        e_e = eve_end.value if eve_end else settings.SCHEDULE_EVENING_END
        jit = int(float(jitter.value)) if jitter else settings.SCHEDULE_JITTER_MINUTES
        priv_mode = priv_set.value.upper() if (priv_set and priv_set.value) else "PUBLIC"

        await schedule_shift_jobs_in_db(db, acc_ids, l_s, l_e, jit, privacy_mode=priv_mode, stagger_proxy_groups_minutes=90)
        await schedule_shift_jobs_in_db(db, acc_ids, e_s, e_e, jit, privacy_mode=priv_mode, stagger_proxy_groups_minutes=90)
        logger.info(f"[DAILY CRON] Đã tự động lên lịch Ca Trưa & Ca Tối ({priv_mode}, tách Proxy 90p) cho {len(acc_ids)} kênh READY.")


async def start_scheduler():
    """Initializes scheduler, recovers stranded jobs, and restores PENDING future jobs cleanly."""
    await recover_orphaned_running_jobs()
    # Phục hồi & đồng bộ danh sách PENDING TRƯỚC khi bật vòng chạy APScheduler để tránh race double-fire
    await restore_pending_jobs_into_scheduler()
    if not scheduler.running:
        scheduler.add_job(
            daily_auto_plan_runner,
            trigger="cron",
            hour=0,
            minute=5,
            id="daily_auto_upload_planner",
            replace_existing=True,
        )
        scheduler.start()
        logger.info("APScheduler đã được khởi động thành công.")
