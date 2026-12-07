import re
import csv
import io
import json
import random
import shutil
import asyncio
from typing import List, Optional, Dict, Any
from pathlib import Path
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update, delete, func, or_, text

from app.db.session import get_db
from app.db.models.account import Account
from app.db.models.proxy import Proxy
from app.schemas.account import (
    AccountCreate, AccountUpdate, AccountResponse,
    BulkCookieImportRequest, CookieImportItem, BulkAccountTextImportRequest,
    BulkManualTakeoverRequest, BulkManualTakeoverCloseRequest,
    SetupProfileRequest, BulkSetupProfileRequest, RunFypRequest, BulkRunFypRequest,
    StopFypRequest, BulkCheckStatusRequest, AutoReloginRequest, VaultUpdateRequest,
    RecreateProfilesDeepRequest, BulkArchiveAccountsRequest, CheckProfileAssetsRequest,
    ResetPasswordRequest, BulkResetPasswordRequest,
)
from app.services.health_check_service import AccountHealthCheckService
from app.services.relogin_service import ReloginService
from app.core.logging import logger
from app.services.account_service import parse_bulk_accounts
from app.services.fingerprint_generator import (
    auto_fix_hardware_fingerprint,
    build_proxy_geo_dict,
    generate_hardware_fingerprint,
    upgrade_fingerprint_preserve_identity,
    validate_hardware_fingerprint,
)
from app.services.portability_service import export_account_profile_zip, import_account_profile_zip
from app.core.security import encrypt_data, decrypt_data
from app.core.config import DATA_DIR, PROFILES_DIR, settings

from app.db.models.niche import Niche
from app.automation.flows.warmup_flow import WarmupFlow
from app.automation.flows.setup_flow import ProfileSetupFlow
from app.automation.flows.fyp_flow import FypAutomationFlow
from app.automation.flows.stats_flow import StatsFlow
from app.automation.flows.reset_password_flow import ResetPasswordFlow, validate_tiktok_password
from app.services.handover_service import HandoverService
from app.services.session_service import SessionService, ACTIVE_MANUAL_SESSIONS
from app.services.status_service import AccountStatusManager
from app.automation.camoufox_adapter import force_cleanup_all_camoufox, kill_processes_using_profile
from app.services.proxy_guard import ProxyKillSwitchTriggered
from app.services.window_tiler import calculate_10_grid_bounds
from app.automation.browser_factory import get_browser_provider

router = APIRouter(prefix="/accounts", tags=["Accounts"])


