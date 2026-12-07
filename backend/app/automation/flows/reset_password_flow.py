import asyncio
import json
import re
import secrets
import shutil
import string
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from playwright.async_api import BrowserContext, Page

from app.automation.browser_factory import get_browser_provider
from app.automation.cookie_manager import extract_and_save_cookies
from app.automation.flows.login_flow import AutoLoginFlow
from app.automation.human_actions import human_type
from app.core.config import DATA_DIR
from app.core.logging import logger
from app.core.security import decrypt_data, encrypt_data
from app.db.models.account import Account
from app.db.models.proxy import Proxy
from app.db.session import AsyncSessionLocal
from app.services.email_otp_service import EmailOtpService
from app.services.health_check_service import AccountHealthCheckService
from app.services.proxy_guard import ProxyGuard
from app.services.session_service import ACTIVE_MANUAL_SESSIONS
from app.services.status_service import AccountStatusManager
from app.services.window_tiler import get_screen_work_area

_SPECIAL_CHARS = "@#$!%&*"
_LETTERS_UPPER = string.ascii_uppercase
_LETTERS_LOWER = string.ascii_lowercase
_DIGITS = string.digits


def generate_strong_tiktok_password(length: int = 12) -> str:
    """
    Sinh mật khẩu mạnh ngẫu nhiên đạt chuẩn TikTok (8-20 ký tự, có chữ hoa, chữ thường, số và ký tự đặc biệt).
    """
    target_len = max(8, min(20, int(length or 12)))
    chars = [
        secrets.choice(_LETTERS_UPPER),
        secrets.choice(_LETTERS_UPPER),
        secrets.choice(_LETTERS_LOWER),
        secrets.choice(_LETTERS_LOWER),
        secrets.choice(_DIGITS),
        secrets.choice(_DIGITS),
        secrets.choice(_SPECIAL_CHARS),
        secrets.choice(_SPECIAL_CHARS),
    ]
    pool = _LETTERS_UPPER + _LETTERS_LOWER + _DIGITS + _SPECIAL_CHARS
    while len(chars) < target_len:
        chars.append(secrets.choice(pool))
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def validate_tiktok_password(password: str) -> Optional[str]:
    """Kiểm tra độ hợp lệ mật khẩu TikTok. Trả về None nếu hợp lệ, hoặc chuỗi mô tả lỗi."""
    if not password or len(password) < 8 or len(password) > 20:
        return "Mật khẩu TikTok phải từ 8 đến 20 ký tự."
    has_letter = any(c.isalpha() for c in password)
    has_digit = any(c.isdigit() for c in password)
    has_special = any(not c.isalnum() for c in password)
    if not (has_letter and has_digit and has_special):
        return "Mật khẩu TikTok phải bao gồm chữ cái, chữ số và ký tự đặc biệt."
    return None


