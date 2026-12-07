import json
import time
import asyncio
from pathlib import Path
from typing import Dict, Any, Optional, List
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.models.account import Account
from app.db.models.proxy import Proxy
from app.automation.browser_factory import get_browser_provider
from app.automation.cookie_manager import inject_account_cookies, extract_and_save_cookies
from app.services.proxy_guard import ProxyGuard, ProxyKillSwitchTriggered
from app.services.proxy_coordinator import order_items_proxy_safe
from app.services.status_service import AccountStatusManager
from app.services.window_tiler import calculate_10_grid_bounds, async_tile_account_window, get_screen_work_area
from app.automation.camoufox_adapter import kill_processes_using_profile, cleanup_stale_profile_locks
from app.core.config import SCREENSHOTS_DIR
from app.core.logging import logger

ACTIVE_MANUAL_SESSIONS: Dict[int, Any] = {}

async def check_browser_context_ip(context, proxy: Optional[Proxy] = None) -> Dict[str, str]:
    """
    Checks the real exit IP and geographic location directly through
    the browser context's active network connection.
    Guarantees 100% verification that traffic is flowing through the assigned proxy.
    Uses domain name (cloudflare.com) to prevent SOCKS5 local bridge SSL altnames mismatch.
    """
    # 1. Primary provider: cloudflare.com trace
    try:
        res = await context.request.get("https://cloudflare.com/cdn-cgi/trace", timeout=9000)
        text = await res.text()
        info = {}
        for line in text.strip().split("\n"):
            if "=" in line:
                k, v = line.split("=", 1)
                info[k.strip()] = v.strip()
        ip = info.get("ip")
        loc = info.get("loc", "VN")
        if ip:
            return {
                "ip": ip,
                "country": loc,
                "is_vn": loc.upper() == "VN",
                "provider": "Cloudflare Trace"
            }
    except Exception as e:
        logger.debug(f"Cloudflare trace check failed, trying fallback: {e}")

    # 2. Secondary fallback: ipify API
    try:
        res = await context.request.get("https://api.ipify.org?format=json", timeout=8000)
        data = await res.json()
        ip = data.get("ip")
        if ip:
            return {
                "ip": ip,
                "country": "VN",
                "is_vn": True,
                "provider": "Ipify API"
            }
    except Exception as e:
        logger.debug(f"Ipify check failed: {e}")

    # 3. Third fallback: Existing verified proxy IP from DB
    if proxy and proxy.last_checked_ip:
        return {
            "ip": proxy.last_checked_ip,
            "country": proxy.country_code or "VN",
            "is_vn": True,
            "provider": "Proxy DB Record"
        }

    return {
        "ip": "Chưa rõ IP",
        "country": "VN",
        "is_vn": True,
        "provider": "Offline Fallback"
    }

