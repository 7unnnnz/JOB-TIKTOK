import asyncio
import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import PROFILES_DIR
from app.core.security import encrypt_data
from app.db.models.account import Account
from app.db.models.checker import CheckerAccount, VideoCheckRecord
from app.db.session import get_db
from app.schemas.checker import (
    CheckerAccountCreate,
    CheckerAccountResponse,
    CheckerAccountUpdate,
    CheckerLoginRequest,
    FolderScanRequest,
    StartVideoCheckRequest,
    VideoCheckRecordResponse,
)
from app.services.account_service import extract_sessionid_from_raw, parse_account_line
from app.services.fingerprint_generator import generate_hardware_fingerprint
from app.services.video_checker_service import (
    ACTIVE_CHECKER_MANUAL_SESSIONS,
    VideoCheckerService,
    parse_custom_proxy_string,
)

router = APIRouter(prefix="/checker", tags=["Video Checker"])


@router.get("/accounts", response_model=List[CheckerAccountResponse])
async def list_checker_accounts(db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(CheckerAccount).order_by(CheckerAccount.id.asc()))
    return list(res.scalars().all())


@router.post("/accounts", response_model=CheckerAccountResponse)
async def create_checker_account(
    payload: CheckerAccountCreate,
    db: AsyncSession = Depends(get_db),
):
    username = (payload.username or "").strip() or None
    email = (payload.email or "").strip() or None
    creds: Dict[str, Any] = {}

    if payload.raw_account_line and payload.raw_account_line.strip():
        parsed = parse_account_line(payload.raw_account_line.strip())
        if parsed:
            username = username or parsed.get("username")
            email = email or parsed.get("email")
            if parsed.get("password"):
                creds["password"] = parsed["password"]
            if parsed.get("email"):
                creds["email"] = parsed["email"]
            if parsed.get("email_password") or parsed.get("email_pwd"):
                creds["email_password"] = parsed.get("email_password") or parsed.get("email_pwd")
            if parsed.get("two_factor_secret"):
                creds["2fa"] = parsed["two_factor_secret"]
            if parsed.get("session_id"):
                creds["sessionid"] = parsed["session_id"]
            if parsed.get("cookie_raw"):
                creds["cookie"] = parsed["cookie_raw"]

    if username:
        creds["username"] = username
    if payload.password:
        creds["password"] = payload.password
    if email:
        creds["email"] = email
    if payload.email_password:
        creds["email_password"] = payload.email_password
    if payload.two_factor_secret:
        creds["2fa"] = payload.two_factor_secret.strip()
    if payload.cookie_raw and payload.cookie_raw.strip():
        creds["cookie"] = payload.cookie_raw.strip()
        sid = extract_sessionid_from_raw(payload.cookie_raw.strip())
        if sid:
            creds["sessionid"] = sid

    proxy_mode = (payload.proxy_mode or "DIRECT").upper()
    custom_proxy_display = None
    custom_proxy_encrypted = None
    if proxy_mode == "CUSTOM":
        if not payload.custom_proxy_raw or not payload.custom_proxy_raw.strip():
            raise HTTPException(status_code=400, detail="Vui lòng nhập chuỗi Proxy riêng khi chọn chế độ CUSTOM.")
        try:
            custom_proxy_display, proxy_dict = parse_custom_proxy_string(payload.custom_proxy_raw)
            from app.core.security import validate_proxy_host
            validate_proxy_host(str(proxy_dict.get("host") or ""))
            custom_proxy_encrypted = encrypt_data(proxy_dict)
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

    has_cookie = bool(creds.get("cookie") or creds.get("sessionid"))
    checker = CheckerAccount(
        label=payload.label.strip() or "Acc Clone CHECK",
        username=username,
        email=email,
        credentials_encrypted=encrypt_data(creds) if creds else None,
        profile_dir_path="pending",
        proxy_mode=proxy_mode,
        custom_proxy_display=custom_proxy_display,
        custom_proxy_encrypted=custom_proxy_encrypted,
        cookie_status="LIVE" if has_cookie else "EMPTY",
        status="IDLE",
        notes=payload.notes,
    )
    db.add(checker)
    await db.commit()
    await db.refresh(checker)

    profile_dir = (PROFILES_DIR / f"checker_acc_{checker.id}").as_posix()
    Path(profile_dir).mkdir(parents=True, exist_ok=True)
    fp = generate_hardware_fingerprint(account_id=9500 + checker.id)
    fp["debug_port"] = 9500 + checker.id
    checker.profile_dir_path = profile_dir
    checker.fingerprint_config_json = json.dumps(fp, ensure_ascii=False)
    await db.commit()
    await db.refresh(checker)

    return checker


