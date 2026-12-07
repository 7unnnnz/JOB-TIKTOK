import asyncio
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.account import Account
from app.db.session import AsyncSessionLocal, get_db
from app.services.analytics_service import AnalyticsService, select_videos_to_hide
from app.services.status_service import AccountStatusManager

router = APIRouter(prefix="/analytics", tags=["Analytics"])

HIDE_PRIVATE_TASK_STATE: Dict[str, Any] = {
    "running": False,
    "stop_requested": False,
    "total_accounts": 0,
    "processed_accounts": 0,
    "current_account_id": None,
    "hidden_count": 0,
    "failed_count": 0,
    "logs": [],
    "last_finished_at": None,
}


class ScanChannelRequest(BaseModel):
    account_id: int
    headless: bool = Field(True, description="Mặc định chạy Ngầm (True) cho nhanh, hỗ trợ Trực tiếp (False)")
    monitor: str = Field("secondary", description="'secondary' hoặc 'primary'")


class ScanAllRequest(BaseModel):
    account_ids: Optional[List[int]] = None
    headless: bool = Field(True)
    monitor: str = Field("secondary")


@router.get("/report")
async def get_analytics_report(db: AsyncSession = Depends(get_db)):
    """
    Trả về báo cáo view live & phân tích chẩn đoán 0-view của toàn bộ các kênh.
    """
    return await AnalyticsService.get_full_report(db)


@router.post("/scan-channel")
async def scan_single_channel_analytics(req: ScanChannelRequest, db: AsyncSession = Depends(get_db)):
    """
    Quét trực tiếp lượt xem & trạng thái từng video trên TikTok Studio Content cho 1 kênh (qua ProxyRhythmCoordinator).
    """
    from app.services.proxy_coordinator import proxy_coordinator
    acc = await db.get(Account, req.account_id)
    if not acc:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy tài khoản #{req.account_id}")
    try:
        async with proxy_coordinator.acquire_proxy_slot(
            proxy_id=acc.proxy_id,
            account_id=acc.id,
            task_type="MIXED",
            min_gap_override=25.0,
        ):
            channel_data = await AnalyticsService.scan_single_channel(
                account_id=req.account_id,
                db=db,
                headless=req.headless,
                monitor=req.monitor,
            )
        return {"success": True, "channel": channel_data}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception:
        raise HTTPException(status_code=500, detail=f"Lỗi quét kênh #{req.account_id}.")


@router.post("/scan-all")
async def scan_all_channels_analytics(req: Optional[ScanAllRequest] = None, db: AsyncSession = Depends(get_db)):
    """
    Quét lần lượt toàn bộ các kênh được chọn theo tầng tách Proxy an toàn.
    """
    from app.db.session import not_archived_clause
    from app.services.proxy_coordinator import order_items_proxy_safe, proxy_coordinator

    headless = req.headless if req else True
    monitor = req.monitor if req else "secondary"

    stmt = select(Account).where(not_archived_clause()).order_by(Account.id.asc())
    if req and req.account_ids:
        stmt = stmt.where(Account.id.in_(req.account_ids))
    accounts = list((await db.execute(stmt)).scalars().all())
    accounts = order_items_proxy_safe(accounts, lambda a: a.proxy_id)

    results = []
    for acc in accounts:
        async with proxy_coordinator.acquire_proxy_slot(
            proxy_id=acc.proxy_id,
            account_id=acc.id,
            task_type="MIXED",
            min_gap_override=25.0,
        ):
            res = await AnalyticsService.scan_single_channel(
                account_id=acc.id,
                db=db,
                headless=headless,
                monitor=monitor,
            )
            results.append(res)

    report = await AnalyticsService.get_full_report(db)
    return {"success": True, "scanned_count": len(results), "report": report}


class HidePrivateRequest(BaseModel):
    account_id: Optional[int] = None
    account_ids: Optional[List[int]] = None
    mode: str = Field("filter", pattern="^(filter|manual)$")
    selected_titles: Optional[List[str]] = None
    max_views: int = Field(200, ge=0, le=100000)
    min_age_hours: float = Field(24.0, ge=0.0, le=8760.0)
    include_low_views: bool = True
    include_restricted: bool = True
    headless: bool = False
    monitor: str = Field("secondary")


