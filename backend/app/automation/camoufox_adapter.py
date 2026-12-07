"""
Process Cleanup Helpers + Camoufox (C++ Patched Firefox) Hybrid Antidetect Engine Adapter.
Retains all legacy lock/zombie process cleanup helpers and exposes `CamoufoxCppAdapter`
for C++-level fingerprint spoofing alongside `PatchrightAdapter`.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import psutil
from playwright.async_api import BrowserContext, Playwright, async_playwright

from app.automation.browser_provider import BrowserProvider
from app.automation.proxy_bridge import LocalHttpBridge, LocalSocks5Bridge
from app.core.config import PROFILES_DIR
from app.core.logging import logger
from app.core.security import decrypt_data
from app.db.models.account import Account
from app.db.models.proxy import Proxy
from app.services.fingerprint_generator import (
    build_proxy_geo_dict,
    upgrade_fingerprint_preserve_identity,
)


def __getattr__(name: str):
    if name == "CamoufoxAdapter":
        from app.automation.patchright_adapter import PatchrightAdapter
        return PatchrightAdapter
    raise AttributeError(f"module {__name__} has no attribute {name}")


class CamoufoxCppAdapter(BrowserProvider):
    """
    C++-patched Firefox Antidetect Engine (`camoufox`) with persistent user_data_dir,
    OS/Screen/Locale/Timezone/WebRTC spoofing, CPU core pinning, and humanized input.
    """

    def __init__(self):
        self._playwright: Optional[Playwright] = None
        self._context: Optional[BrowserContext] = None
        self._proxy_bridge: Optional[Any] = None
        self.debug_port: Optional[int] = None
        self.ws_endpoint: str = ""

    async def launch_context(
        self,
        account: Account,
        proxy: Optional[Proxy] = None,
        headless: bool = False,
        window_bounds: Optional[Dict[str, int]] = None,
    ) -> BrowserContext:
        profile_path = Path(account.profile_dir_path).resolve() / "camoufox"
        fp: Dict[str, Any] = {}
        if account.fingerprint_config_json:
            try:
                fp = json.loads(account.fingerprint_config_json)
            except Exception:
                pass

        fp, changed = upgrade_fingerprint_preserve_identity(
            fp,
            account_id=account.id or 0,
            engine="CAMOUFOX_CPP",
            proxy_geo=build_proxy_geo_dict(proxy),
        )
        if changed and account.id:
            try:
                account.fingerprint_config_json = json.dumps(fp, ensure_ascii=False)
            except Exception:
                pass

        return await self.launch_custom(
            profile_path=profile_path,
            fingerprint=fp,
            proxy=proxy,
            headless=headless,
            window_bounds=window_bounds,
            session_label=f"Acc #{account.id}",
        )

    async def launch_custom(
        self,
        profile_path: Path,
        fingerprint: Optional[Dict[str, Any]] = None,
        proxy: Optional[Proxy] = None,
        headless: bool = False,
        window_bounds: Optional[Dict[str, int]] = None,
        debug_port: Optional[int] = None,
        session_label: str = "Camoufox",
    ) -> BrowserContext:
        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

        from camoufox.utils import launch_options as camoufox_launch_options
        from camoufox.fingerprints import Screen as CamoufoxScreen, generate_fingerprint as gen_camoufox_fp

        profile_path.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(cleanup_stale_profile_locks, profile_path)
        fp = fingerprint or {}
        os_type = str(fp.get("os") or "windows").lower()
        if os_type not in ("windows", "macos", "linux"):
            os_type = "windows"

        screen_cfg = fp.get("screen") or {}
        sw = int(screen_cfg.get("width") or 1920)
        sh = int(screen_cfg.get("height") or 1080)
        cam_screen = CamoufoxScreen(min_width=sw, max_width=sw, min_height=sh, max_height=sh)

        # Persist fixed Camoufox C++ fingerprint per profile so device identity never rotates across launches
        cam_fp_file = profile_path / ".camoufox_fingerprint.json"
        persisted_cam_fp: Optional[Dict[str, Any]] = None
        if cam_fp_file.exists():
            try:
                loaded = json.loads(cam_fp_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and loaded:
                    persisted_cam_fp = loaded
            except Exception:
                persisted_cam_fp = None
        if persisted_cam_fp is None:
            try:
                persisted_cam_fp = await asyncio.to_thread(gen_camoufox_fp, screen=cam_screen, os=os_type)
                if isinstance(persisted_cam_fp, dict):
                    cam_fp_file.write_text(json.dumps(persisted_cam_fp, ensure_ascii=False), encoding="utf-8")
            except Exception:
                persisted_cam_fp = None

        proxy_dict = None
        try:
            if proxy:
                password = decrypt_data(proxy.password_encrypted) if proxy.password_encrypted else ""
                proto = (proxy.protocol or "HTTP").upper()
                if proto in ["SOCKS", "SOCKS5"] and (proxy.username or password):
                    self._proxy_bridge = LocalSocks5Bridge(
                        remote_host=proxy.host,
                        remote_port=proxy.port,
                        username=proxy.username,
                        password=password,
                    )
                    local_port = await self._proxy_bridge.start()
                    proxy_dict = {"server": f"socks5://127.0.0.1:{local_port}"}
                elif proto in ["HTTP", "HTTPS"] and (proxy.username or password):
                    self._proxy_bridge = LocalHttpBridge(
                        remote_host=proxy.host,
                        remote_port=proxy.port,
                        username=proxy.username,
                        password=password,
                    )
                    local_port = await self._proxy_bridge.start()
                    proxy_dict = {"server": f"http://127.0.0.1:{local_port}"}
                else:
                    proxy_dict = {"server": f"{proto.lower()}://{proxy.host}:{proxy.port}"}

            self._playwright = await async_playwright().start()

            # Camoufox native C++ config (timezone + geolocation; never use invalid intl.timezone.override)
            cam_config: Dict[str, Any] = {}
            if fp.get("timezone"):
                cam_config["timezone"] = str(fp["timezone"])
            geo = fp.get("geolocation") or {}
            if isinstance(geo, dict) and geo.get("latitude") is not None and geo.get("longitude") is not None:
                cam_config["geolocation:latitude"] = float(geo["latitude"])
                cam_config["geolocation:longitude"] = float(geo["longitude"])
                cam_config["geolocation:accuracy"] = float(geo.get("accuracy") or 35.0)

            rtc_cfg = fp.get("webrtc") or {}
            # Chặn WebRTC mặc định (chỉ tắt khi mode == "real" tường minh) để chống lộ IP thật
            block_rtc = str(rtc_cfg.get("mode") or "altered").lower() != "real"

            logger.info(
                f"Khởi chạy Camoufox C++ Patched Engine cho {session_label} "
                f"(OS={os_type}, Headless={headless}, block_webrtc={block_rtc})"
            )
            cam_kwargs: Dict[str, Any] = {
                "os": os_type,
                "screen": cam_screen,
                "locale": str(fp.get("locale") or "vi-VN"),
                "block_webrtc": block_rtc,
                "canvas_noise": False,
                "pin_cpu_cores": True,
                "humanize": True,
                "proxy": proxy_dict,
                "headless": headless,
                "config": cam_config or None,
                "i_know_what_im_doing": True,
            }
            if persisted_cam_fp:
                cam_kwargs["fingerprint"] = persisted_cam_fp

            opts = await asyncio.to_thread(camoufox_launch_options, **cam_kwargs)
            ctx = await self._playwright.firefox.launch_persistent_context(
                user_data_dir=str(profile_path),
                **opts,
            )
            assert isinstance(ctx, BrowserContext)
            self._context = ctx
            return self._context
        except Exception:
            await self.close_context()
            raise

    async def close_context(self) -> None:
        if self._context:
            try:
                await self._context.close()
            except Exception as e:
                logger.warning(f"Lỗi khi đóng Camoufox context: {e}")
            finally:
                self._context = None
        if self._playwright:
            try:
                await self._playwright.stop()
            except Exception as e:
                logger.warning(f"Lỗi khi dừng Playwright (Camoufox): {e}")
            finally:
                self._playwright = None
        if self._proxy_bridge:
            try:
                await self._proxy_bridge.stop()
            except Exception as e:
                logger.warning(f"Lỗi khi đóng proxy bridge Camoufox: {e}")
            finally:
                self._proxy_bridge = None

    async def get_cookies(self) -> List[Dict[str, Any]]:
        if not self._context:
            return []
        return await self._context.cookies()

    async def inject_cookies(self, cookies: List[Dict[str, Any]]) -> None:
        if self._context and cookies:
            await self._context.add_cookies(cookies)


def kill_processes_using_profile(profile_dir: Path):
    """
    Finds and terminates any running or zombie browser processes (Chromium/Chrome or Firefox/Camoufox)
    holding or referencing this specific profile directory, including their entire child process tree.
    """
    target_path = str(profile_dir.resolve()).lower().replace("\\", "/")
    target_name = profile_dir.name.lower()
    path_boundary_re = re.compile(rf"(?:{re.escape(target_path)}|profiles/{re.escape(target_name)})(?:/|\"|\'|\s|$)")

    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if any(b in name for b in ["chrome", "chromium", "patchright", "camoufox", "firefox"]):
                cmdline_norm = " ".join(proc.info.get("cmdline") or []).lower().replace("\\", "/")
                if path_boundary_re.search(cmdline_norm):
                    logger.warning(f"Phát hiện tiến trình {name} (PID: {proc.pid}) đang giữ profile {target_name}. Đang hủy...")
                    try:
                        p = psutil.Process(proc.pid)
                        for child in p.children(recursive=True):
                            try:
                                child.kill()
                            except Exception:
                                pass
                        p.kill()
                        try:
                            p.wait(timeout=1.5)
                        except Exception:
                            pass
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass


def cleanup_stale_profile_locks(profile_dir: Path):
    """Cleans up orphaned lock files left behind by crashes or ungraceful exits."""
    kill_processes_using_profile(profile_dir)

    import time

    lock_names = [
        "parent.lock",
        "lock",
        ".parentlock",
        "SingletonLock",
        "SingletonCookie",
        "SingletonSocket",
        "DevToolsActivePort",
    ]
    for lock_name in lock_names:
        lock_file = profile_dir / lock_name
        if lock_file.exists():
            for _ in range(3):
                try:
                    lock_file.unlink()
                    logger.info(f"Đã dọn dẹp file khóa mồ côi {lock_name} tại {profile_dir.name}")
                    break
                except PermissionError:
                    time.sleep(0.2)
                except Exception as e:
                    logger.warning(f"Không thể xóa file khóa {lock_name} tại {profile_dir.name}: {e}")
                    break

    pref_files = [
        profile_dir / "Default" / "Preferences",
        profile_dir / "Preferences",
        profile_dir / "chromium" / "Default" / "Preferences",
        profile_dir / "chromium" / "Preferences",
    ]
    for pf in pref_files:
        if pf.exists():
            try:
                content = pf.read_text(encoding="utf-8", errors="ignore")
                changed = False
                if '"Crashed"' in content:
                    content = content.replace('"Crashed"', '"Normal"')
                    changed = True
                if '"exited_cleanly":false' in content:
                    content = content.replace('"exited_cleanly":false', '"exited_cleanly":true')
                    changed = True
                if '"exited_cleanly": false' in content:
                    content = content.replace('"exited_cleanly": false', '"exited_cleanly": true')
                    changed = True
                if changed:
                    pf.write_text(content, encoding="utf-8")
                    logger.info(f"Đã reset exit_type thành Normal trong {pf.name}")
            except Exception:
                pass


def force_cleanup_all_camoufox() -> int:
    """
    Kills zombie/stranded automation browser processes on Windows strictly scoped to PROFILES_DIR/temp_browsers
    and purges lock files.
    """
    killed_procs = 0
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            name = (proc.info.get("name") or "").lower()
            cmdline = " ".join(proc.info.get("cmdline") or []).lower()

            if "node" in name and "patchright" in cmdline:
                try:
                    proc.kill()
                    killed_procs += 1
                except Exception:
                    pass
                continue

            if any(b in name for b in ["chrome", "chromium", "camoufox", "firefox"]):
                cmdline_norm = cmdline.replace("\\", "/")
                profiles_root_norm = str(PROFILES_DIR.resolve()).lower().replace("\\", "/")
                is_automation = (
                    profiles_root_norm in cmdline_norm
                    or "job-tiktok/data/profiles" in cmdline_norm
                    or "job-tiktok/data/temp_browsers" in cmdline_norm
                    or "camoufox" in name
                )
                if is_automation:
                    try:
                        p = psutil.Process(proc.pid)
                        for child in p.children(recursive=True):
                            try:
                                child.kill()
                            except Exception:
                                pass
                        p.kill()
                        killed_procs += 1
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    cleaned = 0
    if PROFILES_DIR.exists():
        for prof in PROFILES_DIR.glob("acc_*"):
            if prof.is_dir():
                for t_dir in [prof, prof / "chromium", prof / "camoufox"]:
                    if t_dir.exists():
                        for lock_name in ["parent.lock", "lock", ".parentlock", "SingletonLock", "SingletonCookie", "SingletonSocket", "DevToolsActivePort"]:
                            lock_file = t_dir / lock_name
                            if lock_file.exists():
                                try:
                                    lock_file.unlink()
                                    cleaned += 1
                                except Exception:
                                    pass
    logger.info(f"Đã dọn dẹp tiến trình trình duyệt: {killed_procs} tiến trình bị hủy, {cleaned} file khóa đã xóa.")
    return cleaned