@router.put("/accounts/{checker_id}", response_model=CheckerAccountResponse)
async def update_checker_account(
    checker_id: int,
    payload: CheckerAccountUpdate,
    db: AsyncSession = Depends(get_db),
):
    checker = await db.get(CheckerAccount, checker_id)
    if not checker:
        raise HTTPException(status_code=404, detail="Không tìm thấy Acc Clone CHECK.")

    if payload.label is not None and payload.label.strip():
        checker.label = payload.label.strip()
    if payload.notes is not None:
        checker.notes = payload.notes
    if payload.proxy_mode is not None:
        mode = payload.proxy_mode.upper()
        checker.proxy_mode = mode
        if mode == "DIRECT":
            checker.custom_proxy_display = None
            checker.custom_proxy_encrypted = None
        elif mode == "CUSTOM" and payload.custom_proxy_raw:
            try:
                disp, pdict = parse_custom_proxy_string(payload.custom_proxy_raw)
                from app.core.security import validate_proxy_host
                validate_proxy_host(str(pdict.get("host") or ""))
                checker.custom_proxy_display = disp
                checker.custom_proxy_encrypted = encrypt_data(pdict)
                from app.services.proxy_guard import ProxyGuard
                ProxyGuard.invalidate_cache(9500 + checker.id)
            except ValueError as ve:
                raise HTTPException(status_code=400, detail=str(ve))

    await db.commit()
    await db.refresh(checker)
    return checker


@router.delete("/accounts/{checker_id}")
async def delete_checker_account(checker_id: int, db: AsyncSession = Depends(get_db)):
    checker = await db.get(CheckerAccount, checker_id)
    if not checker:
        raise HTTPException(status_code=404, detail="Không tìm thấy Acc Clone CHECK.")
    if checker_id in ACTIVE_CHECKER_MANUAL_SESSIONS:
        await VideoCheckerService.save_and_close_manual_browser(checker_id)
    profile_path = Path(checker.profile_dir_path).resolve()
    profiles_root = PROFILES_DIR.resolve()
    await db.delete(checker)
    await db.commit()
    if profile_path.exists() and profile_path.is_relative_to(profiles_root) and profile_path != profiles_root:
        await asyncio.to_thread(shutil.rmtree, profile_path, True)
    return {"success": True, "message": f"Đã xóa Acc Clone #{checker_id} và thư mục profile riêng."}


@router.post("/accounts/{checker_id}/open-browser")
async def open_checker_manual_browser(
    checker_id: int,
    req: Optional[CheckerLoginRequest] = None,
):
    monitor = req.monitor if req else "secondary"
    return await VideoCheckerService.open_manual_browser(checker_id, monitor=monitor)


@router.post("/accounts/{checker_id}/save-close-browser")
async def save_close_checker_manual_browser(checker_id: int):
    return await VideoCheckerService.save_and_close_manual_browser(checker_id)


@router.post("/accounts/{checker_id}/auto-login")
async def auto_login_checker_account(
    checker_id: int,
    req: Optional[CheckerLoginRequest] = None,
):
    headless = req.headless if req else False
    monitor = req.monitor if req else "secondary"
    return await VideoCheckerService.auto_login_checker(
        checker_id=checker_id,
        headless=headless,
        monitor=monitor,
    )