async def _run_hide_private_direct(
    targets: List[Tuple[int, List[str], Optional[Dict[str, Any]]]],
    monitor: str,
) -> None:
    HIDE_PRIVATE_TASK_STATE.update({
        "running": True,
        "stop_requested": False,
        "total_accounts": len(targets),
        "processed_accounts": 0,
        "current_account_id": None,
        "hidden_count": 0,
        "failed_count": 0,
        "logs": [],
    })
    try:
        for aid, titles, filter_cfg in targets:
            if HIDE_PRIVATE_TASK_STATE["stop_requested"]:
                HIDE_PRIVATE_TASK_STATE["logs"].append(f"Acc #{aid}: Đã dừng theo yêu cầu.")
                break

            HIDE_PRIVATE_TASK_STATE["current_account_id"] = aid
            msg_running = (
                f"Đang mở trình duyệt ẩn {len(titles)} clip sang Riêng tư..."
                if titles
                else "Đang mở trực tiếp TikTok Studio quét & lọc clip để ẩn Riêng tư..."
            )
            AccountStatusManager.set_status(aid, "RUNNING", msg_running, 50)
            try:
                from app.services.proxy_coordinator import proxy_coordinator
                async with AsyncSessionLocal() as pre_db:
                    acc_meta = await pre_db.get(Account, aid)
                    pid = acc_meta.proxy_id if acc_meta else None
                async with proxy_coordinator.acquire_proxy_slot(
                    proxy_id=pid,
                    account_id=aid,
                    task_type="MIXED",
                    min_gap_override=25.0,
                ):
                    async with AsyncSessionLocal() as db:
                        res = await AnalyticsService.hide_account_videos_private(
                            account_id=aid,
                            db=db,
                            target_titles=titles,
                            headless=False,
                            monitor=monitor,
                            filter_cfg=filter_cfg,
                        )
                hidden_c = int(res.get("hidden_count") or 0)
                failed_c = int(res.get("failed_count") or 0)
                skipped_young = int(res.get("skipped_young_count") or 0)
                scanned_pub = int(res.get("scanned_public_count") or 0)
                HIDE_PRIVATE_TASK_STATE["hidden_count"] += hidden_c
                HIDE_PRIVATE_TASK_STATE["failed_count"] += failed_c
                fail_reasons = [
                    d.get("message")
                    for d in (res.get("details") or [])
                    if isinstance(d, dict) and not d.get("success") and d.get("message")
                ]
                err_txt = ""
                if res.get("error"):
                    err_txt = f" — Lỗi: {res['error']}"
                elif fail_reasons:
                    err_txt = f" — Chi tiết: {fail_reasons[0]}"
                extra_note = ""
                if skipped_young > 0 and filter_cfg:
                    extra_note = f" (bỏ qua {skipped_young} clip chưa đủ {filter_cfg.get('min_age_hours', 0):g}h)"
                pub_prefix = f"Quét {scanned_pub} clip công khai → " if filter_cfg is not None else ""
                HIDE_PRIVATE_TASK_STATE["logs"].append(
                    f"Acc #{aid}: {pub_prefix}Đã ẩn {hidden_c} clip, lỗi {failed_c}{extra_note}{err_txt}"
                )
                AccountStatusManager.set_status(
                    aid,
                    "IDLE" if failed_c == 0 else "ERROR",
                    f"Đã ẩn {hidden_c} clip sang Riêng tư{extra_note}" if failed_c == 0 else f"Ẩn {hidden_c}, lỗi {failed_c}{err_txt[:60]}",
                    100 if failed_c == 0 else 0,
                )
            except Exception as exc:
                HIDE_PRIVATE_TASK_STATE["failed_count"] += max(1, len(titles))
                HIDE_PRIVATE_TASK_STATE["logs"].append(f"Acc #{aid}: Lỗi {str(exc)[:100]}")
                AccountStatusManager.set_status(aid, "ERROR", f"Lỗi ẩn clip: {str(exc)[:60]}", 0)
            finally:
                HIDE_PRIVATE_TASK_STATE["processed_accounts"] += 1
    finally:
        HIDE_PRIVATE_TASK_STATE["running"] = False
        HIDE_PRIVATE_TASK_STATE["current_account_id"] = None
        HIDE_PRIVATE_TASK_STATE["last_finished_at"] = datetime.now().isoformat()