@router.get("/export")
async def export_accounts(
    format: str = Query("txt", pattern="^(txt|csv)$"),
    account_ids: Optional[str] = Query(None),
    archived: Optional[bool] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Xuất danh sách tài khoản kèm đầy đủ thông tin đăng nhập, email, backup_email, 2FA, client_id, session_id, cookie và cấu hình."""
    stmt = select(Account).order_by(Account.id.asc())
    if account_ids:
        ids = [int(x.strip()) for x in account_ids.split(",") if x.strip().isdigit()]
        if ids:
            stmt = stmt.where(Account.id.in_(ids))
    elif archived is True:
        stmt = stmt.where(Account.is_archived == True)
    elif archived is False:
        stmt = stmt.where(or_(Account.is_archived == False, Account.is_archived.is_(None)))
    accounts = list((await db.execute(stmt)).scalars().all())
    proxies = {p.id: p for p in (await db.execute(select(Proxy))).scalars().all()}

    headers = [
        "ID", "USERNAME", "PASSWORD", "EMAIL", "EMAIL_PASS",
        "BACKUP_EMAIL", "2FA_TOKEN", "CLIENT_ID", "SESSION_ID",
        "FULL_COOKIE", "DISPLAY_NAME", "PROXY", "STATUS",
        "COOKIE_STATUS", "FOLLOWERS", "LIKES", "VIDEOS",
        "VIDEO_FOLDER", "NOTES",
    ]

    rows_data: List[List[str]] = []
    for acc in accounts:
        c = decrypt_data(acc.credentials_encrypted, as_json=True) or {}
        uname = acc.username or c.get("username") or ""
        pwd = c.get("password") or ""
        email = acc.email or c.get("email") or ""
        epwd = c.get("email_password") or c.get("email_pwd") or ""
        backup_email = c.get("backup_email") or ""
        two_fa = c.get("2fa") or c.get("two_factor_secret") or c.get("token") or ""
        client_id = c.get("client_id") or ""
        session_id = c.get("sessionid") or ""
        raw_ck = c.get("cookie") or c.get("cookies") or ""
        if isinstance(raw_ck, (list, dict)):
            full_cookie = json.dumps(raw_ck, ensure_ascii=False)
        else:
            full_cookie = str(raw_ck)
        p = proxies.get(acc.proxy_id) if acc.proxy_id else None
        proxy_str = f"{p.host}:{p.port}" if p else ""

        rows_data.append([
            str(acc.id),
            uname,
            pwd,
            email,
            epwd,
            backup_email,
            two_fa,
            client_id,
            session_id,
            full_cookie.replace("\n", " ").replace("\r", " "),
            acc.display_name or "",
            proxy_str,
            acc.status or "",
            acc.cookie_status or "",
            str(acc.followers_count or 0),
            str(acc.total_likes or 0),
            str(acc.total_videos or 0),
            acc.dedicated_video_folder or "",
            (acc.notes or "").replace("\n", " ").replace("\r", " "),
        ])

    file_prefix = "tiktok_accounts_archived" if archived is True else "tiktok_accounts_full"

    if format == "csv":
        def _sanitize_csv_cell(val: str) -> str:
            s = str(val or "")
            stripped = s.lstrip(" \t\r\n")
            if (s and s[0] in ("=", "+", "-", "@", "\t", "\r", "\n")) or (stripped and stripped[0] in ("=", "+", "-", "@")):
                return "'" + s
            return s

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(headers)
        writer.writerows([[_sanitize_csv_cell(c) for c in r] for r in rows_data])
        content_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
        return Response(
            content=content_bytes,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{file_prefix}.csv"'},
        )

    lines = ["# " + " | ".join(headers)]
    for r in rows_data:
        safe_cells = [cell.replace("|", " ") if i != 2 and i != 4 else cell for i, cell in enumerate(r)]
        lines.append(" | ".join(safe_cells))
    return Response(
        content=("\n".join(lines) + "\n").encode("utf-8"),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{file_prefix}.txt"'},
    )


@router.get("/live-status")
async def get_live_account_statuses():
    """
    Returns real-time status, active step, and progress for all accounts.
    Used for live pulsating badges and progress bars on frontend.
    """
    return AccountStatusManager.get_all_statuses()


@router.post("/cleanup-locks")
async def cleanup_all_browser_locks():
    """
    Forcefully terminates stranded/zombie browser processes and removes all lock files
    across all account profiles to recover from deadlocks.
    """
    # Đóng sạch ProxyBridge & monitor task đang mở trong bộ nhớ trước khi kill OS process
    sessions_snapshot = list(ACTIVE_MANUAL_SESSIONS.values())
    ACTIVE_MANUAL_SESSIONS.clear()
    for sess in sessions_snapshot:
        try:
            mt = sess.get("monitor_task")
            if mt:
                mt.cancel()
        except Exception:
            pass
        try:
            prov = sess.get("provider")
            if prov:
                await prov.close_context()
        except Exception:
            pass

    cleaned_count = await asyncio.to_thread(force_cleanup_all_camoufox)
    AccountStatusManager.reset_all()
    import gc
    gc.collect()
    return {
        "success": True,
        "cleaned_locks": cleaned_count,
        "message": f"Đã giải phóng toàn bộ tiến trình trình duyệt và dọn dẹp {cleaned_count} file khóa mồ côi."
    }


@router.get("/manual-takeover/active")
async def get_active_manual_sessions():
    """Returns list of account IDs and real IP details currently running in a manual takeover session."""
    info = SessionService.get_active_manual_sessions_info()
    return info


@router.post("/manual-takeover/bulk-open")
async def bulk_open_manual_takeover(
    req: Optional[BulkManualTakeoverRequest] = None,
    db: AsyncSession = Depends(get_db)
):
    """
    Opens up to 10 manual browsers simultaneously tiled across the desktop (5x2 grid)
    for manual human intervention, solving Captchas, or account management.
    """
    account_ids = req.account_ids if req else None
    max_acc = req.max_accounts if req else 10
    cols = req.cols if req else 5
    rows = req.rows if req else 2
    monitor = req.monitor if req and req.monitor else "primary"

    res = await SessionService.open_bulk_manual_takeover(
        db=db,
        account_ids=account_ids,
        max_accounts=max_acc,
        cols=cols,
        rows=rows,
        monitor=monitor
    )
    return res


@router.post("/manual-takeover/bulk-close")
async def bulk_close_manual_takeover(
    req: Optional[BulkManualTakeoverCloseRequest] = None,
    db: AsyncSession = Depends(get_db)
):
    """
    Closes all (or selected) open manual browsers, saves updated cookies into DB,
    and frees system RAM.
    """
    account_ids = req.account_ids if req else None
    res = await SessionService.close_bulk_manual_takeover(
        db=db,
        account_ids=account_ids
    )
    return res


@router.post("/manual-takeover/check-status")
async def check_active_manual_sessions_status():
    """
    Instantly inspects all open manual takeover browser windows (0ms launch time)
    and reports which ones are LIVE, EXPIRED, CAPTCHA, or NET_ERROR.
    """
    res = await AccountHealthCheckService.check_active_manual_sessions()
    return res


@router.post("/check-status-bulk")
async def bulk_check_account_status(req: Optional[BulkCheckStatusRequest] = None):
    """
    Scans selected (or all) accounts with concurrency control.
    Supports direct (headful tiled) or background (headless).
    """
    account_ids = req.account_ids if req else None
    concurrency = req.concurrency if req and req.concurrency else 2
    headless = req.headless if req is not None else False
    monitor = req.monitor if req and req.monitor else "secondary"
    res = await AccountHealthCheckService.check_bulk_accounts(
        account_ids=account_ids,
        concurrency=concurrency,
        headless=headless,
        monitor=monitor
    )
    return res


@router.get("/vault")
async def get_accounts_vault(
    include_archived: bool = False,
    db: AsyncSession = Depends(get_db),
):
    """
    Returns full decrypted information for accounts,
    prioritizing cleanly extracted TikTok Cookie SessionID and Auth credentials.
    """
    stmt = select(Account).order_by(Account.id.asc())
    if not include_archived:
        stmt = stmt.where(or_(Account.is_archived == False, Account.is_archived.is_(None)))
    res = await db.execute(stmt)
    accounts = list(res.scalars().all())
    proxies_map = {p.id: p for p in (await db.execute(select(Proxy))).scalars().all()}

    vault_items = []
    for acc in accounts:
        proxy = proxies_map.get(acc.proxy_id) if acc.proxy_id else None
        creds = decrypt_data(acc.credentials_encrypted, as_json=True) or {}
        cookie_raw = creds.get("cookie", "")

        # Trích xuất sessionid và s_v_web_id từ mọi định dạng cookie
        sessionid = ""
        sv_web_id = ""
        if isinstance(cookie_raw, list):
            for c in cookie_raw:
                if isinstance(c, dict):
                    if c.get("name") == "sessionid":
                        sessionid = c.get("value", "")
                    elif c.get("name") == "s_v_web_id":
                        sv_web_id = c.get("value", "")
        elif isinstance(cookie_raw, str):
            if cookie_raw.strip().startswith("["):
                try:
                    parsed = json.loads(cookie_raw)
                    if isinstance(parsed, list):
                        for c in parsed:
                            if isinstance(c, dict):
                                if c.get("name") == "sessionid":
                                    sessionid = c.get("value", "")
                                elif c.get("name") == "s_v_web_id":
                                    sv_web_id = c.get("value", "")
                except Exception:
                    pass
            if not sessionid:
                m_sid = re.search(r'(?:^|;\s*|\b)sessionid=([^;\s\r\n]+)', cookie_raw)
                if m_sid:
                    sessionid = m_sid.group(1)
            if not sv_web_id:
                m_sv = re.search(r'(?:^|;\s*|\b)s_v_web_id=([^;\s\r\n]+)', cookie_raw)
                if m_sv:
                    sv_web_id = m_sv.group(1)

        if not sessionid and creds.get("sessionid"):
            sessionid = creds.get("sessionid")

        proxy_str = f"{proxy.protocol.upper()}://{proxy.host}:{proxy.port}" if proxy else "Direct"

        vault_items.append({
            "id": acc.id,
            "username": acc.username or f"user_{acc.id}",
            "display_name": acc.display_name or acc.username or "",
            "email": acc.email or creds.get("email", ""),
            "password": creds.get("password", ""),
            "email_pwd": creds.get("email_password") or creds.get("email_pwd", ""),
            "two_factor_secret": creds.get("two_factor_secret") or creds.get("2fa", ""),
            "sessionid": sessionid,
            "s_v_web_id": sv_web_id,
            "cookie_raw": cookie_raw if isinstance(cookie_raw, str) else json.dumps(cookie_raw),
            "cookie_status": acc.cookie_status,
            "status": acc.status,
            "browser_engine": acc.browser_engine or "PATCHRIGHT",
            "proxy_id": acc.proxy_id,
            "proxy_str": proxy_str,
            "proxy_ip": proxy.last_checked_ip if proxy else None,
            "bio": acc.bio or "",
            "followers_count": acc.followers_count or 0,
            "following_count": acc.following_count or 0,
            "total_likes": acc.total_likes or 0,
            "updated_at": acc.updated_at.isoformat() if acc.updated_at else None
        })

    return {
        "success": True,
        "count": len(vault_items),
        "accounts": vault_items
    }


@router.put("/{account_id}/vault")
async def update_account_vault(
    account_id: int,
    payload: VaultUpdateRequest,
    db: AsyncSession = Depends(get_db)
):
    """
    Updates credentials and cookies for a specific account.
    If only sessionid is supplied, it smartly patches sessionid into the existing cookie.
    """
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    creds = decrypt_data(account.credentials_encrypted, as_json=True) or {}

    if payload.password is not None:
        creds["password"] = payload.password
    if payload.email is not None:
        account.email = payload.email
        creds["email"] = payload.email
    if payload.email_pwd is not None:
        creds["email_pwd"] = payload.email_pwd
        creds["email_password"] = payload.email_pwd
    if payload.two_factor_secret is not None:
        creds["2fa"] = payload.two_factor_secret
        creds["two_factor_secret"] = payload.two_factor_secret

    if payload.cookie_raw:
        creds["cookie"] = payload.cookie_raw
        account.cookie_status = "VALID"
    elif payload.sessionid:
        from app.core.security import sanitize_sessionid
        try:
            clean_sid = sanitize_sessionid(payload.sessionid)
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))
        old_raw = creds.get("cookie", "")
        if isinstance(old_raw, list):
            updated_sid = False
            for c in old_raw:
                if isinstance(c, dict) and c.get("name") == "sessionid":
                    c["value"] = clean_sid
                    updated_sid = True
            if not updated_sid:
                old_raw.append({"name": "sessionid", "value": clean_sid, "domain": ".tiktok.com", "path": "/"})
            creds["cookie"] = old_raw
        else:
            old_cookie = str(old_raw or "")
            if "sessionid=" in old_cookie:
                creds["cookie"] = re.sub(r"sessionid=[^;\s]+", lambda _: f"sessionid={clean_sid}", old_cookie)
            else:
                creds["cookie"] = f"sessionid={clean_sid}; " + old_cookie
        creds["sessionid"] = clean_sid
        account.cookie_status = "VALID"

    account.credentials_encrypted = encrypt_data(creds)
    await db.commit()
    await db.refresh(account)

    return {"success": True, "message": f"Đã cập nhật thông tin & Cookie cho Acc #{account_id}"}


@router.post("/{account_id}/check-status")
async def check_single_account_status(
    account_id: int,
    headless: bool = False,
    monitor: str = "secondary"
):
    """
    Inspects a single account's login/proxy/captcha state.
    Supports direct (headful) or background (headless).
    """
    res = await AccountHealthCheckService.check_single_account(
        account_id=account_id,
        headless=headless,
        monitor=monitor
    )
    return res


@router.post("/auto-relogin-expired")
async def bulk_auto_relogin_expired(req: Optional[AutoReloginRequest] = None):
    """
    Automatically re-logins all (or selected) accounts that are in EXPIRED state
    using their stored username/email & password.
    Supports direct (headful tiled) or background (headless).
    """
    account_ids = req.account_ids if req else None
    headless = req.headless if req is not None else False
    monitor = req.monitor if req and req.monitor else "secondary"
    concurrency = req.concurrency if req and req.concurrency else 3
    return await ReloginService.relogin_bulk_expired(
        account_ids=account_ids,
        headless=headless,
        monitor=monitor,
        concurrency=concurrency
    )


@router.post("/{account_id}/auto-relogin")
async def auto_relogin_single_account(account_id: int, req: Optional[AutoReloginRequest] = None):
    """
    Attempts automated login for a single account using stored username/password.
    Supports direct (headful) or background (headless).
    """
    headless = req.headless if req is not None else False
    monitor = req.monitor if req and req.monitor else "primary"
    return await ReloginService.relogin_single_account(
        account_id=account_id,
        headless=headless,
        monitor=monitor
    )


RESET_PASSWORD_TASK_STATE: Dict[str, Any] = {
    "running": False,
    "stop_requested": False,
    "total": 0,
    "processed": 0,
    "succeeded": 0,
    "failed": 0,
    "current_account_id": None,
    "logs": [],
}


async def _run_bulk_reset_password_task(
    account_ids: List[int],
    custom_password: Optional[str],
    monitor: str,
    auto_relogin_after: bool,
) -> None:
    try:
        for aid in account_ids:
            if RESET_PASSWORD_TASK_STATE["stop_requested"]:
                RESET_PASSWORD_TASK_STATE["logs"].append(f"Acc #{aid}: Đã dừng theo yêu cầu.")
                break
            RESET_PASSWORD_TASK_STATE["current_account_id"] = aid
            try:
                res = await ResetPasswordFlow.execute_reset_password(
                    account_id=aid,
                    new_password=custom_password,
                    monitor=monitor,
                    auto_relogin_after=auto_relogin_after,
                )
                if res.get("success"):
                    RESET_PASSWORD_TASK_STATE["succeeded"] += 1
                else:
                    RESET_PASSWORD_TASK_STATE["failed"] += 1
                RESET_PASSWORD_TASK_STATE["logs"].append(res.get("message") or f"Acc #{aid}: Hoàn tất.")
            except Exception as exc:
                RESET_PASSWORD_TASK_STATE["failed"] += 1
                RESET_PASSWORD_TASK_STATE["logs"].append(f"Acc #{aid}: Lỗi {str(exc)[:100]}")
            finally:
                RESET_PASSWORD_TASK_STATE["processed"] += 1
    finally:
        RESET_PASSWORD_TASK_STATE["running"] = False
        RESET_PASSWORD_TASK_STATE["current_account_id"] = None


@router.get("/reset-password/status")
async def get_reset_password_status():
    return RESET_PASSWORD_TASK_STATE


@router.post("/reset-password/stop")
async def stop_reset_password_task():
    if not RESET_PASSWORD_TASK_STATE["running"]:
        return {"success": True, "message": "Không có tiến trình đổi mật khẩu nào đang chạy."}
    RESET_PASSWORD_TASK_STATE["stop_requested"] = True
    return {"success": True, "message": "Đã gửi lệnh dừng sau khi xử lý xong tài khoản hiện tại."}


@router.post("/bulk-reset-password")
async def bulk_reset_password(req: BulkResetPasswordRequest, db: AsyncSession = Depends(get_db)):
    if RESET_PASSWORD_TASK_STATE["running"]:
        raise HTTPException(
            status_code=409,
            detail="Đang có tiến trình đổi mật khẩu chạy tuần tự. Vui lòng đợi xong hoặc bấm Dừng.",
        )

    custom_pw = (req.new_password or "").strip() or None
    if custom_pw is not None:
        pw_err = validate_tiktok_password(custom_pw)
        if pw_err:
            raise HTTPException(status_code=400, detail=pw_err)

    rows = (await db.execute(select(Account.id).where(Account.id.in_(req.account_ids)))).scalars().all()
    valid_ids = [aid for aid in req.account_ids if aid in set(rows)]
    if not valid_ids:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản hợp lệ nào.")

    RESET_PASSWORD_TASK_STATE.update({
        "running": True,
        "stop_requested": False,
        "total": len(valid_ids),
        "processed": 0,
        "succeeded": 0,
        "failed": 0,
        "current_account_id": None,
        "logs": [],
    })
    asyncio.create_task(
        _run_bulk_reset_password_task(
            account_ids=valid_ids,
            custom_password=custom_pw,
            monitor=req.monitor or "secondary",
            auto_relogin_after=req.auto_relogin_after,
        )
    )
    return {
        "success": True,
        "started": True,
        "total": len(valid_ids),
        "message": f"Đã khởi chạy đổi mật khẩu tuần tự (Quên mật khẩu) cho {len(valid_ids)} tài khoản.",
    }


@router.post("/{account_id}/reset-password")
async def reset_password_single_account(
    account_id: int,
    req: Optional[ResetPasswordRequest] = None,
    db: AsyncSession = Depends(get_db),
):
    acc = await db.get(Account, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy tài khoản #{account_id}")

    custom_pw = (req.new_password if req else None) or ""
    custom_pw = custom_pw.strip() or None
    if custom_pw is not None:
        pw_err = validate_tiktok_password(custom_pw)
        if pw_err:
            raise HTTPException(status_code=400, detail=pw_err)

    return await ResetPasswordFlow.execute_reset_password(
        account_id=account_id,
        new_password=custom_pw,
        monitor=(req.monitor if req and req.monitor else "secondary"),
        auto_relogin_after=(req.auto_relogin_after if req is not None else True),
    )


async def _run_single_fyp_task(
    account_id: int,
    continuous: bool,
    video_count: Optional[int],
    headless: bool,
    window_bounds: Optional[Dict[str, int]] = None,
    duration_seconds: Optional[float] = None,
):
    import app.automation.flows.fyp_flow as fyp_mod
    from app.automation.flows.fyp_flow import STOP_FYP_ACCOUNTS
    from app.services.proxy_coordinator import proxy_coordinator, ProxyCancelledWaitError

    if account_id in STOP_FYP_ACCOUNTS:
        STOP_FYP_ACCOUNTS.discard(account_id)
        AccountStatusManager.set_status(account_id, "IDLE", "Đã dừng trước khi chạy", 0)
        return

    from app.db.session import AsyncSessionLocal
    async with AsyncSessionLocal() as session:
        account_meta = await session.get(Account, account_id)
        if not account_meta or account_meta.is_archived:
            return
        proxy_id = account_meta.proxy_id

    def _should_stop() -> bool:
        return account_id in STOP_FYP_ACCOUNTS or bool(getattr(fyp_mod, "CANCEL_BULK_FYP_ROTATION", False))

    def _on_proxy_wait(rem_sec: float, last_acc: Optional[int]) -> None:
        if rem_sec > 0:
            mins = max(1, int((rem_sec + 59) // 60))
            msg = f"Chờ giãn nhịp Proxy #{proxy_id} (~{mins}p, tránh trùng IP Acc #{last_acc})"
        else:
            msg = f"Đang chờ Proxy #{proxy_id} rảnh (Acc #{last_acc} đang dùng)"
        AccountStatusManager.set_status(account_id, "RUNNING_FYP", msg, 5)

    try:
        async with proxy_coordinator.acquire_proxy_slot(
            proxy_id=proxy_id,
            account_id=account_id,
            task_type="FYP",
            stop_check=_should_stop,
            on_wait=_on_proxy_wait,
        ):
            if account_id in STOP_FYP_ACCOUNTS:
                STOP_FYP_ACCOUNTS.discard(account_id)
                AccountStatusManager.set_status(account_id, "IDLE", "Đã dừng trước khi chạy", 0)
                return
            async with AsyncSessionLocal() as session:
                account = await session.get(Account, account_id)
                if not account or account.is_archived:
                    return
                proxy = await session.get(Proxy, account.proxy_id) if account.proxy_id else None
                await FypAutomationFlow.run_fyp_session(
                    account=account,
                    proxy=proxy,
                    video_count=video_count,
                    continuous=continuous,
                    headless=headless,
                    window_bounds=window_bounds,
                    duration_seconds=duration_seconds,
                )
                await session.commit()
    except ProxyCancelledWaitError:
        STOP_FYP_ACCOUNTS.discard(account_id)
        AccountStatusManager.set_status(account_id, "IDLE", "Đã dừng trong lúc chờ giãn nhịp Proxy", 0)
    except Exception as e:
        logger.error(f"Lỗi task FYP Acc #{account_id}: {e}")


@router.post("/bulk-run-fyp")
async def bulk_run_fyp(
    req: Optional[BulkRunFypRequest] = None,
    db: AsyncSession = Depends(get_db)
):
    """
    Executes automated FYP natural feed browsing & engagement session
    for multiple accounts with strict Proxy Anti-Collision stratification:
    - Never runs 2 accounts sharing the same proxy_id simultaneously or in the same wave.
    - Runs Tier 1 (all unique proxies) completely before Tier 2 in phase-aligned order,
      plus global cross-account proxy cooldown protection.
    """
    from app.db.session import not_archived_clause
    from app.services.proxy_coordinator import (
        build_proxy_safe_waves,
        order_items_proxy_safe,
        partition_into_proxy_tiers,
        proxy_coordinator,
    )

    stmt = select(Account).where(not_archived_clause())
    if req and req.account_ids and len(req.account_ids) > 0:
        stmt = stmt.where(Account.id.in_(req.account_ids))
    else:
        max_acc = req.max_accounts if req else 50
        stmt = stmt.where(Account.cookie_status.in_(["VALID", "LIVE"])).order_by(Account.id.asc()).limit(max_acc)

    res = await db.execute(stmt)
    accounts = list(res.scalars().all())

    if not accounts:
        raise HTTPException(status_code=400, detail="Không tìm thấy tài khoản hợp lệ để chạy tương tác FYP.")

    is_continuous = req.continuous if req is not None else True
    video_cnt = req.video_count_per_account if req else None
    is_headless = req.headless if req is not None else False
    monitor = req.monitor if req and req.monitor else "secondary"
    rotate_batches = req.rotate_group_batches if req is not None else True
    min_mins = req.min_minutes if req is not None else 10.0
    max_mins = max(min_mins, req.max_minutes if req is not None else 15.0)
    total_acc = len(accounts)

    from app.services.window_tiler import calculate_10_grid_bounds
    import app.automation.flows.fyp_flow as fyp_mod
    fyp_mod.CANCEL_BULK_FYP_ROTATION = False

    if rotate_batches:
        from app.core.async_utils import spawn_background_task
        tiers = partition_into_proxy_tiers(accounts, lambda a: a.proxy_id)
        raw_conc = req.concurrency if req and getattr(req, "concurrency", None) is not None else 4
        req_conc = max(2, min(raw_conc, 4)) if total_acc >= 2 else 1
        min_w = min(2, req_conc)
        max_w = max(min_w, req_conc)
        waves = build_proxy_safe_waves(accounts, lambda a: a.proxy_id, min_wave=min_w, max_wave=max_w)

        async def _run_waves():
            for w_idx, wave in enumerate(waves):
                if fyp_mod.CANCEL_BULK_FYP_ROTATION:
                    logger.info("Đã nhận lệnh dừng xoay vòng FYP hàng loạt.")
                    break
                logger.info(
                    f"[FYP-PROXY-SAFE] Bắt đầu đợt {w_idx + 1}/{len(waves)} "
                    f"(acc={[a.id for a in wave]}, proxy={[a.proxy_id for a in wave]})"
                )
                wave_tasks = []
                for pos, acc in enumerate(wave):
                    bounds = calculate_10_grid_bounds(index=pos, total=total_acc, monitor=monitor, account_id=acc.id) if not is_headless else None
                    dur_sec = random.uniform(min_mins * 60.0, max_mins * 60.0) if (is_continuous or not video_cnt) else None
                    stagger_sec = pos * random.uniform(6.0, 14.0) if (pos > 0 and not is_headless) else (pos * random.uniform(2.0, 5.0) if pos > 0 else 0.0)

                    async def _wave_worker(aid=acc.id, d_start=stagger_sec, b=bounds, d=dur_sec):
                        if d_start > 0:
                            await asyncio.sleep(d_start)
                        if fyp_mod.CANCEL_BULK_FYP_ROTATION:
                            return
                        await _run_single_fyp_task(
                            account_id=aid,
                            continuous=is_continuous if (video_cnt is not None) else True,
                            video_count=None if is_continuous else video_cnt,
                            headless=is_headless,
                            window_bounds=b,
                            duration_seconds=d,
                        )
                    wave_tasks.append(_wave_worker())
                await asyncio.gather(*wave_tasks, return_exceptions=True)
                if w_idx < len(waves) - 1 and not fyp_mod.CANCEL_BULK_FYP_ROTATION:
                    rest_sec = random.uniform(18.0, 35.0)
                    logger.info(f"[FYP-PROXY-SAFE] Xong đợt {w_idx + 1}/{len(waves)}. Nghỉ {rest_sec:.0f}s trước đợt tiếp theo...")
                    await asyncio.sleep(rest_sec)

        spawn_background_task(_run_waves(), name="bulk_fyp_waves")
        return {
            "success": True,
            "total_requested": len(accounts),
            "waves": len(waves),
            "proxy_tiers": len(tiers),
            "continuous": is_continuous,
            "mode": "Chạy ngầm" if is_headless else f"Trực tiếp ({monitor})",
            "message": (
                f"Đã bắt đầu xoay vòng lướt FYP AN TOÀN PROXY cho {len(accounts)} tài khoản "
                f"({len(tiers)} tầng tách IP, {len(waves)} đợt tối đa {max_w} nick khác Proxy, "
                + (f"{min_mins:.0f}–{max_mins:.0f} phút/đợt" if (is_continuous or not video_cnt) else f"{video_cnt} video/nick")
                + ")."
            )
        }

    # Chế độ không xoay vòng: vẫn sắp xếp theo Tầng Proxy đồng pha + khóa chống trùng Proxy (2-4 luồng)
    ordered_accounts = order_items_proxy_safe(accounts, lambda a: a.proxy_id)
    raw_conc = req.concurrency if req and getattr(req, "concurrency", None) is not None else 4
    clamped_conc = max(2, min(raw_conc, 4)) if len(ordered_accounts) >= 2 else 1
    max_workers = max(1, min(clamped_conc, len(ordered_accounts)))
    pending_accs = list(ordered_accounts)
    dispatched_proxies: set[int] = set()
    queue_lock = asyncio.Lock()

    async def _fyp_pool_worker(worker_idx: int):
        if worker_idx > 0:
            await asyncio.sleep(worker_idx * random.uniform(5.0, 12.0))
        while True:
            if fyp_mod.CANCEL_BULK_FYP_ROTATION:
                return
            chosen: Optional[Account] = None
            wait_sec = 0.0
            async with queue_lock:
                if not pending_accs:
                    return
                candidates = [
                    (i, a) for i, a in enumerate(pending_accs)
                    if a.proxy_id is None or a.proxy_id not in dispatched_proxies
                ]
                if candidates:
                    ready_rel, wait_sec = proxy_coordinator.pick_next_ready_index(
                        [a for _, a in candidates],
                        get_account_id=lambda a: a.id,
                        get_proxy_id=lambda a: a.proxy_id,
                        task_type="FYP",
                    )
                    if ready_rel is not None:
                        orig_idx, chosen = candidates[ready_rel]
                        pending_accs.pop(orig_idx)
                        if chosen.proxy_id is not None:
                            dispatched_proxies.add(chosen.proxy_id)
                else:
                    wait_sec = 1.5

            if chosen is None:
                await asyncio.sleep(min(2.0, max(0.5, wait_sec)))
                continue

            bounds = calculate_10_grid_bounds(index=worker_idx, total=total_acc, monitor=monitor, account_id=chosen.id) if not is_headless else None
            try:
                await _run_single_fyp_task(
                    account_id=chosen.id,
                    continuous=is_continuous,
                    video_count=video_cnt,
                    headless=is_headless,
                    window_bounds=bounds,
                )
            finally:
                if chosen.proxy_id is not None:
                    async with queue_lock:
                        dispatched_proxies.discard(chosen.proxy_id)

    from app.core.async_utils import spawn_background_task
    for w_i in range(max_workers):
        spawn_background_task(_fyp_pool_worker(w_i), name=f"bulk_fyp_worker_{w_i}")

    return {
        "success": True,
        "total_requested": len(accounts),
        "continuous": is_continuous,
        "mode": "Chạy ngầm" if is_headless else f"Trực tiếp ({monitor})",
        "message": f"Đã bắt đầu lướt FYP AN TOÀN PROXY cho {len(accounts)} tài khoản ({'liên tục đến khi dừng' if is_continuous else f'{video_cnt} video'})."
    }


@router.post("/stop-fyp-bulk")
async def stop_bulk_fyp_endpoint(req: Optional[StopFypRequest] = None):
    """Signals all or selected accounts to stop their running FYP sessions."""
    count = FypAutomationFlow.stop_bulk_fyp(req.account_ids if req else None)
    return {
        "success": True,
        "stopped_count": count,
        "message": f"Đã gửi lệnh dừng lướt FYP cho {count} tài khoản."
    }


@router.post("/randomize-user-ids")
async def randomize_user_ids_endpoint(req: Optional[BulkSetupProfileRequest] = None):
    """Tự động đổi TikTok ID (username) sang tên tự nhiên ngẫu nhiên cho các tài khoản dạng user... và lưu DB."""
    from app.services.tiktok_id_service import TikTokIdService
    return await TikTokIdService.randomize_bulk_user_ids(
        account_ids=req.account_ids if req else None,
        headless=req.headless if (req and req.headless is not None) else False,
        monitor=req.monitor if (req and req.monitor) else "secondary",
    )


@router.post("/deep-audit")
async def run_deep_audit_endpoint(req: Optional[StopFypRequest] = None):
    """Kiểm tra chuyên sâu toàn bộ tài khoản (TikTok Live + Cookie + Proxy + Tương tác) và phân nhóm READY / WARMUP."""
    from app.services.deep_audit_service import DeepAuditService
    return await DeepAuditService.run_deep_audit(
        account_ids=req.account_ids if req else None
    )


@router.post("/{account_id}/readiness-group")
async def set_account_readiness_group(
    account_id: int,
    group: str = Query(..., pattern="^(READY|WARMUP)$"),
    db: AsyncSession = Depends(get_db),
):
    """Chuyển tay tài khoản giữa nhóm READY (Sẵn sàng đăng) và WARMUP (Cần nuôi thêm)."""
    acc = await db.get(Account, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail="Account not found")
    acc.readiness_group = group
    acc.readiness_reason = (
        "Chuyển tay sang nhóm Sẵn sàng đăng (READY)"
        if group == "READY"
        else "Chuyển tay sang nhóm Cần nuôi thêm (WARMUP)"
    )
    await db.commit()
    return {
        "success": True,
        "account_id": account_id,
        "readiness_group": acc.readiness_group,
        "readiness_reason": acc.readiness_reason,
    }


@router.post("/check-profile-assets")
async def check_accounts_profile_assets(
    req: Optional[CheckProfileAssetsRequest] = None,
    db: AsyncSession = Depends(get_db),
):
    """Kiểm tra thực tế trên TikTok xem các tài khoản đã có Avatar (AVT) và Bio hay chưa."""
    stmt = select(Account).where(or_(Account.is_archived == False, Account.is_archived.is_(None))).order_by(Account.id.asc())
    if req and req.account_ids:
        stmt = stmt.where(Account.id.in_(req.account_ids))
    target_accounts = list((await db.execute(stmt)).scalars().all())
    if not target_accounts:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản nào để kiểm tra AVT/BIO.")

    from app.services.proxy_coordinator import order_items_proxy_safe, proxy_coordinator
    target_accounts = order_items_proxy_safe(target_accounts, lambda a: a.proxy_id)

    is_headless = req.headless if req else True
    monitor = req.monitor if req else "secondary"
    max_conc = max(1, min((req.concurrency if req else 3), 5))
    sem = asyncio.Semaphore(max_conc)

    async def _check_one(acc_id: int, proxy_id: Optional[int]) -> Dict[str, Any]:
        async with proxy_coordinator.acquire_proxy_slot(
            proxy_id=proxy_id,
            account_id=acc_id,
            task_type="MIXED",
            min_gap_override=20.0,
        ):
            async with sem:
                from app.db.session import AsyncSessionLocal
                async with AsyncSessionLocal() as session:
                    acc = await session.get(Account, acc_id)
                    if not acc:
                        return {"success": False, "account_id": acc_id, "error": "Account not found"}
                    proxy = await session.get(Proxy, acc.proxy_id) if acc.proxy_id else None
                    try:
                        res = await StatsFlow.scrape_account_stats(
                            acc, proxy=proxy, headless=is_headless, monitor=monitor
                        )
                        await session.commit()
                        return {
                            "success": bool(res.get("success")),
                            "account_id": acc.id,
                            "slot_number": acc.slot_number or acc.id,
                            "username": acc.username,
                            "has_avatar": acc.has_avatar,
                            "has_bio": acc.has_bio,
                            "error": res.get("message") if not res.get("success") else None,
                        }
                    except Exception as e:
                        return {
                            "success": False,
                            "account_id": acc.id,
                            "slot_number": acc.slot_number or acc.id,
                            "username": acc.username,
                            "has_avatar": acc.has_avatar,
                            "has_bio": acc.has_bio,
                            "error": str(e),
                        }

    results = await asyncio.gather(*[_check_one(a.id, a.proxy_id) for a in target_accounts])
    missing_avt = sum(1 for r in results if r.get("has_avatar") is False)
    missing_bio = sum(1 for r in results if r.get("has_bio") is False)
    return {
        "success": True,
        "total": len(results),
        "missing_avatar_count": missing_avt,
        "missing_bio_count": missing_bio,
        "results": results,
    }


@router.post("/bulk-setup-profile")
async def bulk_setup_profile(
    req: Optional[BulkSetupProfileRequest] = None,
    db: AsyncSession = Depends(get_db)
):
    """
    Executes automated profile customization (Avatar, Display Name, Bio)
    for selected accounts concurrently arranged in a 5x2 grid.
    All windows stay open simultaneously until all accounts have completed.
    """
    from app.db.session import not_archived_clause
    stmt = select(Account).where(not_archived_clause())
    if req and req.account_ids and len(req.account_ids) > 0:
        stmt = stmt.where(Account.id.in_(req.account_ids))
    else:
        max_acc = req.max_accounts if req else 10
        stmt = stmt.where(Account.cookie_status.in_(["VALID", "LIVE"])).order_by(Account.id.asc()).limit(max_acc)

    if req and req.avatar_folder_path:
        from app.core.security import validate_media_dir
        try:
            validate_media_dir(req.avatar_folder_path, must_exist=True)
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

    res = await db.execute(stmt)
    accounts = list(res.scalars().all())

    if not accounts:
        raise HTTPException(status_code=400, detail="Không tìm thấy tài khoản nào để cập nhật hồ sơ.")

    is_headless = req.headless if (req and req.headless is not None) else False
    target_accounts = accounts if (req and req.account_ids) else accounts[:(req.max_accounts if req else 10)]
    total_acc = len(target_accounts)

    max_conc = max(1, min((req.concurrency if req and getattr(req, "concurrency", None) else 3), 5))
    setup_sem = asyncio.Semaphore(max_conc)

    from app.services.proxy_coordinator import order_items_proxy_safe, proxy_coordinator
    target_accounts = order_items_proxy_safe(target_accounts, lambda a: a.proxy_id)

    async def _run_single_account(idx: int, acc_id: int, proxy_id: Optional[int]):
        monitor = req.monitor if req and req.monitor else "primary"
        bounds = calculate_10_grid_bounds(idx, total=total_acc, cols=5, rows=2, monitor=monitor, account_id=acc_id) if not is_headless else None

        async with proxy_coordinator.acquire_proxy_slot(
            proxy_id=proxy_id,
            account_id=acc_id,
            task_type="MIXED",
            min_gap_override=20.0,
        ):
            if idx > 0 and not is_headless:
                await asyncio.sleep(random.uniform(4.0, 12.0))
            async with setup_sem:
                from app.db.session import AsyncSessionLocal
                async with AsyncSessionLocal() as session:
                    acc = await session.get(Account, acc_id)
                    if not acc:
                        return {"success": False, "account_id": acc_id, "error": "Account not found"}
                    niche = await session.get(Niche, acc.niche_id) if acc.niche_id else None
                    proxy = await session.get(Proxy, acc.proxy_id) if acc.proxy_id else None
                    req_avatar = req.update_avatar if req else True
                    req_bio = req.update_bio if (req and req.update_bio is not None) else False
                    if req and getattr(req, "only_missing", False):
                        missing_avatar = (acc.has_avatar is False) or (acc.has_avatar is None and not acc.avatar_path)
                        missing_bio = (acc.has_bio is False) or (acc.has_bio is None and not acc.bio)
                        req_avatar = bool(req_avatar and missing_avatar)
                        req_bio = bool(req_bio and missing_bio)
                        if not req_avatar and not req_bio:
                            return {
                                "success": True,
                                "skipped": True,
                                "account_id": acc.id,
                                "avatar_updated": False,
                                "bio_updated": False,
                                "message": "Tài khoản đã có đủ Avatar và Bio.",
                            }

                    override_data = {
                        "update_avatar": req_avatar,
                        "update_bio": req_bio,
                        "avatar_source_mode": req.avatar_source_mode if req else "folder",
                        "avatar_folder_path": req.avatar_folder_path if req else None,
                        "ai_avatar_prompt": req.ai_avatar_prompt if req else None,
                    }

                    # Đóng trình duyệt ngay sau mỗi acc (trước khi nhả khóa proxy) tránh giữ mở 30 Chrome gây OOM & trùng IP
                    try:
                        setup_res = await ProfileSetupFlow.setup_account_profile(
                            account=acc,
                            niche=niche,
                            proxy=proxy,
                            override_data=override_data,
                            headless=is_headless,
                            window_bounds=bounds,
                            close_on_finish=True,
                            provider=None,
                            monitor=monitor,
                        )
                        await session.commit()
                        return setup_res
                    except Exception as e:
                        logger.error(f"Lỗi setup profile Acc #{acc.id}: {e}")
                        return {"success": False, "account_id": acc.id, "error": str(e)}

    tasks = [_run_single_account(i, acc.id, acc.proxy_id) for i, acc in enumerate(target_accounts)]
    outputs = await asyncio.gather(*tasks, return_exceptions=True)

    results = []
    for item in outputs:
        if isinstance(item, dict):
            results.append(item)
        elif isinstance(item, Exception):
            results.append({"success": False, "error": str(item)})

    req_only_missing = bool(req and getattr(req, "only_missing", False))
    req_update_bio = req.update_bio if (req and req.update_bio is not None) else False
    req_update_avatar = req.update_avatar if req else True

    successful_accounts = []
    failed_accounts = []
    for r in results:
        is_ok = bool(r.get("success"))
        if not req_only_missing:
            if req_update_bio and not r.get("bio_updated"):
                is_ok = False
            if req_update_avatar and not r.get("avatar_updated"):
                is_ok = False

        if is_ok:
            successful_accounts.append(r)
        else:
            failed_accounts.append(r)

    return {
        "success": len(failed_accounts) == 0,
        "total_requested": len(target_accounts),
        "completed": len(successful_accounts),
        "failed": len(failed_accounts),
        "successful_ids": [r.get("account_id") for r in successful_accounts if r.get("account_id")],
        "failed_details": [
            {
                "account_id": r.get("account_id"),
                "error": r.get("error") or r.get("message") or "Lưu thất bại"
            }
            for r in failed_accounts
        ],
        "details": results
    }


@router.post("/recreate-profiles-deep")
async def recreate_profiles_deep(
    req: Optional[RecreateProfilesDeepRequest] = None,
    db: AsyncSession = Depends(get_db)
):
    """
    Purges old Chromium profiles, generates 100% brand-new deep hardware fingerprints
    (WebGL RTX GPU, deterministic Canvas 2D seed, AudioContext seed, CPU/RAM, unique CDP port),
    and resets cookie_status to 'EMPTY' for clean re-login.
    """
    stmt = select(Account)
    if req and req.account_ids and len(req.account_ids) > 0:
        stmt = stmt.where(Account.id.in_(req.account_ids))
    else:
        stmt = stmt.where(or_(Account.is_archived == False, Account.is_archived.is_(None)))
    res = await db.execute(stmt)
    accounts = list(res.scalars().all())

    if not accounts:
        raise HTTPException(status_code=400, detail="Không tìm thấy tài khoản nào để tạo mới profile.")

    # Dọn dẹp an toàn các tiến trình trình duyệt đang chạy của các tài khoản mục tiêu
    for acc in accounts:
        sess = ACTIVE_MANUAL_SESSIONS.pop(acc.id, None)
        if sess and sess.get("provider"):
            try:
                await sess["provider"].close_context()
            except Exception:
                pass
        if acc.profile_dir_path and acc.profile_dir_path != "pending":
            profile_root = Path(acc.profile_dir_path).resolve()
            await asyncio.to_thread(kill_processes_using_profile, profile_root)

    profiles_root_resolved = PROFILES_DIR.resolve()
    updated_accounts = []
    for acc in accounts:
        # 1. Dọn sạch cả thư mục profile chromium & camoufox cũ (bắt buộc nằm trong PROFILES_DIR)
        profile_root = Path(acc.profile_dir_path).resolve()
        if not profile_root.is_relative_to(profiles_root_resolved) or profile_root == profiles_root_resolved:
            profile_root = (profiles_root_resolved / f"acc_{acc.id}").resolve()
            acc.profile_dir_path = profile_root.as_posix()

        for sub_name in ("chromium", "camoufox"):
            sub_dir = (profile_root / sub_name).resolve()
            if sub_dir.exists() and sub_dir.is_relative_to(profiles_root_resolved) and sub_dir != profiles_root_resolved:
                try:
                    await asyncio.to_thread(shutil.rmtree, sub_dir, True)
                except Exception as e:
                    logger.warning(f"Lỗi khi xóa profile {sub_name} acc #{acc.id}: {e}")
        (profile_root / "chromium").mkdir(parents=True, exist_ok=True)

        # 2. Sinh mới bộ vân tay phần cứng chuyên sâu kèm cổng Debug từ xa CDP & khớp Proxy Geo
        proxy_obj = await db.get(Proxy, acc.proxy_id) if acc.proxy_id else None
        use_eng = acc.browser_engine if acc.browser_engine in ("PATCHRIGHT", "CAMOUFOX_CPP") else (getattr(settings, "DEFAULT_BROWSER_ENGINE", "PATCHRIGHT") or "PATCHRIGHT")
        new_fp = generate_hardware_fingerprint(
            account_id=acc.id,
            engine=use_eng,
            proxy_geo=build_proxy_geo_dict(proxy_obj),
        )
        acc.fingerprint_config_json = json.dumps(new_fp, ensure_ascii=False)
        acc.browser_engine = use_eng

        # Chỉ giữ trạng thái cookie nếu không bị EXPIRED và thực sự có cookie/sessionid trong DB
        has_cookies = False
        if acc.credentials_encrypted:
            try:
                creds = decrypt_data(acc.credentials_encrypted, as_json=True) or {}
                if creds.get("cookie") or creds.get("sessionid"):
                    has_cookies = True
            except Exception:
                pass
        if acc.cookie_status == "EXPIRED":
            acc.cookie_status = "EXPIRED"
        else:
            acc.cookie_status = "VALID" if has_cookies else "EMPTY"
        acc.status = "IDLE"

        AccountStatusManager.set_status(
            acc.id,
            "IDLE",
            f"Đã cấp vân tay sâu mới (CDP Port: {new_fp['debug_port']})",
            0
        )
        updated_accounts.append({
            "account_id": acc.id,
            "username": acc.username,
            "debug_port": new_fp["debug_port"],
            "webgl_renderer": new_fp["webgl"]["renderer"],
            "cpu_cores": new_fp["hardwareConcurrency"],
            "ram_gb": new_fp["deviceMemory"],
            "canvas_seed": new_fp["canvasNoiseSeed"]
        })

    from app.services.audit_service import log_activity
    await log_activity(
        "PROFILE_RESET",
        f"Reset sâu profile & sinh vân tay mới cho {len(updated_accounts)} tài khoản.",
        level="WARN",
        db=db,
    )
    await db.commit()
    logger.info(f"Đã tạo mới Profile & cấp vân tay sâu cho {len(updated_accounts)} tài khoản.")

    return {
        "success": True,
        "message": f"Đã tạo mới Profile & cấp vân tay phần cứng chuyên sâu cho {len(updated_accounts)} tài khoản.",
        "accounts": updated_accounts
    }


@router.post("/{account_id}/scrape-stats")
async def trigger_scrape_stats(
    account_id: int,
    headless: bool = Query(True),
    monitor: str = Query("secondary"),
    db: AsyncSession = Depends(get_db),
):
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    proxy = await db.get(Proxy, account.proxy_id) if account.proxy_id else None

    try:
        res = await StatsFlow.scrape_account_stats(account, proxy, headless=headless, monitor=monitor)
        await db.commit()
        await db.refresh(account)
        return res
    except ProxyKillSwitchTriggered as e:
        await db.commit()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi khi đọc chỉ số kênh: {str(e)}")

@router.get("/{account_id}/handover")
async def get_handover_pack(account_id: int, db: AsyncSession = Depends(get_db)):
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    res = await HandoverService.export_handover_pack(account, db)
    return res

@router.post("/{account_id}/warmup")
async def trigger_warmup(
    account_id: int, 
    force_day: Optional[int] = None,
    db: AsyncSession = Depends(get_db)
):
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    niche = await db.get(Niche, account.niche_id) if account.niche_id else None
    proxy = await db.get(Proxy, account.proxy_id) if account.proxy_id else None

    try:
        res = await WarmupFlow.run_warmup_session(account, niche, proxy, force_day=force_day)
        await db.commit()
        await db.refresh(account)
        return res
    except ProxyKillSwitchTriggered as e:
        await db.commit()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi khi chạy Warmup: {str(e)}")

@router.post("/{account_id}/run-fyp")
async def trigger_run_fyp(
    account_id: int,
    req: Optional[RunFypRequest] = None,
    db: AsyncSession = Depends(get_db)
):
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    is_continuous = req.continuous if req is not None else True
    video_cnt = req.video_count if req else None
    is_headless = req.headless if req is not None else False
    monitor = req.monitor if req and req.monitor else "secondary"

    from app.services.window_tiler import calculate_10_grid_bounds
    bounds = calculate_10_grid_bounds(index=0, total=1, monitor=monitor, account_id=account.id) if not is_headless else None

    # Khởi chạy trong background task để UI không bị treo và người dùng có thể bấm dừng bất cứ lúc nào
    asyncio.create_task(_run_single_fyp_task(
        account_id=account.id,
        continuous=is_continuous,
        video_count=video_cnt,
        headless=is_headless,
        window_bounds=bounds
    ))

    return {
        "success": True,
        "account_id": account.id,
        "continuous": is_continuous,
        "mode": "Chạy ngầm" if is_headless else f"Trực tiếp ({monitor})",
        "message": f"Đã bắt đầu lướt FYP cho Acc #{account.id} ({'liên tục đến khi dừng' if is_continuous else f'{video_cnt} video'})."
    }


@router.post("/{account_id}/stop-fyp")
async def stop_single_fyp(account_id: int):
    """Signals an account to stop its running FYP session."""
    FypAutomationFlow.stop_fyp(account_id)
    return {
        "success": True,
        "account_id": account_id,
        "message": f"Đã gửi lệnh dừng lướt FYP cho Acc #{account_id}."
    }


@router.post("/{account_id}/setup-profile")
async def trigger_setup_profile(
    account_id: int,
    req: Optional[SetupProfileRequest] = None,
    db: AsyncSession = Depends(get_db)
):
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    niche = await db.get(Niche, account.niche_id) if account.niche_id else None
    proxy = await db.get(Proxy, account.proxy_id) if account.proxy_id else None

    override_data = req.model_dump(exclude_unset=True) if req else {}
    is_headless = req.headless if (req and req.headless is not None) else False
    monitor = req.monitor if req and req.monitor else "primary"

    from app.services.window_tiler import calculate_10_grid_bounds
    bounds = calculate_10_grid_bounds(index=0, total=1, monitor=monitor, account_id=account.id) if not is_headless else None

    try:
        res = await ProfileSetupFlow.setup_account_profile(
            account=account,
            niche=niche,
            proxy=proxy,
            override_data=override_data,
            headless=is_headless,
            window_bounds=bounds,
            monitor=monitor
        )
        await db.commit()
        await db.refresh(account)
        return res
    except ProxyKillSwitchTriggered as e:
        await db.commit()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi khi Setup Profile: {str(e)}")


@router.post("/{account_id}/verify-session")
async def verify_session(
    account_id: int,
    headless: bool = False,
    monitor: str = "secondary",
    db: AsyncSession = Depends(get_db)
):
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    proxy = await db.get(Proxy, account.proxy_id) if account.proxy_id else None

    try:
        res = await SessionService.verify_session_alive(
            account=account,
            proxy=proxy,
            headless=headless,
            monitor=monitor
        )
        await db.commit()
        await db.refresh(account)
        return res
    except ProxyKillSwitchTriggered as e:
        await db.commit()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi kiểm tra phiên: {str(e)}")

@router.post("/{account_id}/manual-takeover")
async def manual_takeover(account_id: int, db: AsyncSession = Depends(get_db)):
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    proxy = await db.get(Proxy, account.proxy_id) if account.proxy_id else None

    try:
        res = await SessionService.open_manual_takeover(account, proxy)
        await db.commit()
        return res
    except ProxyKillSwitchTriggered as e:
        await db.commit()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Không thể mở trình duyệt thủ công: {str(e)}")

@router.post("/{account_id}/close-manual")
async def close_manual(account_id: int, db: AsyncSession = Depends(get_db)):
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    res = await SessionService.close_manual_takeover(account)
    await db.commit()
    await db.refresh(account)
    return res

async def _get_occupied_active_slots(db: AsyncSession) -> set[int]:
    rows = (
        await db.execute(
            select(Account.id, Account.slot_number).where(
                or_(Account.is_archived == False, Account.is_archived.is_(None))
            )
        )
    ).all()
    return {int(slot if slot is not None else acc_id) for acc_id, slot in rows}


def _allocate_slot(occupied_slots: set[int], preferred_slot: Optional[int] = None) -> int:
    if preferred_slot and preferred_slot >= 1 and preferred_slot not in occupied_slots:
        occupied_slots.add(preferred_slot)
        return preferred_slot
    next_slot = (max(occupied_slots) + 1) if occupied_slots else 1
    occupied_slots.add(next_slot)
    return next_slot


_ARCHIVE_ID_BASE = 1001
_ACCOUNT_ID_LOCK: Optional[asyncio.Lock] = None


def _get_account_id_lock() -> asyncio.Lock:
    global _ACCOUNT_ID_LOCK
    if _ACCOUNT_ID_LOCK is None:
        _ACCOUNT_ID_LOCK = asyncio.Lock()
    return _ACCOUNT_ID_LOCK


async def _next_archive_id(db: AsyncSession) -> int:
    max_id = (await db.execute(select(func.max(Account.id)))).scalar() or 0
    return max(_ARCHIVE_ID_BASE, int(max_id) + 1)


async def _reassign_account_id_db_only(db: AsyncSession, old_id: int, new_id: int) -> Optional[tuple[Path, Path]]:
    """Cập nhật ID trong DB & trả về cặp (old_prof, new_prof) để đổi tên trên đĩa SAU khi commit thành công."""
    if old_id == new_id:
        return None
    old_prof = (PROFILES_DIR / f"acc_{old_id}").resolve()
    new_prof = (PROFILES_DIR / f"acc_{new_id}").resolve()
    new_prof_str = new_prof.as_posix()

    # Tắt tạm thời foreign_keys cho phiên cập nhật khóa chính (đảm bảo toàn bộ bảng con được cập nhật theo)
    await db.execute(text("UPDATE accounts SET id = :new_id, profile_dir_path = :prof WHERE id = :old_id"), {
        "new_id": new_id, "prof": new_prof_str, "old_id": old_id
    })
    for tbl, col in [
        ("published_posts", "account_id"),
        ("jobs", "account_id"),
        ("videos", "account_id"),
        ("videos", "used_by_account_id"),
        ("activity_logs", "account_id"),
    ]:
        await db.execute(
            text(f"UPDATE {tbl} SET {col} = :new_id WHERE {col} = :old_id"),
            {"new_id": new_id, "old_id": old_id},
        )

    from app.db.models.app_setting import AppSetting
    setting = await db.get(AppSetting, "last_analytics_report_json")
    if setting and setting.value:
        try:
            cache = json.loads(setting.value)
            if str(old_id) in cache:
                entry = cache.pop(str(old_id))
                if isinstance(entry, dict):
                    entry["id"] = new_id
                cache[str(new_id)] = entry
                setting.value = json.dumps(cache, ensure_ascii=False)
        except Exception as e:
            logger.warning(f"Không thể cập nhật analytics cache khi đổi ID {old_id}->{new_id}: {e}")

    return (old_prof, new_prof)


@router.post("/archive")
async def bulk_archive_accounts(
    req: BulkArchiveAccountsRequest,
    db: AsyncSession = Depends(get_db),
):
    """Chuyển hàng loạt tài khoản vào kho lưu trữ riêng (cấp ID riêng >= 1001) hoặc khôi phục ra dùng lại."""
    unique_ids = list(dict.fromkeys(req.account_ids))
    if not unique_ids:
        raise HTTPException(status_code=400, detail="Danh sách tài khoản trống.")

    async with _get_account_id_lock():
        accs = list(
            (await db.execute(select(Account).where(Account.id.in_(unique_ids)))).scalars().all()
        )
        if not accs:
            raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản nào khớp ID.")

        # Đóng sạch browser đang mở trên các acc chuẩn bị đổi ID
        for acc in accs:
            sess = ACTIVE_MANUAL_SESSIONS.pop(acc.id, None)
            if sess and sess.get("provider"):
                try:
                    await sess["provider"].close_context()
                except Exception:
                    pass

        occupied_slots = await _get_occupied_active_slots(db) if not req.archived else set()
        final_ids: List[int] = []

        # Không bao giờ đổi khóa chính accounts.id (tránh vỡ FK SQLite & lệch kwargs APScheduler).
        # Chỉ chuyển trạng thái is_archived và cấp phát/giữ nguyên slot_number hiển thị.
        for acc in accs:
            if req.archived:
                if acc.slot_number is None:
                    acc.slot_number = acc.id
                acc.is_archived = True
                acc.proxy_id = None
                acc.status = "ARCHIVED"
            else:
                preferred = acc.slot_number or acc.id
                target_slot = _allocate_slot(occupied_slots, preferred)
                acc.slot_number = target_slot
                acc.is_archived = False
                if acc.status == "ARCHIVED":
                    acc.status = "IDLE"
            final_ids.append(acc.id)

        from app.services.audit_service import log_activity
        await log_activity(
            "ACCOUNT_ARCHIVE" if req.archived else "ACCOUNT_RESTORE",
            f"{'Lưu trữ' if req.archived else 'Khôi phục'} {len(final_ids)} tài khoản: {final_ids[:20]}",
            db=db,
        )
        await db.commit()

    return {
        "success": True,
        "archived": bool(req.archived),
        "updated_count": len(final_ids),
        "account_ids": final_ids,
        "message": (
            f"Đã chuyển {len(final_ids)} tài khoản vào Kho lưu trữ riêng."
            if req.archived
            else f"Đã khôi phục {len(final_ids)} tài khoản từ Kho lưu trữ ra danh sách hoạt động."
        ),
    }


@router.get("", response_model=List[AccountResponse])
async def list_accounts(
    batch_name: Optional[str] = None,
    status: Optional[str] = None,
    cookie_status: Optional[str] = None,
    niche_id: Optional[int] = None,
    archived: Optional[bool] = None,
    include_archived: bool = False,
    db: AsyncSession = Depends(get_db)
):
    stmt = select(Account).order_by(Account.id.desc())
    if archived is True:
        stmt = stmt.where(Account.is_archived == True)
    elif archived is False or not include_archived:
        stmt = stmt.where(or_(Account.is_archived == False, Account.is_archived.is_(None)))
    if batch_name:
        stmt = stmt.where(Account.batch_name == batch_name)
    if status:
        stmt = stmt.where(Account.status == status)
    if cookie_status:
        stmt = stmt.where(Account.cookie_status == cookie_status)
    if niche_id:
        stmt = stmt.where(Account.niche_id == niche_id)
    
    result = await db.execute(stmt)
    return result.scalars().all()

@router.post("", response_model=AccountResponse)
async def create_account(
    payload: AccountCreate,
    db: AsyncSession = Depends(get_db)
):
    # Prepare encrypted credentials
    creds = {}
    if payload.cookie_raw:
        creds["cookie"] = payload.cookie_raw
    if payload.password:
        creds["password"] = payload.password
    if payload.two_factor_secret:
        creds["2fa"] = payload.two_factor_secret

    credentials_encrypted = encrypt_data(creds) if creds else None
    cookie_status = "VALID" if payload.cookie_raw else "UNCHECKED"
    occupied_slots = await _get_occupied_active_slots(db)
    assigned_slot = _allocate_slot(occupied_slots, payload.target_slot)
    explicit_id = assigned_slot if (await db.get(Account, assigned_slot) is None) else None

    default_engine = getattr(settings, "DEFAULT_BROWSER_ENGINE", "PATCHRIGHT") or "PATCHRIGHT"
    use_engine = payload.browser_engine if payload.browser_engine in ("PATCHRIGHT", "CAMOUFOX_CPP") else default_engine

    # Temporary placeholder profile path until ID is assigned
    account = Account(
        **({"id": explicit_id} if explicit_id is not None else {}),
        batch_name=payload.batch_name,
        niche_id=payload.niche_id,
        proxy_id=payload.proxy_id,
        browser_engine=use_engine,
        profile_dir_path="pending",
        fingerprint_config_json=None,
        email=payload.email,
        username=payload.username,
        display_name=payload.display_name,
        bio=payload.bio,
        dedicated_video_folder=payload.dedicated_video_folder,
        credentials_encrypted=credentials_encrypted,
        cookie_status=cookie_status,
        status="NEW",
        slot_number=assigned_slot,
        notes=payload.notes
    )
    db.add(account)
    await db.commit()
    await db.refresh(account)

    # Assign persistent profile directory & proxy-aligned deep fingerprint
    if payload.dedicated_video_folder:
        from app.core.security import validate_media_dir
        try:
            account.dedicated_video_folder = str(validate_media_dir(payload.dedicated_video_folder, must_exist=False))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

    profile_dir = (PROFILES_DIR / f"acc_{account.id}").as_posix()
    Path(profile_dir).mkdir(parents=True, exist_ok=True)
    account.profile_dir_path = profile_dir
    if account.proxy_id is None:
        from sqlalchemy import func
        clean_proxies = list(
            (await db.execute(
                select(Proxy)
                .where(
                    Proxy.status == "ALIVE",
                    or_(Proxy.last_trust_grade.is_(None), Proxy.last_trust_grade != "SPAM"),
                )
                .order_by(Proxy.id.asc())
            )).scalars().all()
        )
        if clean_proxies:
            usage_rows = (await db.execute(
                select(Account.proxy_id, func.count(Account.id))
                .where(not_archived_clause(), Account.proxy_id.is_not(None))
                .group_by(Account.proxy_id)
            )).all()
            usage_map = {pid: int(cnt) for pid, cnt in usage_rows}
            candidates = [p for p in clean_proxies if usage_map.get(p.id, 0) < max(1, int(p.max_accounts or 2))]
            pool = candidates or clean_proxies
            picked = min(pool, key=lambda p: (usage_map.get(p.id, 0), p.id))
            account.proxy_id = picked.id
    proxy_obj = await db.get(Proxy, account.proxy_id) if account.proxy_id else None
    account.fingerprint_config_json = json.dumps(
        generate_hardware_fingerprint(
            account_id=account.id,
            engine=use_engine,
            proxy_geo=build_proxy_geo_dict(proxy_obj),
        ),
        ensure_ascii=False,
    )
    await db.commit()
    await db.refresh(account)

    return account

@router.get("/{account_id}", response_model=AccountResponse)
async def get_account(account_id: int, db: AsyncSession = Depends(get_db)):
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")
    return account

@router.put("/{account_id}", response_model=AccountResponse)
async def update_account(
    account_id: int,
    payload: AccountUpdate,
    db: AsyncSession = Depends(get_db)
):
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    update_data = payload.model_dump(exclude_unset=True)
    
    # Handle cookie update
    if "cookie_raw" in update_data:
        cookie_raw = update_data.pop("cookie_raw")
        if cookie_raw:
            creds = decrypt_data(account.credentials_encrypted, as_json=True) or {}
            creds["cookie"] = cookie_raw
            account.credentials_encrypted = encrypt_data(creds)
            account.cookie_status = "VALID"

    if "dedicated_video_folder" in update_data and update_data["dedicated_video_folder"]:
        from app.core.security import validate_media_dir
        try:
            update_data["dedicated_video_folder"] = str(validate_media_dir(update_data["dedicated_video_folder"], must_exist=False))
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

    proxy_changed = "proxy_id" in update_data
    engine_changed = "browser_engine" in update_data

    for field, val in update_data.items():
        setattr(account, field, val)

    # Đồng bộ lại WebRTC/Timezone/UA/Engine mỗi khi đổi Proxy hoặc Engine mà không làm mất Cookie
    if proxy_changed or engine_changed or not account.fingerprint_config_json:
        px = await db.get(Proxy, account.proxy_id) if account.proxy_id else None
        cur_fp = {}
        if account.fingerprint_config_json:
            try:
                cur_fp = json.loads(account.fingerprint_config_json)
            except Exception:
                cur_fp = {}
        synced_fp, _ = upgrade_fingerprint_preserve_identity(
            cur_fp,
            account_id=account.id,
            engine=account.browser_engine or "PATCHRIGHT",
            proxy_geo=build_proxy_geo_dict(px),
        )
        account.fingerprint_config_json = json.dumps(synced_fp, ensure_ascii=False)

    await db.commit()
    await db.refresh(account)
    return account

@router.delete("/{account_id}")
async def delete_account(account_id: int, db: AsyncSession = Depends(get_db)):
    account = await db.get(Account, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")
    sess = ACTIVE_MANUAL_SESSIONS.pop(account_id, None)
    if sess:
        if sess.get("monitor_task"):
            sess["monitor_task"].cancel()
        if sess.get("provider"):
            try:
                await sess["provider"].close_context()
            except Exception:
                pass
    prof_path = Path(account.profile_dir_path).resolve() if account.profile_dir_path and account.profile_dir_path != "pending" else None
    profiles_root = PROFILES_DIR.resolve()
    from app.services.audit_service import log_activity
    await log_activity(
        "ACCOUNT_DELETE",
        f"Xóa vĩnh viễn tài khoản #{account_id} (@{account.username or 'unknown'})",
        level="WARN",
        db=db,
    )
    await db.delete(account)
    await db.commit()
    if prof_path and prof_path.exists() and prof_path.is_relative_to(profiles_root) and prof_path != profiles_root:
        await asyncio.to_thread(kill_processes_using_profile, prof_path)
        await asyncio.to_thread(shutil.rmtree, prof_path, True)
    return {"success": True, "message": f"Account {account_id} deleted"}

@router.post("/import-cookies")
async def import_cookies_bulk(
    payload: BulkCookieImportRequest,
    db: AsyncSession = Depends(get_db)
):
    created_accounts = []
    default_engine = getattr(settings, "DEFAULT_BROWSER_ENGINE", "PATCHRIGHT") or "PATCHRIGHT"
    for item in payload.items:
        creds = {"cookie": item.cookie_raw}
        account = Account(
            batch_name=item.batch_name or "Bulk_Import",
            niche_id=item.niche_id,
            proxy_id=item.proxy_id,
            browser_engine=default_engine,
            profile_dir_path="pending",
            fingerprint_config_json=None,
            username=item.username,
            dedicated_video_folder=item.dedicated_video_folder,
            credentials_encrypted=encrypt_data(creds),
            cookie_status="VALID",
            status="NEW"
        )
        db.add(account)
        await db.flush()

        profile_dir = (PROFILES_DIR / f"acc_{account.id}").as_posix()
        Path(profile_dir).mkdir(parents=True, exist_ok=True)
        account.profile_dir_path = profile_dir
        px = await db.get(Proxy, item.proxy_id) if item.proxy_id else None
        account.fingerprint_config_json = json.dumps(
            generate_hardware_fingerprint(
                account_id=account.id,
                engine=default_engine,
                proxy_geo=build_proxy_geo_dict(px),
            ),
            ensure_ascii=False,
        )
        created_accounts.append(account)

    await db.commit()
    return {"success": True, "count": len(created_accounts), "account_ids": [a.id for a in created_accounts]}

@router.post("/bulk-import-text")
async def bulk_import_accounts_text(
    payload: BulkAccountTextImportRequest,
    db: AsyncSession = Depends(get_db)
):
    """
    Bulk import accounts from popular pipe-delimited format:
    username|password|cookie(or base64)|email|email_password|2fa|...
    Automatically decodes Base64 cookies and assigns VN proxies round-robin.
    """
    if len(payload.raw_text or "") > 2_000_000:
        raise HTTPException(status_code=413, detail="Văn bản nhập hàng loạt vượt quá giới hạn 2 MB.")
    parsed = parse_bulk_accounts(payload.raw_text)
    if not parsed:
        raise HTTPException(status_code=400, detail="Không tìm thấy tài khoản hợp lệ trong văn bản đã nhập!")
    if len(parsed) > 500:
        raise HTTPException(status_code=400, detail="Mỗi lần nhập tối đa 500 tài khoản.")

    # Load clean ALIVE proxies for least-loaded auto-assignment (không bao giờ gán proxy DEAD/DIRTY_IP/SPAM)
    proxies = []
    proxy_usage: Dict[int, int] = {}
    if payload.auto_assign_proxies:
        from sqlalchemy import func
        proxies = list(
            (await db.execute(
                select(Proxy)
                .where(
                    Proxy.status == "ALIVE",
                    or_(Proxy.last_trust_grade.is_(None), Proxy.last_trust_grade != "SPAM"),
                )
                .order_by(Proxy.id.asc())
            )).scalars().all()
        )
        usage_rows = (await db.execute(
            select(Account.proxy_id, func.count(Account.id))
            .where(not_archived_clause(), Account.proxy_id.is_not(None))
            .group_by(Account.proxy_id)
        )).all()
        proxy_usage = {pid: int(cnt) for pid, cnt in usage_rows}

    created = []
    skipped = []
    occupied_slots = await _get_occupied_active_slots(db)
    requested_slots = [s for s in (payload.target_slots or []) if s >= 1 and s not in occupied_slots]
    slot_cursor = 0

    for i, item in enumerate(parsed):
        uname = item.get("username")
        # Check if username already exists
        if uname:
            existing = (await db.execute(select(Account).where(Account.username == uname))).scalar_one_or_none()
            if existing:
                skipped.append(uname)
                continue

        # Determine proxy (least-loaded respecting Proxy.max_accounts)
        assigned_proxy_id = payload.proxy_id
        if not assigned_proxy_id and payload.auto_assign_proxies and proxies:
            under_cap = [p for p in proxies if proxy_usage.get(p.id, 0) < max(1, int(p.max_accounts or 2))]
            pool = under_cap or proxies
            picked_px = min(pool, key=lambda p: (proxy_usage.get(p.id, 0), p.id))
            assigned_proxy_id = picked_px.id
            proxy_usage[assigned_proxy_id] = proxy_usage.get(assigned_proxy_id, 0) + 1

        # Package credentials
        creds = {
            "cookie": item["cookie_raw"],
            "password": item["password"]
        }
        if item.get("session_id"):
            creds["sessionid"] = item["session_id"]
        if item.get("two_factor_secret"):
            creds["2fa"] = item["two_factor_secret"]
            creds["two_factor_secret"] = item["two_factor_secret"]
        if item.get("two_factor_token"):
            creds["token"] = item["two_factor_token"]
        if item.get("email_password"):
            creds["email_pwd"] = item["email_password"]
        if item.get("email"):
            creds["email"] = item["email"]

        preferred_slot = requested_slots[slot_cursor] if slot_cursor < len(requested_slots) else None
        if preferred_slot is not None:
            slot_cursor += 1
        assigned_slot = _allocate_slot(occupied_slots, preferred_slot)
        explicit_id = assigned_slot if (await db.get(Account, assigned_slot) is None) else None

        default_engine = getattr(settings, "DEFAULT_BROWSER_ENGINE", "PATCHRIGHT") or "PATCHRIGHT"
        use_engine = payload.browser_engine if payload.browser_engine in ("PATCHRIGHT", "CAMOUFOX_CPP") else default_engine
        px_map = {p.id: p for p in proxies}

        account = Account(
            **({"id": explicit_id} if explicit_id is not None else {}),
            batch_name=payload.batch_name or "Bulk_Import",
            niche_id=payload.niche_id,
            proxy_id=assigned_proxy_id,
            browser_engine=use_engine,
            profile_dir_path="pending",
            fingerprint_config_json=None,
            email=item.get("email"),
            username=uname,
            display_name=uname,
            credentials_encrypted=encrypt_data(creds),
            cookie_status="VALID" if item.get("cookie_raw") else "UNCHECKED",
            status="NEW",
            slot_number=assigned_slot,
            notes=item.get("notes")
        )
        db.add(account)
        await db.flush()

        profile_dir = (PROFILES_DIR / f"acc_{account.id}").as_posix()
        Path(profile_dir).mkdir(parents=True, exist_ok=True)
        account.profile_dir_path = profile_dir
        px = px_map.get(assigned_proxy_id) if assigned_proxy_id else (await db.get(Proxy, assigned_proxy_id) if assigned_proxy_id else None)
        account.fingerprint_config_json = json.dumps(
            generate_hardware_fingerprint(
                account_id=account.id,
                engine=use_engine,
                proxy_geo=build_proxy_geo_dict(px),
            ),
            ensure_ascii=False,
        )
        created.append(account)

    await db.commit()
    return {
        "success": True,
        "total_parsed": len(parsed),
        "imported_count": len(created),
        "skipped_count": len(skipped),
        "skipped_usernames": skipped,
        "accounts": [
            {
                "id": a.id,
                "username": a.username,
                "email": a.email,
                "proxy_id": a.proxy_id,
                "cookie_status": a.cookie_status,
                "status": a.status
            }
            for a in created
        ]
    }


# ==========================================
# DEEP FINGERPRINT INSPECTOR & PORTABLE ZIP
# ==========================================

class AntidetectSyncRequest(BaseModel):
    account_ids: Optional[List[int]] = None
    engine: Optional[str] = Field(None, description="PATCHRIGHT | CAMOUFOX_CPP")
    preserve_identity: bool = Field(True, description="Giữ nguyên GPU/Seed/Cookie gốc, chỉ bổ sung lớp Antidetect sâu & khớp Proxy")
    os_type: Optional[str] = Field(None, description="windows | macos | linux")


@router.post("/antidetect-sync")
async def antidetect_sync_accounts(
    req: Optional[AntidetectSyncRequest] = None,
    db: AsyncSession = Depends(get_db),
):
    """
    Nâng cấp & đồng bộ Antidetect sâu cho toàn bộ (hoặc nhóm) tài khoản TikTok Auto:
    - Mặc định preserve_identity=True: GIỮ NGUYÊN Cookie, Chrome Profile và bản sắc thiết bị cũ,
      chỉ bổ sung UA/Sec-CH-UA/ClientRects/MediaDevices/MAC tách biệt và đồng bộ WebRTC/Timezone/Geo theo Proxy.
    - Hỗ trợ chuyển Engine hàng loạt (PATCHRIGHT / CAMOUFOX_CPP) và cảnh báo Proxy bẩn / dùng chung quá dày.
    """
    from app.db.session import not_archived_clause

    stmt = select(Account).where(not_archived_clause()).order_by(Account.id.asc())
    if req and req.account_ids:
        stmt = select(Account).where(Account.id.in_(req.account_ids)).order_by(Account.id.asc())

    accounts = list((await db.execute(stmt)).scalars().all())
    if not accounts:
        return {"success": True, "total": 0, "updated_count": 0, "clean_count": 0, "message": "Không có tài khoản nào cần đồng bộ."}

    proxies_map = {p.id: p for p in (await db.execute(select(Proxy))).scalars().all()}
    all_active = list((await db.execute(select(Account.id, Account.proxy_id).where(not_archived_clause()))).all())
    proxy_density: Dict[int, int] = {}
    for _, pid in all_active:
        if pid is not None:
            proxy_density[pid] = proxy_density.get(pid, 0) + 1

    default_engine = getattr(settings, "DEFAULT_BROWSER_ENGINE", "PATCHRIGHT") or "PATCHRIGHT"
    req_engine = req.engine if (req and req.engine in ("PATCHRIGHT", "CAMOUFOX_CPP")) else None
    preserve = req.preserve_identity if req is not None else True
    req_os = req.os_type if (req and req.os_type in ("windows", "macos", "linux")) else None

    updated_count = 0
    clean_count = 0
    dirty_proxy_accs = []
    overloaded_proxy_accs = []
    seen_uas = set()
    details = []

    for acc in accounts:
        px = proxies_map.get(acc.proxy_id) if acc.proxy_id else None
        geo = build_proxy_geo_dict(px)
        use_engine = req_engine or (acc.browser_engine if acc.browser_engine in ("PATCHRIGHT", "CAMOUFOX_CPP") else default_engine)

        cur_fp: Dict[str, Any] = {}
        if acc.fingerprint_config_json:
            try:
                cur_fp = json.loads(acc.fingerprint_config_json)
            except Exception:
                cur_fp = {}

        if preserve:
            if req_os:
                cur_fp["os"] = req_os
            new_fp, changed = upgrade_fingerprint_preserve_identity(
                cur_fp,
                account_id=acc.id,
                engine=use_engine,
                proxy_geo=geo,
            )
        else:
            new_fp = generate_hardware_fingerprint(
                account_id=acc.id,
                os_type=req_os or str(cur_fp.get("os") or "windows"),  # type: ignore[arg-type]
                engine=use_engine,
                proxy_geo=geo,
            )
            changed = True

        engine_changed = (acc.browser_engine != use_engine)
        if changed or engine_changed:
            updated_count += 1
        acc.browser_engine = use_engine
        acc.fingerprint_config_json = json.dumps(new_fp, ensure_ascii=False)

        val = validate_hardware_fingerprint(
            new_fp,
            has_proxy=bool(px),
            proxy_timezone=px.timezone if px else None,
        )
        if val["risk_score"] == 0:
            clean_count += 1

        if new_fp.get("userAgent"):
            seen_uas.add(new_fp["userAgent"])

        if px and ((px.status or "").upper() in ("DIRTY_IP", "DEAD", "WRONG_REGION") or (px.last_trust_grade or "") == "SPAM"):
            dirty_proxy_accs.append({"account_id": acc.id, "username": acc.username, "proxy_id": px.id, "status": px.status, "fraud_score": px.last_fraud_score})
        if px and proxy_density.get(px.id, 0) >= 3:
            overloaded_proxy_accs.append({"account_id": acc.id, "proxy_id": px.id, "accounts_on_proxy": proxy_density[px.id]})

        details.append({
            "account_id": acc.id,
            "username": acc.username,
            "browser_engine": acc.browser_engine,
            "risk_score": val["risk_score"],
            "webrtc_ip": (new_fp.get("webrtc") or {}).get("publicIp"),
            "timezone": new_fp.get("timezone"),
        })

    await db.commit()
    return {
        "success": True,
        "total": len(accounts),
        "updated_count": updated_count,
        "clean_count": clean_count,
        "distinct_user_agents": len(seen_uas),
        "dirty_proxy_accounts": dirty_proxy_accs,
        "overloaded_proxy_accounts": overloaded_proxy_accs,
        "message": (
            f"Đã chuẩn hóa Antidetect (giữ nguyên Cookie & Profile) cho {len(accounts)} tài khoản: "
            f"{clean_count}/{len(accounts)} sạch 0/100 Risk, {len(seen_uas)} User-Agent tách biệt."
        ),
        "details": details,
    }


@router.get("/{account_id}/fingerprint")
async def get_account_fingerprint(account_id: int, db: AsyncSession = Depends(get_db)):
    acc = await db.get(Account, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail="Tài khoản không tồn tại")
    fp = json.loads(acc.fingerprint_config_json) if acc.fingerprint_config_json else generate_hardware_fingerprint(account_id=acc.id)
    val = validate_hardware_fingerprint(fp, has_proxy=bool(acc.proxy_id))
    return {"success": True, "account_id": acc.id, "browser_engine": acc.browser_engine, "fingerprint": fp, "validation": val}


@router.put("/{account_id}/fingerprint")
async def update_account_fingerprint(account_id: int, payload: Dict[str, Any], db: AsyncSession = Depends(get_db)):
    acc = await db.get(Account, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail="Tài khoản không tồn tại")
    fp = payload.get("fingerprint") if isinstance(payload.get("fingerprint"), dict) else payload
    if payload.get("browser_engine") in ("PATCHRIGHT", "CAMOUFOX_CPP"):
        acc.browser_engine = payload["browser_engine"]
    acc.fingerprint_config_json = json.dumps(fp, ensure_ascii=False)
    val = validate_hardware_fingerprint(fp, has_proxy=bool(acc.proxy_id))
    await db.commit()
    return {"success": True, "account_id": acc.id, "browser_engine": acc.browser_engine, "fingerprint": fp, "validation": val}


@router.post("/{account_id}/fingerprint/autofix")
async def autofix_account_fingerprint(account_id: int, db: AsyncSession = Depends(get_db)):
    acc = await db.get(Account, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail="Tài khoản không tồn tại")
    fp = json.loads(acc.fingerprint_config_json) if acc.fingerprint_config_json else generate_hardware_fingerprint(account_id=acc.id)
    proxy_geo = None
    if acc.proxy_id:
        px = await db.get(Proxy, acc.proxy_id)
        if px:
            proxy_geo = {"ip": px.last_checked_ip or "", "country_code": px.country_code or "VN"}
    fixed = auto_fix_hardware_fingerprint(fp, proxy_geo=proxy_geo)
    acc.fingerprint_config_json = json.dumps(fixed, ensure_ascii=False)
    val = validate_hardware_fingerprint(fixed, has_proxy=bool(acc.proxy_id))
    await db.commit()
    return {"success": True, "fingerprint": fixed, "validation": val}


@router.post("/{account_id}/fingerprint/randomize")
async def randomize_account_fingerprint(
    account_id: int,
    os_type: str = Query("windows"),
    engine: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    acc = await db.get(Account, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail="Tài khoản không tồn tại")
    use_engine = engine if engine in ("PATCHRIGHT", "CAMOUFOX_CPP") else (acc.browser_engine or "PATCHRIGHT")
    proxy_geo = None
    if acc.proxy_id:
        px = await db.get(Proxy, acc.proxy_id)
        if px:
            proxy_geo = {"ip": px.last_checked_ip or "", "country_code": px.country_code or "VN"}
    new_fp = generate_hardware_fingerprint(account_id=acc.id, os_type=os_type, engine=use_engine, proxy_geo=proxy_geo)  # type: ignore[arg-type]
    acc.browser_engine = use_engine
    acc.fingerprint_config_json = json.dumps(new_fp, ensure_ascii=False)
    val = validate_hardware_fingerprint(new_fp, has_proxy=bool(acc.proxy_id))
    await db.commit()
    return {"success": True, "browser_engine": acc.browser_engine, "fingerprint": new_fp, "validation": val}


@router.get("/{account_id}/export-zip")
async def export_account_zip(account_id: int, db: AsyncSession = Depends(get_db)):
    from starlette.background import BackgroundTask
    from app.services.audit_service import log_activity

    acc = await db.get(Account, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail="Tài khoản không tồn tại")
    export_dir = (DATA_DIR / "exports").resolve()
    try:
        out_zip = await asyncio.to_thread(export_account_profile_zip, acc, export_dir)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    await log_activity("EXPORT_ZIP", f"Xuất gói ZIP profile Acc #{account_id}", account_id=account_id, db=db)
    await db.commit()

    def _remove_export_zip(p: Path) -> None:
        try:
            p.unlink(missing_ok=True)
        except Exception:
            pass

    return FileResponse(
        path=str(out_zip),
        filename=out_zip.name,
        media_type="application/zip",
        background=BackgroundTask(_remove_export_zip, out_zip),
    )


@router.post("/import-zip")
async def import_account_zip(file: UploadFile = File(...), db: AsyncSession = Depends(get_db)):
    import uuid as _uuid
    from app.core.security import validate_tiktok_username
    from app.services.portability_service import MAX_IMPORT_ZIP_BYTES

    tmp_dir = (DATA_DIR / "exports").resolve()
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_zip = tmp_dir / f"import_{_uuid.uuid4().hex[:8]}.zip"
    try:
        total_bytes = 0
        with open(tmp_zip, "wb") as out_f:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > MAX_IMPORT_ZIP_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File ZIP vượt giới hạn tối đa ({MAX_IMPORT_ZIP_BYTES // (1024 * 1024)} MB).",
                    )
                out_f.write(chunk)

        occupied = {
            r[0]
            for r in (await db.execute(select(Account.slot_number).where(Account.slot_number.is_not(None)))).all()
        }
        next_slot = _allocate_slot(occupied, None)
        new_acc = Account(
            username=f"imported_{next_slot}",
            display_name=f"Imported #{next_slot}",
            browser_engine="PATCHRIGHT",
            profile_dir_path="pending",
            slot_number=next_slot,
            status="IDLE",
            cookie_status="EMPTY",
        )
        db.add(new_acc)
        await db.flush()
        target_dir = (PROFILES_DIR / f"acc_{new_acc.id}").resolve()
        try:
            meta, cookies = await asyncio.to_thread(import_account_profile_zip, tmp_zip, target_dir)
        except ValueError as ve:
            await db.rollback()
            raise HTTPException(status_code=400, detail=str(ve))

        if meta.get("username"):
            try:
                safe_u = validate_tiktok_username(str(meta["username"]))
                if safe_u:
                    new_acc.username = safe_u
            except ValueError:
                new_acc.username = f"imported_{next_slot}"
        if meta.get("display_name"):
            new_acc.display_name = str(meta["display_name"])[:120]
        if meta.get("batch_name"):
            new_acc.batch_name = str(meta["batch_name"])[:80]
        if meta.get("browser_engine") in ("PATCHRIGHT", "CAMOUFOX_CPP"):
            new_acc.browser_engine = str(meta["browser_engine"])
        fp = meta.get("fingerprint") if isinstance(meta.get("fingerprint"), dict) else generate_hardware_fingerprint(account_id=new_acc.id)
        new_acc.fingerprint_config_json = json.dumps(fp, ensure_ascii=False)
        if cookies:
            new_acc.credentials_encrypted = encrypt_data({"cookie": cookies})
            new_acc.cookie_status = "VALID"
        new_acc.profile_dir_path = target_dir.as_posix()
        await db.commit()
        return {"success": True, "account_id": new_acc.id, "username": new_acc.username, "browser_engine": new_acc.browser_engine}
    finally:
        if tmp_zip.exists():
            tmp_zip.unlink(missing_ok=True)
