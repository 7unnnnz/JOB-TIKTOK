import random
import asyncio
from pathlib import Path
from typing import Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, update, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.automation.flows.upload_flow import UploadFlow
from app.core.security import validate_media_dir
from app.db.models.account import Account
from app.db.models.niche import Niche
from app.db.models.proxy import Proxy
from app.db.models.published_post import PublishedPost
from app.db.models.video import Video
from app.db.session import AsyncSessionLocal, get_db
from app.services.content_service import ContentService
from app.services.proxy_guard import ProxyKillSwitchTriggered
from app.services.smart_video_selector import clear_posted_markers_in_folder, scan_channel_folder
from app.services.window_tiler import calculate_10_grid_bounds

router = APIRouter(prefix="/videos", tags=["Videos"])


class AutoMapRootRequest(BaseModel):
    root_folder: Optional[str] = Field(None, description="Đường dẫn thư mục gốc chứa các thư mục kênh")
    root_folder_2: Optional[str] = Field(None, description="Đường dẫn thư mục gốc cho cụm acc 11..20 (vd: F:\\Youtube Shorts\\Tiktok_#2)")
    group_index: Optional[int] = Field(None, ge=1, description="Chỉ định map riêng 1 nhóm (1 = #1-#10, 2 = #11-#20, ...)")
    group_folders: Optional[Dict[int, str]] = Field(None, description="Ánh xạ {số_nhóm: đường_dẫn_gốc} để map tùy chọn từng nhóm")


class UpdateAccountFolderRequest(BaseModel):
    folder_path: str = Field(..., description="Đường dẫn thư mục video của kênh")


class PublishNowRequest(BaseModel):
    privacy_mode: str = Field("PRIVATE", description="PRIVATE (Chỉ mình tôi) | PUBLIC | FRIENDS")
    skip_cooldown: bool = Field(True, description="Bỏ qua bước lướt FYP 3-5 phút sau khi đăng")
    headless: bool = Field(False, description="Chạy ẩn trình duyệt hay mở trực quan")
    monitor: str = Field("primary")


class BulkPublishRequest(BaseModel):
    account_ids: Optional[List[int]] = None
    privacy_mode: str = Field("PRIVATE")
    skip_cooldown: bool = Field(True)
    headless: bool = Field(False)
    monitor: str = Field("primary")
    concurrency: int = Field(2, ge=1, le=5)


