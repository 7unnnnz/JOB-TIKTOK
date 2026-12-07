import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import logger
from app.db.models.account import Account
from app.db.models.app_setting import AppSetting
from app.db.models.proxy import Proxy
from app.db.models.published_post import PublishedPost
from app.db.models.video import Video
from app.db.session import get_db
from app.services.content_service import ContentService
from app.services.smart_video_selector import scan_channel_folder
from app.workers.scheduler import execute_account_upload_job

router = APIRouter(prefix="/publish", tags=["Publish"])


class RunSinglePublishRequest(BaseModel):
    account_id: int
    privacy_mode: str = Field("PUBLIC", description="'PUBLIC' hoặc 'PRIVATE'")
    headless: bool = Field(False, description="Mặc định Trực tiếp (False), hỗ trợ chạy ngầm (True)")
    monitor: str = Field("secondary", description="'secondary' hoặc 'primary'")
    manual_post: bool = Field(False, description="False = Tự động bấm Đăng 100%, True = Thủ công bấm Đăng")
    enable_cooldown: bool = Field(True, description="Giữ trình duyệt lướt FYP hạ nhiệt 3-5 phút sau khi đăng")
    cooldown_min_minutes: float = Field(3.0, ge=0.25, le=30.0)
    cooldown_max_minutes: float = Field(5.0, ge=0.25, le=30.0)
    close_browser_after: bool = Field(True, description="Tự động đóng browser sau khi hết hạ nhiệt")
    slot_index: Optional[int] = Field(None, ge=0, le=1, description="Vị trí cửa sổ 0 (trái) hoặc 1 (phải) khi chạy 2 luồng")
    slot_total: int = Field(1, ge=1, le=2)


class RunBatchPublishRequest(BaseModel):
    account_ids: List[int] = Field(..., description="Danh sách ID các kênh cần đăng")
    privacy_mode: str = Field("PUBLIC", description="'PUBLIC' hoặc 'PRIVATE'")
    headless: bool = Field(False, description="Mặc định Trực tiếp (False), hỗ trợ chạy ngầm (True)")
    monitor: str = Field("secondary", description="'secondary' hoặc 'primary'")
    manual_post: bool = Field(False)
    enable_cooldown: bool = Field(True)
    cooldown_min_minutes: float = Field(3.0, ge=0.25, le=30.0)
    cooldown_max_minutes: float = Field(5.0, ge=0.25, le=30.0)
    close_browser_after: bool = Field(True)
    concurrency: int = Field(2, ge=1, le=2, description="Số luồng đăng bài đồng thời (mặc định 2 luồng)")


@router.get("/channels")
async def get_publishable_channels(db: AsyncSession = Depends(get_db)):
    """
    Trả về danh sách tất cả các tài khoản cùng thông tin thư mục,
    số lượng video khả dụng theo thuật toán SmartVideoSelector.
    """
    from app.db.session import not_archived_clause
    stmt = select(Account).where(not_archived_clause()).order_by(Account.id.asc())
    accounts = list((await db.execute(stmt)).scalars().all())
    proxies_map = {p.id: p for p in (await db.execute(select(Proxy))).scalars().all()}

    results = []
    for acc in accounts:
        pr = proxies_map.get(acc.proxy_id) if acc.proxy_id else None
        proxy_str = f"{pr.host}:{pr.port}" if pr else None

        available_count = 0
        latest_date = None
        sources = []
        has_folder = False

        if acc.dedicated_video_folder:
            f_path = Path(acc.dedicated_video_folder)
            if f_path.exists() and f_path.is_dir():
                has_folder = True
                try:
                    posted_md5s, posted_paths, posted_sigs = await ContentService._get_account_posted_context(acc.id, db)
                    scan_info = await asyncio.to_thread(
                        scan_channel_folder,
                        f_path,
                        posted_md5s=posted_md5s,
                        posted_paths=posted_paths,
                        verify_md5=False,
                        posted_signatures=posted_sigs,
                    )
                    available_count = scan_info["total_available"]
                    latest_date = scan_info["latest_date"]
                    sources = scan_info["sources"]
                except Exception as e:
                    logger.warning(f"Lỗi scan folder cho Acc #{acc.id}: {e}")

        results.append({
            "id": acc.id,
            "slot_number": acc.slot_number or acc.id,
            "username": acc.username,
            "display_name": acc.display_name or acc.username,
            "status": acc.status,
            "cookie_status": acc.cookie_status,
            "dedicated_video_folder": acc.dedicated_video_folder,
            "has_folder": has_folder,
            "available_videos": available_count,
            "latest_clip_date": latest_date,
            "sources": sources,
            "proxy": proxy_str,
            "total_videos_posted": acc.total_videos or 0,
            "readiness_group": acc.readiness_group or "WARMUP",
            "readiness_reason": acc.readiness_reason,
            "followers_count": acc.followers_count or 0,
            "total_likes": acc.total_likes or 0,
            "total_videos": acc.total_videos or 0,
        })

    return {"channels": results}


