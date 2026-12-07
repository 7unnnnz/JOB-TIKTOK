import re
import time
import random
import asyncio
from typing import Dict, Any, List, Optional
from playwright.async_api import Page
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.models.account import Account
from app.db.models.proxy import Proxy
from app.db.session import AsyncSessionLocal
from app.automation.browser_factory import get_browser_provider
from app.automation.cookie_manager import inject_account_cookies
from app.services.proxy_guard import ProxyGuard, ProxyKillSwitchTriggered
from app.services.proxy_coordinator import order_items_proxy_safe, proxy_coordinator
from app.services.session_service import ACTIVE_MANUAL_SESSIONS
from app.services.status_service import AccountStatusManager
from app.core.logging import logger


class AccountHealthCheckService:
    """
    Service to accurately inspect, verify and classify TikTok account browser status:
    - 🟢 LIVE: Valid session, successfully logged in.
    - 🔴 EXPIRED: Logged out / expired cookies.
    - 🟡 CAPTCHA: Blocked by TikTok puzzle / verification challenge.
    - ⚪ NET_ERROR: Network failure, proxy down, or connection refused.
    """

    @staticmethod
    async def evaluate_page_status(page: Page) -> Dict[str, Any]:
        """
        Evaluates DOM, URL, and title of a page to determine account state:
        - ⚪ NET_ERROR: Firefox error page, connection failure, blank page, proxy down.
        - 🟡 CAPTCHA: Blocked by TikTok puzzle/captcha modal.
        - 🔴 EXPIRED: Logged out, session expired, login/signup dialog/button visible.
        - 🟢 LIVE: Confirmed logged-in elements (User avatar icon, nav-profile, upload button).
        """
        url = page.url or ""
        title = ""
        try:
            title = await page.title()
        except Exception:
            pass

        # ---------------------------------------------------------
        # 1. NETWORK / PROXY / PAGE CRASH FAILURE (NET_ERROR)
        # ---------------------------------------------------------
        # If url is blank or about:blank or about:neterror
        if not url or url == "about:blank" or "about:neterror" in url:
            return {
                "status": "NET_ERROR",
                "detail": "Không thể kết nối đến TikTok (Trang trống / Proxy die)",
                "username": None
            }

        # Check title for network error strings in VN & EN
        net_err_keywords = [
            "sự cố khi tải trang",
            "không thể kết nối",
            "problem loading page",
            "unable to connect",
            "server not found",
            "connection timed out",
            "secure connection failed",
            "proxy server is refusing"
        ]
        lower_title = title.lower()
        if any(kw in lower_title for kw in net_err_keywords):
            return {
                "status": "NET_ERROR",
                "detail": f"Lỗi kết nối Firefox ({title})",
                "username": None
            }

        # Check DOM error indicators
        try:
            error_count = await page.locator(
                "#errorPageContainer, #errorShortDescText, .neterror, "
                "h1:has-text('Không thể kết nối'), h1:has-text('Sự cố khi tải trang')"
            ).count()
            if error_count > 0:
                return {
                    "status": "NET_ERROR",
                    "detail": "Máy chủ TikTok không phản hồi hoặc Proxy die",
                    "username": None
                }
        except Exception:
            # If locator fails because context is destroyed or page is chrome error page
            return {
                "status": "NET_ERROR",
                "detail": "Không thể truy cập nội dung trang (Lỗi kết nối)",
                "username": None
            }

        # ---------------------------------------------------------
        # 2. CAPTCHA / PUZZLE CHALLENGE (CAPTCHA)
        # ---------------------------------------------------------
        # Check URLs in frames
        try:
            for frame in page.frames:
                furl = (frame.url or "").lower()
                if any(k in furl for k in ["verification-sg.tiktok.com", "rc-captcha", "secsdk", "/verify/"]):
                    return {
                        "status": "CAPTCHA",
                        "detail": "Gặp Captcha ghép hình / xoay hình (Cần can thiệp thủ công)",
                        "username": None
                    }
        except Exception:
            pass

        captcha_selectors = [
            "iframe[src*='verification']",
            "iframe[src*='captcha']",
            "#tiktok-verify-ele",
            "div:has-text('Drag the slider')",
            "div:has-text('fit the puzzle')",
            "div:has-text('Kéo thanh trượt để ghép hình')",
            "div:has-text('Kéo thanh trượt')",
            "div:has-text('Xác minh để tiếp tục')",
            "div:has-text('Verify to continue')",
            ".secsdk_captcha_modal",
            "[data-e2e='captcha']",
            "#captcha_container",
            "div[class*='captcha']"
        ]
        for sel in captcha_selectors:
            try:
                if await page.locator(sel).first.is_visible(timeout=500):
                    return {
                        "status": "CAPTCHA",
                        "detail": "Gặp Captcha ghép hình (Cần can thiệp thủ công)",
                        "username": None
                    }
            except Exception:
                pass

        # ---------------------------------------------------------
        # 3. DIRECT CHECK FOR DEFINITIVE LOGGED-OUT SIGNALS (EXPIRED)
        # ---------------------------------------------------------
        # A. URL indicates login or signup
        if "/login" in url or "/signup" in url:
            return {
                "status": "EXPIRED",
                "detail": "Bị chuyển hướng đến trang Đăng nhập",
                "username": None
            }

        # B. Title indicates login or register
        logout_title_keywords = [
            "đăng ký", "đăng nhập", "log in", "sign up", "login", "signup"
        ]
        if any(kw in lower_title for kw in logout_title_keywords):
            return {
                "status": "EXPIRED",
                "detail": f"Đã bị Logout / Hết hạn session (Tiêu đề: {title})",
                "username": None
            }

        # C. Nút Đăng nhập xuất hiện trên Header / Top navigation (Dấu hiệu Logout rõ ràng nhất)
        top_login_selectors = [
            "[data-e2e='top-login-button']",
            "header button:has-text('Đăng nhập')",
            "header button:has-text('Log in')",
            "#header-login-button",
            "header a[href*='/login']",
            "[data-e2e='nav-login-button']",
            "button:has-text('Đăng nhập'):not([type='submit'])"
        ]
        for sel in top_login_selectors:
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=600):
                    return {
                        "status": "EXPIRED",
                        "detail": "Đã bị Logout (Xuất hiện nút Đăng nhập trên giao diện)",
                        "username": None
                    }
            except Exception:
                pass

        # D. Modals và Dialog bắt buộc đăng nhập hoặc Guest prompt
        logged_out_modal_selectors = [
            "div:has-text('Bạn muốn xem gì trên TikTok')",
            "div:has-text('Bạn thích gì trên TikTok')",
            "div:has-text('Đăng nhập vào TikTok')",
            "div:has-text('Đăng nhập để follow các tác giả')",
            "div:has-text('Đăng nhập để theo dõi tác giả')",
            "div:has-text('Log in to TikTok')",
            "[data-e2e='login-modal']"
        ]
        for sel in logged_out_modal_selectors:
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=500):
                    return {
                        "status": "EXPIRED",
                        "detail": "Đã bị Logout / Phiên khách (Xuất hiện popup Đăng nhập)",
                        "username": None
                    }
            except Exception:
                pass

        # E. Profile page inspection: Khi URL là trang cá nhân /@username
        # - Nếu là tài khoản chính chủ ĐANG ĐĂNG NHẬP, TikTok BẮT BUỘC hiển thị nút "Sửa hồ sơ" / "Edit profile"
        # - Nếu là GUEST / LOGOUT, TikTok hiển thị nút màu đỏ "Follow" / "Theo dõi", nút "Tin nhắn", và KHÔNG CÓ nút Sửa hồ sơ
        is_profile_page = "/@" in url
        if is_profile_page:
            # Check for Edit Profile (Chỉ xuất hiện khi tài khoản này đang đăng nhập)
            edit_profile_found = False
            edit_profile_selectors = [
                "[data-e2e='edit-profile-endpoint']",
                "[data-e2e='edit-profile']",
                "[data-e2e*='edit-profile']",
                "button:has-text('Chỉnh sửa hồ sơ')",
                "button:has-text('Sửa hồ sơ')",
                "button:has-text('Edit profile')",
                "button:has-text('Edit Profile')",
                "button:has-text('Quảng bá bài đăng')",
                "[data-e2e='user-settings']"
            ]
            for sel in edit_profile_selectors:
                try:
                    if await page.locator(sel).first.is_visible(timeout=600):
                        edit_profile_found = True
                        break
                except Exception:
                    pass

            if edit_profile_found:
                m = re.search(r"/@([^/?]+)", url)
                extracted_username = m.group(1) if m else None
                return {
                    "status": "LIVE",
                    "detail": "Đang đăng nhập thành công (Chính chủ hồ sơ)",
                    "username": extracted_username
                }

            # Nếu KHÔNG có "Sửa hồ sơ" trên trang cá nhân -> Kiểm tra dấu hiệu tài khoản Khách
            guest_indicators = [
                "[data-e2e='follow-button']",
                "button:has-text('Follow')",
                "button:has-text('Theo dõi')",
                "button:has-text('Đã follow')",
                "button:has-text('Tin nhắn')",
                "button:has-text('Message')"
            ]
            for sel in guest_indicators:
                try:
                    if await page.locator(sel).first.is_visible(timeout=500):
                        return {
                            "status": "EXPIRED",
                            "detail": "Bị Logout / Phiên khách (Xuất hiện nút Follow/Tin nhắn thay vì Sửa hồ sơ)",
                            "username": None
                        }
                except Exception:
                    pass

            # Nếu trang cá nhân không có nút Sửa hồ sơ và cũng không có Profile Menu ở Header -> Chắc chắn EXPIRED
            try:
                has_header_avatar = await page.locator("header [data-e2e='profile-icon'], [data-e2e='profile-icon']").first.is_visible(timeout=400)
                if not has_header_avatar:
                    return {
                        "status": "EXPIRED",
                        "detail": "Trang cá nhân không có quyền Sửa hồ sơ (Chưa đăng nhập)",
                        "username": None
                    }
            except Exception:
                pass

        # ---------------------------------------------------------
        # 4. COOKIE VALIDATION (Kiểm tra sessionid thực tế nếu có)
        # ---------------------------------------------------------
        cookie_checked = False
        has_sessionid = False
        try:
            ctx = getattr(page, "context", None)
            if ctx is not None and hasattr(ctx, "cookies"):
                cookies = await ctx.cookies()
                if isinstance(cookies, (list, tuple)) and len(cookies) > 0:
                    cookie_checked = True
                    for c in cookies:
                        if isinstance(c, dict) and c.get("name") in ["sessionid", "sessionid_ss", "sid_tt"]:
                            if len(c.get("value", "")) >= 20:
                                has_sessionid = True
                                break
        except Exception:
            pass

        # Nếu có cookies từ trình duyệt nhưng hoàn toàn không có sessionid -> 100% EXPIRED
        if cookie_checked and not has_sessionid:
            return {
                "status": "EXPIRED",
                "detail": "Trình duyệt không chứa Cookie sessionid đăng nhập hợp lệ (Đã logout)",
                "username": None
            }

        # ---------------------------------------------------------
        # 5. LOGGED IN CONTROLS (LIVE) - Cho trang Home/Feed hoặc chung
        # ---------------------------------------------------------
        # Profile icon in top header (avatar menu của tài khoản đang đăng nhập)
        try:
            header_profile = page.locator("header [data-e2e='profile-icon'], [data-e2e='profile-icon']").first
            if await header_profile.is_visible(timeout=600):
                return {
                    "status": "LIVE",
                    "detail": "Đang đăng nhập thành công (Profile menu)",
                    "username": None
                }
        except Exception:
            pass

        # Nút Upload / Inbox độc quyền của tài khoản đã đăng nhập
        try:
            auth_controls = page.locator(
                "[data-e2e='upload-icon'], a[href*='/upload'], "
                "[data-e2e='inbox-icon'], [data-e2e='message-icon']"
            ).first
            if await auth_controls.is_visible(timeout=600):
                return {
                    "status": "LIVE",
                    "detail": "Đang hoạt động (Có nút Upload/Inbox)",
                    "username": None
                }
        except Exception:
            pass

        # Kiểm tra nav-profile ở sidebar (chỉ khi có data-e2e hoặc nav riêng biệt)
        try:
            nav_profile = page.locator("[data-e2e='nav-profile'], nav a[href*='/@']:has-text('Hồ sơ'), nav a[href*='/@']:has-text('Profile'), nav a[href*='/@']").first
            if await nav_profile.is_visible(timeout=600):
                href = await nav_profile.get_attribute("href") or ""
                m = re.search(r"/@([^/?]+)", href)
                extracted_username = m.group(1) if m else None
                return {
                    "status": "LIVE",
                    "detail": "Đang đăng nhập thành công (Thanh điều hướng Profile)",
                    "username": extracted_username
                }
        except Exception:
            pass

        # Fallback: Nếu có sessionid hợp lệ và không có bất kỳ dấu hiệu logout nào
        if has_sessionid and "tiktok.com" in url:
            return {
                "status": "LIVE",
                "detail": "Phiên đăng nhập hợp lệ (Cookie sessionid active)",
                "username": None
            }

        return {
            "status": "EXPIRED",
            "detail": "Không phát hiện phiên đăng nhập (Cần đăng nhập lại)",
            "username": None
        }

    @classmethod
    async def check_single_account(
        cls,
        account_id: int,
        headless: bool = True,
        monitor: str = "primary",
        window_bounds: Optional[Dict[str, int]] = None
    ) -> Dict[str, Any]:
        """
        Inspects status of a single account.
        If browser is already open in manual session, inspects DOM directly (0 extra RAM).
        Otherwise launches browser context in direct (headful) or background (headless) mode.
        """
        AccountStatusManager.set_status(account_id, "RUNNING_CHECK", "Đang kiểm tra trạng thái đăng nhập...", 15)

        # Trực tiếp đọc từ cửa sổ thủ công đang mở nếu có
        if account_id in ACTIVE_MANUAL_SESSIONS:
            sess = ACTIVE_MANUAL_SESSIONS[account_id]
            ctx = sess.get("context")
            if ctx and ctx.pages:
                page = ctx.pages[0]
                cur_url = (page.url or "").lower()
                if not cur_url or cur_url == "about:blank" or "tiktok.com" not in cur_url:
                    try:
                        await page.goto("https://www.tiktok.com", wait_until="domcontentloaded", timeout=25000)
                        await asyncio.sleep(2.0)
                    except Exception as e:
                        logger.warning(f"Điều hướng cửa sổ mở sẵn của Acc #{account_id} về tiktok.com: {e}")
                eval_res = await cls.evaluate_page_status(page)
                await cls._update_db_account_status(account_id, eval_res)
                return {
                    "account_id": account_id,
                    "status": eval_res["status"],
                    "detail": eval_res["detail"],
                    "username": eval_res.get("username"),
                    "source": "manual_window"
                }

        # Nếu không có cửa sổ mở sẵn, khởi động trình duyệt
        async with AsyncSessionLocal() as db:
            account = await db.get(Account, account_id)
            if not account:
                return {"account_id": account_id, "status": "ERROR", "detail": "Tài khoản không tồn tại"}

            proxy = await db.get(Proxy, account.proxy_id) if account.proxy_id else None
            try:
                await ProxyGuard.preflight_proxy_guard(proxy)
            except ProxyKillSwitchTriggered as ks_err:
                await db.commit()
                eval_res = {"status": "NET_ERROR", "detail": str(ks_err)[:140], "username": None}
                await cls._update_db_account_status(account_id, eval_res)
                return {"account_id": account_id, **eval_res}

            provider = get_browser_provider(account.browser_engine)

            if not headless and not window_bounds:
                from app.services.window_tiler import calculate_10_grid_bounds
                window_bounds = calculate_10_grid_bounds(index=0, total=1, monitor=monitor, account_id=account_id)

            context = None
            try:
                context = await provider.launch_context(
                    account=account,
                    proxy=proxy,
                    headless=headless,
                    window_bounds=window_bounds if not headless else None
                )
                await db.commit()
                await inject_account_cookies(context, account.credentials_encrypted)
                page = context.pages[0] if context.pages else await context.new_page()
                page.set_default_timeout(30000)

                AccountStatusManager.set_status(account_id, "RUNNING_CHECK", "Đang nạp trang TikTok...", 50)
                try:
                    await page.goto("https://www.tiktok.com", wait_until="domcontentloaded", timeout=25000)
                    await asyncio.sleep(2.5)
                except Exception as e:
                    eval_res = {"status": "NET_ERROR", "detail": f"Không thể tải trang: {str(e)[:60]}", "username": None}
                    await cls._update_db_account_status(account_id, eval_res)
                    return {"account_id": account_id, **eval_res}

                eval_res = await cls.evaluate_page_status(page)
                await cls._update_db_account_status(account_id, eval_res)

                return {
                    "account_id": account_id,
                    "status": eval_res["status"],
                    "detail": eval_res["detail"],
                    "username": eval_res.get("username"),
                    "source": "headless_scan"
                }
            except Exception as e:
                eval_res = {"status": "NET_ERROR", "detail": f"Lỗi khởi động: {str(e)[:60]}", "username": None}
                await cls._update_db_account_status(account_id, eval_res)
                return {"account_id": account_id, **eval_res}
            finally:
                if provider:
                    await provider.close_context()

    @classmethod
    async def _update_db_account_status(cls, account_id: int, eval_res: Dict[str, Any]):
        """Persists the evaluated status and extracted username into SQLite DB."""
        st = eval_res["status"]
        detail = eval_res["detail"]
        uname = eval_res.get("username")

        async with AsyncSessionLocal() as db:
            acc = await db.get(Account, account_id)
            if acc:
                acc.cookie_status = st
                if uname and not acc.username:
                    acc.username = uname
                await db.commit()

        status_msg = f"Kết quả: {detail}"
        next_state = "MANUAL_TAKEOVER" if account_id in ACTIVE_MANUAL_SESSIONS else "IDLE"
        AccountStatusManager.set_status(
            account_id,
            next_state,
            status_msg,
            100,
            extra={"cookie_status": st}
        )

    @classmethod
    async def check_bulk_accounts(
        cls,
        account_ids: Optional[List[int]] = None,
        concurrency: int = 2,
        headless: bool = True,
        monitor: str = "primary"
    ) -> Dict[str, Any]:
        """
        Executes health check for multiple accounts with concurrency control.
        Supports headless=True (background) or headless=False (direct tiled on screen).
        """
        from app.services.window_tiler import calculate_10_grid_bounds
        async with AsyncSessionLocal() as db:
            stmt = select(Account.id, Account.proxy_id)
            if account_ids and len(account_ids) > 0:
                stmt = stmt.where(Account.id.in_(account_ids))
            stmt = stmt.order_by(Account.id.asc())
            res = await db.execute(stmt)
            raw_targets = [(int(row[0]), row[1]) for row in res.fetchall()]

        if not raw_targets:
            return {
                "success": False,
                "total_checked": 0,
                "total_scanned": 0,
                "live_count": 0,
                "expired_count": 0,
                "captcha_count": 0,
                "net_error_count": 0,
                "counts": {"LIVE": 0, "EXPIRED": 0, "CAPTCHA": 0, "NET_ERROR": 0},
                "message": "Không có tài khoản nào được chọn để kiểm tra.",
                "results": []
            }

        ordered_targets = order_items_proxy_safe(raw_targets, lambda t: t[1])
        sem = asyncio.Semaphore(max(1, min(concurrency, 3)))
        results = []

        async def _check_with_sem(idx: int, aid: int, pid: Optional[int]):
            bounds = calculate_10_grid_bounds(index=idx, total=len(ordered_targets), monitor=monitor, account_id=aid) if not headless else None
            async with proxy_coordinator.acquire_proxy_slot(
                proxy_id=pid,
                account_id=aid,
                task_type="MIXED",
                min_gap_override=12.0,
            ):
                if idx > 0 and not headless:
                    await asyncio.sleep(random.uniform(4.0, 12.0))
                async with sem:
                    res = await cls.check_single_account(
                        account_id=aid,
                        headless=headless,
                        monitor=monitor,
                        window_bounds=bounds
                    )
                    results.append(res)
                    await asyncio.sleep(1.0)

        tasks = [_check_with_sem(i, aid, pid) for i, (aid, pid) in enumerate(ordered_targets)]
        await asyncio.gather(*tasks)

        # Tổng hợp kết quả
        counts = {"LIVE": 0, "EXPIRED": 0, "CAPTCHA": 0, "NET_ERROR": 0}
        for r in results:
            st = r.get("status")
            if st in counts:
                counts[st] += 1

        summary_msg = f"Quét {len(results)} nick xong: {counts['LIVE']} Live, {counts['EXPIRED']} Logout, {counts['CAPTCHA']} Captcha, {counts['NET_ERROR']} Lỗi mạng."
        logger.info(summary_msg)

        return {
            "success": True,
            "total_checked": len(results),
            "total_scanned": len(results),
            "live_count": counts.get("LIVE", 0),
            "expired_count": counts.get("EXPIRED", 0),
            "captcha_count": counts.get("CAPTCHA", 0),
            "net_error_count": counts.get("NET_ERROR", 0),
            "counts": counts,
            "message": summary_msg,
            "details": results
        }

    @classmethod
    async def check_active_manual_sessions(cls) -> Dict[str, Any]:
        """
        Instantly inspects all open manual takeover windows (0ms launch time).
        """
        active_ids = list(ACTIVE_MANUAL_SESSIONS.keys())
        if not active_ids:
            return {
                "success": True,
                "count": 0,
                "scanned_sessions": 0,
                "total_checked": 0,
                "live_count": 0,
                "expired_count": 0,
                "captcha_count": 0,
                "net_error_count": 0,
                "counts": {"LIVE": 0, "EXPIRED": 0, "CAPTCHA": 0, "NET_ERROR": 0},
                "message": "Hiện không có cửa sổ thủ công nào đang mở.",
                "results": []
            }

        results = []
        for aid in active_ids:
            sess = ACTIVE_MANUAL_SESSIONS[aid]
            ctx = sess.get("context")
            if ctx and ctx.pages:
                page = ctx.pages[0]
                eval_res = await cls.evaluate_page_status(page)
                await cls._update_db_account_status(aid, eval_res)
                results.append({
                    "account_id": aid,
                    "status": eval_res["status"],
                    "detail": eval_res["detail"],
                    "username": eval_res.get("username")
                })

        counts = {"LIVE": 0, "EXPIRED": 0, "CAPTCHA": 0, "NET_ERROR": 0}
        for r in results:
            st = r.get("status")
            if st in counts:
                counts[st] += 1

        return {
            "success": True,
            "count": len(results),
            "scanned_sessions": len(results),
            "total_checked": len(results),
            "live_count": counts.get("LIVE", 0),
            "expired_count": counts.get("EXPIRED", 0),
            "captcha_count": counts.get("CAPTCHA", 0),
            "net_error_count": counts.get("NET_ERROR", 0),
            "counts": counts,
            "message": f"Đã quét {len(results)} cửa sổ: {counts['LIVE']} Live, {counts['EXPIRED']} Logout, {counts['CAPTCHA']} Captcha, {counts['NET_ERROR']} Lỗi mạng.",
            "details": results
        }