@router.post("/scan-folder")
async def scan_video_check_folder(req: FolderScanRequest):
    from app.core.security import validate_media_dir
    try:
        safe_folder = validate_media_dir(req.folder_path, must_exist=False)
        return await asyncio.to_thread(VideoCheckerService.scan_source_folder, str(safe_folder))
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        raise HTTPException(status_code=400, detail="Lỗi quét thư mục video.")


@router.post("/start")
async def start_video_check_batch(req: StartVideoCheckRequest):
    from app.core.security import validate_media_dir
    try:
        safe_folder = validate_media_dir(req.source_folder, must_exist=False)
        res = await VideoCheckerService.run_check_batch(
            checker_account_id=req.checker_account_id,
            source_folder=str(safe_folder),
            selected_files=req.selected_files,
            publish_only=req.publish_only,
            interval_min_seconds=req.interval_min_seconds,
            interval_max_seconds=req.interval_max_seconds,
            use_ffmpeg_render=req.use_ffmpeg_render,
            enable_stage1_checks=req.enable_stage1_checks,
            wait_minutes=req.wait_minutes,
            min_views=req.min_views,
            auto_delete_after_check=req.auto_delete_after_check,
            move_files_to_folders=req.move_files_to_folders,
            headless=req.headless,
            monitor=req.monitor,
        )
        if not res.get("success"):
            raise HTTPException(status_code=400, detail=res.get("message", "Không thể khởi chạy CHECK."))
        return res
    except HTTPException:
        raise
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        raise HTTPException(status_code=500, detail="Lỗi khởi chạy tiến trình CHECK.")


@router.post("/stop/{checker_id}")
async def stop_video_check(checker_id: int):
    VideoCheckerService.stop_checker(checker_id)
    return {"success": True, "message": f"Đã gửi lệnh dừng CHECK cho Acc Clone #{checker_id}."}


@router.post("/accounts/{checker_id}/hide-all-private")
async def hide_all_checker_videos_private(
    checker_id: int,
    req: Optional[CheckerLoginRequest] = None,
):
    """Ẩn toàn bộ clip đang Công khai trên Acc Clone sang Riêng tư (Chỉ mình tôi)."""
    headless = req.headless if req is not None else False
    monitor = req.monitor if req and req.monitor else "secondary"
    res = await VideoCheckerService.hide_all_videos_private(
        checker_account_id=checker_id,
        headless=headless,
        monitor=monitor,
    )
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("message", "Không thể ẩn riêng tư full clip."))
    return res


@router.post("/accounts/{checker_id}/check-published")
async def check_published_on_clone_endpoint(
    checker_id: int,
    auto_delete: bool = Query(False),
    min_views: int = Query(5, ge=0),
    headless: bool = Query(False),
    monitor: str = Query("secondary"),
):
    """Khâu CHECK riêng: mở Studio Content của Acc Clone để đọc lại view & cảnh báo của các video đã đăng."""
    return await VideoCheckerService.check_published_on_clone(
        checker_account_id=checker_id,
        auto_delete=auto_delete,
        min_views=min_views,
        headless=headless,
        monitor=monitor,
    )


@router.get("/live-status")
async def get_checker_live_status():
    return {
        "live_states": VideoCheckerService.get_all_live_states(),
        "active_manual_ids": list(ACTIVE_CHECKER_MANUAL_SESSIONS.keys()),
    }