@router.post("/hide-private")
async def trigger_hide_videos_private(req: HidePrivateRequest, db: AsyncSession = Depends(get_db)):
    """
    Mở trình duyệt trực tiếp (không chạy nền) để ẩn các clip sang Riêng tư ('Chỉ mình tôi') trên TikTok Studio:
    - mode='filter': tự động lọc từ cache hoặc mở TikTok Studio quét live & ẩn nếu chưa có cache.
    - mode='manual': ẩn đúng các tiêu đề clip người dùng đã tick chọn cho 1 kênh.
    """
    if HIDE_PRIVATE_TASK_STATE["running"]:
        raise HTTPException(status_code=409, detail="Đang có tiến trình ẩn clip Riêng tư đang chạy. Vui lòng đợi hoàn tất hoặc bấm Dừng.")

    report = await AnalyticsService.get_full_report(db)
    channels = report.get("channels", [])
    if req.account_id is not None:
        channels = [c for c in channels if c["id"] == req.account_id]
    elif req.account_ids:
        id_set = set(req.account_ids)
        channels = [c for c in channels if c["id"] in id_set]

    filter_cfg = {
        "max_views": req.max_views,
        "min_age_hours": req.min_age_hours,
        "include_low_views": req.include_low_views,
        "include_restricted": req.include_restricted,
    }

    targets: List[Tuple[int, List[str], Optional[Dict[str, Any]]]] = []
    for ch in channels:
        if req.mode == "filter":
            # Luôn quét live toàn bộ bảng TikTok Studio Content để không bỏ sót clip mới / clip nằm dưới scroll
            targets.append((ch["id"], [], filter_cfg))
        else:
            vids = ch.get("videos") or []
            if vids:
                matched = select_videos_to_hide(
                    videos=vids,
                    mode="manual",
                    selected_titles=req.selected_titles,
                )
                titles = [v["title"] for v in matched if v.get("title")]
            else:
                titles = [t.strip() for t in (req.selected_titles or []) if t and t.strip()]
            if titles:
                targets.append((ch["id"], titles, None))

    if not targets:
        raise HTTPException(
            status_code=400,
            detail="Không tìm thấy clip công khai nào phù hợp điều kiện để ẩn sang Riêng tư.",
        )

    total_clips = sum(len(t) for _, t, _ in targets)
    # Set running=True đồng bộ trước create_task để triệt tiêu TOCTOU race condition
    HIDE_PRIVATE_TASK_STATE.update({
        "running": True,
        "stop_requested": False,
        "total_accounts": len(targets),
        "processed_accounts": 0,
        "current_account_id": None,
        "hidden_count": 0,
        "failed_count": 0,
        "logs": [],
    })
    # Luôn chạy trực tiếp hiện cửa sổ trình duyệt (headless=False), không chạy nền
    from app.core.async_utils import spawn_background_task
    spawn_background_task(_run_hide_private_direct(targets, req.monitor), name="hide_private_direct")
    return {
        "success": True,
        "started": True,
        "target_accounts": len(targets),
        "target_clips": total_clips,
        "headless": False,
        "message": (
            f"Đã mở trình duyệt chạy trực tiếp ẩn {total_clips} clip trên {len(targets)} kênh sang Riêng tư."
            if total_clips > 0
            else f"Đã mở trình duyệt chạy trực tiếp quét & ẩn clip khớp bộ lọc cho {len(targets)} kênh."
        ),
    }


@router.get("/hide-private/status")
async def get_hide_private_status():
    return HIDE_PRIVATE_TASK_STATE


@router.post("/hide-private/stop")
async def stop_hide_private_task():
    if not HIDE_PRIVATE_TASK_STATE["running"]:
        return {"success": True, "message": "Không có tiến trình ẩn clip nào đang chạy."}
    HIDE_PRIVATE_TASK_STATE["stop_requested"] = True
    return {"success": True, "message": "Đã gửi lệnh dừng sau khi xử lý xong kênh hiện tại."}
