import asyncio
import json
import os
import random
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.automation.browser_factory import get_browser_provider
from app.automation.camoufox_adapter import cleanup_stale_profile_locks
from app.automation.cookie_manager import extract_and_save_cookies
from app.core.config import DATA_DIR, PROFILES_DIR
from app.core.logging import logger
from app.db.models.account import Account
from app.db.models.proxy import Proxy
from app.services.fingerprint_generator import (
    auto_fix_hardware_fingerprint,
    generate_hardware_fingerprint,
    validate_hardware_fingerprint,
)
from app.services.proxy_guard import ProxyGuard
from app.services.session_service import check_browser_context_ip, inject_ip_status_hud
from app.services.window_tiler import calculate_10_grid_bounds, get_screen_work_area

# Global dictionary tracking all currently opened Antidetect Browser sessions
ACTIVE_ANTIDETECT_SESSIONS: Dict[str, Dict[str, Any]] = {}

_PROFILE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{4,64}$")
_META_FILENAME = "_profile_meta.json"


def _antidetect_profiles_root() -> Path:
    root = (PROFILES_DIR / "antidetect").resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _resolve_saved_profile_dir(profile_id: str) -> Path:
    pid = (profile_id or "").strip()
    if not _PROFILE_ID_RE.match(pid):
        raise ValueError("Mã Profile không hợp lệ")
    root = _antidetect_profiles_root()
    target = (root / pid).resolve()
    if not target.is_relative_to(root) or target == root:
        raise ValueError("Đường dẫn Profile không hợp lệ")
    return target


def _write_profile_meta_sync(profile_dir: Path, meta: Dict[str, Any]) -> None:
    profile_dir.mkdir(parents=True, exist_ok=True)
    meta_path = profile_dir / _META_FILENAME
    tmp_path = profile_dir / f"{_META_FILENAME}.tmp"
    tmp_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, meta_path)


def _read_profile_meta_sync(profile_dir: Path) -> Dict[str, Any]:
    meta_path = profile_dir / _META_FILENAME
    if meta_path.exists():
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    # Auto-discover legacy persistent folder created before _profile_meta.json
    pid = profile_dir.name
    stat = profile_dir.stat()
    is_firefox = (profile_dir / "prefs.js").exists() or (profile_dir / "places.sqlite").exists()
    engine = "CAMOUFOX_CPP" if is_firefox else "PATCHRIGHT"
    return {
        "profile_id": pid,
        "name": f"Profile #{pid}",
        "engine": engine,
        "os_type": "windows",
        "proxy_id": None,
        "initial_url": "https://browserleaks.com/webgl",
        "notes": "Profile đã lưu trên ổ đĩa",
        "created_at": stat.st_ctime,
        "last_used_at": stat.st_mtime,
        "last_ip": "Chưa rõ",
        "last_country": "VN",
        "fingerprint": None,
    }


def _proxy_to_geo_dict(proxy: Optional[Proxy]) -> Optional[Dict[str, Any]]:
    if not proxy:
        return None
    return {
        "ip": proxy.last_checked_ip or "",
        "country_code": (proxy.country_code or "VN").upper(),
    }