@router.get("/records", response_model=List[VideoCheckRecordResponse])
async def list_video_check_records(
    limit: int = Query(100, ge=1, le=500),
    verdict: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(VideoCheckRecord).order_by(VideoCheckRecord.id.desc()).limit(limit)
    if verdict and verdict.upper() != "ALL":
        stmt = stmt.where(VideoCheckRecord.verdict == verdict.upper())
    res = await db.execute(stmt)
    return list(res.scalars().all())


@router.delete("/records")
async def clear_video_check_records(db: AsyncSession = Depends(get_db)):
    await db.execute(delete(VideoCheckRecord))
    await db.commit()
    return {"success": True, "message": "Đã xóa sạch lịch sử CHECK video."}


class PushPassedRequest(BaseModel):
    source_folder: str = Field(..., min_length=1)
    mode: str = Field("move", pattern="^(move|copy)$")
    target_account_ids: Optional[List[int]] = Field(
        None,
        description="Danh sách ID kênh đích (để trống sẽ phân bổ xoay vòng vào tất cả kênh READY đã gắn thư mục)",
    )
    only_ready: bool = Field(True)


@router.post("/push-passed")
async def push_passed_videos_to_channels(
    req: PushPassedRequest,
    db: AsyncSession = Depends(get_db),
):
    """Đẩy các clip đã lọc sạch trong <source_folder>/_PASSED/ (+ .txt kèm theo) sang thư mục của các kênh đăng bài."""
    from datetime import datetime
    from app.services.video_checker_service import VIDEO_EXTENSIONS

    src_root = Path(req.source_folder.strip()).resolve()
    passed_dir = src_root / "_PASSED"
    if not passed_dir.exists() or not passed_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Không tìm thấy thư mục _PASSED tại: {passed_dir}")

    passed_videos = [
        p for p in sorted(passed_dir.iterdir(), key=lambda x: x.name.lower())
        if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
    ]
    if not passed_videos:
        raise HTTPException(status_code=400, detail="Không có clip nào trong thư mục _PASSED/ để đẩy sang kênh.")

    stmt = select(Account).where(Account.dedicated_video_folder.is_not(None)).order_by(Account.id.asc())
    if req.target_account_ids:
        stmt = stmt.where(Account.id.in_(req.target_account_ids))
    elif req.only_ready:
        stmt = stmt.where(Account.readiness_group == "READY")

    target_accounts = [
        a for a in (await db.execute(stmt)).scalars().all()
        if a.dedicated_video_folder and Path(a.dedicated_video_folder).exists()
    ]
    if not target_accounts:
        raise HTTPException(
            status_code=400,
            detail="Không tìm thấy kênh đích nào đã gắn thư mục video tồn tại trên ổ đĩa.",
        )

    day_folder_name = datetime.now().strftime("%d.%m")
    distributed: List[Dict[str, Any]] = []

    for idx, vid_path in enumerate(passed_videos):
        target_acc = target_accounts[idx % len(target_accounts)]
        dest_dir = Path(target_acc.dedicated_video_folder).resolve() / day_folder_name
        dest_dir.mkdir(parents=True, exist_ok=True)

        dest_vid = dest_dir / vid_path.name
        if dest_vid.exists():
            dest_vid = dest_dir / f"{vid_path.stem}_{idx}{vid_path.suffix}"

        paired_txt = vid_path.with_suffix(".txt")
        if req.mode == "copy":
            shutil.copy2(str(vid_path), str(dest_vid))
            if paired_txt.exists():
                shutil.copy2(str(paired_txt), str(dest_vid.with_suffix(".txt")))
        else:
            shutil.move(str(vid_path), str(dest_vid))
            if paired_txt.exists():
                shutil.move(str(paired_txt), str(dest_vid.with_suffix(".txt")))

        distributed.append({
            "filename": vid_path.name,
            "account_id": target_acc.id,
            "username": target_acc.username,
            "dest_path": str(dest_vid),
        })

    action_vi = "đã sao chép" if req.mode == "copy" else "đã chuyển"
    return {
        "success": True,
        "total_pushed": len(distributed),
        "target_channels_count": len(target_accounts),
        "items": distributed,
        "message": f"Thành công: {action_vi} {len(distributed)} clip sạch từ _PASSED/ vào {len(target_accounts)} kênh (thư mục ngày {day_folder_name}).",
    }
