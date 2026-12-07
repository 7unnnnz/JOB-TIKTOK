from typing import Any, Dict, List, Literal, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import logger
from app.db.models.proxy import Proxy
from app.db.session import get_db
from app.services.antidetect_service import AntidetectService
from app.services.fingerprint_generator import (
    auto_fix_hardware_fingerprint,
    generate_hardware_fingerprint,
    validate_hardware_fingerprint,
)
from app.services.proxy_guard import ProxyKillSwitchTriggered
from app.services.sync_service import WindowSyncConfig, window_sync_service

router = APIRouter(prefix="/antidetect", tags=["Antidetect Browser"])


class LaunchAntidetectRequest(BaseModel):
    initial_url: Optional[str] = Field("https://browserleaks.com/webgl", description="Trang web mở khởi đầu")
    proxy_id: Optional[int] = Field(None, description="ID Proxy sử dụng (nếu có)")
    is_disposable: bool = Field(True, description="Trình duyệt dùng 1 lần, tự xóa rác khi đóng")
    custom_name: Optional[str] = Field(None, description="Tên gợi nhớ cho cửa sổ trình duyệt")
    auto_tile: bool = Field(True, description="Tự động căn chỉnh vị trí trên màn hình")
    headless: bool = Field(False, description="Chạy ở chế độ ngầm (dành cho test)")
    engine: Literal["PATCHRIGHT", "CAMOUFOX_CPP"] = Field("PATCHRIGHT", description="Nhân trình duyệt: Chromium Stealth hoặc Camoufox C++")
    os_type: Literal["windows", "macos", "linux"] = Field("windows", description="Hệ điều hành giả lập")
    auto_match_proxy_geo: bool = Field(True, description="Tự đồng bộ Timezone/Geo/WebRTC theo Proxy")
    fingerprint_override: Optional[Dict[str, Any]] = Field(None, description="Bộ thông số fingerprint tùy chỉnh trước")


class SaveProfileRequest(BaseModel):
    profile_name: str = Field(..., description="Tên hồ sơ cần lưu vào danh sách tài khoản")


class FingerprintPreviewRequest(BaseModel):
    os_type: Literal["windows", "macos", "linux"] = "windows"
    engine: Literal["PATCHRIGHT", "CAMOUFOX_CPP"] = "PATCHRIGHT"
    proxy_id: Optional[int] = None


class FingerprintValidateRequest(BaseModel):
    fingerprint: Dict[str, Any]
    proxy_id: Optional[int] = None
    proxy_timezone: str = ""


class BroadcastUrlRequest(BaseModel):
    url: str


class ReopenSavedProfileRequest(BaseModel):
    initial_url: Optional[str] = None
    proxy_id: Optional[int] = None
    use_saved_proxy: bool = True
    auto_tile: bool = True
    headless: bool = False
    auto_match_proxy_geo: bool = True


class UpdateSavedProfileRequest(BaseModel):
    name: Optional[str] = None
    proxy_id: Optional[int] = None
    clear_proxy: bool = False
    initial_url: Optional[str] = None
    notes: Optional[str] = None


@router.get("/sessions")
async def list_active_antidetect_sessions():
    """Lấy danh sách tất cả các phiên trình duyệt Antidetect đang chạy trực tiếp trên PC."""
    sessions = AntidetectService.get_active_sessions()
    return {"success": True, "count": len(sessions), "sessions": sessions}


@router.get("/profiles")
async def list_saved_antidetect_profiles():
    """Lấy danh sách các Profile Antidetect cố định đã lưu trên ổ cứng (tắt trình duyệt không mất)."""
    profiles = AntidetectService.list_saved_profiles()
    return {"success": True, "count": len(profiles), "profiles": profiles}


