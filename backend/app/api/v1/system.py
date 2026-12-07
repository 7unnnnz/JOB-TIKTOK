import asyncio
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import SCREENSHOTS_DIR
from app.db.models.account import Account
from app.db.models.activity_log import ActivityLog
from app.db.models.proxy import Proxy
from app.db.session import get_db, not_archived_clause
from app.schemas.system import DashboardOverviewResponse, SystemMetricsResponse
from app.services.audit_service import log_activity
from app.services.maintenance_service import (
    cleanup_storage_sync,
    create_hot_backup_sync,
    get_storage_report,
    list_backups_sync,
    resolve_backup_file,
    validate_and_restore_backup_sync,
)
from app.services.resource_guard import get_system_metrics_async

router = APIRouter(prefix="/system", tags=["System"])


class CleanupRequest(BaseModel):
    clean_profiles_cache: bool = True
    clean_shell_cache: bool = True
    clean_temp_render: bool = True
    clean_exports: bool = True
    checkpoint_wal: bool = True


class CreateBackupRequest(BaseModel):
    include_secret_key: bool = False


@router.get("/metrics", response_model=SystemMetricsResponse)
async def read_metrics():
    return await get_system_metrics_async()


@router.get("/overview", response_model=DashboardOverviewResponse)
async def read_dashboard_overview(db: AsyncSession = Depends(get_db)):
    metrics = await get_system_metrics_async()
    active_filter = not_archived_clause()

    total_accs = await db.scalar(select(func.count(Account.id)).where(active_filter)) or 0
    warming_accs = await db.scalar(
        select(func.count(Account.id)).where(
            active_filter,
            or_(
                Account.status.in_(["WARMING_D1", "WARMING_D2", "WARMING_D3", "WARMING_UP"]),
                Account.readiness_group == "WARMUP",
            ),
        )
    ) or 0
    active_accs = await db.scalar(
        select(func.count(Account.id)).where(
            active_filter,
            or_(Account.status.in_(["ACTIVE", "IDLE", "SETUP_DONE"]), Account.cookie_status.in_(["LIVE", "VALID"])),
        )
    ) or 0
    need_human_accs = await db.scalar(
        select(func.count(Account.id)).where(
            active_filter,
            or_(
                Account.status == "PAUSED_HUMAN",
                Account.cookie_status.in_(["EXPIRED", "CAPTCHA"]),
            ),
        )
    ) or 0
    shadowban_accs = await db.scalar(
        select(func.count(Account.id)).where(active_filter, Account.status == "SHADOWBAN_SUSPECT")
    ) or 0
    target_reached_accs = await db.scalar(
        select(func.count(Account.id)).where(active_filter, Account.status == "TARGET_REACHED")
    ) or 0

    total_proxies = await db.scalar(select(func.count(Proxy.id))) or 0
    alive_proxies = await db.scalar(
        select(func.count(Proxy.id)).where(Proxy.status == "ALIVE")
    ) or 0

    return DashboardOverviewResponse(
        total_accounts=total_accs,
        warming_accounts=warming_accs,
        active_accounts=active_accs,
        need_human_accounts=need_human_accs,
        suspect_shadowban_accounts=shadowban_accs,
        target_reached_accounts=target_reached_accs,
        total_proxies=total_proxies,
        alive_proxies=alive_proxies,
        system_metrics=metrics,
    )


@router.get("/storage")
async def get_system_storage():
    """Báo cáo chi tiết dung lượng thư mục data/ và dung lượng cache có thể dọn an toàn."""
    return await asyncio.to_thread(get_storage_report)


@router.post("/cleanup")
async def trigger_system_cleanup(req: Optional[CleanupRequest] = None):
    """Dọn an toàn cache Chromium (giữ nguyên cookie/session), temp_render, exports và checkpoint WAL."""
    cfg = req or CleanupRequest()
    res = await asyncio.to_thread(
        cleanup_storage_sync,
        clean_profiles_cache=cfg.clean_profiles_cache,
        clean_shell_cache=cfg.clean_shell_cache,
        clean_temp_render=cfg.clean_temp_render,
        clean_exports=cfg.clean_exports,
        checkpoint_wal=cfg.checkpoint_wal,
    )
    await log_activity(
        "SYSTEM_CLEANUP",
        f"Dọn đĩa an toàn: giải phóng {res['freed_mb']} MB ({res['removed_cache_dirs']} thư mục cache, {res['removed_files']} tệp tạm).",
    )
    return res


@router.get("/backups")
async def list_system_backups():
    """Liệt kê danh sách bản sao lưu trong data/backups/."""
    return {"backups": await asyncio.to_thread(list_backups_sync)}