@router.post("/auto-map-root")
async def auto_map_root_folder(req: AutoMapRootRequest, db: AsyncSession = Depends(get_db)):
    try:
        if req.root_folder:
            validate_media_dir(req.root_folder, must_exist=True)
        if req.root_folder_2:
            validate_media_dir(req.root_folder_2, must_exist=True)
        if req.group_folders:
            for _g, fp in req.group_folders.items():
                if fp:
                    validate_media_dir(fp, must_exist=True)
        return await ContentService.auto_map_root_folder(
            req.root_folder,
            db,
            root_folder_2=req.root_folder_2,
            group_index=req.group_index,
            group_folders=req.group_folders,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/clear-maps")
async def clear_video_folder_maps(
    group_index: Optional[int] = Query(None, ge=1, description="Chỉ xóa map của nhóm chỉ định; để trống sẽ xóa toàn bộ"),
    db: AsyncSession = Depends(get_db),
):
    """Xóa đường dẫn thư mục đã map (dedicated_video_folder) khỏi tài khoản theo slot_number để map lại từ đầu."""
    from sqlalchemy import func
    from app.db.session import not_archived_clause

    stmt = select(Account).where(not_archived_clause(), Account.dedicated_video_folder.is_not(None))
    if group_index is not None:
        start_slot = (group_index - 1) * 10 + 1
        end_slot = group_index * 10
        effective_slot = func.coalesce(Account.slot_number, Account.id)
        stmt = stmt.where(effective_slot >= start_slot, effective_slot <= end_slot)

    accs = list((await db.execute(stmt)).scalars().all())
    for acc in accs:
        acc.dedicated_video_folder = None
    await db.commit()

    scope_label = f"Nhóm {group_index}" if group_index is not None else "toàn bộ các kênh"
    return {
        "success": True,
        "cleared_count": len(accs),
        "message": f"Đã xóa liên kết thư mục của {len(accs)} kênh ({scope_label}). Bạn có thể map lại từ đầu!",
    }


@router.get("/overview")
async def get_channels_content_overview(db: AsyncSession = Depends(get_db)):
    """Trả về tổng quan kho clip của tất cả tài khoản kèm clip tiếp theo sắp đăng."""
    res = await db.execute(
        select(Account)
        .where(or_(Account.is_archived == False, Account.is_archived.is_(None)))
        .order_by(Account.slot_number.asc(), Account.id.asc())
    )
    accounts = list(res.scalars().all())
    items = []
    for acc in accounts:
        folder = acc.dedicated_video_folder
        if folder and Path(folder).exists():
            posted_md5s, posted_paths, posted_sigs = await ContentService._get_account_posted_context(acc.id, db)
            info = await asyncio.to_thread(
                scan_channel_folder,
                Path(folder),
                posted_md5s=posted_md5s,
                posted_paths=posted_paths,
                posted_signatures=posted_sigs,
            )
            next_clip = info["candidates"][0].to_dict() if info["candidates"] else None
            items.append({
                "account_id": acc.id,
                "slot_number": acc.slot_number or acc.id,
                "username": acc.username,
                "cookie_status": acc.cookie_status,
                "status": acc.status,
                "folder": folder,
                "exists": True,
                "sources": info["sources"],
                "latest_date": info["latest_date"],
                "available_count": info["total_available"],
                "posted_count": info["total_posted"],
                "next_clip": next_clip,
            })
        else:
            items.append({
                "account_id": acc.id,
                "slot_number": acc.slot_number or acc.id,
                "username": acc.username,
                "cookie_status": acc.cookie_status,
                "status": acc.status,
                "folder": folder,
                "exists": False,
                "sources": [],
                "latest_date": None,
                "available_count": 0,
                "posted_count": 0,
                "next_clip": None,
            })
    return {"channels": items, "total_channels": len(items)}


@router.put("/accounts/{account_id}/folder")
async def update_account_folder(
    account_id: int,
    req: UpdateAccountFolderRequest,
    db: AsyncSession = Depends(get_db),
):
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    try:
        folder = validate_media_dir(req.folder_path, must_exist=True)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    account.dedicated_video_folder = str(folder)
    await db.commit()
    return await ContentService.get_channel_queue_preview(account, db)


@router.post("/sync-posted")
async def sync_posted_markers_endpoint(
    account_id: Optional[int] = Query(None, description="ID kênh cần đồng bộ (bỏ trống = toàn bộ kênh đang map)"),
    db: AsyncSession = Depends(get_db),
):
    """Đối chiếu Lịch sử đăng bài trong DB với thư mục vừa map và tự đánh dấu lại [POSTED]_ cho các clip đã đăng."""
    from app.db.session import not_archived_clause

    stmt = select(Account).where(
        not_archived_clause(),
        Account.dedicated_video_folder.is_not(None),
    )
    if account_id is not None:
        stmt = stmt.where(Account.id == account_id)

    accounts = list((await db.execute(stmt.order_by(Account.id.asc()))).scalars().all())
    total_marked = 0
    details = []
    for acc in accounts:
        res = await ContentService.sync_posted_markers_for_account(acc, db)
        total_marked += int(res.get("marked_count") or 0)
        details.append(res)

    return {
        "success": True,
        "synced_accounts": len(accounts),
        "total_marked": total_marked,
        "details": details,
        "message": f"Đã đồng bộ lại {total_marked} clip [POSTED]_ từ Lịch sử cho {len(accounts)} kênh đang map.",
    }


@router.post("/accounts/{account_id}/clear-posted")
async def clear_account_posted(
    account_id: int,
    keep_db_history: bool = Query(False, description="True = chỉ gỡ tiền tố [POSTED]_ trên đĩa, giữ lịch sử chống trùng DB"),
    db: AsyncSession = Depends(get_db),
):
    """Gỡ tiền tố [POSTED]_ trên ổ đĩa và tùy chọn xóa trạng thái đã đăng (USED/RESERVED + PublishedPost) trong DB."""
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    fs_res = {"unmarked_files": 0, "removed_markers": 0}
    if account.dedicated_video_folder:
        try:
            folder = validate_media_dir(account.dedicated_video_folder, must_exist=True)
            fs_res = await asyncio.to_thread(clear_posted_markers_in_folder, folder)
        except ValueError:
            pass

    db_deleted = 0
    if not keep_db_history:
        post_del_res = await db.execute(
            delete(PublishedPost).where(PublishedPost.account_id == account_id)
        )
        del_res = await db.execute(
            delete(Video).where(
                Video.account_id == account_id,
                Video.status.in_(["USED", "RESERVED"]),
            )
        )
        db_deleted = int(del_res.rowcount or 0) + int(post_del_res.rowcount or 0)
    await db.commit()

    return {
        "success": True,
        "account_id": account_id,
        "unmarked_files": fs_res["unmarked_files"],
        "removed_markers": fs_res["removed_markers"],
        "reset_db_records": db_deleted,
        "keep_db_history": keep_db_history,
        "message": (
            f"Đã gỡ {fs_res['unmarked_files']} file [POSTED]_ cho Acc #{account_id} (giữ nguyên lịch sử chống trùng DB)."
            if keep_db_history
            else f"Đã xóa trạng thái Posted cho Acc #{account_id}: gỡ {fs_res['unmarked_files']} file [POSTED]_, reset {db_deleted} bản ghi DB."
        ),
    }


@router.get("/accounts/{account_id}/queue-preview")
async def preview_account_queue(
    account_id: int,
    limit: int = 25,
    db: AsyncSession = Depends(get_db),
):
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")
    return await ContentService.get_channel_queue_preview(account, db, limit=limit)


@router.post("/accounts/{account_id}/scan")
async def scan_account_videos(account_id: int, db: AsyncSession = Depends(get_db)):
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")
    return await ContentService.scan_account_video_folder(account, db)


@router.get("/accounts/{account_id}")
async def list_account_videos(
    account_id: int,
    status: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Video).where(Video.account_id == account_id).order_by(Video.id.desc())
    if status:
        stmt = stmt.where(Video.status == status)
    result = await db.execute(stmt)
    videos = result.scalars().all()
    return [{
        "id": v.id,
        "title_hint": v.title_hint,
        "caption_text": v.caption_text,
        "source_channel": v.source_channel,
        "clip_date": v.clip_date,
        "status": v.status,
        "original_md5": v.original_md5,
        "original_path": v.original_path,
        "paired_txt_path": v.paired_txt_path,
        "used_at": v.used_at,
    } for v in videos]


@router.get("/accounts/{account_id}/inventory")
async def check_inventory(account_id: int, db: AsyncSession = Depends(get_db)):
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")
    return await ContentService.check_inventory_levels(account, db)


@router.post("/accounts/{account_id}/publish-now")
async def publish_now(
    account_id: int,
    req: Optional[PublishNowRequest] = None,
    db: AsyncSession = Depends(get_db),
):
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    video = await ContentService.get_next_available_video(account, db)
    if not video:
        raise HTTPException(status_code=400, detail="Không còn video nào khả dụng trong kho!")

    niche = await db.get(Niche, account.niche_id) if account.niche_id else None
    proxy = await db.get(Proxy, account.proxy_id) if account.proxy_id else None

    privacy_mode = req.privacy_mode if req else "PRIVATE"
    skip_cooldown = req.skip_cooldown if req else True
    headless = req.headless if req else False
    monitor = req.monitor if req else "primary"
    bounds = calculate_10_grid_bounds(0, total=1, monitor=monitor, account_id=account.id) if not headless else None

    from app.services.proxy_coordinator import proxy_coordinator
    from app.workers.scheduler import WORKER_SEMAPHORE

    try:
        async with proxy_coordinator.acquire_proxy_slot(
            proxy_id=account.proxy_id,
            account_id=account.id,
            task_type="PUBLISH",
            exit_ip=proxy.last_checked_ip if proxy else None,
        ):
            async with WORKER_SEMAPHORE:
                res = await UploadFlow.publish_video(
                    account=account,
                    video=video,
                    niche=niche,
                    proxy=proxy,
                    privacy_mode=privacy_mode,
                    skip_cooldown=skip_cooldown,
                    headless=headless,
                    window_bounds=bounds,
                    db_session=db,
                )
        await db.commit()
        await db.refresh(account)
        return res
    except ProxyKillSwitchTriggered as e:
        video.status = "AVAILABLE"
        await db.commit()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        video.status = "AVAILABLE"
        await db.commit()
        raise HTTPException(status_code=500, detail=f"Lỗi khi upload video: {type(e).__name__}")


@router.post("/bulk-publish-test")
async def bulk_publish_test(req: BulkPublishRequest, db: AsyncSession = Depends(get_db)):
    """Chạy đăng thử nghiệm (Private) cho nhiều tài khoản qua ProxyRhythmCoordinator & WORKER_SEMAPHORE."""
    from app.db.session import not_archived_clause
    from app.services.proxy_coordinator import order_items_proxy_safe, proxy_coordinator
    from app.workers.scheduler import WORKER_SEMAPHORE

    stmt = select(Account).where(not_archived_clause()).order_by(Account.id.asc())
    if req.account_ids:
        stmt = stmt.where(Account.id.in_(req.account_ids))
    accounts = list((await db.execute(stmt)).scalars().all())
    if not accounts:
        raise HTTPException(status_code=400, detail="Không tìm thấy tài khoản nào.")

    accounts = order_items_proxy_safe(accounts, lambda a: a.proxy_id)
    sem = asyncio.Semaphore(max(1, min(req.concurrency, 3)))
    total = len(accounts)

    async def _run_one(idx: int, acc_id: int, proxy_id: Optional[int]):
        if idx > 0 and not req.headless:
            await asyncio.sleep(random.uniform(8.0, 25.0))
        async with proxy_coordinator.acquire_proxy_slot(
            proxy_id=proxy_id,
            account_id=acc_id,
            task_type="PUBLISH",
        ):
            async with sem:
                async with WORKER_SEMAPHORE:
                    async with AsyncSessionLocal() as session:
                        acc = await session.get(Account, acc_id)
                        if not acc or acc.is_archived:
                            return {"success": False, "account_id": acc_id, "error": "Account not found"}
                        video = await ContentService.get_next_available_video(acc, session)
                        if not video:
                            return {"success": False, "account_id": acc_id, "error": "Hết clip khả dụng trong thư mục"}
                        niche = await session.get(Niche, acc.niche_id) if acc.niche_id else None
                        proxy = await session.get(Proxy, acc.proxy_id) if acc.proxy_id else None
                        bounds = calculate_10_grid_bounds(idx, total=total, cols=5, rows=2, monitor=req.monitor, account_id=acc_id) if not req.headless else None
                        try:
                            res = await UploadFlow.publish_video(
                                account=acc,
                                video=video,
                                niche=niche,
                                proxy=proxy,
                                privacy_mode=req.privacy_mode,
                                skip_cooldown=req.skip_cooldown,
                                headless=req.headless,
                                window_bounds=bounds,
                                db_session=session,
                            )
                            await session.commit()
                            return res
                        except Exception as e:
                            video.status = "AVAILABLE"
                            await session.commit()
                            return {"success": False, "account_id": acc_id, "error": str(e)}

    results = await asyncio.gather(*[_run_one(i, a.id, a.proxy_id) for i, a in enumerate(accounts)])
    ok = [r for r in results if isinstance(r, dict) and r.get("success")]
    fail = [r for r in results if not (isinstance(r, dict) and r.get("success"))]
    return {
        "success": len(fail) == 0 and len(ok) > 0,
        "completed": len(ok),
        "failed": len(fail),
        "total": total,
        "results": results,
    }