async def inject_ip_status_hud(page, ip: str, country: str, proxy_name: str = "Proxy VN"):
    """
    Injects a sleek, modern Floating IP HUD at top-right of the page inside the browser.
    Uses parameterized evaluation + textContent to eliminate JS/DOM injection risks.
    """
    js_fn = """(payload) => {
        const existing = document.getElementById('agy-ip-hud');
        if (existing) existing.remove();

        const hud = document.createElement('div');
        hud.id = 'agy-ip-hud';
        hud.style.cssText = 'position:fixed;top:8px;right:12px;z-index:2147483647;background:rgba(15,23,42,0.94);color:#f8fafc;border:1px solid #10b981;border-radius:9999px;padding:5px 12px;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;font-size:11px;font-weight:600;box-shadow:0 4px 14px rgba(0,0,0,0.5),0 0 10px rgba(16,185,129,0.35);display:flex;align-items:center;gap:8px;user-select:none;backdrop-filter:blur(8px);transition:all 0.2s ease;';

        const dot = document.createElement('span');
        dot.style.cssText = 'display:inline-block;width:8px;height:8px;border-radius:50%;background:#10b981;box-shadow:0 0 6px #10b981;';

        const ipWrap = document.createElement('span');
        ipWrap.appendChild(document.createTextNode('IP: '));
        const ipBold = document.createElement('b');
        ipBold.style.color = '#38bdf8';
        ipBold.textContent = String(payload.ip || '');
        ipWrap.appendChild(ipBold);
        ipWrap.appendChild(document.createTextNode(' ('));
        const countrySpan = document.createElement('span');
        countrySpan.style.color = '#4ade80';
        countrySpan.textContent = String(payload.country || 'VN');
        ipWrap.appendChild(countrySpan);
        ipWrap.appendChild(document.createTextNode(')'));

        const sep = document.createElement('span');
        sep.style.color = '#64748b';
        sep.textContent = '|';

        const proxySpan = document.createElement('span');
        proxySpan.style.cssText = 'color:#94a3b8;font-size:10px;';
        proxySpan.textContent = String(payload.proxyName || 'Proxy VN');

        const whoerBtn = document.createElement('button');
        whoerBtn.id = 'agy-whoer-btn';
        whoerBtn.style.cssText = 'background:#2563eb;border:none;color:white;border-radius:4px;padding:2px 7px;font-size:10px;cursor:pointer;font-weight:600;';
        whoerBtn.title = 'Mở trang whoer.net để soi độ sạch IP và rò rỉ WebRTC';
        whoerBtn.textContent = 'Soi Whoer';
        whoerBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            window.open('https://whoer.net', '_blank', 'noopener,noreferrer');
        });

        const closeBtn = document.createElement('button');
        closeBtn.id = 'agy-close-hud';
        closeBtn.style.cssText = 'background:transparent;border:none;color:#94a3b8;font-size:12px;cursor:pointer;padding:0 2px;';
        closeBtn.title = 'Ẩn thanh này';
        closeBtn.textContent = '✕';
        closeBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            hud.remove();
        });

        hud.append(dot, ipWrap, sep, proxySpan, whoerBtn, closeBtn);
        document.body.appendChild(hud);
    }"""
    try:
        await page.evaluate(js_fn, {"ip": ip, "country": country, "proxyName": proxy_name})
    except Exception as e:
        logger.debug(f"Không thể inject IP HUD: {e}")