@router.post("/run-single")
async def publish_single_channel(req: RunSinglePublishRequest, db: AsyncSession = Depends(get_db)):
    """
    Thực thi đăng video ngay lập tức cho 1 kênh cụ thể.
    """
    account = await db.get(Account, req.account_id)
    if not account:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy tài khoản #{req.account_id}")

    res = await execute_account_upload_job(
        account_id=req.account_id,
        privacy_mode=req.privacy_mode,
        skip_cooldown=not req.enable_cooldown,
        headless=req.headless,
        monitor=req.monitor,
        manual_post=req.manual_post,
        enable_cooldown=req.enable_cooldown,
        cooldown_min_minutes=req.cooldown_min_minutes,
        cooldown_max_minutes=req.cooldown_max_minutes,
        close_browser_after=req.close_browser_after,
        slot_index=req.slot_index,
        slot_total=req.slot_total,
    )
    return res


@router.post("/confirm-manual-post/{account_id}")
async def confirm_manual_post_endpoint(account_id: int):
    """Xác nhận người dùng đã bấm nút Đăng thủ công trên trình duyệt để bắt đầu hạ nhiệt FYP."""
    from app.automation.flows.upload_flow import MANUAL_POST_CONFIRMED
    MANUAL_POST_CONFIRMED.add(account_id)
    return {"success": True, "account_id": account_id, "message": f"Đã xác nhận Acc #{account_id} bấm Đăng xong -> Chuyển sang hạ nhiệt FYP."}


@router.post("/skip-cooldown/{account_id}")
async def skip_cooldown_endpoint(account_id: int):
    """Bỏ qua thời gian đếm ngược hạ nhiệt FYP sau khi đăng và đóng trình duyệt ngay."""
    from app.automation.flows.upload_flow import SKIP_COOLDOWN_ACCOUNTS
    SKIP_COOLDOWN_ACCOUNTS.add(account_id)
    return {"success": True, "account_id": account_id, "message": f"Đã gửi lệnh kết thúc hạ nhiệt FYP và đóng browser Acc #{account_id}."}


@router.post("/batch/start", status_code=202)
async def start_async_batch_publish(req: RunBatchPublishRequest):
    """Khởi chạy đăng bài hàng loạt bất đồng bộ ở Backend (202 Accepted) — không mất tiến độ khi đổi trang."""
    from app.services.batch_publish_service import batch_publish_manager
    try:
        return await batch_publish_manager.start_batch(
            account_ids=req.account_ids,
            privacy_mode=req.privacy_mode,
            headless=req.headless,
            monitor=req.monitor,
            manual_post=req.manual_post,
            enable_cooldown=req.enable_cooldown,
            cooldown_min_minutes=req.cooldown_min_minutes,
            cooldown_max_minutes=req.cooldown_max_minutes,
            close_browser_after=req.close_browser_after,
            concurrency=req.concurrency,
        )
    except RuntimeError as re_err:
        raise HTTPException(status_code=409, detail=str(re_err))
    except ValueError as val_err:
        raise HTTPException(status_code=400, detail=str(val_err))


@router.get("/batch/status")
async def get_async_batch_publish_status():
    """Trả trạng thái realtime của hàng đợi Async Batch Publish ở Backend."""
    from app.services.batch_publish_service import batch_publish_manager
    return batch_publish_manager.get_status()


@router.post("/batch/stop")
async def stop_async_batch_publish():
    """Dừng an toàn hàng đợi Async Batch Publish (không cắt ngang kênh đang bấm Đăng)."""
    from app.services.batch_publish_service import batch_publish_manager
    return batch_publish_manager.request_stop()