class ResetPasswordFlow:
    """
    Đổi mật khẩu TikTok trên PC thông qua luồng Quên mật khẩu (Forgot Password):
    - Luôn mở trình duyệt trực tiếp (headless=False) để xử lý Captcha kéo trượt hoặc nhập OTP thủ công nếu thiếu Email.
    - Tự động điền Email & đọc mã OTP từ Hotmail/Outlook nếu tài khoản đã có Email + Email Password / OAuth Token.
    - Chỉ lưu mật khẩu mới vào DB sau khi TikTok xác nhận đổi mật khẩu thành công, sau đó tự lấy Cookie LIVE mới.
    """

    @classmethod
    async def execute_reset_password(
        cls,
        account_id: int,
        new_password: Optional[str] = None,
        monitor: str = "secondary",
        timeout_seconds: int = 240,
        auto_relogin_after: bool = True,
    ) -> Dict[str, Any]:
        target_password = (new_password or "").strip() or generate_strong_tiktok_password(12)
        pw_err = validate_tiktok_password(target_password)
        if pw_err:
            return {"success": False, "account_id": account_id, "message": pw_err}

        async with AsyncSessionLocal() as db:
            account = await db.get(Account, account_id)
            if not account:
                return {"success": False, "account_id": account_id, "message": "Tài khoản không tồn tại trong hệ thống."}

            proxy = await db.get(Proxy, account.proxy_id) if account.proxy_id else None
            creds = decrypt_data(account.credentials_encrypted, as_json=True) or {}
            email_cand = (account.email or creds.get("email") or "").strip()
            email_password = creds.get("email_password") or creds.get("email_pwd")
            two_fa_secret = creds.get("2fa") or creds.get("two_factor_secret")

        has_email = bool(email_cand and "@" in email_cand)
        is_oauth_hotmail = EmailOtpService.is_microsoft_token(two_fa_secret)
        is_hotmail = is_oauth_hotmail or (
            has_email and EmailOtpService.is_microsoft_email(email_cand) and bool(email_password)
        )

        if proxy:
            try:
                await ProxyGuard.preflight_proxy_guard(proxy)
            except Exception as exc:
                AccountStatusManager.set_status(account_id, "ERROR", f"Proxy lỗi: {str(exc)[:60]}", 0)
                return {"success": False, "account_id": account_id, "message": f"Proxy không khả dụng: {str(exc)}"}

        is_manual_session = account_id in ACTIVE_MANUAL_SESSIONS
        provider = None
        context: Optional[BrowserContext] = None
        otp_fetch_task: Optional[asyncio.Task] = None
        temp_profile_dir: Optional[Path] = None

        try:
            AccountStatusManager.set_status(account_id, "RUNNING", "Đang mở trình duyệt Quên mật khẩu...", 15)
            provider = get_browser_provider(account.browser_engine)
            left, top, screen_w, screen_h = get_screen_work_area(monitor=monitor)
            window_bounds = {"x": left, "y": top, "width": screen_w, "height": screen_h, "maximize": True}

            # Dùng profile tạm sạch (không mang cookie đang đăng nhập) để tránh TikTok báo 404 tại /login/forget-password
            # đồng thời vẫn giữ nguyên fingerprint + proxy của acc và bảo vệ profile gốc nếu hủy giữa chừng.
            fp = {}
            if account.fingerprint_config_json:
                try:
                    fp = json.loads(account.fingerprint_config_json)
                except Exception:
                    fp = {}

            temp_profile_dir = (DATA_DIR / "temp_reset_profiles" / f"acc_{account_id}_{int(time.time())}").resolve()
            if hasattr(provider, "launch_custom"):
                context = await provider.launch_custom(
                    profile_path=temp_profile_dir,
                    fingerprint=fp,
                    proxy=proxy,
                    headless=False,
                    window_bounds=window_bounds,
                    session_label=f"ResetPwd Acc #{account_id}",
                )
            else:
                context = await provider.launch_context(
                    account=account,
                    proxy=proxy,
                    headless=False,
                    window_bounds=window_bounds,
                )
                try:
                    await context.clear_cookies()
                except Exception:
                    pass

            page: Page = context.pages[0] if context.pages else await context.new_page()
            page.set_default_timeout(20000)

            # Đi qua /login/phone-or-email/email rồi bấm 'Quên mật khẩu?' để vào đúng route reset của TikTok Web
            await page.goto("https://www.tiktok.com/login/phone-or-email/email", wait_until="domcontentloaded", timeout=35000)
            await asyncio.sleep(2.5)

            clicked_forgot = False
            for fp_sel in (
                "a[href*='forget-password']",
                "a:has-text('Quên mật khẩu')",
                "a:has-text('Forgot password')",
                "span:has-text('Quên mật khẩu')",
                "span:has-text('Forgot password')",
            ):
                try:
                    fp_loc = page.locator(fp_sel).first
                    if await fp_loc.is_visible(timeout=1500):
                        await fp_loc.click()
                        clicked_forgot = True
                        await asyncio.sleep(2.0)
                        break
                except Exception:
                    continue

            if not clicked_forgot or "/404" in (page.url or "").lower():
                await page.goto(
                    "https://www.tiktok.com/login/phone-or-email/forget-password",
                    wait_until="domcontentloaded",
                    timeout=35000,
                )
                await asyncio.sleep(2.5)

            # Chuyển sang tab Email nếu TikTok đang hiển thị tab Số điện thoại
            for email_tab_sel in (
                "a:has-text('Đặt lại bằng email')",
                "a:has-text('Reset with email')",
                "div[role='tab']:has-text('Email')",
                "button:has-text('Email')",
                "span:has-text('Đặt lại bằng email')",
                "span:has-text('Reset with email')",
                "a:has-text('Email')",
            ):
                try:
                    tab = page.locator(email_tab_sel).first
                    if await tab.is_visible(timeout=800):
                        await tab.click()
                        await asyncio.sleep(1.0)
                        break
                except Exception:
                    continue

            email_filled = False
            send_code_clicked = False
            otp_fetching_started = False
            otp_filled = False
            password_filled = False
            submit_clicked_at: Optional[float] = None
            captcha_prompted = False
            manual_email_prompted = False
            manual_otp_prompted = False
            exclude_email_ids: Set[str] = set()
            otp_trigger_time: Optional[datetime] = None

            start_ts = time.time()
            while time.time() - start_ts < timeout_seconds:
                cur_url = (page.url or "").lower()

                # 1. Kiểm tra nếu đã đăng nhập thành công sau khi đặt lại mật khẩu
                if submit_clicked_at is not None:
                    eval_res = await AccountHealthCheckService.evaluate_page_status(page)
                    if eval_res["status"] == "LIVE":
                        await cls._save_new_password(account_id, target_password, context=context, mark_live=True)
                        AccountStatusManager.set_status(
                            account_id,
                            "MANUAL_TAKEOVER" if is_manual_session else "IDLE",
                            "Đã đổi mật khẩu & cập nhật Cookie LIVE mới!",
                            100,
                            extra={"cookie_status": "LIVE"},
                        )
                        return {
                            "success": True,
                            "account_id": account_id,
                            "cookie_refreshed": True,
                            "message": f"Acc #{account_id}: Đổi mật khẩu thành công và đã cập nhật Cookie LIVE!",
                        }

                    # Kiểm tra thông báo thành công hoặc chuyển về trang đăng nhập sau khi submit mật khẩu mới
                    try:
                        body_low = (await page.evaluate("() => (document.body?.innerText || '').toLowerCase()")) or ""
                    except Exception:
                        body_low = ""
                    reset_ok_markers = (
                        "đặt lại mật khẩu thành công",
                        "đổi mật khẩu thành công",
                        "password reset",
                        "password has been reset",
                        "successfully changed",
                    )
                    landed_on_login = (
                        "forget-password" not in cur_url
                        and ("/login" in cur_url or any(m in body_low for m in reset_ok_markers))
                    )
                    if landed_on_login and (time.time() - submit_clicked_at) >= 2.0:
                        await cls._save_new_password(account_id, target_password, context=None, mark_live=False)
                        logger.info(f"Acc #{account_id}: TikTok đã xác nhận đặt lại mật khẩu và lưu mật khẩu mới vào DB.")
                        break

                # 2. Kiểm tra Captcha kéo trượt
                try:
                    if await page.locator(".secsdk_captcha_modal, div:has-text('Kéo thanh trượt để ghép hình')").first.is_visible():
                        if not captcha_prompted:
                            captcha_prompted = True
                            AccountStatusManager.set_status(
                                account_id,
                                "PAUSED_HUMAN",
                                "🟡 Dính Captcha — Vui lòng kéo thanh trượt trên cửa sổ trình duyệt!",
                                55,
                            )
                except Exception:
                    pass

                # 3. Điền Email & bấm Gửi mã nếu có email trong DB
                if not email_filled:
                    email_input = await cls._find_first_visible(
                        page,
                        (
                            "input[name='email']",
                            "input[type='email']",
                            "input[placeholder*='Địa chỉ email']",
                            "input[placeholder*='Email address']",
                            "input[placeholder*='email' i]",
                        ),
                    )
                    if email_input is not None:
                        if has_email:
                            await email_input.click()
                            await page.keyboard.press("Control+A")
                            await page.keyboard.press("Backspace")
                            await asyncio.sleep(0.2)
                            await human_type(page, email_input, email_cand, delay_min_ms=45, delay_max_ms=110)
                            email_filled = True
                            AccountStatusManager.set_status(
                                account_id,
                                "RUNNING",
                                f"Đã điền Email ({email_cand}), chuẩn bị gửi mã OTP...",
                                30,
                            )
                        elif not manual_email_prompted:
                            manual_email_prompted = True
                            AccountStatusManager.set_status(
                                account_id,
                                "PAUSED_HUMAN",
                                "Acc chưa lưu Email — Vui lòng nhập Email & bấm Gửi mã trên trình duyệt!",
                                30,
                            )

                if email_filled and not send_code_clicked:
                    send_btn = await cls._find_first_visible(
                        page,
                        (
                            "button:has-text('Gửi mã')",
                            "button:has-text('Send code')",
                            "button:has-text('Gửi')",
                            "[role='button']:has-text('Gửi mã')",
                            "[role='button']:has-text('Send code')",
                        ),
                    )
                    if send_btn is not None:
                        try:
                            if await send_btn.is_enabled():
                                if is_hotmail:
                                    if is_oauth_hotmail:
                                        exclude_email_ids = await EmailOtpService.get_latest_email_ids(two_fa_secret)
                                    else:
                                        exclude_email_ids = await EmailOtpService.get_latest_imap_uids(email_cand, email_password)
                                otp_trigger_time = datetime.now(timezone.utc) - timedelta(seconds=15)
                                await send_btn.click()
                                send_code_clicked = True
                                AccountStatusManager.set_status(
                                    account_id,
                                    "RUNNING",
                                    "Đã bấm Gửi mã OTP, đang chờ mã xác minh...",
                                    45,
                                )
                                await asyncio.sleep(1.5)
                        except Exception:
                            pass

                # 4. Chờ & điền mã OTP 6 chữ số
                code_single = await cls._find_first_visible(
                    page,
                    (
                        "input[placeholder*='6 chữ số']",
                        "input[placeholder*='6-digit']",
                        "input[placeholder*='Nhập mã']",
                        "input[placeholder*='Enter code']",
                        "input[maxlength='6']",
                        "input[name='code']",
                        "input[autocomplete='one-time-code']",
                    ),
                )
                code_multi = page.locator("div[class*='digit'] input, input[data-index], div[class*='code-input'] input")
                multi_count = await code_multi.count()
                is_code_screen = code_single is not None or multi_count == 6

                if is_code_screen and not otp_filled:
                    # Nếu người dùng tự điền OTP bằng tay rồi thì đánh dấu đã điền
                    try:
                        if code_single is not None and len((await code_single.input_value() or "").strip()) >= 6:
                            otp_filled = True
                    except Exception:
                        pass

                    if not otp_filled and is_hotmail:
                        if not otp_fetching_started:
                            otp_fetching_started = True
                            if otp_trigger_time is None:
                                otp_trigger_time = datetime.now(timezone.utc) - timedelta(minutes=2)
                            AccountStatusManager.set_status(
                                account_id,
                                "RUNNING",
                                f"Đang tự động đọc hòm thư {email_cand} để lấy mã OTP...",
                                55,
                            )
                            otp_fetch_task = asyncio.create_task(
                                EmailOtpService.fetch_tiktok_otp_smart(
                                    refresh_token=two_fa_secret,
                                    email_addr=email_cand,
                                    email_password=email_password,
                                    context=context,
                                    wait_seconds=75,
                                    poll_interval=2.5,
                                    min_datetime=otp_trigger_time,
                                    exclude_msg_ids=exclude_email_ids,
                                )
                            )
                        if otp_fetch_task and otp_fetch_task.done():
                            try:
                                otp_code = otp_fetch_task.result()
                            except Exception:
                                otp_code = None
                            otp_fetch_task = None
                            if otp_code:
                                if multi_count == 6:
                                    for idx, ch in enumerate(otp_code[:6]):
                                        await code_multi.nth(idx).fill(ch)
                                        await asyncio.sleep(0.05)
                                elif code_single is not None:
                                    await code_single.click()
                                    await code_single.fill(otp_code)
                                otp_filled = True
                                AccountStatusManager.set_status(
                                    account_id,
                                    "RUNNING",
                                    "Đã tự điền mã OTP, tiếp tục nhập mật khẩu mới...",
                                    70,
                                )
                                await asyncio.sleep(1.0)
                            elif not manual_otp_prompted:
                                manual_otp_prompted = True
                                AccountStatusManager.set_status(
                                    account_id,
                                    "PAUSED_HUMAN",
                                    f"Chưa nhận được OTP tự động — Vui lòng nhập mã OTP trên trình duyệt!",
                                    60,
                                )
                    elif not otp_filled and not manual_otp_prompted:
                        manual_otp_prompted = True
                        AccountStatusManager.set_status(
                            account_id,
                            "PAUSED_HUMAN",
                            "📧 Vui lòng nhập mã OTP 6 số từ Email vào trình duyệt!",
                            60,
                        )

                # 5. Phát hiện ô nhập Mật khẩu mới (1 hoặc 2 ô)
                pwd_inputs = page.locator("input[type='password']")
                pwd_count = await pwd_inputs.count()
                visible_pwds: List[Any] = []
                for idx in range(pwd_count):
                    cand = pwd_inputs.nth(idx)
                    try:
                        if await cand.is_visible():
                            visible_pwds.append(cand)
                    except Exception:
                        continue

                if visible_pwds and not password_filled:
                    # Nếu trên cùng 1 form có cả ô OTP mà chưa có mã thì chờ có OTP rồi mới bấm submit
                    for pw_loc in visible_pwds:
                        await pw_loc.click()
                        await page.keyboard.press("Control+A")
                        await page.keyboard.press("Backspace")
                        await asyncio.sleep(0.15)
                        await human_type(page, pw_loc, target_password, delay_min_ms=40, delay_max_ms=100)
                    password_filled = True
                    AccountStatusManager.set_status(
                        account_id,
                        "RUNNING",
                        "Đã điền mật khẩu mới, đang xác nhận đặt lại...",
                        80,
                    )
                    await asyncio.sleep(0.8)

                # 6. Bấm nút Submit khi đã điền mật khẩu mới (và OTP đã có nếu đang hiện ô OTP)
                otp_ready = (not is_code_screen) or otp_filled
                if not otp_ready and code_single is not None:
                    try:
                        if len((await code_single.input_value() or "").strip()) >= 6:
                            otp_ready = True
                    except Exception:
                        pass

                if password_filled and otp_ready and submit_clicked_at is None:
                    submit_btn = await cls._find_first_visible(
                        page,
                        (
                            "button[type='submit']",
                            "button:has-text('Đăng nhập')",
                            "button:has-text('Log in')",
                            "button:has-text('Tiếp theo')",
                            "button:has-text('Next')",
                            "button:has-text('Xác nhận')",
                            "button:has-text('Confirm')",
                            "button:has-text('Đặt lại')",
                            "button:has-text('Reset')",
                        ),
                    )
                    if submit_btn is not None:
                        try:
                            if await submit_btn.is_enabled():
                                await submit_btn.click()
                                submit_clicked_at = time.time()
                                AccountStatusManager.set_status(
                                    account_id,
                                    "RUNNING",
                                    "Đã gửi yêu cầu đặt lại mật khẩu, đang chờ TikTok xác nhận...",
                                    88,
                                )
                                await asyncio.sleep(2.0)
                        except Exception:
                            pass

                await asyncio.sleep(1.2)
            else:
                AccountStatusManager.set_status(account_id, "ERROR", "Hết thời gian chờ đổi mật khẩu (Timeout)", 0)
                return {
                    "success": False,
                    "account_id": account_id,
                    "message": f"Acc #{account_id}: Hết thời gian chờ đổi mật khẩu ({timeout_seconds}s).",
                }
        except Exception as exc:
            logger.error(f"Lỗi đổi mật khẩu Acc #{account_id}: {exc}", exc_info=True)
            AccountStatusManager.set_status(account_id, "ERROR", f"Lỗi đổi mật khẩu: {str(exc)[:50]}", 0)
            return {"success": False, "account_id": account_id, "message": f"Lỗi: {str(exc)}"}
        finally:
            if otp_fetch_task and not otp_fetch_task.done():
                otp_fetch_task.cancel()
            if provider:
                try:
                    await provider.close_context()
                except Exception:
                    pass
            if temp_profile_dir and temp_profile_dir.exists():
                try:
                    shutil.rmtree(temp_profile_dir, ignore_errors=True)
                except Exception:
                    pass

        # Nếu TikTok chuyển về /login sau khi reset -> tự động đăng nhập lại bằng mật khẩu mới để lấy Cookie LIVE
        if auto_relogin_after:
            AccountStatusManager.set_status(
                account_id,
                "RUNNING_LOGIN",
                "Đổi mật khẩu thành công! Đang đăng nhập lại lấy Cookie LIVE...",
                92,
            )
            relogin_res = await AutoLoginFlow.execute_login(
                account_id=account_id,
                timeout_seconds=180,
                headless=False,
                monitor=monitor,
            )
            if relogin_res.get("success"):
                return {
                    "success": True,
                    "account_id": account_id,
                    "cookie_refreshed": True,
                    "message": f"Acc #{account_id}: Đổi mật khẩu thành công và đã đăng nhập lấy Cookie LIVE mới!",
                }
            return {
                "success": True,
                "account_id": account_id,
                "cookie_refreshed": False,
                "message": (
                    f"Acc #{account_id}: Đã lưu mật khẩu mới vào DB, nhưng đăng nhập lấy Cookie tự động chưa xong "
                    f"({relogin_res.get('message', 'Cần kiểm tra lại')})."
                ),
            }

        return {
            "success": True,
            "account_id": account_id,
            "cookie_refreshed": False,
            "message": f"Acc #{account_id}: Đã đặt lại mật khẩu và lưu vào DB.",
        }

    @staticmethod
    async def _find_first_visible(page: Page, selectors: tuple) -> Optional[Any]:
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if await loc.count() > 0 and await loc.is_visible(timeout=250):
                    return loc
            except Exception:
                continue
        return None

    @staticmethod
    async def _save_new_password(
        account_id: int,
        new_password: str,
        context: Optional[BrowserContext] = None,
        mark_live: bool = False,
    ) -> None:
        async with AsyncSessionLocal() as db:
            acc = await db.get(Account, account_id)
            if not acc:
                return
            creds = decrypt_data(acc.credentials_encrypted, as_json=True) or {}
            creds["password"] = new_password
            encrypted = encrypt_data(creds)
            if context is not None:
                encrypted = await extract_and_save_cookies(context, encrypted)
            acc.credentials_encrypted = encrypted
            if mark_live:
                acc.cookie_status = "LIVE"
                acc.status = "ACTIVE"
            await db.commit()
