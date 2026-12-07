import sys
import json
import socket
import asyncio
from typing import List, Dict, Any, Optional
from pathlib import Path
import httpx
from patchright.async_api import async_playwright, BrowserContext, Page, Playwright

from app.db.models.account import Account
from app.db.models.proxy import Proxy
from app.automation.browser_provider import BrowserProvider
from app.automation.proxy_bridge import LocalSocks5Bridge, LocalHttpBridge
from app.automation.stealth.cdp_fingerprint import (
    build_cdp_fingerprint_script,
    build_cdp_user_agent_metadata,
)
from app.automation.camoufox_adapter import cleanup_stale_profile_locks
from app.core.async_utils import spawn_background_task
from app.core.security import decrypt_data
from app.core.logging import logger
from app.services.fingerprint_generator import (
    build_proxy_geo_dict,
    upgrade_fingerprint_preserve_identity,
)


def _patch_chromium_preferences(profile_path: Path, fp: Dict[str, Any]) -> None:
    """Pre-configure Chromium Default/Preferences for clean language, WebRTC, and exit state."""
    default_dir = profile_path / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    pref_path = default_dir / "Preferences"
    prefs: Dict[str, Any] = {}
    if pref_path.exists():
        try:
            prefs = json.loads(pref_path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            prefs = {}
    prefs.setdefault("profile", {})["exit_type"] = "Normal"
    prefs.setdefault("profile", {})["exited_cleanly"] = True
    langs = fp.get("languages") or [fp.get("locale") or "vi-VN"]
    prefs.setdefault("intl", {})["accept_languages"] = ",".join(str(x) for x in langs if x)
    webrtc_cfg = fp.get("webrtc") or {}
    if webrtc_cfg.get("block_leak", True):
        prefs.setdefault("webrtc", {})["ip_handling_policy"] = "disable_non_proxied_udp"
    prefs.setdefault("credentials_enable_service", False)
    prefs.setdefault("translate", {})["enabled"] = False
    try:
        pref_path.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


class PatchrightAdapter(BrowserProvider):
    """
    Patchright Antidetect Engine (Chromium Primary + Deep CDP Overrides + Worker Target Sync).
    Patched Playwright driver that masks navigator.webdriver, removes CDP Runtime.enable leaks,
    applies CDP Client Hints / Timezone / Geolocation overrides (including Dedicated/Shared Workers),
    and injects Hardware Fingerprint Shield.
    """

    def __init__(self):
        self._playwright: Optional[Playwright] = None
        self._context: Optional[BrowserContext] = None
        self._proxy_bridge: Optional[Any] = None
        self._cdp_sessions: List[Any] = []
        self.debug_port: Optional[int] = None
        self.ws_endpoint: str = ""

    async def launch_context(
        self,
        account: Account,
        proxy: Optional[Proxy] = None,
        headless: bool = False,
        window_bounds: Optional[Dict[str, int]] = None,
    ) -> BrowserContext:
        profile_path = Path(account.profile_dir_path).resolve() / "chromium"
        fp: Dict[str, Any] = {}
        if account.fingerprint_config_json:
            try:
                fp = json.loads(account.fingerprint_config_json)
            except Exception:
                pass

        fp, changed = upgrade_fingerprint_preserve_identity(
            fp,
            account_id=account.id or 0,
            engine=account.browser_engine or "PATCHRIGHT",
            proxy_geo=build_proxy_geo_dict(proxy),
        )
        if changed and account.id:
            try:
                account.fingerprint_config_json = json.dumps(fp, ensure_ascii=False)
            except Exception:
                pass

        debug_port = int(fp.get("debug_port", 9222 + (account.id if account.id else 1)))
        return await self.launch_custom(
            profile_path=profile_path,
            fingerprint=fp,
            proxy=proxy,
            headless=headless,
            window_bounds=window_bounds,
            debug_port=debug_port,
            session_label=f"Acc #{account.id}",
        )

    async def _apply_cdp_to_page(
        self,
        context: BrowserContext,
        page: Page,
        fp: Dict[str, Any],
        stealth_script: str,
    ) -> None:
        cdp = None
        keep_cdp_for_workers = False
        try:
            cdp = await context.new_cdp_session(page)
            ua_meta = build_cdp_user_agent_metadata(fp) if fp.get("userAgent") else None
            if ua_meta:
                await cdp.send("Network.setUserAgentOverride", ua_meta)
            if fp.get("timezone"):
                try:
                    await cdp.send("Emulation.setTimezoneOverride", {"timezoneId": str(fp["timezone"])})
                except Exception:
                    pass
            if fp.get("locale"):
                try:
                    await cdp.send("Emulation.setLocaleOverride", {"locale": str(fp["locale"])})
                except Exception:
                    pass
            geo = fp.get("geolocation") or {}
            if (
                isinstance(geo, dict)
                and geo.get("mode") != "block"
                and geo.get("latitude") is not None
                and geo.get("longitude") is not None
            ):
                try:
                    await cdp.send(
                        "Emulation.setGeolocationOverride",
                        {
                            "latitude": float(geo["latitude"]),
                            "longitude": float(geo["longitude"]),
                            "accuracy": float(geo.get("accuracy") or 35.0),
                        },
                    )
                except Exception:
                    pass

            # Đồng bộ UA/Sec-CH-UA/Locale cho Dedicated/Shared Worker targets qua CDP AutoAttach
            if ua_meta:
                async def _sync_worker_target(params: Dict[str, Any]) -> None:
                    sid = params.get("sessionId")
                    tinfo = params.get("targetInfo") or {}
                    ttype = str(tinfo.get("type") or "")
                    if not sid or cdp is None:
                        return
                    try:
                        if ttype in ("worker", "shared_worker", "service_worker"):
                            await cdp.send("Network.setUserAgentOverride", ua_meta)
                    except Exception:
                        pass
                    if params.get("waitingForDebugger"):
                        try:
                            await cdp.send("Runtime.runIfWaitingForDebugger")
                        except Exception:
                            pass

                try:
                    cdp.on(
                        "Target.attachedToTarget",
                        lambda p: spawn_background_task(_sync_worker_target(p), name="cdp_worker_sync"),
                    )
                    await cdp.send(
                        "Target.setAutoAttach",
                        {
                            "autoAttach": True,
                            "waitForDebuggerOnStart": False,
                            "flatten": True,
                        },
                    )
                    keep_cdp_for_workers = True
                    self._cdp_sessions.append(cdp)
                except Exception:
                    pass

            if page.url in ("about:blank", ""):
                await page.evaluate(stealth_script)
        except Exception:
            pass
        finally:
            if cdp is not None and not keep_cdp_for_workers:
                try:
                    await cdp.detach()
                except Exception:
                    pass

    async def launch_custom(
        self,
        profile_path: Path,
        fingerprint: Optional[Dict[str, Any]] = None,
        proxy: Optional[Proxy] = None,
        headless: bool = False,
        window_bounds: Optional[Dict[str, int]] = None,
        debug_port: Optional[int] = None,
        session_label: str = "Custom",
    ) -> BrowserContext:
        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

        profile_path.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(cleanup_stale_profile_locks, profile_path)
        fp = fingerprint or {}
        await asyncio.to_thread(_patch_chromium_preferences, profile_path, fp)

        screen = fp.get("screen", {"width": 1920, "height": 1080})
        viewport = None
        if window_bounds and not headless:
            if not window_bounds.get("maximize"):
                viewport = {"width": window_bounds.get("width", 384), "height": window_bounds.get("height", 516)}
        else:
            viewport = {"width": screen.get("width", 1920), "height": screen.get("height", 1080)}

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

            def _pick_free_port(preferred: Optional[int]) -> int:
                if preferred:
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                        try:
                            s.bind(("127.0.0.1", preferred))
                            return preferred
                        except OSError:
                            pass
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.bind(("127.0.0.1", 0))
                    return int(s.getsockname()[1])

            preferred_port = debug_port or (int(fp["debug_port"]) if fp.get("debug_port") else None)
            port = _pick_free_port(preferred_port)
            self.debug_port = port

            logger.info(f"Khởi chạy Patchright (Chromium) cho {session_label} (CDP Port: {port}, Headless: {headless})")
            self._playwright = await async_playwright().start()

            launch_args = [
                f"--remote-debugging-port={port}",
                "--remote-debugging-address=127.0.0.1",
                "--disable-blink-features=AutomationControlled",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-infobars",
                "--disable-session-crashed-bubble",
                "--hide-crash-restore-bubble",
                "--disable-features=InfiniteSessionRestore",
                "--mute-audio",
                "--disable-background-timer-throttling",
                "--disable-backgrounding-occluded-windows",
                "--disable-renderer-backgrounding",
                "--disable-ipc-flooding-protection",
            ]
            if str(fp.get("os") or "windows").lower() == "windows":
                launch_args.extend(["--use-gl=angle", "--use-angle=d3d11"])

            if window_bounds and not headless:
                if window_bounds.get("maximize"):
                    launch_args.extend([
                        f"--window-position={window_bounds.get('x', 0)},{window_bounds.get('y', 0)}",
                        "--start-maximized",
                    ])
                else:
                    launch_args.extend([
                        f"--window-position={window_bounds.get('x', 0)},{window_bounds.get('y', 0)}",
                        f"--window-size={window_bounds.get('width', 384)},{window_bounds.get('height', 516)}",
                    ])

            launch_kwargs: Dict[str, Any] = {
                "user_data_dir": str(profile_path),
                "headless": headless,
                "viewport": viewport,
                "locale": fp.get("locale", "vi-VN"),
                "timezone_id": fp.get("timezone", "Asia/Ho_Chi_Minh"),
                "proxy": proxy_dict,
                "args": launch_args,
            }
            if fp.get("userAgent"):
                launch_kwargs["user_agent"] = str(fp["userAgent"])

            self._context = await self._playwright.chromium.launch_persistent_context(**launch_kwargs)

            # Fetch actual wsEndpoint for Local API / debugging consumers
            try:
                async with httpx.AsyncClient(timeout=1.5) as c:
                    r = await c.get(f"http://127.0.0.1:{self.debug_port}/json/version")
                    if r.status_code == 200:
                        self.ws_endpoint = str(r.json().get("webSocketDebuggerUrl") or "")
            except Exception:
                self.ws_endpoint = ""

            # Attach Deep Hardware Fingerprint Shield & CDP Overrides (single init_script, no duplicate injection)
            try:
                stealth_script = build_cdp_fingerprint_script(fp)
                await self._context.add_init_script(stealth_script)
                if isinstance(getattr(self._context, "pages", None), list):
                    self._context.on(
                        "page",
                        lambda p: spawn_background_task(
                            self._apply_cdp_to_page(self._context, p, fp, stealth_script),
                            name=f"cdp_page_{session_label}",
                        ),
                    )
                    for pg in self._context.pages:
                        await self._apply_cdp_to_page(self._context, pg, fp, stealth_script)
                logger.info(
                    f"{session_label}: Đã kích hoạt Deep Fingerprint Shield "
                    f"(WebGL: {fp.get('webgl', {}).get('renderer', 'RTX')[:35]}... | "
                    f"CPU: {fp.get('hardwareConcurrency', 8)}c | RAM: {fp.get('deviceMemory', 8)}GB)"
                )
            except Exception as e:
                logger.warning(f"Lỗi khi gắn init script Hardware Fingerprint cho {session_label}: {e}")

            if window_bounds and not headless:
                bounds_cdp = None
                try:
                    page = self._context.pages[0] if self._context.pages else await self._context.new_page()
                    bounds_cdp = await self._context.new_cdp_session(page)
                    win_info = await bounds_cdp.send("Browser.getWindowForTarget")
                    if win_info and "windowId" in win_info:
                        await bounds_cdp.send(
                            "Browser.setWindowBounds",
                            {
                                "windowId": win_info["windowId"],
                                "bounds": {
                                    "left": window_bounds.get("x", 0),
                                    "top": window_bounds.get("y", 0),
                                    "width": window_bounds.get("width", 384),
                                    "height": window_bounds.get("height", 516),
                                    "windowState": "normal",
                                },
                            },
                        )
                        if window_bounds.get("maximize"):
                            await bounds_cdp.send(
                                "Browser.setWindowBounds",
                                {"windowId": win_info["windowId"], "bounds": {"windowState": "maximized"}},
                            )
                            await asyncio.sleep(0.35)
                        try:
                            await page.bring_to_front()
                        except Exception:
                            pass
                except Exception as e:
                    logger.warning(f"Lỗi khi đặt bounds qua CDP cho {session_label}: {e}")
                finally:
                    if bounds_cdp is not None:
                        try:
                            await bounds_cdp.detach()
                        except Exception:
                            pass

            return self._context
        except Exception:
            await self.close_context()
            raise

    async def connect_over_cdp(self, port: int) -> BrowserContext:
        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        self._playwright = await async_playwright().start()
        browser = await self._playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        if browser.contexts:
            self._context = browser.contexts[0]
        else:
            self._context = await browser.new_context()
        return self._context

    async def close_context(self) -> None:
        for sess in list(self._cdp_sessions):
            try:
                await sess.detach()
            except Exception:
                pass
        self._cdp_sessions.clear()

        if self._context:
            try:
                await self._context.close()
            except Exception as e:
                logger.warning(f"Lỗi khi đóng Patchright context: {e}")
            finally:
                self._context = None
        if self._playwright:
            try:
                await self._playwright.stop()
            except Exception:
                pass
            finally:
                self._playwright = None
        if self._proxy_bridge:
            try:
                await self._proxy_bridge.stop()
            except Exception:
                pass
            finally:
                self._proxy_bridge = None

    async def get_cookies(self) -> List[Dict[str, Any]]:
        if not self._context:
            return []
        return await self._context.cookies()

    async def inject_cookies(self, cookies: List[Dict[str, Any]]) -> None:
        if self._context and cookies:
            await self._context.add_cookies(cookies)

    async def set_cookies(self, cookies: List[Dict[str, Any]]) -> None:
        await self.inject_cookies(cookies)
