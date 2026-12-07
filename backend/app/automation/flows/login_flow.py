import re
import time
import hmac
import struct
import base64
import hashlib
import asyncio
from pathlib import Path
from typing import Dict, Any, Optional, Set
from datetime import datetime, timezone, timedelta
from playwright.async_api import Page, BrowserContext

from app.db.models.account import Account
from app.db.models.proxy import Proxy
from app.db.session import AsyncSessionLocal
from app.core.security import decrypt_data, encrypt_data
from app.core.logging import logger
from app.automation.browser_factory import get_browser_provider
from app.automation.human_actions import human_type, human_mouse_move
from app.automation.cookie_manager import extract_and_save_cookies
from app.services.status_service import AccountStatusManager
from app.services.session_service import ACTIVE_MANUAL_SESSIONS
from app.services.health_check_service import AccountHealthCheckService
from app.services.proxy_guard import ProxyGuard
from app.services.window_tiler import calculate_10_grid_bounds, get_screen_work_area
from app.services.email_otp_service import EmailOtpService


def generate_totp_code(secret: str) -> Optional[str]:
    """
    RFC 6238 Standard TOTP implementation using Python built-in standard library.
    Generates a 6-digit verification code from 2FA Base32 secret without external dependencies.
    """
    if not secret:
        return None
    try:
        clean_secret = secret.strip().replace(" ", "").upper()
        # Add padding if needed
        clean_secret += "=" * ((8 - len(clean_secret) % 8) % 8)
        key = base64.b32decode(clean_secret, casefold=True)
        counter = int(time.time() // 30)
        msg = struct.pack(">Q", counter)
        digest = hmac.new(key, msg, hashlib.sha1).digest()
        offset = digest[19] & 0x0F
        code = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1000000
        return f"{code:06d}"
    except Exception as e:
        logger.warning(f"Lỗi tạo mã TOTP 2FA từ secret: {e}")
        return None


async def inject_relogin_hud(page: Page, account_id: int, username: str):
    """Không chèn HUD trên trình duyệt theo cấu hình để giữ giao diện TikTok gọn gàng."""
    pass


async def update_relogin_hud_message(page: Page, message: str, is_warning: bool = False):
    """Không chèn HUD trên trình duyệt theo cấu hình để giữ giao diện TikTok gọn gàng."""
    pass


class AutoLoginFlow:
    """
    Automated Relogin Engine for TikTok accounts:
    1. Loads username/email and password from encrypted credentials.
    2. Navigates to TikTok login page.
    3. Simulates human typing for credentials.
    4. Submits login form.
    5. Detects and handles Captcha slider (alerts user to slide on visible screen).
    6. Automatically injects 2FA TOTP code if requested and secret exists.
    7. Once logged in, extracts new live cookies, saves to DB, sets status = LIVE.
    """

    @classmethod
    async def execute_login(
        cls,
        account_id: int,
        timeout_seconds: int = 180,
        window_bounds: Optional[Dict[str, int]] = None,
        headless: bool = False,
        monitor: str = "primary"
    ) -> Dict[str, Any]:
        async with AsyncSessionLocal() as db:
            account = await db.get(Account, account_id)
            if not account:
                return {"success": False, "message": "Tài khoản không tồn tại trong hệ thống."}

            proxy = await db.get(Proxy, account.proxy_id) if account.proxy_id else None

            # Decrypt credentials
            creds = decrypt_data(account.credentials_encrypted, as_json=True) or {}
            password = creds.get("password")
            
            # ƯU TIÊN ĐĂNG NHẬP BẰNG EMAIL:
            # Trên TikTok Web, các tài khoản tạo bằng Hotmail/Gmail nếu gõ username ngẫu nhiên (user...)
            # sẽ bị TikTok chặn và báo lỗi 'Lỗi máy chủ nội bộ. Vui lòng thử lại sau.'
            # Đăng nhập bằng Email chuẩn xác 100% và kích hoạt được luồng đọc OTP tự động.
            email_cand = account.email or creds.get("email")
            user_cand = account.username or creds.get("username")
            login_identity = email_cand if (email_cand and "@" in email_cand) else (user_cand or "")
            two_fa_secret = creds.get("2fa") or creds.get("two_factor_secret")

            if not password:
                AccountStatusManager.set_status(account_id, "ERROR", "Thiếu mật khẩu trong DB để đăng nhập lại", 0)
                return {"success": False, "message": "Tài khoản này không có mật khẩu được lưu để đăng nhập lại."}

            if not login_identity:
                AccountStatusManager.set_status(account_id, "ERROR", "Thiếu username/email để đăng nhập lại", 0)
                return {"success": False, "message": "Không tìm thấy username hoặc email để đăng nhập."}

        # Preflight proxy check
        if proxy:
            try:
                await ProxyGuard.preflight_proxy_guard(proxy)
            except Exception as e:
                return {"success": False, "message": f"Proxy không khả dụng: {str(e)}"}

        is_manual_session = account_id in ACTIVE_MANUAL_SESSIONS
        provider = None
        context: Optional[BrowserContext] = None
        otp_fetch_task: Optional[asyncio.Task] = None

        if is_manual_session:
            sess = ACTIVE_MANUAL_SESSIONS[account_id]
            context = sess.get("context")
            provider = sess.get("provider")
            page = context.pages[0] if (context and context.pages) else (await context.new_page())
            logger.info(f"Phát hiện Acc #{account_id} đang mở sẵn cửa sổ. Thực hiện ĐĂNG NHẬP LẠI TRỰC TIẾP trên cửa sổ này!")
            AccountStatusManager.set_status(account_id, "RUNNING_LOGIN", "Đăng nhập lại trực tiếp trên cửa sổ mở sẵn...", 15)
        else:
            provider = get_browser_provider(account.browser_engine)
            AccountStatusManager.set_status(account_id, "RUNNING_LOGIN", "Đang mở trình duyệt để đăng nhập lại...", 10)

            # Default centered window bounds on selected monitor if none provided and not headless
            if not window_bounds and not headless:
                s_left, s_top, s_w, s_h = get_screen_work_area(monitor=monitor)
                w_width = min(1100, s_w)
                w_height = min(820, s_h)
                window_bounds = {
                    "x": s_left + (s_w - w_width) // 2,
                    "y": s_top + (s_h - w_height) // 2,
                    "width": w_width,
                    "height": w_height
                }

        try:
            if not is_manual_session:
                context = await provider.launch_context(
                    account=account,
                    proxy=proxy,
                    headless=headless,
                    window_bounds=window_bounds if not headless else None
                )
                page = context.pages[0] if context.pages else await context.new_page()

            page.set_default_timeout(35000)

            login_url = "https://www.tiktok.com/login/phone-or-email/email"
            AccountStatusManager.set_status(account_id, "RUNNING_LOGIN", "Đang tải trang đăng nhập TikTok...", 25)

            try:
                await page.goto(login_url, wait_until="domcontentloaded", timeout=40000)
            except Exception as e:
                logger.warning(f"Goto {login_url} warning: {e}")

            await asyncio.sleep(2.0)
            await inject_relogin_hud(page, account_id, login_identity)

            # -----------------------------------------------------------------
            # 0. Chuyển dứt điểm sang Tab "Đăng nhập bằng email hoặc tên người dùng"
            # -----------------------------------------------------------------
            for _ in range(3):
                if "/email" in page.url:
                    break
                try:
                    email_tab = page.locator(
                        "a[href*='phone-or-email/email'], "
                        "a:has-text('email hoặc tên người dùng'), "
                        "a:has-text('email hoặc'), "
                        "a:has-text('Email hoặc'), "
                        "a:has-text('email or username'), "
                        "a:has-text('Email or username'), "
                        "div:has-text('Số điện thoại / email / TikTok ID')"
                    ).first
                    if await email_tab.is_visible(timeout=1500):
                        logger.info(f"Acc #{account_id}: Bấm chuyển sang tab 'Đăng nhập bằng email hoặc tên người dùng'...")
                        await email_tab.click()
                        await asyncio.sleep(1.5)
                        break
                except Exception:
                    pass
                await asyncio.sleep(0.5)

            # Nếu trang đang ở chế độ đăng nhập bằng mã, bấm chuyển sang "Đăng nhập bằng mật khẩu"
            try:
                login_with_pwd = page.locator(
                    "a:has-text('Đăng nhập bằng mật khẩu'), "
                    "a:has-text('Log in with password'), "
                    "span:has-text('Đăng nhập bằng mật khẩu')"
                ).first
                if await login_with_pwd.is_visible(timeout=1500):
                    logger.info(f"Acc #{account_id}: Bấm chuyển sang 'Đăng nhập bằng mật khẩu'...")
                    await login_with_pwd.click()
                    await asyncio.sleep(1.0)
            except Exception:
                pass

            # -----------------------------------------------------------------
            # 1. Điền Username / Email (Tuyệt đối không điền vào ô Số điện thoại)
            # -----------------------------------------------------------------
            AccountStatusManager.set_status(account_id, "RUNNING_LOGIN", f"Đang điền tài khoản: {login_identity}...", 40)
            user_selectors = [
                "input[name='username']",
                "input[placeholder*='Email hoặc tên người dùng']",
                "input[placeholder*='Email hoặc TikTok ID']",
                "input[placeholder*='Email or username']",
                "input[placeholder*='TikTok ID']",
                "input[placeholder*='tên người dùng']",
                "input[placeholder*='username']",
                "input[type='email']",
                "input[autocomplete='username']"
            ]
            user_input = None
            for sel in user_selectors:
                try:
                    loc = page.locator(sel).first
                    if await loc.is_visible(timeout=1500):
                        user_input = sel
                        break
                except Exception:
                    pass

            if user_input:
                await page.click(user_input)
                await page.keyboard.press("Control+A")
                await page.keyboard.press("Backspace")
                await asyncio.sleep(0.2)
                await human_type(page, user_input, login_identity, delay_min_ms=50, delay_max_ms=130)
            else:
                logger.warning(f"Không tìm thấy ô nhập username cho acc #{account_id}")

            await asyncio.sleep(0.5)

            # -----------------------------------------------------------------
            # 2. Điền Mật khẩu
            # -----------------------------------------------------------------
            AccountStatusManager.set_status(account_id, "RUNNING_LOGIN", "Đang điền mật khẩu...", 55)
            pwd_selectors = [
                "input[type='password']",
                "input[name='password']",
                "input[placeholder*='Mật khẩu']",
                "input[placeholder*='Password']"
            ]
            pwd_input = None
            for sel in pwd_selectors:
                try:
                    loc = page.locator(sel).first
                    if await loc.is_visible(timeout=1500):
                        pwd_input = sel
                        break
                except Exception:
                    pass

            if pwd_input:
                await page.click(pwd_input)
                await page.keyboard.press("Control+A")
                await page.keyboard.press("Backspace")
                await asyncio.sleep(0.2)
                await human_type(page, pwd_input, password, delay_min_ms=60, delay_max_ms=140)
            else:
                logger.warning(f"Không tìm thấy ô nhập password cho acc #{account_id}")

            await asyncio.sleep(0.8)

            # -----------------------------------------------------------------
            # 3. Bấm Submit hoặc nhấn Enter
            # -----------------------------------------------------------------
            AccountStatusManager.set_status(account_id, "RUNNING_LOGIN", "Đang bấm nút Đăng nhập...", 70)
            submit_selectors = [
                "button[type='submit']",
                "button:has-text('Đăng nhập')",
                "button:has-text('Log in')"
            ]
            submitted = False
            for sel in submit_selectors:
                try:
                    btn = page.locator(sel).first
                    if await btn.is_visible(timeout=1000):
                        await btn.click()
                        submitted = True
                        break
                except Exception:
                    pass

            # Fallback nhấn phím Enter trên ô mật khẩu
            if not submitted and pwd_input:
                await page.keyboard.press("Enter")

            # -----------------------------------------------------------------
            # 4. Monitor Loop: Captcha, Email OTP Verification, and Success
            # -----------------------------------------------------------------
            start_monitor = time.time()
            captcha_prompted = False
            email_verify_clicked = False
            otp_fetching_started = False
            otp_filled = False
            exclude_email_ids: Set[str] = set()
            otp_trigger_time: Optional[datetime] = None

            email_password = creds.get("email_password") or creds.get("email_pwd")
            is_oauth_hotmail = EmailOtpService.is_microsoft_token(two_fa_secret)
            is_hotmail = is_oauth_hotmail or (EmailOtpService.is_microsoft_email(email_cand) and bool(email_password))

            while time.time() - start_monitor < timeout_seconds:
                # A. Check for Login Success
                eval_res = await AccountHealthCheckService.evaluate_page_status(page)
                if eval_res["status"] == "LIVE":
                    if otp_fetch_task and not otp_fetch_task.done():
                        otp_fetch_task.cancel()

                    logger.info(f"Acc #{account_id} ĐÃ ĐĂNG NHẬP THÀNH CÔNG!")
                    AccountStatusManager.set_status(account_id, "RUNNING_LOGIN", "Đăng nhập thành công! Đang lưu cookie mới...", 95)
                    await update_relogin_hud_message(page, "🎉 ĐĂNG NHẬP THÀNH CÔNG! Đang lưu Cookie...", is_warning=False)
                    await asyncio.sleep(1.5)

                    # Extract new cookies & save to DB
                    async with AsyncSessionLocal() as db:
                        acc = await db.get(Account, account_id)
                        if acc:
                            acc.credentials_encrypted = await extract_and_save_cookies(context, acc.credentials_encrypted)
                            acc.cookie_status = "LIVE"
                            acc.status = "ACTIVE"
                            if eval_res.get("username") and not acc.username:
                                acc.username = eval_res["username"]
                            await db.commit()

                    next_status = "MANUAL_TAKEOVER" if is_manual_session else "IDLE"
                    AccountStatusManager.set_status(account_id, next_status, "Đăng nhập lại thành công! Cookie đã LIVE", 100, extra={"cookie_status": "LIVE"})
                    return {
                        "success": True,
                        "status": "LIVE",
                        "account_id": account_id,
                        "message": f"Tài khoản #{account_id} đã đăng nhập thành công và lưu cookie mới an toàn!"
                    }

                # B. Check for Captcha Slider
                if eval_res["status"] == "CAPTCHA" or await page.locator(".secsdk_captcha_modal, div:has-text('Kéo thanh trượt để ghép hình')").first.is_visible():
                    if not captcha_prompted:
                        captcha_prompted = True
                        AccountStatusManager.set_status(account_id, "PAUSED_HUMAN", "🟡 Dính Captcha - Vui lòng kéo thanh trượt trên màn hình!", 75)
                        await update_relogin_hud_message(page, "⚠️ VUI LÒNG KÉO THANH TRƯỢT GHÉP HÌNH! (Hệ thống sẽ tự nhận diện khi xong)", is_warning=True)
                        logger.info(f"Acc #{account_id} gặp Captcha ghép hình. Đang chờ người dùng kéo trượt...")

                # C. Check for "Xác minh đó là bạn" (Verify identity method selection modal - kể cả trong iframe)
                verify_frame = None
                for fr in [page] + list(page.frames):
                    try:
                        vm = fr.locator(
                            "div:has-text('Xác minh đó là bạn'), "
                            "div:has-text('Verify your identity'), "
                            "div:has-text('Xác minh danh tính')"
                        ).first
                        if await vm.is_visible():
                            verify_frame = fr
                            break
                    except Exception:
                        continue

                if verify_frame is not None and not email_verify_clicked:
                    em_text = account.email or "email"
                    if is_hotmail:
                        logger.info(f"Acc #{account_id}: Phát hiện màn hình 'Xác minh đó là bạn'. Bắt đầu quy trình tự động lấy mã qua Hotmail...")
                        await update_relogin_hud_message(
                            page,
                            f"🤖 TỰ ĐỘNG BẤM GỬI MÃ ĐẾN {em_text}...",
                            is_warning=False
                        )
                        AccountStatusManager.set_status(
                            account_id,
                            "RUNNING_LOGIN",
                            f"Đang chuẩn bị gửi mã OTP đến {em_text}...",
                            75
                        )
                        # Lưu danh sách ID email hiện tại để lọc bỏ OTP cũ
                        if is_oauth_hotmail:
                            exclude_email_ids = await EmailOtpService.get_latest_email_ids(two_fa_secret)
                        else:
                            exclude_email_ids = await EmailOtpService.get_latest_imap_uids(email_cand, email_password)
                        otp_trigger_time = datetime.now(timezone.utc) - timedelta(seconds=15)

                        # Bấm vào dòng Email để TikTok gửi mã (tìm ngay trong verify_frame - hỗ trợ cả iframe)
                        email_options = verify_frame.locator(
                            "div[role='button']:has-text('Email'), "
                            "[class*='verify-method-item']:has-text('@'), "
                            "span:has-text('@outlook.com'), "
                            "p:has-text('@outlook.com'), "
                            "span:has-text('@hotmail.com'), "
                            "p:has-text('@hotmail.com'), "
                            "span:has-text('@gmail.com'), "
                            "p:has-text('@gmail.com'), "
                            "div:has-text('@outlook.com'), "
                            "div:has-text('@hotmail.com')"
                        ).last
                        try:
                            clicked = False
                            if await email_options.is_visible(timeout=2500):
                                await email_options.click(force=True)
                                clicked = True
                            else:
                                fallback_email = verify_frame.get_by_text(re.compile(r"@(outlook|hotmail|gmail|live)\.com", re.I)).last
                                if await fallback_email.is_visible(timeout=1500):
                                    await fallback_email.click(force=True)
                                    clicked = True
                            if clicked:
                                email_verify_clicked = True
                                logger.info(f"Acc #{account_id}: Đã bấm chọn Email để gửi mã xác minh.")
                                await asyncio.sleep(2.0)
                        except Exception as e:
                            logger.warning(f"Lỗi khi bấm nút Email: {e}")
                    else:
                        AccountStatusManager.set_status(
                            account_id,
                            "PAUSED_HUMAN",
                            f"📧 Cần mã xác minh Email ({em_text}) - Nhập mã trên màn hình",
                            75
                        )
                        await update_relogin_hud_message(
                            page,
                            f"📧 BẤM CHỌN EMAIL VÀ NHẬP MÃ 6 CHỮ SỐ GỬI VỀ: {em_text}",
                            is_warning=True
                        )

                # D. Check for 6-digit OTP code input screen
                code_single = page.locator(
                    "input[placeholder*='6 chữ số'], "
                    "input[placeholder*='6-digit'], "
                    "input[maxlength='6'], "
                    "input[placeholder*='mã xác minh'], "
                    "input[name='code'], "
                    "input[autocomplete='one-time-code']"
                ).first

                code_multi = page.locator("div[class*='digit'] input, input[data-index], div[class*='code-input'] input")
                multi_count = await code_multi.count()

                code_prompt = page.locator(
                    "div:has-text('Nhập mã gồm 6 chữ số'), "
                    "div:has-text('Enter 6-digit code'), "
                    "div:has-text('Mã của bạn đã được gửi đến'), "
                    "div:has-text('Mã gồm 6 chữ số')"
                ).first

                is_code_screen = await code_single.is_visible() or multi_count == 6 or await code_prompt.is_visible()

                if is_code_screen and not otp_filled:
                    if is_hotmail:
                        if not otp_fetching_started:
                            otp_fetching_started = True
                            if otp_trigger_time is None:
                                otp_trigger_time = datetime.now(timezone.utc) - timedelta(minutes=2)
                            await update_relogin_hud_message(
                                page,
                                f"🤖 ĐANG TỰ ĐỘNG ĐỌC HÒM THƯ HOTMAIL ({account.email or ''}) ĐỂ LẤY MÃ OTP...",
                                is_warning=False
                            )
                            AccountStatusManager.set_status(
                                account_id,
                                "RUNNING_LOGIN",
                                f"Đang tự động đọc hòm thư {account.email or 'Hotmail'} để lấy OTP...",
                                80
                            )
                            otp_fetch_task = asyncio.create_task(
                                EmailOtpService.fetch_tiktok_otp_smart(
                                    refresh_token=two_fa_secret,
                                    email_addr=email_cand,
                                    email_password=email_password,
                                    context=context,
                                    wait_seconds=70,
                                    poll_interval=2.5,
                                    min_datetime=otp_trigger_time,
                                    exclude_msg_ids=exclude_email_ids
                                )
                            )

                        if otp_fetch_task and otp_fetch_task.done():
                            try:
                                otp_code = otp_fetch_task.result()
                            except Exception as otp_exc:
                                logger.warning(f"Acc #{account_id}: Task lấy OTP lỗi: {otp_exc}")
                                otp_code = None
                            otp_fetch_task = None
                            if otp_code:
                                logger.info(f"Acc #{account_id}: Đã lấy được mã OTP! Đang tự động điền vào TikTok...")
                                await update_relogin_hud_message(
                                    page,
                                    "🎉 ĐÃ LẤY ĐƯỢC MÃ OTP! Đang tự động điền...",
                                    is_warning=False
                                )
                                AccountStatusManager.set_status(
                                    account_id,
                                    "RUNNING_LOGIN",
                                    "Đang tự động điền mã OTP...",
                                    88
                                )

                                # Điền vào ô input
                                if multi_count == 6:
                                    for idx, ch in enumerate(otp_code):
                                        await code_multi.nth(idx).fill(ch)
                                        await asyncio.sleep(0.06)
                                elif await code_single.is_visible():
                                    await code_single.click()
                                    await code_single.fill(otp_code)
                                else:
                                    await page.keyboard.type(otp_code, delay=80)

                                otp_filled = True
                                await asyncio.sleep(1.0)

                                # Bấm nút xác nhận / tiếp tục nếu có
                                for btn_sel in [
                                    "button:has-text('Tiếp tục')",
                                    "button:has-text('Xác nhận')",
                                    "button:has-text('Xác minh')",
                                    "button:has-text('Tiếp theo')",
                                    "button:has-text('Next')",
                                    "button:has-text('Confirm')",
                                    "button:has-text('Verify')",
                                    "button[type='submit']"
                                ]:
                                    try:
                                        s_btn = page.locator(btn_sel).first
                                        if await s_btn.is_visible(timeout=500) and await s_btn.is_enabled():
                                            await s_btn.click()
                                            break
                                    except Exception:
                                        pass
                                await page.keyboard.press("Enter")
                                await asyncio.sleep(2.0)
                            else:
                                # Không lấy được mã sau 70s
                                logger.warning(f"Acc #{account_id}: Hết thời gian chờ mã OTP từ Hotmail")
                                await update_relogin_hud_message(
                                    page,
                                    f"⚠️ Chưa nhận được mã từ {account.email or 'Hotmail'}. Bạn hãy nhập trên màn hình!",
                                    is_warning=True
                                )
                                AccountStatusManager.set_status(
                                    account_id,
                                    "PAUSED_HUMAN",
                                    f"Chưa nhận được OTP từ {account.email or 'email'} - Vui lòng nhập trên màn hình",
                                    75
                                )
                    elif two_fa_secret:
                        # TOTP Base32 secret thông thường
                        totp_code = generate_totp_code(two_fa_secret)
                        if totp_code:
                            logger.info(f"Acc #{account_id} phát hiện yêu cầu TOTP 2FA. Đang tự động điền...")
                            AccountStatusManager.set_status(account_id, "RUNNING_LOGIN", "Đang tự động điền mã TOTP 2FA...", 80)
                            if await code_single.is_visible():
                                await code_single.fill(totp_code)
                            else:
                                await page.keyboard.type(totp_code, delay=80)
                            otp_filled = True
                            await page.keyboard.press("Enter")
                            await asyncio.sleep(1.5)
                    else:
                        await update_relogin_hud_message(
                            page,
                            f"⚠️ Vui lòng nhập mã 6 số gửi về {account.email or 'email'} vào ô trên màn hình!",
                            is_warning=True
                        )

                # E. Check for wrong credentials message
                wrong_pwd = page.locator("div:has-text('không chính xác'), div:has-text('không đúng'), div:has-text('Incorrect username or password')").first
                if await wrong_pwd.is_visible():
                    err_text = await wrong_pwd.inner_text()
                    AccountStatusManager.set_status(account_id, "ERROR", f"Lỗi đăng nhập: {err_text[:40]}", 0)
                    return {
                        "success": False,
                        "status": "EXPIRED",
                        "account_id": account_id,
                        "message": f"Đăng nhập thất bại: {err_text[:60]}"
                    }

                # F. Check for internal server error (Lỗi máy chủ nội bộ do TikTok không nhận diện username)
                server_err = page.locator("div:has-text('Lỗi máy chủ nội bộ'), div:has-text('Server error'), div:has-text('Vui lòng thử lại sau')").first
                if await server_err.is_visible():
                    fallback_email = account.email or creds.get("email")
                    if fallback_email and "@" in fallback_email and login_identity != fallback_email:
                        logger.warning(f"Acc #{account_id}: TikTok báo 'Lỗi máy chủ nội bộ' khi nhập username. Đang tự động đổi sang Email: {fallback_email}...")
                        await update_relogin_hud_message(page, f"🔄 TikTok báo lỗi Username, đang tự động đổi sang đăng nhập bằng Email ({fallback_email})...", is_warning=False)
                        login_identity = fallback_email
                        if user_input:
                            await page.click(user_input)
                            await page.keyboard.press("Control+A")
                            await page.keyboard.press("Backspace")
                            await asyncio.sleep(0.2)
                            await human_type(page, user_input, login_identity, delay_min_ms=50, delay_max_ms=130)
                        if pwd_input:
                            await page.click(pwd_input)
                            await page.keyboard.press("Control+A")
                            await page.keyboard.press("Backspace")
                            await asyncio.sleep(0.2)
                            await human_type(page, pwd_input, password, delay_min_ms=60, delay_max_ms=140)
                        await asyncio.sleep(0.8)
                        for sel in submit_selectors:
                            try:
                                btn = page.locator(sel).first
                                if await btn.is_visible(timeout=1000):
                                    await btn.click()
                                    break
                            except Exception:
                                pass
                        await asyncio.sleep(3.0)
                        continue
                    else:
                        err_text = await server_err.inner_text()
                        logger.error(f"Acc #{account_id}: TikTok báo '{err_text}' cho {login_identity}. Có thể IP bị rate-limit hoặc TikTok yêu cầu xác minh khác.")
                        AccountStatusManager.set_status(account_id, "ERROR", f"Lỗi máy chủ TikTok: {err_text[:35]}", 0)
                        return {
                            "success": False,
                            "status": "EXPIRED",
                            "account_id": account_id,
                            "message": f"TikTok từ chối đăng nhập: {err_text[:50]}. Vui lòng thử lại sau hoặc đổi IP proxy."
                        }

                await asyncio.sleep(1.5)

            # Timeout reached without confirmation
            AccountStatusManager.set_status(account_id, "IDLE", "Hết thời gian chờ đăng nhập (Timeout)", 0)
            return {
                "success": False,
                "status": "EXPIRED",
                "account_id": account_id,
                "message": f"Hết thời gian chờ đăng nhập ({timeout_seconds}s). Vui lòng thử lại hoặc đăng nhập thủ công."
            }

        except Exception as e:
            logger.error(f"Lỗi ngoại lệ trong quá trình auto-relogin acc #{account_id}: {e}", exc_info=True)
            AccountStatusManager.set_status(account_id, "ERROR", f"Lỗi: {str(e)[:40]}", 0)
            return {"success": False, "status": "ERROR", "message": f"Lỗi khởi động trình duyệt: {str(e)}"}

        finally:
            if otp_fetch_task and not otp_fetch_task.done():
                otp_fetch_task.cancel()
            if not is_manual_session and provider:
                try:
                    await provider.close_context()
                except Exception:
                    pass
            elif is_manual_session:
                AccountStatusManager.set_status(
                    account_id,
                    "MANUAL_TAKEOVER",
                    "Đã hoàn tất tiến trình đăng nhập trên cửa sổ mở sẵn",
                    100
                )