@router.post("/run-batch-sequential")
async def publish_batch_sequential(req: RunBatchPublishRequest, db: AsyncSession = Depends(get_db)):
    """
    Thực thi đăng bài song song tối đa 2 luồng cho danh sách các kênh được chọn với thuật toán
    chống trùng nhịp Proxy đa tầng:
    1. Lọc bỏ mọi tài khoản đã lưu trữ (archived).
    2. Phân tầng đồng pha theo Proxy (Tầng 1: đủ toàn bộ Proxy khác nhau -> Tầng 2 đồng pha)
       để 2 kênh chung Proxy luôn cách xa nhau tối đa (với 30 acc/15 proxy => cách ~40-45 phút).
    3. Ưu tiên bốc kênh có Proxy rảnh và đã hết cooldown toàn cục; kết hợp khóa độc quyền
       & giãn nhịp chéo tối thiểu 18-21 phút ở tầng thực thi.
    """
    import random
    from app.db.session import not_archived_clause
    from app.services.proxy_coordinator import (
        order_items_proxy_safe,
        partition_into_proxy_tiers,
        proxy_coordinator,
    )

    if not req.account_ids:
        raise HTTPException(status_code=400, detail="Vui lòng chọn ít nhất 1 kênh để đăng!")

    accs_res = await db.execute(
        select(Account.id, Account.proxy_id)
        .where(Account.id.in_(req.account_ids), not_archived_clause())
    )
    rows = list(accs_res.all())
    if not rows:
        raise HTTPException(status_code=400, detail="Không tìm thấy kênh hợp lệ (chưa lưu trữ) để đăng!")

    proxy_by_acc = {row[0]: row[1] for row in rows}
    valid_ids = list(proxy_by_acc.keys())
    tiers = partition_into_proxy_tiers(valid_ids, lambda aid: proxy_by_acc.get(aid))
    ordered_ids = order_items_proxy_safe(valid_ids, lambda aid: proxy_by_acc.get(aid))

    logger.info(
        f"[PUBLISH-PROXY-SAFE] Khởi chạy đăng bài cho {len(ordered_ids)} kênh "
        f"({len(tiers)} tầng tách IP, thứ tự={ordered_ids})"
    )

    max_workers = min(max(1, req.concurrency), 2, len(ordered_ids))
    pending = list(ordered_ids)
    dispatched_proxies: set[int] = set()
    lock = asyncio.Lock()
    results: List[Dict[str, Any]] = []

    async def _worker(slot_idx: int) -> None:
        if slot_idx > 0:
            # Lệch nhẹ 3-10s giữa 2 worker để tránh mở 2 trình duyệt trùng mili-giây
            await asyncio.sleep(random.uniform(3.0, 10.0))

        while True:
            chosen_id: Optional[int] = None
            chosen_proxy: Optional[int] = None
            wait_sec = 0.5

            async with lock:
                if not pending:
                    return

                candidates = [
                    (idx, aid) for idx, aid in enumerate(pending)
                    if proxy_by_acc.get(aid) is None or proxy_by_acc.get(aid) not in dispatched_proxies
                ]
                if candidates:
                    ready_rel, wait_sec = proxy_coordinator.pick_next_ready_index(
                        [aid for _, aid in candidates],
                        get_account_id=lambda aid: aid,
                        get_proxy_id=lambda aid: proxy_by_acc.get(aid),
                        task_type="PUBLISH",
                    )
                    if ready_rel is not None:
                        orig_idx, chosen_id = candidates[ready_rel]
                        pending.pop(orig_idx)
                        chosen_proxy = proxy_by_acc.get(chosen_id)
                        if chosen_proxy is not None:
                            dispatched_proxies.add(chosen_proxy)
                    elif not dispatched_proxies:
                        # Không có worker nào đang chạy proxy khác -> nhận acc sắp nguội nhất để vào cổng chờ hiển thị UI
                        best_orig_idx, best_aid = min(
                            candidates,
                            key=lambda pair: proxy_coordinator.remaining_cooldown_seconds(
                                proxy_by_acc.get(pair[1]), pair[1], task_type="PUBLISH"
                            )[0],
                        )
                        pending.pop(best_orig_idx)
                        chosen_id = best_aid
                        chosen_proxy = proxy_by_acc.get(chosen_id)
                        if chosen_proxy is not None:
                            dispatched_proxies.add(chosen_proxy)
                else:
                    wait_sec = 1.0

            if chosen_id is None:
                await asyncio.sleep(min(2.0, max(0.5, wait_sec)))
                continue

            try:
                logger.info(
                    f"[BATCH-2THREAD] Worker #{slot_idx + 1} xử lý Acc #{chosen_id} "
                    f"(Proxy #{chosen_proxy if chosen_proxy is not None else 'DIRECT'})"
                )
                res = await execute_account_upload_job(
                    account_id=chosen_id,
                    privacy_mode=req.privacy_mode,
                    skip_cooldown=not req.enable_cooldown,
                    headless=req.headless,
                    monitor=req.monitor,
                    manual_post=req.manual_post,
                    enable_cooldown=req.enable_cooldown,
                    cooldown_min_minutes=req.cooldown_min_minutes,
                    cooldown_max_minutes=req.cooldown_max_minutes,
                    close_browser_after=req.close_browser_after,
                    slot_index=slot_idx if max_workers == 2 else None,
                    slot_total=max_workers,
                )
                results.append(res)
            finally:
                if chosen_proxy is not None:
                    async with lock:
                        dispatched_proxies.discard(chosen_proxy)

    await asyncio.gather(*[_worker(i) for i in range(max_workers)])
    success_count = sum(1 for r in results if r.get("success"))
    failed_count = len(results) - success_count

    return {
        "total": len(ordered_ids),
        "proxy_tiers": len(tiers),
        "success_count": success_count,
        "failed_count": failed_count,
        "results": results,
    }