@router.post("/backup")
async def create_system_backup(req: Optional[CreateBackupRequest] = None):
    """Tạo bản sao lưu nóng SQLite (`sqlite3.backup`) kèm kiểm tra integrity_check."""
    include_secret = bool(req.include_secret_key) if req else False
    try:
        res = await asyncio.to_thread(create_hot_backup_sync, include_secret_key=include_secret)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Không thể tạo backup: {type(e).__name__}")
    await log_activity(
        "SYSTEM_BACKUP",
        f"Tạo bản sao lưu {res['filename']} ({res['size_mb']} MB, include_secret_key={res['include_secret_key']}).",
    )
    return res


@router.get("/backups/{filename}/download")
async def download_system_backup(filename: str):
    """Tải bản sao lưu từ data/backups/ (được gắn Cache-Control: no-store qua middleware)."""
    try:
        fpath = resolve_backup_file(filename)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except FileNotFoundError as fe:
        raise HTTPException(status_code=404, detail=str(fe))
    media_type = "application/zip" if fpath.suffix.lower() == ".zip" else "application/octet-stream"
    return FileResponse(path=str(fpath), filename=fpath.name, media_type=media_type)


@router.post("/restore")
async def restore_system_backup(file: UploadFile = File(...)):
    """Khôi phục `data/app.db` từ bản sao lưu `.zip` hoặc `.db` sau khi kiểm tra integrity_check."""
    buf = bytearray()
    max_bytes = 100 * 1024 * 1024
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise HTTPException(status_code=413, detail="Tệp backup vượt quá giới hạn 100 MB.")
    try:
        res = await asyncio.to_thread(validate_and_restore_backup_sync, bytes(buf), file.filename or "restore.zip")
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Khôi phục thất bại: {type(e).__name__}")
    await log_activity(
        "SYSTEM_RESTORE",
        f"Khôi phục DB thành công từ {file.filename} (pre_restore={res.get('pre_restore_backup')}).",
        level="WARN",
    )
    return res


@router.get("/activity-logs")
async def list_activity_logs(
    level: Optional[str] = Query(None, description="INFO | WARN | ERROR"),
    action: Optional[str] = Query(None),
    account_id: Optional[int] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    """Liệt kê nhật ký hoạt động hệ thống (Audit Log) từ bảng activity_logs."""
    stmt = select(ActivityLog).order_by(ActivityLog.id.desc())
    count_stmt = select(func.count(ActivityLog.id))
    if level:
        lvl = level.strip().upper()
        stmt = stmt.where(ActivityLog.level == lvl)
        count_stmt = count_stmt.where(ActivityLog.level == lvl)
    if action:
        act = action.strip().upper()
        stmt = stmt.where(ActivityLog.action == act)
        count_stmt = count_stmt.where(ActivityLog.action == act)
    if account_id is not None:
        stmt = stmt.where(ActivityLog.account_id == account_id)
        count_stmt = count_stmt.where(ActivityLog.account_id == account_id)

    total = await db.scalar(count_stmt) or 0
    rows = (await db.execute(stmt.offset(offset).limit(limit))).scalars().all()
    return {
        "total": total,
        "items": [
            {
                "id": r.id,
                "account_id": r.account_id,
                "job_id": r.job_id,
                "level": r.level,
                "action": r.action,
                "message": r.message,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
    }


@router.get("/screenshots")
async def list_diagnostic_screenshots(limit: int = Query(20, ge=1, le=100)):
    """Liệt kê ảnh chụp chẩn đoán lỗi gần nhất trong data/screenshots/."""
    sdir = SCREENSHOTS_DIR.resolve()
    if not sdir.exists():
        return {"screenshots": []}
    files = sorted(
        [p for p in sdir.iterdir() if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg")],
        key=lambda x: x.stat().st_mtime,
        reverse=True,
    )[:limit]
    return {
        "screenshots": [
            {
                "filename": p.name,
                "size_kb": round(p.stat().st_size / 1024, 1),
                "created_at": p.stat().st_mtime,
            }
            for p in files
        ]
    }


@router.get("/screenshots/{filename}")
async def get_diagnostic_screenshot(filename: str):
    """Trả ảnh chẩn đoán lỗi (kiểm tra chặt is_relative_to SCREENSHOTS_DIR)."""
    sdir = SCREENSHOTS_DIR.resolve()
    clean = Path(filename).name
    if clean != filename or Path(clean).suffix.lower() not in (".png", ".jpg", ".jpeg"):
        raise HTTPException(status_code=400, detail="Tên tệp ảnh không hợp lệ.")
    target = (sdir / clean).resolve()
    if not target.is_relative_to(sdir) or not target.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy ảnh chẩn đoán.")
    media = "image/png" if target.suffix.lower() == ".png" else "image/jpeg"
    return FileResponse(path=str(target), filename=target.name, media_type=media)