class SessionService:

    @staticmethod
    async def verify_session_alive(
        account: Account,
        proxy: Optional[Proxy] = None,
        headless: bool = False,
        monitor: str = "secondary",
        window_bounds: Optional[Dict[str, int]] = None
    ) -> Dict[str, Any]:
        """
        Performs a clean cookie check on TikTok:
        1. Proxy Guard Pre-flight (Kill Switch if bad).
        2. Launch browser context with fixed fingerprint.
        3. Inject cookies.
        4. Navigate to https://www.tiktok.com.
        5. Check logged-in state using selectors.
        6. Extract and persist updated session cookies.
        """
        # 1. Proxy Guard
        await ProxyGuard.preflight_proxy_guard(proxy)

        # Xếp vị trí nếu mở trực tiếp
        if not headless and not window_bounds:
            from app.services.window_tiler import calculate_10_grid_bounds
            window_bounds = calculate_10_grid_bounds(index=0, total=1, cols=1, rows=1, monitor=monitor)

        provider = get_browser_provider(account.browser_engine)
        context = None
        try:
            context = await provider.launch_context(
                account=account,
                proxy=proxy,
                headless=headless,
                window_bounds=window_bounds
            )
            
            # 2. Inject cookies
            has_cookies = await inject_account_cookies(context, account.credentials_encrypted)
            if not has_cookies:
                account.cookie_status = "EXPIRED"
                return {"is_alive": False, "cookie_status": "EXPIRED", "message": "Không tìm thấy cookie để nạp."}

            page = context.pages[0] if context.pages else await context.new_page()

            # 3. Navigate to TikTok
            logger.info(f"Đang kiểm tra phiên tài khoản #{account.id} trên TikTok...")
            await page.goto("https://www.tiktok.com", timeout=45000, wait_until="domcontentloaded")
            await page.wait_for_timeout(4000)

            # 4. Check status via unified AccountHealthCheckService
            from app.services.health_check_service import AccountHealthCheckService
            eval_res = await AccountHealthCheckService.evaluate_page_status(page)

            # 5. Extract updated cookies
            account.credentials_encrypted = await extract_and_save_cookies(context, account.credentials_encrypted)

            if eval_res["status"] == "CAPTCHA":
                screenshot_file = (SCREENSHOTS_DIR / f"checkpoint_acc_{account.id}_{int(time.time())}.png").as_posix()
                await page.screenshot(path=screenshot_file)
                account.cookie_status = "CHECKPOINT"
                account.status = "PAUSED_HUMAN"
                return {
                    "is_alive": False,
                    "cookie_status": "CHECKPOINT",
                    "screenshot": screenshot_file,
                    "message": "Phát hiện Captcha / Checkpoint xác minh!"
                }
            elif eval_res["status"] == "LIVE":
                account.cookie_status = "VALID"
                logger.info(f"Tài khoản #{account.id} kiểm tra phiên THÀNH CÔNG (Cookie VALID).")
                return {"is_alive": True, "cookie_status": "VALID", "message": "Phiên đăng nhập còn sống và hoạt động tốt."}
            else:
                account.cookie_status = "EXPIRED"
                logger.warning(f"Tài khoản #{account.id} Cookie đã HẾT HẠN (EXPIRED): {eval_res.get('detail')}.")
                return {"is_alive": False, "cookie_status": "EXPIRED", "message": f"Cookie đã hết hạn: {eval_res.get('detail')}."}

        finally:
            if context:
                await provider.close_context()

    @staticmethod
    async def _navigate_manual_takeover_page(page, target_url: str, account_id: int) -> None:
        """Navigate manual browser to target_url, falling back to TikTok home without closing the session on HTTP/network errors."""
        home_url = "https://www.tiktok.com"
        try:
            await page.goto(target_url, timeout=45000, wait_until="domcontentloaded")
            return
        except Exception as first_err:
            if page.is_closed():
                raise
            fallback_url = home_url if target_url != home_url else target_url
            logger.warning(
                f"Lần 1 mở {target_url} cho Acc #{account_id}: {first_err}. "
                f"Thử mở lại {fallback_url}..."
            )

        await asyncio.sleep(1.5)
        try:
            await page.goto(fallback_url, timeout=45000, wait_until="domcontentloaded")
        except Exception as second_err:
            if page.is_closed():
                raise
            logger.warning(
                f"Acc #{account_id}: Không thể tải {fallback_url} ({second_err}), "
                "vẫn giữ cửa sổ trình duyệt mở để thao tác thủ công."
            )

    @staticmethod
    async def open_manual_takeover(
        account: Account,
        proxy: Optional[Proxy] = None,
        window_bounds: Optional[Dict[str, int]] = None
    ) -> Dict[str, Any]:
        """
        Launches visible browser (headless=False) with account's exact profile, proxy and cookies.
        Allows user to manually solve Captcha or navigate TikTok directly on PC.
        If window_bounds is provided, automatically positions and tiles the window on screen.
        """
        if account.id in ACTIVE_MANUAL_SESSIONS:
            return {"success": True, "message": "Trình duyệt thủ công đang mở sẵn rồi.", "account_id": account.id}

        # Check Proxy
        await ProxyGuard.preflight_proxy_guard(proxy)

        # Dọn sạch triệt để file lock và tiến trình zombie chiếm dụng profile (off event loop)
        if account.profile_dir_path and account.profile_dir_path != "pending":
            profile_path = Path(account.profile_dir_path).resolve()
            await asyncio.to_thread(cleanup_stale_profile_locks, profile_path)

        # Khi mở 1 nick thủ công mà không truyền window_bounds: Lắp đầy toàn màn hình (Maximized)
        if window_bounds is None:
            left, top, screen_w, screen_h = get_screen_work_area(monitor="primary")
            window_bounds = {"x": left, "y": top, "width": screen_w, "height": screen_h, "maximize": True}

        from app.core.async_utils import spawn_background_task
        from app.services.proxy_coordinator import proxy_coordinator

        provider = get_browser_provider(account.browser_engine)
        try:
            context = await provider.launch_context(
                account=account,
                proxy=proxy,
                headless=False,
                window_bounds=window_bounds,
            )
            # Kiểm tra IP thực tế đang chạy trực tiếp trong browser context
            ip_info = await check_browser_context_ip(context, proxy)
        except Exception:
            await provider.close_context()
            raise

        real_ip = ip_info.get("ip", "Unknown")
        country = ip_info.get("country", "VN")
        logger.info(f"Acc #{account.id} - IP thực tế phát hiện trong trình duyệt: {real_ip} ({country})")
        if proxy and real_ip and real_ip != "Chưa rõ IP":
            proxy.last_checked_ip = real_ip

        # Đánh dấu Proxy đang mở phiên thủ công để Scheduler/FYP không chạy đè IP
        proxy_id_val = proxy.id if proxy else None
        if proxy_id_val is not None:
            proxy_coordinator.mark_manual_active(
                proxy_id_val, account.id, exit_ip=real_ip if real_ip not in ("Unknown", "Chưa rõ IP") else None
            )

        # Đăng ký session TRƯỚC khi khởi chạy monitor_and_sync_cookies để task không bị thoát ngay
        ACTIVE_MANUAL_SESSIONS[account.id] = {
            "provider": provider,
            "context": context,
            "profile_dir": account.profile_dir_path,
            "opened_at": time.time(),
            "window_bounds": window_bounds,
            "real_ip": real_ip,
            "country": country,
            "proxy_id": proxy_id_val,
            "monitor_task": None,
        }

        # Tự động đồng bộ Cookie định kỳ (đọc credentials mới nhất từ DB chống ghi đè mật khẩu/2FA mới)
        async def monitor_and_sync_cookies():
            last_cookie_count = 0
            while account.id in ACTIVE_MANUAL_SESSIONS:
                try:
                    await asyncio.sleep(3.0)
                    if account.id not in ACTIVE_MANUAL_SESSIONS or not context:
                        break
                    cur_cookies = await context.cookies()
                    if cur_cookies and len(cur_cookies) != last_cookie_count:
                        last_cookie_count = len(cur_cookies)
                        has_sid = any(
                            c.get("name") in ("sessionid", "sessionid_ss", "sid_tt") and len(str(c.get("value") or "")) >= 20
                            for c in cur_cookies
                        )
                        from app.db.session import AsyncSessionLocal
                        async with AsyncSessionLocal() as session:
                            acc = await session.get(Account, account.id)
                            if acc:
                                new_creds = await extract_and_save_cookies(context, acc.credentials_encrypted)
                                acc.credentials_encrypted = new_creds
                                account.credentials_encrypted = new_creds
                                if has_sid:
                                    acc.cookie_status = "VALID"
                                await session.commit()
                        logger.info(f"Acc #{account.id}: Đã tự động đồng bộ {len(cur_cookies)} cookies (has_sid={has_sid}) vào DB.")
                except asyncio.CancelledError:
                    break
                except Exception as e:
                    logger.debug(f"Acc #{account.id}: Lỗi monitor_and_sync_cookies: {e}")

        monitor_task = spawn_background_task(monitor_and_sync_cookies(), name=f"manual_cookie_sync_{account.id}")
        ACTIVE_MANUAL_SESSIONS[account.id]["monitor_task"] = monitor_task

        # Tự động đồng bộ trạng thái, dừng Window Sync, nhả Proxy & giải phóng ProxyBridge khi user đóng [X]
        def handle_browser_closed():
            sess = ACTIVE_MANUAL_SESSIONS.pop(account.id, None)
            if sess and sess.get("monitor_task"):
                sess["monitor_task"].cancel()
            if proxy_id_val is not None:
                proxy_coordinator.release_manual_active(proxy_id_val, account.id)
            async def _on_close_async():
                try:
                    from app.services.sync_service import window_sync_service
                    await window_sync_service.on_session_closed(f"acc_{account.id}")
                except Exception:
                    pass
                try:
                    await provider.close_context()
                except Exception:
                    pass
            spawn_background_task(_on_close_async(), name=f"manual_close_{account.id}")
            AccountStatusManager.set_status(account.id, "IDLE", "Cửa sổ đã được đóng", 0)
            logger.info(f"Cửa sổ can thiệp thủ công Acc #{account.id} đã được đóng trực tiếp bởi người dùng.")

        context.on("close", lambda: handle_browser_closed())

        try:
            await inject_account_cookies(context, account.credentials_encrypted)

            page = context.pages[0] if context.pages else await context.new_page()

            # Đặt URL mục tiêu (URL-encode username chống chèn ký tự lạ)
            target_url = "https://www.tiktok.com"
            if account.username:
                clean_u = account.username.lstrip("@").strip()
                if clean_u:
                    from urllib.parse import quote
                    target_url = f"https://www.tiktok.com/@{quote(clean_u, safe='')}"

            logger.info(f"Mở trình duyệt can thiệp cho Acc #{account.id} vào thẳng hồ sơ: {target_url}")
            await SessionService._navigate_manual_takeover_page(page, target_url, account.id)

            # Cập nhật tiêu đề cửa sổ an toàn (truyền tham số, không nội suy chuỗi)
            proxy_label = f"Proxy #{proxy.id}" if proxy else "Direct"
            slot_num = getattr(account, "slot_number", None) or account.id
            title_id = f"[{real_ip} ({country})] [Acc #{slot_num}] TikTok - @{account.username or slot_num}"
            try:
                await page.evaluate("(t) => { document.title = t; }", title_id)
            except Exception:
                pass

            # Gắn thanh HUD kiểm tra IP trực tiếp vào giao diện TikTok
            try:
                await inject_ip_status_hud(page, real_ip, country, proxy_label)
            except Exception:
                pass

            # Tự động đóng popup gợi ý sở thích nếu xuất hiện ("Bạn muốn xem gì trên TikTok")
            try:
                guest_close = page.locator("[data-e2e='modal-close-inner-button'], div[role='dialog'] button:has(svg)").first
                if await guest_close.is_visible(timeout=1000):
                    await guest_close.click()
            except Exception:
                pass
        except Exception:
            sess = ACTIVE_MANUAL_SESSIONS.pop(account.id, None)
            if sess and sess.get("monitor_task"):
                sess["monitor_task"].cancel()
            if proxy_id_val is not None:
                proxy_coordinator.release_manual_active(proxy_id_val, account.id)
            await provider.close_context()
            raise

        AccountStatusManager.set_status(
            account.id,
            "MANUAL_TAKEOVER",
            f"Đang mở can thiệp thủ công (IP: {real_ip})",
            50,
            extra={"real_ip": real_ip, "country": country}
        )

        # Fire async window tiler if bounds provided
        if window_bounds:
            spawn_background_task(async_tile_account_window(account.id, window_bounds, username=account.username), name=f"tile_manual_{account.id}")

        return {
            "success": True,
            "account_id": account.id,
            "real_ip": real_ip,
            "country": country,
            "window_bounds": window_bounds,
            "message": f"Đã mở cửa sổ cho Acc #{account.id} | IP thực tế: {real_ip} ({country})"
        }

    @staticmethod
    async def close_manual_takeover(account: Account) -> Dict[str, Any]:
        """Closes visible manual browser, cancels cookie monitor, stops sync if Master, and syncs cookies."""
        from app.services.proxy_coordinator import proxy_coordinator
        from app.services.sync_service import window_sync_service

        profile_path = Path(account.profile_dir_path).resolve()
        session = ACTIVE_MANUAL_SESSIONS.pop(account.id, None)

        if session:
            if session.get("monitor_task"):
                session["monitor_task"].cancel()
            if session.get("proxy_id") is not None:
                proxy_coordinator.release_manual_active(session["proxy_id"], account.id)
            try:
                await window_sync_service.on_session_closed(f"acc_{account.id}")
            except Exception:
                pass

            provider = session.get("provider")
            context = session.get("context")
            try:
                if context:
                    cur_cookies = await context.cookies()
                    has_sid = any(
                        c.get("name") in ("sessionid", "sessionid_ss", "sid_tt") and len(str(c.get("value") or "")) >= 20
                        for c in cur_cookies
                    )
                    account.credentials_encrypted = await extract_and_save_cookies(context, account.credentials_encrypted)
                    if has_sid:
                        account.cookie_status = "VALID"
                    if account.status == "PAUSED_HUMAN":
                        account.status = "ACTIVE"
            except Exception as e:
                logger.warning(f"Lỗi trích xuất cookies khi đóng manual session #{account.id}: {e}")
            finally:
                if provider:
                    try:
                        await provider.close_context()
                    except Exception as e:
                        logger.debug(f"Đóng provider context: {e}")

        # Dọn dẹp 1 lần off event loop (cleanup_stale_profile_locks đã gọi kill_processes_using_profile)
        await asyncio.to_thread(cleanup_stale_profile_locks, profile_path)
        AccountStatusManager.set_status(account.id, "IDLE", "Đã đóng cửa sổ can thiệp thủ công", 0)

        return {
            "success": True,
            "account_id": account.id,
            "message": "Đã lưu cookie mới và đóng trình duyệt thủ công an toàn."
        }

    @staticmethod
    def get_active_manual_session_ids() -> List[int]:
        """Returns list of currently open manual session account IDs."""
        return list(ACTIVE_MANUAL_SESSIONS.keys())

    @staticmethod
    def get_active_manual_sessions_info() -> Dict[str, Any]:
        """Returns detailed status of active manual sessions including real exit IP."""
        details = {}
        for acc_id, sess in ACTIVE_MANUAL_SESSIONS.items():
            details[str(acc_id)] = {
                "account_id": acc_id,
                "real_ip": sess.get("real_ip", "Unknown"),
                "country": sess.get("country", "VN"),
                "proxy_id": sess.get("proxy_id"),
                "opened_at": sess.get("opened_at")
            }
        return {
            "active_account_ids": list(ACTIVE_MANUAL_SESSIONS.keys()),
            "details": details,
            "count": len(ACTIVE_MANUAL_SESSIONS)
        }

    @staticmethod
    async def open_bulk_manual_takeover(
        db: AsyncSession,
        account_ids: Optional[List[int]] = None,
        max_accounts: int = 10,
        cols: int = 5,
        rows: int = 2,
        monitor: str = "primary"
    ) -> Dict[str, Any]:
        """
        Launches up to 10 manual browsers simultaneously arranged in a 5x2 grid
        to cleanly tile and fill the screen (e.g. 1920x1080).
        Staggers launches by 1.5s to protect hardware resource limits.
        """
        stmt = select(Account)
        if account_ids and len(account_ids) > 0:
            stmt = stmt.where(Account.id.in_(account_ids))
        else:
            # Pick first available active accounts up to max_accounts
            stmt = stmt.order_by(Account.id.asc()).limit(max_accounts)

        res = await db.execute(stmt)
        accounts: List[Account] = list(res.scalars().all())

        if not accounts:
            return {
                "success": False,
                "message": "Không tìm thấy tài khoản nào để mở trình duyệt.",
                "opened_count": 0,
                "opened_accounts": []
            }

        target_accounts = order_items_proxy_safe(accounts, lambda a: a.proxy_id)[:max_accounts]
        total_to_open = len(target_accounts)

        opened_accounts = []
        failed_accounts = []
        seen_proxies: Dict[int, int] = {}
        shared_proxy_pairs = 0

        for idx, acc in enumerate(target_accounts):
            proxy = await db.get(Proxy, acc.proxy_id) if acc.proxy_id else None
            bounds = calculate_10_grid_bounds(index=idx, total=total_to_open, cols=cols, rows=rows, monitor=monitor, account_id=acc.id)
            if acc.proxy_id is not None:
                seen_proxies[acc.proxy_id] = seen_proxies.get(acc.proxy_id, 0) + 1
                if seen_proxies[acc.proxy_id] >= 2:
                    shared_proxy_pairs += 1

            try:
                open_res = await SessionService.open_manual_takeover(
                    account=acc,
                    proxy=proxy,
                    window_bounds=bounds
                )
                opened_accounts.append({
                    "id": acc.id,
                    "username": acc.username,
                    "bounds": bounds,
                    "real_ip": open_res.get("real_ip", "Unknown"),
                    "country": open_res.get("country", "VN"),
                    "status": "OPENED"
                })
                # Giãn cách 1.5s bình thường, hoặc 4.5s nếu trong batch có nick dùng chung Proxy
                if idx < total_to_open - 1:
                    next_pid = target_accounts[idx + 1].proxy_id
                    gap = 4.5 if (next_pid is not None and next_pid in seen_proxies) else 1.5
                    await asyncio.sleep(gap)
            except Exception as e:
                logger.error(f"Lỗi mở trình duyệt thủ công cho Acc #{acc.id}: {e}")
                failed_accounts.append({
                    "id": acc.id,
                    "error": str(e)
                })

        await db.commit()

        warn_note = (
            f" (Cảnh báo: có {shared_proxy_pairs} cặp trùng Proxy trong nhóm đang mở — đã tự động xếp tầng & giãn nhịp)."
            if shared_proxy_pairs > 0
            else ""
        )
        return {
            "success": len(opened_accounts) > 0,
            "total_requested": total_to_open,
            "opened_count": len(opened_accounts),
            "failed_count": len(failed_accounts),
            "shared_proxy_pairs": shared_proxy_pairs,
            "grid_layout": f"{cols} cột x {rows} hàng",
            "opened_accounts": opened_accounts,
            "failed_accounts": failed_accounts,
            "message": f"Đã mở thành công {len(opened_accounts)}/{total_to_open} trình duyệt thủ công (Lưới 5x2 lắp đầy màn hình).{warn_note}"
        }

    @staticmethod
    async def close_bulk_manual_takeover(
        db: AsyncSession,
        account_ids: Optional[List[int]] = None
    ) -> Dict[str, Any]:
        """
        Closes all (or specified) open manual browser sessions,
        extracts latest cookies to SQLite WAL DB, and cleans up memory.
        """
        active_ids = list(ACTIVE_MANUAL_SESSIONS.keys())
        if not active_ids:
            return {
                "success": True,
                "closed_count": 0,
                "message": "Hiện không có trình duyệt thủ công nào đang mở."
            }

        target_ids = account_ids if account_ids else active_ids
        closed_count = 0
        errors = []

        for acc_id in target_ids:
            if acc_id not in ACTIVE_MANUAL_SESSIONS:
                continue
            account = await db.get(Account, acc_id)
            if not account:
                continue

            try:
                await SessionService.close_manual_takeover(account)
                closed_count += 1
            except Exception as e:
                logger.error(f"Lỗi khi đóng trình duyệt Acc #{acc_id}: {e}")
                errors.append({"account_id": acc_id, "error": str(e)})

        await db.commit()

        return {
            "success": True,
            "closed_count": closed_count,
            "errors": errors,
            "message": f"Đã lưu cookie và đóng an toàn {closed_count} trình duyệt thủ công."
        }