class DedupeModeRequest(BaseModel):
    global_dedupe: bool = False


@router.get("/dedupe-mode")
async def get_dedupe_mode(db: AsyncSession = Depends(get_db)):
    enabled = await ContentService.is_global_dedupe_enabled(db)
    return {"global_dedupe": enabled}


@router.post("/dedupe-mode")
async def set_dedupe_mode(req: DedupeModeRequest, db: AsyncSession = Depends(get_db)):
    setting = await db.get(AppSetting, "global_clip_dedupe")
    val = "true" if req.global_dedupe else "false"
    if setting:
        setting.value = val
    else:
        db.add(AppSetting(key="global_clip_dedupe", value=val))
    await db.commit()
    return {
        "success": True,
        "global_dedupe": req.global_dedupe,
        "message": (
            "Đã bật Chống trùng chéo toàn hệ thống (clip đã đăng ở 1 kênh sẽ bị chặn ở mọi kênh khác)."
            if req.global_dedupe
            else "Đã chuyển về Chống trùng theo từng kênh (chặn trùng clip trên chính kênh đó)."
        ),
    }


@router.get("/history")
async def get_publish_history(
    account_id: Optional[int] = Query(None),
    visibility: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    limit: int = Query(200, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
):
    """
    Lấy lịch sử đăng bài kèm đầy đủ chữ ký file .mp4 (tên file, dung lượng, thời lượng, MD5), hỗ trợ lọc & tìm kiếm.
    """
    stmt = select(PublishedPost).order_by(PublishedPost.id.desc())
    if account_id is not None:
        stmt = stmt.where(PublishedPost.account_id == account_id)
    if visibility and visibility.upper() in ("PUBLIC", "PRIVATE"):
        stmt = stmt.where(PublishedPost.visibility == visibility.upper())
    if search and search.strip():
        kw = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                PublishedPost.caption_used.ilike(kw),
                PublishedPost.mp4_name.ilike(kw),
                PublishedPost.original_path.ilike(kw),
                PublishedPost.source_channel.ilike(kw),
            )
        )
    stmt = stmt.limit(limit)
    posts = list((await db.execute(stmt)).scalars().all())

    acc_ids = {p.account_id for p in posts if p.account_id}
    vid_ids = {p.video_id for p in posts if p.video_id}
    accs_map = (
        {a.id: a for a in (await db.execute(select(Account).where(Account.id.in_(acc_ids)))).scalars().all()}
        if acc_ids else {}
    )
    vids_map = (
        {v.id: v for v in (await db.execute(select(Video).where(Video.id.in_(vid_ids)))).scalars().all()}
        if vid_ids else {}
    )

    history_list = []
    for p in posts:
        acc = accs_map.get(p.account_id) if p.account_id else None
        vid = vids_map.get(p.video_id) if p.video_id else None

        mp4_name = p.mp4_name
        if not mp4_name and (p.original_path or (vid and vid.original_path)):
            from app.services.smart_video_selector import normalize_mp4_name
            mp4_name = normalize_mp4_name(p.original_path or vid.original_path)

        size_bytes = p.file_size_bytes if p.file_size_bytes is not None else (vid.file_size_bytes if vid else None)
        dur_sec = p.duration_sec if p.duration_sec is not None else (vid.duration_sec if vid else None)
        md5_val = p.original_md5 or (vid.original_md5 if vid else None)

        history_list.append({
            "id": p.id,
            "account_id": p.account_id,
            "slot_number": (acc.slot_number or acc.id) if acc else p.account_id,
            "username": acc.username if acc else f"Acc #{p.account_id}",
            "display_name": acc.display_name if acc else None,
            "video_id": p.video_id,
            "mp4_name": mp4_name,
            "file_size_bytes": size_bytes,
            "duration_sec": dur_sec,
            "original_md5": md5_val,
            "source_channel": p.source_channel or (vid.source_channel if vid else None),
            "clip_date": p.clip_date or (vid.clip_date if vid else None),
            "visibility": p.visibility or "PRIVATE",
            "caption": p.caption_used,
            "published_at": p.published_at.isoformat() if p.published_at else None,
            "tiktok_video_url": p.post_url,
        })

    return {"history": history_list}