@router.post("/profiles/{profile_id}/launch")
async def launch_saved_antidetect_profile(
    profile_id: str,
    req: ReopenSavedProfileRequest,
    db: AsyncSession = Depends(get_db),
):
    """Mở lại một Profile Antidetect đã từng dùng (giữ nguyên Cookie, LocalStorage và Vân tay)."""
    proxy = None
    try:
        saved_list = AntidetectService.list_saved_profiles()
        saved_item = next((p for p in saved_list if p["profile_id"] == profile_id), None)
        if not saved_item:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy Profile #{profile_id}")

        target_proxy_id = saved_item.get("proxy_id") if req.use_saved_proxy and req.proxy_id is None else req.proxy_id
        if target_proxy_id:
            proxy = await db.get(Proxy, target_proxy_id)
            if not proxy:
                raise HTTPException(status_code=404, detail=f"Không tìm thấy Proxy #{target_proxy_id}")

        return await AntidetectService.launch_saved_profile(
            profile_id=profile_id,
            proxy=proxy,
            override_proxy=not req.use_saved_proxy,
            initial_url=req.initial_url,
            auto_tile=req.auto_tile,
            headless=req.headless,
            auto_match_proxy_geo=req.auto_match_proxy_geo,
        )
    except HTTPException:
        raise
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except (ProxyKillSwitchTriggered, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Lỗi mở lại Profile Antidetect #{profile_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Không thể mở lại Profile: {str(e)}")


@router.put("/profiles/{profile_id}")
async def update_saved_antidetect_profile(
    profile_id: str,
    req: UpdateSavedProfileRequest,
    db: AsyncSession = Depends(get_db),
):
    """Đổi tên, đổi Proxy mặc định, URL hoặc ghi chú cho Profile Antidetect đã lưu."""
    if req.proxy_id is not None and not req.clear_proxy:
        px = await db.get(Proxy, req.proxy_id)
        if not px:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy Proxy #{req.proxy_id}")
    try:
        return await AntidetectService.update_saved_profile(
            profile_id=profile_id,
            name=req.name,
            proxy_id=req.proxy_id,
            clear_proxy=req.clear_proxy,
            initial_url=req.initial_url,
            notes=req.notes,
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/profiles/{profile_id}")
async def delete_saved_antidetect_profile(profile_id: str):
    """Xóa vĩnh viễn một Profile Antidetect cố định khỏi ổ cứng."""
    try:
        return await AntidetectService.delete_saved_profile(profile_id)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/launch")
async def launch_antidetect_browser(req: LaunchAntidetectRequest, db: AsyncSession = Depends(get_db)):
    """Khởi chạy trình duyệt sạch với Hybrid Engine, Bayesian Fingerprint + Risk Validator và Proxy Kill-Switch."""
    proxy = None
    if req.proxy_id:
        proxy = await db.get(Proxy, req.proxy_id)
        if not proxy:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy Proxy #{req.proxy_id}")

    try:
        return await AntidetectService.launch_new_browser(
            initial_url=req.initial_url or "https://browserleaks.com/webgl",
            proxy=proxy,
            is_disposable=req.is_disposable,
            custom_name=req.custom_name,
            auto_tile=req.auto_tile,
            headless=req.headless,
            engine=req.engine,
            os_type=req.os_type,
            fingerprint_override=req.fingerprint_override,
            auto_match_proxy_geo=req.auto_match_proxy_geo,
        )
    except (ProxyKillSwitchTriggered, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Lỗi khởi chạy trình duyệt Antidetect: {e}")
        raise HTTPException(status_code=500, detail=f"Không thể khởi chạy trình duyệt: {str(e)}")


@router.post("/generate-fingerprint")
async def preview_generate_fingerprint(req: FingerprintPreviewRequest, db: AsyncSession = Depends(get_db)):
    """Sinh trước bộ Fingerprint nhất quán + chấm Risk Score để xem hoặc tùy chỉnh trước khi mở."""
    proxy_geo = None
    if req.proxy_id:
        px = await db.get(Proxy, req.proxy_id)
        if px:
            proxy_geo = {"ip": px.last_checked_ip or "", "country_code": px.country_code or "VN"}
    fp = generate_hardware_fingerprint(os_type=req.os_type, engine=req.engine, proxy_geo=proxy_geo)
    val = validate_hardware_fingerprint(fp, has_proxy=bool(req.proxy_id))
    return {"success": True, "fingerprint": fp, "validation": val}


@router.post("/validate-fingerprint")
async def validate_fp(req: FingerprintValidateRequest):
    val = validate_hardware_fingerprint(req.fingerprint, has_proxy=bool(req.proxy_id), proxy_timezone=req.proxy_timezone)
    return {"success": True, **val}


@router.post("/autofix-fingerprint")
async def autofix_fp(req: FingerprintValidateRequest, db: AsyncSession = Depends(get_db)):
    proxy_geo = None
    if req.proxy_id:
        px = await db.get(Proxy, req.proxy_id)
        if px:
            proxy_geo = {"ip": px.last_checked_ip or "", "country_code": px.country_code or "VN"}
    fixed = auto_fix_hardware_fingerprint(req.fingerprint, proxy_geo=proxy_geo)
    val = validate_hardware_fingerprint(fixed, has_proxy=bool(req.proxy_id))
    return {"success": True, "fingerprint": fixed, "validation": val}


@router.post("/sessions/{session_id}/close")
async def close_antidetect_session(session_id: str):
    res = await AntidetectService.close_session(session_id)
    if not res.get("success"):
        raise HTTPException(status_code=404, detail=res.get("message"))
    return res


@router.post("/close-all")
async def close_all_antidetect_sessions():
    return await AntidetectService.close_all_sessions()


@router.post("/tile")
async def tile_antidetect_sessions(monitor: str = "primary"):
    return await AntidetectService.tile_all_sessions(monitor=monitor)


@router.post("/sessions/{session_id}/save-profile")
async def save_session_as_profile(
    session_id: str,
    req: SaveProfileRequest,
    db: AsyncSession = Depends(get_db),
):
    if not req.profile_name or not req.profile_name.strip():
        raise HTTPException(status_code=400, detail="Vui lòng nhập tên hồ sơ")

    res = await AntidetectService.save_session_as_profile(
        session_id=session_id,
        profile_name=req.profile_name.strip(),
        db=db,
    )
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("message"))
    return res


# ==========================================
# MULTI-WINDOW SYNCHRONIZER ENDPOINTS
# ==========================================

@router.get("/sync/status")
async def get_sync_status():
    return {"success": True, **window_sync_service.status()}


@router.post("/sync/start")
async def start_window_sync(cfg: WindowSyncConfig):
    try:
        res = await window_sync_service.start(cfg)
        return {"success": True, **res}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sync/stop")
async def stop_window_sync():
    res = await window_sync_service.stop()
    return {"success": True, **res}


@router.post("/sync/broadcast-url")
async def sync_broadcast_url(req: BroadcastUrlRequest):
    try:
        count = await window_sync_service.broadcast_url(req.url)
        return {"success": True, "navigated": count}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sync/broadcast-reload")
async def sync_broadcast_reload():
    count = await window_sync_service.broadcast_reload()
    return {"success": True, "reloaded": count}


@router.get("/quick-presets")
async def get_quick_presets(db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(Proxy).where(Proxy.status != "DEAD"))
    proxies = res.scalars().all()

    url_presets = [
        {"name": "BrowserLeaks (WebGL / Canvas / Audio)", "url": "https://browserleaks.com/webgl"},
        {"name": "Iphey (Anti-detect & Trust Score)", "url": "https://iphey.com"},
        {"name": "CreepJS (Fingerprint Detector)", "url": "https://abrahamjuliot.github.io/creepjs/"},
        {"name": "Pixelscan (Hardware Fingerprint)", "url": "https://pixelscan.net"},
        {"name": "TikTok Web (Trang chủ)", "url": "https://www.tiktok.com"},
        {"name": "TikTok Login (Đăng nhập)", "url": "https://www.tiktok.com/login"},
        {"name": "Whoer IP Test", "url": "https://whoer.net"},
    ]

    proxy_list = [
        {
            "id": p.id,
            "name": p.name or f"Proxy #{p.id}",
            "host": p.host,
            "port": p.port,
            "protocol": p.protocol,
            "country_code": p.country_code or "VN",
            "status": p.status,
            "last_checked_ip": p.last_checked_ip,
            "tag": f"Proxy #{p.id} ({p.protocol}://{p.host}:{p.port}) - {p.last_checked_ip or 'Chưa test'}",
        }
        for p in proxies
    ]

    return {"url_presets": url_presets, "proxies": proxy_list}