class AntidetectService:
    """
    Manages standalone and persistent Antidetect Browser sessions with hybrid engine support
    (Patchright Chromium Stealth + Camoufox C++ Patched), coherent Bayesian hardware fingerprints,
    risk validation, dynamic proxy binding, and live window control.
    """

    @classmethod
    def get_active_sessions(cls) -> List[Dict[str, Any]]:
        """Returns clean serializable summary of all active antidetect browser sessions."""
        now = time.time()
        sessions = []
        for sid, sdata in list(ACTIVE_ANTIDETECT_SESSIONS.items()):
            fp = sdata.get("fingerprint", {})
            gpu_renderer = fp.get("webgl", {}).get("renderer", "NVIDIA RTX")
            screen = fp.get("screen", {})
            val = sdata.get("validation") or validate_hardware_fingerprint(
                fp,
                has_proxy=bool(sdata.get("proxy_id")),
            )
            sessions.append(
                {
                    "session_id": sid,
                    "label": sdata.get("label", f"Trình duyệt #{sid}"),
                    "engine": sdata.get("engine", "PATCHRIGHT"),
                    "opened_at": sdata.get("opened_at", now),
                    "uptime_seconds": int(now - sdata.get("opened_at", now)),
                    "initial_url": sdata.get("initial_url", ""),
                    "real_ip": sdata.get("real_ip", "Unknown"),
                    "country": sdata.get("country", "VN"),
                    "proxy_id": sdata.get("proxy_id"),
                    "is_disposable": sdata.get("is_disposable", True),
                    "debug_port": sdata.get("debug_port"),
                    "ws_endpoint": sdata.get("ws_endpoint", ""),
                    "risk_score": val.get("risk_score", 0),
                    "validation": val,
                    "fingerprint": {
                        "os": fp.get("os", "windows"),
                        "user_agent": fp.get("userAgent", ""),
                        "timezone": fp.get("timezone", "Asia/Ho_Chi_Minh"),
                        "gpu": gpu_renderer,
                        "screen": f"{screen.get('width', 1920)}x{screen.get('height', 1080)}",
                        "cpu_cores": fp.get("hardwareConcurrency", 8),
                        "ram_gb": fp.get("deviceMemory", 8),
                        "canvas_seed": fp.get("canvasNoiseSeed"),
                        "audio_seed": fp.get("audioNoiseSeed"),
                        "webgl_seed": fp.get("webgl", {}).get("noiseSeed"),
                        "client_rects_seed": fp.get("clientRectsNoiseSeed"),
                        "mac_address": fp.get("macAddress", ""),
                    },
                }
            )
        return sessions

    @classmethod
    def list_saved_profiles(cls) -> List[Dict[str, Any]]:
        """List all persistent Antidetect browser profiles stored under PROFILES_DIR/antidetect."""
        root = _antidetect_profiles_root()
        profiles: List[Dict[str, Any]] = []
        for entry in root.iterdir():
            if not entry.is_dir() or not _PROFILE_ID_RE.match(entry.name):
                continue
            meta = _read_profile_meta_sync(entry)
            pid = entry.name
            fp = meta.get("fingerprint") or {}
            gpu = (fp.get("webgl") or {}).get("renderer", "Tự động theo máy") if isinstance(fp, dict) else "Tự động theo máy"
            val = validate_hardware_fingerprint(fp, has_proxy=bool(meta.get("proxy_id"))) if isinstance(fp, dict) and fp else {"risk_score": 0, "status": "clean", "issues": []}
            active = ACTIVE_ANTIDETECT_SESSIONS.get(pid)
            profiles.append(
                {
                    "profile_id": pid,
                    "name": meta.get("name") or f"Profile #{pid}",
                    "engine": meta.get("engine") or "PATCHRIGHT",
                    "os_type": meta.get("os_type") or (fp.get("os") if isinstance(fp, dict) else None) or "windows",
                    "proxy_id": meta.get("proxy_id"),
                    "initial_url": meta.get("initial_url") or "https://browserleaks.com/webgl",
                    "notes": meta.get("notes") or "",
                    "created_at": meta.get("created_at") or entry.stat().st_ctime,
                    "last_used_at": meta.get("last_used_at") or entry.stat().st_mtime,
                    "last_ip": active.get("real_ip") if active else (meta.get("last_ip") or "Chưa rõ"),
                    "last_country": active.get("country") if active else (meta.get("last_country") or "VN"),
                    "is_running": active is not None,
                    "risk_score": val.get("risk_score", 0),
                    "gpu": gpu,
                    "has_fingerprint": bool(fp),
                }
            )
        profiles.sort(key=lambda x: (1 if x["is_running"] else 0, float(x["last_used_at"] or 0)), reverse=True)
        return profiles

    @classmethod
    async def update_saved_profile(
        cls,
        profile_id: str,
        name: Optional[str] = None,
        proxy_id: Optional[int] = None,
        clear_proxy: bool = False,
        initial_url: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> Dict[str, Any]:
        profile_dir = _resolve_saved_profile_dir(profile_id)
        if not profile_dir.exists():
            raise FileNotFoundError(f"Không tìm thấy Profile #{profile_id}")
        meta = await asyncio.to_thread(_read_profile_meta_sync, profile_dir)
        if name is not None and name.strip():
            meta["name"] = name.strip()
        if clear_proxy:
            meta["proxy_id"] = None
        elif proxy_id is not None:
            meta["proxy_id"] = proxy_id
        if initial_url is not None and initial_url.strip():
            meta["initial_url"] = initial_url.strip()
        if notes is not None:
            meta["notes"] = notes.strip()
        await asyncio.to_thread(_write_profile_meta_sync, profile_dir, meta)
        if profile_id in ACTIVE_ANTIDETECT_SESSIONS and name and name.strip():
            ACTIVE_ANTIDETECT_SESSIONS[profile_id]["label"] = name.strip()
        return {"success": True, "profile_id": profile_id, "name": meta["name"], "proxy_id": meta.get("proxy_id")}

    @classmethod
    async def delete_saved_profile(cls, profile_id: str) -> Dict[str, Any]:
        profile_dir = _resolve_saved_profile_dir(profile_id)
        if not profile_dir.exists():
            raise FileNotFoundError(f"Không tìm thấy Profile #{profile_id}")
        if profile_id in ACTIVE_ANTIDETECT_SESSIONS:
            await cls.close_session(profile_id)
            await asyncio.sleep(0.8)
        root = _antidetect_profiles_root()
        if profile_dir.resolve().is_relative_to(root):
            await asyncio.to_thread(shutil.rmtree, profile_dir, True)
        return {"success": True, "message": f"Đã xóa vĩnh viễn Profile #{profile_id}"}

    @classmethod
    async def launch_saved_profile(
        cls,
        profile_id: str,
        proxy: Optional[Proxy] = None,
        override_proxy: bool = False,
        initial_url: Optional[str] = None,
        auto_tile: bool = True,
        headless: bool = False,
        auto_match_proxy_geo: bool = True,
    ) -> Dict[str, Any]:
        profile_dir = _resolve_saved_profile_dir(profile_id)
        if not profile_dir.exists():
            raise FileNotFoundError(f"Không tìm thấy Profile #{profile_id}")
        if profile_id in ACTIVE_ANTIDETECT_SESSIONS:
            raise RuntimeError(f"Profile #{profile_id} đang được mở trên màn hình rồi")
        meta = await asyncio.to_thread(_read_profile_meta_sync, profile_dir)
        saved_fp = meta.get("fingerprint") if isinstance(meta.get("fingerprint"), dict) else None
        return await cls.launch_new_browser(
            initial_url=initial_url or meta.get("initial_url") or "https://browserleaks.com/webgl",
            proxy=proxy,
            is_disposable=False,
            custom_name=meta.get("name") or f"Profile #{profile_id}",
            auto_tile=auto_tile,
            headless=headless,
            engine=meta.get("engine") or "PATCHRIGHT",
            os_type=meta.get("os_type") or "windows",
            fingerprint_override=saved_fp,
            auto_match_proxy_geo=auto_match_proxy_geo,
            profile_id=profile_id,
        )

    @classmethod
    async def launch_new_browser(
        cls,
        initial_url: str = "https://browserleaks.com/webgl",
        proxy: Optional[Proxy] = None,
        is_disposable: bool = True,
        custom_name: Optional[str] = None,
        window_bounds: Optional[Dict[str, int]] = None,
        auto_tile: bool = True,
        headless: bool = False,
        engine: str = "PATCHRIGHT",
        os_type: str = "windows",
        fingerprint_override: Optional[Dict[str, Any]] = None,
        auto_match_proxy_geo: bool = True,
        profile_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Create and launch a clean isolated browser session with coherent deep fingerprint,
        proxy kill-switch verification, and optional C++ Camoufox or Chromium Patchright core.
        """
        session_id = profile_id.strip() if profile_id and profile_id.strip() else uuid.uuid4().hex[:8]
        if profile_id:
            _resolve_saved_profile_dir(session_id)
            if session_id in ACTIVE_ANTIDETECT_SESSIONS:
                raise RuntimeError(f"Profile #{session_id} đang mở rồi")
        label = custom_name.strip() if custom_name and custom_name.strip() else f"Browser #{session_id}"
        norm_engine = "CAMOUFOX_CPP" if str(engine or "").upper() == "CAMOUFOX_CPP" else "PATCHRIGHT"
        norm_os = os_type.lower() if os_type and os_type.lower() in ("windows", "macos", "linux") else "windows"

        # 1. Validate Initial URL upfront (chỉ http/https công khai hoặc about:blank, chống SSRF trước khi mở process)
        clean_url = initial_url.strip() if initial_url and initial_url.strip() else "https://browserleaks.com/webgl"
        if clean_url != "about:blank" and not clean_url.startswith("http://") and not clean_url.startswith("https://"):
            clean_url = f"https://{clean_url}"
        if clean_url != "about:blank":
            from app.core.security import validate_outbound_url
            clean_url = validate_outbound_url(clean_url, allow_private=False)

        # 2. Allocate unique Remote Debugging Port (CDP) avoiding any collision
        used_ports = {s["debug_port"] for s in ACTIVE_ANTIDETECT_SESSIONS.values() if s.get("debug_port")}
        debug_port = 12000 + random.randint(100, 9900)
        while debug_port in used_ports:
            debug_port = 12000 + random.randint(100, 9900)

        # 2. Proxy Preflight Check (Kill Switch before spawning browser)
        proxy_geo = _proxy_to_geo_dict(proxy)
        if proxy:
            guard_res = await ProxyGuard.preflight_proxy_guard(proxy)
            if guard_res.get("ip"):
                proxy_geo = {
                    "ip": guard_res["ip"],
                    "country_code": guard_res.get("country_code") or (proxy.country_code or "VN"),
                }

        # 3. Generate or validate coherent deep hardware fingerprint
        if fingerprint_override:
            fp = dict(fingerprint_override)
            if auto_match_proxy_geo and proxy_geo:
                fp = auto_fix_hardware_fingerprint(fp, proxy_geo=proxy_geo)
        else:
            fp = generate_hardware_fingerprint(
                os_type=norm_os,  # type: ignore[arg-type]
                engine=norm_engine,
                proxy_geo=proxy_geo if auto_match_proxy_geo else None,
            )
        fp["debug_port"] = debug_port
        validation = validate_hardware_fingerprint(fp, has_proxy=bool(proxy))
        if auto_match_proxy_geo and validation["risk_score"] > 0:
            fp = auto_fix_hardware_fingerprint(fp, proxy_geo=proxy_geo)
            fp["debug_port"] = debug_port
            validation = validate_hardware_fingerprint(fp, has_proxy=bool(proxy))

        # 4. Setup Profile Directory cleanly inside DATA_DIR / PROFILES_DIR
        if is_disposable:
            profile_dir = (DATA_DIR / "temp_browsers" / session_id).resolve()
        else:
            profile_dir = (PROFILES_DIR / "antidetect" / session_id).resolve()
        profile_dir.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(cleanup_stale_profile_locks, profile_dir)

        # 5. Window positioning
        if window_bounds is None:
            active_count = len(ACTIVE_ANTIDETECT_SESSIONS)
            if auto_tile and active_count > 0:
                grid = calculate_10_grid_bounds(index=active_count % 10, monitor="primary")
                window_bounds = grid
            else:
                left, top, screen_w, screen_h = get_screen_work_area(monitor="primary")
                window_bounds = {"x": left, "y": top, "width": screen_w, "height": screen_h, "maximize": True}

        # 6. Launch Browser Context via Hybrid Factory
        provider = get_browser_provider(norm_engine)
        context = await provider.launch_custom(
            profile_path=profile_dir,
            fingerprint=fp,
            proxy=proxy,
            headless=headless,
            window_bounds=window_bounds,
            debug_port=debug_port,
            session_label=label,
        )

        try:
            # 7. Check real network exit IP
            ip_info = await check_browser_context_ip(context, proxy)
            real_ip = ip_info.get("ip", "Unknown")
            country = ip_info.get("country", "VN")
            logger.info(f"Antidetect [{label}] ({norm_engine}) - IP thực tế: {real_ip} ({country}) | Risk={validation['risk_score']}")

            # 8. Setup window close event handler
            def on_browser_close():
                logger.info(f"Cửa sổ Antidetect [{label}] (#{session_id}) đã đóng.")
                ACTIVE_ANTIDETECT_SESSIONS.pop(session_id, None)

                async def _cleanup_all():
                    try:
                        from app.services.sync_service import window_sync_service
                        await window_sync_service.on_session_closed(session_id)
                    except Exception:
                        pass
                    try:
                        await provider.close_context()
                    except Exception:
                        pass
                    if is_disposable:
                        await asyncio.sleep(2.0)
                        try:
                            temp_root = (DATA_DIR / "temp_browsers").resolve()
                            if profile_dir.resolve().is_relative_to(temp_root):
                                await asyncio.to_thread(shutil.rmtree, profile_dir, True)
                                logger.info(f"Đã dọn sạch thư mục tạm của phiên Antidetect #{session_id}")
                        except Exception as ex:
                            logger.warning(f"Lỗi dọn profile tạm #{session_id}: {ex}")

                from app.core.async_utils import spawn_background_task
                spawn_background_task(_cleanup_all(), name=f"antidetect_cleanup_{session_id}")

            context.on("close", lambda: on_browser_close())

            # 9. Navigate to Initial URL
            page = context.pages[0] if context.pages else await context.new_page()
            try:
                if clean_url != "about:blank":
                    await page.goto(clean_url, timeout=45000, wait_until="domcontentloaded")
            except Exception as e:
                logger.warning(f"Không thể mở trang {clean_url} cho {label}: {e}")

            # 10. Inject Window Title & Floating IP HUD
            proxy_label = f"Proxy #{proxy.id}" if proxy else "Direct Mạng Gốc"
            try:
                await page.evaluate("(t) => { document.title = t; }", f"[{real_ip}] {label} - Antidetect")
            except Exception:
                pass
            if clean_url != "about:blank":
                await inject_ip_status_hud(page, real_ip, country, proxy_label)
        except Exception:
            try:
                await provider.close_context()
            except Exception:
                pass
            if is_disposable and profile_dir.exists():
                temp_root = (DATA_DIR / "temp_browsers").resolve()
                if profile_dir.resolve().is_relative_to(temp_root):
                    await asyncio.to_thread(shutil.rmtree, profile_dir, True)
            raise

        ws_endpoint = getattr(provider, "ws_endpoint", "") or ""
        actual_port = getattr(provider, "debug_port", None)
        session_record = {
            "session_id": session_id,
            "label": label,
            "engine": norm_engine,
            "provider": provider,
            "context": context,
            "fingerprint": fp,
            "validation": validation,
            "initial_url": clean_url,
            "profile_dir": profile_dir,
            "is_disposable": is_disposable,
            "opened_at": time.time(),
            "proxy_id": proxy.id if proxy else None,
            "real_ip": real_ip,
            "country": country,
            "debug_port": actual_port,
            "ws_endpoint": ws_endpoint,
            "window_bounds": window_bounds,
        }
        ACTIVE_ANTIDETECT_SESSIONS[session_id] = session_record

        # Persist metadata for reusable non-disposable profiles
        if not is_disposable:
            try:
                existing_meta = await asyncio.to_thread(_read_profile_meta_sync, profile_dir)
                now_ts = time.time()
                meta_to_save = {
                    "profile_id": session_id,
                    "name": label,
                    "engine": norm_engine,
                    "os_type": norm_os,
                    "proxy_id": proxy.id if proxy else None,
                    "initial_url": clean_url,
                    "notes": existing_meta.get("notes") or "",
                    "created_at": existing_meta.get("created_at") or now_ts,
                    "last_used_at": now_ts,
                    "last_ip": real_ip,
                    "last_country": country,
                    "fingerprint": fp,
                }
                await asyncio.to_thread(_write_profile_meta_sync, profile_dir, meta_to_save)
            except Exception as meta_err:
                logger.warning(f"Không thể lưu metadata cho Profile #{session_id}: {meta_err}")

        return {
            "success": True,
            "session_id": session_id,
            "label": label,
            "engine": norm_engine,
            "debug_port": actual_port,
            "ws_endpoint": ws_endpoint,
            "real_ip": real_ip,
            "country": country,
            "initial_url": clean_url,
            "is_disposable": is_disposable,
            "risk_score": validation["risk_score"],
            "validation": validation,
            "fingerprint": fp,
        }

    @classmethod
    async def close_session(cls, session_id: str) -> Dict[str, Any]:
        session = ACTIVE_ANTIDETECT_SESSIONS.pop(session_id, None)
        if not session:
            return {"success": False, "message": f"Không tìm thấy phiên {session_id} đang mở"}

        try:
            from app.services.sync_service import window_sync_service
            await window_sync_service.on_session_closed(session_id)
        except Exception:
            pass

        provider = session.get("provider")
        if provider:
            try:
                await provider.close_context()
            except Exception as e:
                logger.warning(f"Lỗi khi đóng provider phiên #{session_id}: {e}")

        profile_dir: Optional[Path] = session.get("profile_dir")
        if session.get("is_disposable") and profile_dir and profile_dir.exists():
            await asyncio.sleep(1.0)
            try:
                temp_root = (DATA_DIR / "temp_browsers").resolve()
                if profile_dir.resolve().is_relative_to(temp_root):
                    await asyncio.to_thread(shutil.rmtree, profile_dir, True)
            except Exception as e:
                logger.warning(f"Lỗi xóa profile tạm #{session_id}: {e}")

        return {"success": True, "message": f"Đã đóng thành công trình duyệt #{session_id}"}

    @classmethod
    async def close_all_sessions(cls) -> Dict[str, Any]:
        sids = list(ACTIVE_ANTIDETECT_SESSIONS.keys())
        closed_count = 0
        for sid in sids:
            try:
                await cls.close_session(sid)
                closed_count += 1
            except Exception as e:
                logger.warning(f"Lỗi đóng phiên #{sid}: {e}")
        return {"success": True, "closed_count": closed_count}

    @classmethod
    async def tile_all_sessions(cls, monitor: str = "primary") -> Dict[str, Any]:
        sessions = list(ACTIVE_ANTIDETECT_SESSIONS.values())
        if not sessions:
            return {"success": False, "message": "Không có trình duyệt nào đang mở"}

        count = len(sessions)
        for i, sdata in enumerate(sessions):
            context = sdata.get("context")
            if not context:
                continue
            bounds = calculate_10_grid_bounds(index=i % 10, monitor=monitor)
            try:
                page = context.pages[0] if context.pages else None
                if page and sdata.get("engine", "PATCHRIGHT") == "PATCHRIGHT":
                    cdp = await context.new_cdp_session(page)
                    win_info = await cdp.send("Browser.getWindowForTarget")
                    if win_info and "windowId" in win_info:
                        await cdp.send(
                            "Browser.setWindowBounds",
                            {
                                "windowId": win_info["windowId"],
                                "bounds": {
                                    "left": bounds["x"],
                                    "top": bounds["y"],
                                    "width": bounds["width"],
                                    "height": bounds["height"],
                                    "windowState": "normal",
                                },
                            },
                        )
            except Exception as e:
                logger.warning(f"Lỗi chia grid cho phiên #{sdata.get('session_id')}: {e}")

        return {"success": True, "message": f"Đã sắp xếp {count} cửa sổ trình duyệt"}

    @classmethod
    async def save_session_as_profile(
        cls,
        session_id: str,
        profile_name: str,
        db: AsyncSession,
    ) -> Dict[str, Any]:
        session = ACTIVE_ANTIDETECT_SESSIONS.get(session_id)
        if not session:
            return {"success": False, "message": f"Không tìm thấy phiên {session_id} đang mở"}

        context = session.get("context")
        fp = session.get("fingerprint", {})
        proxy_id = session.get("proxy_id")
        engine = session.get("engine", "PATCHRIGHT")
        src_profile_dir: Path = session.get("profile_dir")

        credentials_encrypted = None
        has_cookies = False
        if context:
            try:
                credentials_encrypted = await extract_and_save_cookies(context, None)
                if credentials_encrypted:
                    has_cookies = True
            except Exception as e:
                logger.warning(f"Lỗi trích xuất cookie từ phiên #{session_id}: {e}")

        max_slot_res = await db.execute(
            select(func.max(Account.slot_number)).where(Account.is_archived == False)  # noqa: E712
        )
        next_slot = (max_slot_res.scalar() or 0) + 1

        account = Account(
            username=profile_name.strip() if profile_name else f"Profile_{session_id}",
            display_name=profile_name.strip() if profile_name else f"Hồ sơ {session_id}",
            status="ACTIVE",
            cookie_status="VALID" if has_cookies else "EMPTY",
            browser_engine=engine,
            profile_dir_path="pending",
            fingerprint_config_json=json.dumps(fp, ensure_ascii=False),
            proxy_id=proxy_id,
            slot_number=next_slot,
            notes=f"Được lưu từ phiên Antidetect ({engine}) #{session_id} lúc {time.strftime('%Y-%m-%d %H:%M:%S')}",
        )
        if credentials_encrypted:
            account.credentials_encrypted = credentials_encrypted

        db.add(account)
        await db.commit()
        await db.refresh(account)

        dest_profile_dir = (PROFILES_DIR / f"acc_{account.id}").resolve()
        dest_profile_dir.mkdir(parents=True, exist_ok=True)
        engine_subdir = "camoufox" if engine == "CAMOUFOX_CPP" else "chromium"
        dest_browser_dir = dest_profile_dir / engine_subdir

        if src_profile_dir and src_profile_dir.exists():
            try:
                await asyncio.to_thread(shutil.copytree, src_profile_dir, dest_browser_dir, dirs_exist_ok=True)
            except Exception as e:
                logger.warning(f"Lỗi sao chép profile sang thư mục vĩnh viễn: {e}")

        account.profile_dir_path = str(dest_profile_dir)
        await db.commit()
        await db.refresh(account)
        session["is_disposable"] = False

        return {
            "success": True,
            "message": f"Đã lưu thành công thành Hồ sơ #{account.id} ({account.username})",
            "account_id": account.id,
            "username": account.username,
            "browser_engine": engine,
        }
