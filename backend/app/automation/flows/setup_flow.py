import json
import time
import random
import asyncio
from pathlib import Path
from typing import Dict, Any, Optional
from playwright.async_api import Page

from app.db.models.account import Account
from app.db.models.niche import Niche
from app.db.models.proxy import Proxy
from app.automation.browser_factory import get_browser_provider
from app.automation.cookie_manager import inject_account_cookies, extract_and_save_cookies
from app.automation.human_actions import human_type, human_mouse_move
from app.services.proxy_guard import ProxyGuard
from app.services.spintax_service import spintax, generate_generic_bio
from app.services.status_service import AccountStatusManager
from app.services.session_service import ACTIVE_MANUAL_SESSIONS, SessionService
from app.services.window_tiler import get_screen_work_area, calculate_10_grid_bounds, async_tile_account_window
from app.media.avatar_processor import process_avatar_image
from app.services.health_check_service import AccountHealthCheckService
from app.core.security import decrypt_data
from app.core.config import settings, DATA_DIR
from app.core.logging import logger

DEFAULT_NAME_SPINTAX = "{Khám Phá|Review|Ẩm Thực|Món Ngon|Góc Nhỏ|Thế Giới} {Việt Nam|Sài Gòn|Hà Nội|Phố|Mỗi Ngày}"
DEFAULT_BIO_SPINTAX = "{Mỗi ngày là một niềm vui|Cứ bình thản mà sống|Góc nhỏ bình yên|Lan tỏa năng lượng tích cực} {✨|🌿|☕|🌻|🕊️|🤍} {Chúc bạn một ngày an yên|Keep smiling|Cùng kết nối nhé} {❤️|🥰|🍀}"



async def inject_setup_hud(page: Page, account_id: int, username: str, initial_text: str):
    """Không chèn HUD trên trình duyệt theo cấu hình để giữ giao diện TikTok gọn gàng."""
    pass


async def update_setup_hud_message(page: Page, message: str, is_warning: bool = False):
    """Không chèn HUD trên trình duyệt theo cấu hình để giữ giao diện TikTok gọn gàng."""
    pass


async def resilient_goto(page: Page, url: str, max_retries: int = 3, timeout: int = 35000):
    """Navigates to URL with automatic retries and homepage fallback for transient TikTok HTTP/proxy blocks."""
    for attempt in range(1, max_retries + 1):
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
            return
        except Exception as e:
            err_str = str(e)
            if attempt == max_retries:
                if "ERR_HTTP_RESPONSE_CODE_FAILURE" in err_str and url.rstrip("/") != "https://www.tiktok.com":
                    logger.warning(f"Vào thẳng {url} bị chặn HTTP code, tự động chuyển hướng qua trang chủ TikTok...")
                    await asyncio.sleep(2.0)
                    await page.goto("https://www.tiktok.com", wait_until="domcontentloaded", timeout=timeout)
                    return
                raise
            logger.warning(f"Thử tải lại {url} lần {attempt}/{max_retries} do lỗi kết nối: {err_str[:80]}")
            await asyncio.sleep(2.5 * attempt)


SAVE_PROFILE_LOCK = asyncio.Lock()


class ProfileSetupFlow:
    """
    Automates TikTok Profile Customization:
    1. Avatar upload with unique pixel/MD5 mutation to evade clone-detection algorithms.
    2. Display Name update via Vietnamese spintax or user-override.
    3. Bio update with 80-character boundary safety.
    4. Optional Username update if supported and provided.
    """

    @classmethod
    async def setup_account_profile(
        cls,
        account: Account,
        niche: Optional[Niche] = None,
        proxy: Optional[Proxy] = None,
        override_data: Optional[Dict[str, Any]] = None,
        headless: bool = False,
        window_bounds: Optional[Dict[str, int]] = None,
        close_on_finish: bool = True,
        provider: Optional[Any] = None,
        monitor: str = "primary"
    ) -> Dict[str, Any]:
        override_data = override_data or {}
        monitor = monitor or override_data.get("monitor") or "primary"

        is_manual_session = account.id in ACTIVE_MANUAL_SESSIONS
        if is_manual_session:
            sess = ACTIVE_MANUAL_SESSIONS[account.id]
            context = sess.get("context")
            provider = sess.get("provider")
            page = context.pages[0] if (context and context.pages) else (await context.new_page())
            logger.info(f"Phát hiện Acc #{account.id} đang mở sẵn cửa sổ. Cập nhật Profile TRỰC TIẾP trên cửa sổ này!")
            AccountStatusManager.set_status(account.id, "RUNNING_SETUP", "Cập nhật Profile trực tiếp trên cửa sổ mở sẵn...", 15)
        else:
            # 0.1 Giải phóng FYP session nếu tài khoản đang chạy lướt FYP
            from app.automation.flows.fyp_flow import ACTIVE_FYP_ACCOUNTS, FypAutomationFlow
            if account.id in ACTIVE_FYP_ACCOUNTS or AccountStatusManager.get_status(account.id).get("state") == "RUNNING_FYP":
                logger.info(f"Phát hiện Acc #{account.id} đang chạy FYP. Dừng an toàn để nhường profile cho Setup Profile...")
                AccountStatusManager.set_status(account.id, "RUNNING_SETUP", "Đang dừng FYP để chuẩn bị cập nhật hồ sơ...", 3)
                FypAutomationFlow.stop_fyp(account.id)
                for _ in range(16):
                    await asyncio.sleep(0.5)
                    if account.id not in ACTIVE_FYP_ACCOUNTS and AccountStatusManager.get_status(account.id).get("state") != "RUNNING_FYP":
                        break
                await asyncio.sleep(1.0)

            # 1. Proxy Guard
            AccountStatusManager.set_status(account.id, "RUNNING_SETUP", "Kiểm tra Proxy Guard...", 5)
            await ProxyGuard.preflight_proxy_guard(proxy)

            AccountStatusManager.set_status(account.id, "RUNNING_SETUP", "Khởi động trình duyệt setup...", 10)
            provider = provider or get_browser_provider(account.browser_engine)

            # Khi mở 1 nick trực tiếp và chưa truyền bounds: Lắp đầy toàn màn hình (Maximized)
            if window_bounds is None and not headless:
                left, top, screen_w, screen_h = get_screen_work_area()
                window_bounds = {"x": left, "y": top, "width": screen_w, "height": screen_h, "maximize": True}

            context = await provider.launch_context(
                account=account,
                proxy=proxy,
                headless=headless if not settings.DRY_RUN else True,
                window_bounds=window_bounds if not headless else None
            )
            AccountStatusManager.set_status(account.id, "RUNNING_SETUP", "Nạp cookie và mở trang cá nhân...", 20)
            await inject_account_cookies(context, account.credentials_encrypted)
            page = context.pages[0] if context.pages else await context.new_page()

        try:
            page.set_default_timeout(35000)

            # Đặt tiêu đề cửa sổ kèm [Acc #ID] để hỗ trợ định vị Win32 (parameterized chống JS injection)
            title_tag = f"[Acc #{account.id}] TikTok - @{account.username or account.id}"
            try:
                await page.evaluate("(t) => { document.title = t; }", title_tag)
            except Exception:
                pass

            if not headless and window_bounds:
                from app.core.async_utils import spawn_background_task
                spawn_background_task(async_tile_account_window(account.id, window_bounds, username=account.username), name=f"tile_setup_{account.id}")

            # Navigate to TikTok profile page
            logger.info(f"Đang mở trang cá nhân để sửa hồ sơ cho tài khoản #{account.id} ({account.username or 'NoName'})...")
            clean_u = account.username.lstrip("@").strip() if account.username else None
            if clean_u:
                from urllib.parse import quote
                target_url = f"https://www.tiktok.com/@{quote(clean_u, safe='')}"
            else:
                target_url = "https://www.tiktok.com"

            await resilient_goto(page, target_url)
            await asyncio.sleep(random.uniform(2.5, 4.0))

            # Tái xác lập tiêu đề cửa sổ sau khi trang TikTok nạp xong
            try:
                await page.evaluate("(t) => { document.title = t; }", title_tag)
            except Exception:
                pass

            # Gắn HUD trực quan trên màn hình
            await inject_setup_hud(page, account.id, account.username or "NoName", "Đang tải trang cá nhân...")

            # -----------------------------------------------------------------
            # 2. CAPTCHA DETECTION & AUTO-PAUSE / AUTO-RESUME
            # -----------------------------------------------------------------
            async def is_captcha_active() -> bool:
                try:
                    # 1. Kiểm tra URL chính nếu bị chuyển hướng sang trang checkpoint/auth
                    c_url = (page.url or "").lower()
                    if any(x in c_url for x in ["/verify/", "/passport/web/auth", "captcha"]):
                        return True

                    # 2. Kiểm tra tất cả Frames (TikTok nhúng Captcha qua verification-sg.tiktok.com hoặc rc-captcha iframe)
                    for frame in page.frames:
                        furl = (frame.url or "").lower()
                        if any(k in furl for k in ["verification-sg.tiktok.com", "rc-captcha", "secsdk", "/verify/"]):
                            return True

                    # 3. Kiểm tra DOM phần tử Captcha ở trang chính
                    main_selectors = [
                        "iframe[src*='verification']",
                        "iframe[src*='captcha']",
                        "iframe[src*='secsdk']",
                        "iframe#secsdk-captcha-drag-wrapper",
                        "#tiktok-verify-ele",
                        "#captcha_container",
                        ".captcha-verify-container",
                        ".secsdk_captcha_modal",
                        "div[id*='verify-bar']",
                        "div[class*='verify-wrap']",
                        "div[class*='captcha_verify']",
                        "[data-e2e='captcha']"
                    ]
                    for sel in main_selectors:
                        try:
                            loc = page.locator(sel).first
                            if await loc.count() > 0 and await loc.is_visible(timeout=150):
                                return True
                        except Exception:
                            pass

                    # 4. Kiểm tra các câu thông báo đặc trưng của Captcha (kể cả trong iframes)
                    captcha_keywords = [
                        "Drag the slider",
                        "fit the puzzle",
                        "Kéo thanh trượt",
                        "Verify to continue",
                        "Xác minh để tiếp tục",
                        "Failed to load hashcash",
                        "Unable to verify"
                    ]
                    for frame in page.frames:
                        for kw in captcha_keywords:
                            try:
                                loc = frame.locator(f"text='{kw}'").first
                                if await loc.count() > 0 and await loc.is_visible(timeout=100):
                                    return True
                            except Exception:
                                pass
                except Exception:
                    pass
                return False

            # Đóng các guest modal / popup phụ nếu có (như "Bạn muốn xem gì trên TikTok", TUXModal, v.v.)
            async def dismiss_guest_modal():
                try:
                    await page.keyboard.press("Escape")
                except Exception:
                    pass
                close_selectors = [
                    "[data-e2e='modal-close-inner-button']",
                    "div[data-floating-ui-portal] button[aria-label*='Close']",
                    "div[data-floating-ui-portal] button:has(svg)",
                    "div[role='dialog'] button:has(svg)",
                    "button:has-text('Bỏ qua')",
                    "button:has-text('Skip')",
                    "button:has-text('Không phải bây giờ')",
                    "button:has-text('Not now')"
                ]
                for sel in close_selectors:
                    try:
                        loc = page.locator(sel).first
                        if await loc.count() > 0 and await loc.is_visible(timeout=200):
                            await loc.click(force=True)
                            await asyncio.sleep(0.4)
                            break
                    except Exception:
                        pass

            await dismiss_guest_modal()

            async def handle_captcha_pause(step_desc: str = "cập nhật"):
                if await is_captcha_active():
                    logger.info(f"Acc #{account.id}: Phát hiện Captcha xoay/ghép hình ({step_desc})! Tự động dừng để người dùng giải...")
                    AccountStatusManager.set_status(
                        account.id,
                        "PAUSED_HUMAN",
                        "🟡 Dính Captcha - Vui lòng kéo xoay hình trên màn hình!",
                        50
                    )
                    await update_setup_hud_message(
                        page,
                        "⚠️ DÍNH CAPTCHA XOAY/GHÉP HÌNH! Vui lòng xoay hình để khớp (Tool đang chờ bạn giải xong để tự động chạy tiếp)",
                        is_warning=True
                    )

                    # Lắng nghe liên tục mỗi 1s cho đến khi người dùng giải xong (tối đa 300s = 5 phút)
                    start_wait = time.time()
                    solved = False
                    while time.time() - start_wait < 300:
                        await asyncio.sleep(1.0)
                        if not await is_captcha_active():
                            # Chờ thêm 1.5s để TikTok xử lý token và đóng hẳn modal
                            await asyncio.sleep(1.5)
                            if not await is_captcha_active():
                                solved = True
                                logger.info(f"Acc #{account.id}: ĐÃ GIẢI XONG CAPTCHA! Tự động tiếp tục cập nhật...")
                                try:
                                    account.credentials_encrypted = await extract_and_save_cookies(context, account.credentials_encrypted)
                                    account.cookie_status = "VALID"
                                    logger.info(f"Acc #{account.id}: Đã lưu vé xác thực Captcha vào cookie database.")
                                except Exception as ce:
                                    logger.warning(f"Lỗi lưu cookie sau giải captcha: {ce}")
                                AccountStatusManager.set_status(
                                    account.id,
                                    "RUNNING_SETUP",
                                    "🎉 Đã giải Captcha xong! Đang tiếp tục xử lý hồ sơ...",
                                    60
                                )
                                await update_setup_hud_message(
                                    page,
                                    "🎉 ĐÃ GIẢI XONG CAPTCHA! Đang tiếp tục xử lý hồ sơ...",
                                    is_warning=False
                                )
                                await asyncio.sleep(1.5)
                                break

                    if not solved:
                        account.status = "PAUSED_HUMAN"
                        err_msg = "Hết thời gian 300s chờ giải Captcha trên màn hình."
                        AccountStatusManager.set_status(account.id, "PAUSED_HUMAN", err_msg, 50)
                        await update_setup_hud_message(page, f"❌ {err_msg}", is_warning=True)
                        raise RuntimeError(err_msg)

            # NẾU PHÁT HIỆN CAPTCHA: TỰ ĐỘNG DỪNG, CHỜ NGƯỜI DÙNG GIẢI RỒI TỰ CHẠY TIẾP
            await handle_captcha_pause("mở trang cá nhân")

            # Lấy username từ URL nếu hiện tại account chưa có
            current_url = page.url
            if "/@" in current_url:
                import re
                u_match = re.search(r"/@([^/?]+)", current_url)
                if u_match and not account.username:
                    account.username = u_match.group(1)
                    logger.info(f"Đã trích xuất TikTok ID cho Acc #{account.id}: @{account.username}")

            # -----------------------------------------------------------------
            # 3. TÌM VÀ CLICK NÚT SỬA HỒ SƠ
            # -----------------------------------------------------------------
            await dismiss_guest_modal()

            # 3.0 Kiểm tra phiên đăng nhập: Nếu EXPIRED (chưa đăng nhập), tự động relogin hoặc báo lỗi rõ ràng
            eval_res = await AccountHealthCheckService.evaluate_page_status(page)
            if eval_res.get("status") == "EXPIRED":
                logger.warning(f"Acc #{account.id}: Phát hiện phiên EXPIRED khi Setup profile.")
                creds = decrypt_data(account.credentials_encrypted, as_json=True) or {}
                if creds.get("password"):
                    logger.info(f"Acc #{account.id}: Đang tự động đăng nhập lại trước khi cập nhật hồ sơ...")
                    AccountStatusManager.set_status(account.id, "RUNNING_SETUP", "Phiên hết hạn, đang tự động đăng nhập lại...", 20)
                    # Nếu không phải manual session, đóng context hiện tại để tránh 2 Chromium tranh lock cùng profile_dir_path
                    if not is_manual_session and provider:
                        try:
                            await provider.close_context()
                        except Exception:
                            pass
                        await asyncio.sleep(1.0)

                    from app.automation.flows.login_flow import AutoLoginFlow
                    login_res = await AutoLoginFlow.execute_login(
                        account_id=account.id,
                        headless=headless,
                        monitor=monitor
                    )
                    if login_res.get("success"):
                        logger.info(f"Acc #{account.id}: Đăng nhập lại thành công! Mở lại trang cá nhân...")
                        if not is_manual_session and provider:
                            from app.db.session import AsyncSessionLocal
                            async with AsyncSessionLocal() as rdb:
                                fresh_acc = await rdb.get(Account, account.id)
                                if fresh_acc:
                                    account.credentials_encrypted = fresh_acc.credentials_encrypted
                                    account.cookie_status = fresh_acc.cookie_status
                            context = await provider.launch_context(
                                account=account,
                                proxy=proxy,
                                headless=headless if not settings.DRY_RUN else True,
                                window_bounds=window_bounds if not headless else None
                            )
                            await inject_account_cookies(context, account.credentials_encrypted)
                            page = context.pages[0] if context.pages else await context.new_page()
                            page.set_default_timeout(35000)

                        target_url = f"https://www.tiktok.com/@{account.username or ''}" if account.username else "https://www.tiktok.com"
                        await resilient_goto(page, target_url, max_retries=2, timeout=35000)
                        await asyncio.sleep(2.5)
                        await dismiss_guest_modal()
                    else:
                        account.cookie_status = "EXPIRED"
                        account.status = "ERROR"
                        err_msg = f"Tài khoản #{account.id} hết hạn đăng nhập (EXPIRED). Đăng nhập tự động thất bại: {login_res.get('message', '')}"
                        AccountStatusManager.set_status(account.id, "ERROR", f"Lỗi Setup: {err_msg}", 0)
                        raise RuntimeError(err_msg)
                else:
                    account.cookie_status = "EXPIRED"
                    account.status = "ERROR"
                    err_msg = f"Tài khoản #{account.id} chưa đăng nhập hoặc cookie đã hết hạn (EXPIRED). Vui lòng Đăng nhập lại trước khi Cập nhật Profile!"
                    AccountStatusManager.set_status(account.id, "ERROR", f"Lỗi Setup: {err_msg}", 0)
                    raise RuntimeError(err_msg)

            edit_btn_selectors = [
                "[data-e2e='edit-profile-entrance']",
                "[data-e2e='edit-profile']",
                "[data-e2e*='edit-profile']",
                "button[data-e2e*='edit']",
                "button:has-text('Chỉnh sửa hồ sơ')",
                "button:has-text('Sửa hồ sơ')",
                "button:has-text('Edit profile')",
                "button:has-text('hồ sơ')",
                "div[role='button']:has-text('Chỉnh sửa hồ sơ')",
                "div[role='button']:has-text('Sửa hồ sơ')",
                "div[role='button']:has-text('Edit profile')",
                "div[role='button']:has-text('hồ sơ')",
                "a:has-text('Chỉnh sửa hồ sơ')",
                "a:has-text('Sửa hồ sơ')",
                "a:has-text('Edit profile')",
                "a:has-text('hồ sơ')",
                "button[aria-label*='Edit']",
                "button[aria-label*='Chỉnh sửa']",
                "button[aria-label*='Sửa']",
                "[data-e2e='edit-profile-btn']",
                "button:has(svg):has-text('hồ sơ')",
                "button:has(svg):has-text('Profile')"
            ]

            dialog_locator = page.locator(
                "[data-e2e='edit-profile-popup'], [data-e2e='edit-profile-dialog'], "
                "div[role='dialog']:has-text('Chỉnh sửa hồ sơ'), div[role='dialog']:has-text('Sửa hồ sơ'), "
                "div[role='dialog'][aria-label*='hồ sơ'], div[role='dialog']:has-text('Edit profile')"
            ).first

            edit_clicked = False
            for attempt in range(10):
                # Luôn kiểm tra xem có dính Captcha không trước khi tìm nút
                await handle_captcha_pause("tìm nút Sửa hồ sơ")
                await dismiss_guest_modal()

                # Kiểm tra nếu modal form đã được mở sẵn
                if await dialog_locator.count() > 0 and await dialog_locator.is_visible(timeout=500):
                    edit_clicked = True
                    logger.info(f"Acc #{account.id}: Form 'Sửa hồ sơ' đã sẵn sàng.")
                    break

                # Tìm nút Sửa hồ sơ
                for sel in edit_btn_selectors:
                    btn = page.locator(sel).first
                    if await btn.is_visible(timeout=1500):
                        try:
                            await btn.scroll_into_view_if_needed()
                            await btn.click(timeout=3000)
                        except Exception:
                            try:
                                await btn.click(force=True, timeout=2000)
                            except Exception:
                                pass

                        # Chờ form dialog thực sự xuất hiện
                        try:
                            await dialog_locator.wait_for(state="visible", timeout=5000)
                            edit_clicked = True
                            logger.info(f"Acc #{account.id}: Đã mở thành công form 'Sửa hồ sơ' qua selector '{sel}'.")
                            await update_setup_hud_message(page, "👆 Form 'Sửa hồ sơ' đã mở...", is_warning=False)
                            break
                        except Exception:
                            pass

                if edit_clicked:
                    break

                # Nếu sau 2 lần thử vẫn chưa bấm được nút, chủ động bấm vào menu "Hồ sơ" bên thanh điều hướng để đảm bảo vào đúng trang profile chính mình
                if attempt >= 2 or "/@" not in page.url:
                    try:
                        profile_nav = page.locator("a[href*='/@']:has-text('Hồ sơ'), a[href*='/@']:has-text('Profile'), [data-e2e='nav-profile'], [data-e2e='profile-icon']").first
                        if await profile_nav.is_visible(timeout=1500):
                            await profile_nav.click()
                            await asyncio.sleep(2.5)
                        else:
                            await asyncio.sleep(1.0)
                    except Exception:
                        await asyncio.sleep(1.0)
                else:
                    await asyncio.sleep(1.0)

            if not edit_clicked:
                # Kiểm tra lại xem có phải do tài khoản bị Logout / Hết hạn phiên không
                re_eval = await AccountHealthCheckService.evaluate_page_status(page)
                if re_eval.get("status") == "EXPIRED":
                    err_msg = f"Tài khoản #{account.id} đã hết hạn phiên (EXPIRED). Không thể mở form Sửa hồ sơ vì chưa đăng nhập."
                    account.cookie_status = "EXPIRED"
                else:
                    err_msg = f"Không tìm thấy hoặc không mở được form 'Sửa hồ sơ' cho Acc #{account.id}."
                AccountStatusManager.set_status(account.id, "ERROR", f"Lỗi Setup: {err_msg}", 0)
                await update_setup_hud_message(page, f"❌ {err_msg}", is_warning=True)
                raise RuntimeError(err_msg)

            # 1. AVATAR UPDATE (Tùy chọn: 1. Thư mục ảnh tải sẵn | 2. Tự gen bằng AI)
            avatar_updated = False
            update_avatar = override_data.get("update_avatar", True)
            if update_avatar:
                avatar_mode = (override_data.get("avatar_source_mode") or "folder").lower()
                AccountStatusManager.set_status(
                    account.id,
                    "RUNNING_SETUP",
                    "Đang tạo Avatar bằng AI..." if avatar_mode == "ai" else "Đang chọn & xử lý Avatar từ thư mục...",
                    35,
                )
                await update_setup_hud_message(
                    page,
                    "🤖 Đang tạo Avatar mới bằng AI..." if avatar_mode == "ai" else "🖼️ Đang xử lý và tải lên Avatar mới...",
                    is_warning=False,
                )
                avatar_source = None

                if avatar_mode == "ai":
                    from app.services.ai_avatar_service import AiAvatarService
                    try:
                        avatar_source = await AiAvatarService.generate_avatar(
                            account_id=account.id,
                            custom_prompt=override_data.get("ai_avatar_prompt"),
                        )
                    except Exception as ai_err:
                        err_msg = f"Tạo Avatar bằng AI thất bại cho Acc #{account.id}: {ai_err}"
                        AccountStatusManager.set_status(account.id, "ERROR", f"Lỗi Setup: {err_msg}", 0)
                        await update_setup_hud_message(page, f"❌ {err_msg}", is_warning=True)
                        raise RuntimeError(err_msg)
                else:
                    def _pick_images(folder: Path) -> list[Path]:
                        imgs = []
                        for ext in ("*.jpg", "*.jpeg", "*.png", "*.webp"):
                            imgs.extend(folder.glob(ext))
                        return [p for p in imgs if p.name.lower() != "default.jpg"]

                    # Priority 1: User-supplied single avatar file
                    if override_data.get("avatar_path"):
                        p = Path(override_data["avatar_path"])
                        if not p.exists():
                            err_msg = f"Không tìm thấy file Avatar chỉ định: {p}"
                            AccountStatusManager.set_status(account.id, "ERROR", f"Lỗi Setup: {err_msg}", 0)
                            raise RuntimeError(err_msg)
                        avatar_source = p

                    # Priority 2: Custom folder path chosen in modal
                    custom_folder = (override_data.get("avatar_folder_path") or "").strip()
                    if not avatar_source and custom_folder:
                        folder_p = Path(custom_folder)
                        if not folder_p.exists() or not folder_p.is_dir():
                            err_msg = f"Thư mục Avatar không tồn tại: '{custom_folder}'"
                            AccountStatusManager.set_status(account.id, "ERROR", f"Lỗi Setup: {err_msg}", 0)
                            await update_setup_hud_message(page, f"❌ {err_msg}", is_warning=True)
                            raise RuntimeError(err_msg)
                        images = _pick_images(folder_p)
                        if not images:
                            err_msg = f"Thư mục '{custom_folder}' không có ảnh hợp lệ (.jpg/.png/.webp)."
                            AccountStatusManager.set_status(account.id, "ERROR", f"Lỗi Setup: {err_msg}", 0)
                            await update_setup_hud_message(page, f"❌ {err_msg}", is_warning=True)
                            raise RuntimeError(err_msg)
                        avatar_source = random.choice(images)

                    # Priority 3: Niche avatar folder
                    if not avatar_source and niche and niche.avatar_folder_path:
                        avatar_dir = Path(niche.avatar_folder_path)
                        if avatar_dir.exists():
                            images = _pick_images(avatar_dir)
                            if images:
                                avatar_source = random.choice(images)

                    # Priority 4: Default data/avatars folder
                    if not avatar_source:
                        default_dir = DATA_DIR / "avatars" if "DATA_DIR" in globals() else Path("data/avatars")
                        images = _pick_images(default_dir) if default_dir.exists() else []
                        if not images:
                            err_msg = (
                                "Thư mục ảnh tải sẵn (data/avatars/) đang trống (không tính default.jpg). "
                                "Vui lòng copy ảnh vào thư mục hoặc chọn chế độ Tự Gen AI!"
                            )
                            AccountStatusManager.set_status(account.id, "ERROR", f"Lỗi Setup: {err_msg}", 0)
                            await update_setup_hud_message(page, f"❌ {err_msg}", is_warning=True)
                            raise RuntimeError(err_msg)
                        avatar_source = random.choice(images)

                if avatar_source and avatar_source.exists():
                    profile_dir = Path(account.profile_dir_path)
                    profile_dir.mkdir(parents=True, exist_ok=True)
                    processed_avatar = profile_dir / "avatar_unique.jpg"
                    try:
                        _, new_hash = process_avatar_image(avatar_source, processed_avatar)
                        logger.info(f"Đã tạo avatar mới (MD5: {new_hash[:8]}...) cho Acc #{account.id}")

                        # 1. Cơ chế 2 tầng upload Avatar: DOM input file hoặc Native File Chooser trigger
                        avatar_input = page.locator("input[type='file'][accept*='image'], input[type='file']").first
                        file_set = False

                        if await avatar_input.count() > 0:
                            logger.info(f"Acc #{account.id}: Tìm thấy input[type=file] trong DOM, đang nạp ảnh...")
                            await avatar_input.set_input_files(str(processed_avatar.resolve()))
                            file_set = True
                        else:
                            logger.info(f"Acc #{account.id}: Chưa có sẵn input file trong DOM. Kích hoạt File Chooser qua click Avatar container...")
                            avatar_triggers = [
                                "div[role='dialog'] [data-e2e*='avatar']",
                                "div[role='dialog'] div[class*='avatar']",
                                "div[role='dialog'] div[class*='DivContainer']:has(svg)",
                                "div[role='dialog'] div:has(> img[class*='avatar'])",
                                "div[role='dialog'] div:has(> img)",
                                "div[role='dialog'] svg:has(path)",
                                "[data-e2e='edit-avatar-entrance']"
                            ]
                            try:
                                async with page.expect_file_chooser(timeout=7000) as fc_info:
                                    for t_sel in avatar_triggers:
                                        t_elem = page.locator(t_sel).first
                                        if await t_elem.is_visible(timeout=1000):
                                            try:
                                                await t_elem.click(force=True)
                                                break
                                            except Exception:
                                                pass
                                file_chooser = await fc_info.value
                                await file_chooser.set_files(str(processed_avatar.resolve()))
                                file_set = True
                                logger.info(f"Acc #{account.id}: Đã nạp ảnh thành công qua File Chooser!")
                            except Exception as fc_err:
                                logger.warning(f"Acc #{account.id}: Lỗi kích hoạt File Chooser: {fc_err}")

                        if file_set:
                            await asyncio.sleep(random.uniform(2.0, 3.0))
                            # Xử lý Popup Cắt ảnh (Crop confirmation modal) nếu xuất hiện
                            # Lưu ý: TikTok tiếng Việt dịch nút "Apply" trong modal Cắt ảnh là "Đăng ký" (hoặc "Áp dụng")
                            crop_selectors = [
                                "[data-e2e='crop-confirm']",
                                "div[role='dialog'] button:has-text('Đăng ký'):not([data-e2e])",
                                "div[role='dialog'] button:has-text('Áp dụng'):not([data-e2e])",
                                "div[role='dialog'] button:has-text('Apply'):not([data-e2e])",
                                "div[role='dialog']:nth-of-type(2) button:not(:has-text('Hủy')):not(:has-text('Cancel'))",
                            ]
                            crop_clicked = False
                            for c_sel in crop_selectors:
                                c_btn = page.locator(c_sel).last
                                try:
                                    if await c_btn.is_visible(timeout=2500):
                                        await c_btn.click(force=True)
                                        crop_clicked = True
                                        logger.info(f"Acc #{account.id}: Đã bấm xác nhận cắt ảnh qua selector '{c_sel}'.")
                                        break
                                except Exception:
                                    pass

                            # Chờ TikTok upload ảnh đã crop lên CDN và mở khóa nút Lưu (edit-profile-save hết disabled)
                            if crop_clicked:
                                try:
                                    await page.locator("button[data-e2e='edit-profile-save']:not([disabled])").first.wait_for(state="visible", timeout=10000)
                                    logger.info(f"Acc #{account.id}: Ảnh Avatar đã tải lên xong, nút Lưu đã được kích hoạt!")
                                except Exception:
                                    await asyncio.sleep(2.5)
                            else:
                                await asyncio.sleep(2.0)

                            account.avatar_path = str(processed_avatar)
                            avatar_updated = True
                            logger.info(f"Acc #{account.id}: Hoàn tất tải lên Avatar mới!")
                        else:
                            logger.warning(f"Acc #{account.id}: Không thể nạp file ảnh vào TikTok form!")
                    except Exception as e:
                        logger.warning(f"Lỗi khi upload avatar Acc #{account.id}: {e}")
            else:
                logger.info(f"Acc #{account.id}: Bỏ qua cập nhật Avatar theo tùy chọn người dùng.")

            await asyncio.sleep(random.uniform(1.5, 3.0))

            # 2. DISPLAY NAME UPDATE (Chỉ cập nhật nếu người dùng cung cấp display_name)
            name_updated = False
            chosen_name = override_data.get("display_name")
            if chosen_name:
                AccountStatusManager.set_status(account.id, "RUNNING_SETUP", f"Đang đổi Tên hiển thị thành '{chosen_name}'...", 60)
                await update_setup_hud_message(page, f"✏️ Đang đổi tên hiển thị: {chosen_name}...", is_warning=False)
                name_input_selectors = [
                    "input[placeholder='Tên']",
                    "input[placeholder='Name']",
                    "input[data-e2e='edit-name']",
                    "input[name='profileName']"
                ]
                for sel in name_input_selectors:
                    elem = page.locator(sel).first
                    if await elem.is_visible(timeout=1500):
                        await elem.click()
                        await elem.fill(chosen_name)
                        await elem.dispatch_event("input")
                        await elem.dispatch_event("change")
                        account.display_name = chosen_name
                        name_updated = True
                        logger.info(f"Đã đổi Display Name Acc #{account.id} thành '{chosen_name}'")
                        break
                await asyncio.sleep(random.uniform(1.5, 2.5))

            # 3. BIO UPDATE (Tùy chọn - mặc định tắt không đổi bio)
            bio_updated = False
            bio_typed = False
            chosen_bio = None
            update_bio = override_data.get("update_bio", False)
            if update_bio:
                chosen_bio = override_data.get("bio")
                if not chosen_bio:
                    # Mặc định sử dụng kho Bio chung chung, đa dạng, tự nhiên theo yêu cầu người dùng
                    chosen_bio = generate_generic_bio()

                AccountStatusManager.set_status(account.id, "RUNNING_SETUP", "Đang cập nhật Tiểu sử (Bio)...", 80)
                await update_setup_hud_message(page, f"✍️ Đang gõ Bio: \"{chosen_bio[:45]}\"...", is_warning=False)

                bio_selectors = [
                    "div[role='dialog'] textarea",
                    "[data-e2e='edit-profile-dialog'] textarea",
                    "textarea[placeholder*='Tiểu sử']",
                    "textarea[placeholder*='Bio']",
                    "textarea[data-e2e='edit-bio']",
                    "textarea[name='profileBio']",
                    "textarea"
                ]
                for sel in bio_selectors:
                    elem = page.locator(sel).first
                    if await elem.is_visible(timeout=2000):
                        await elem.scroll_into_view_if_needed()
                        await elem.click()
                        await elem.fill(chosen_bio)
                        await elem.dispatch_event("input")
                        await elem.dispatch_event("change")
                        # Click ra ngoài modal header để blur và cập nhật React state
                        try:
                            modal_header = page.locator("div[role='dialog'] h1, div[role='dialog'] span:has-text('Sửa hồ sơ'), div[role='dialog'] span:has-text('Edit profile')").first
                            if await modal_header.is_visible(timeout=500):
                                await modal_header.click()
                        except Exception:
                            pass
                        bio_typed = True
                        logger.info(f"Acc #{account.id}: Đã điền Bio vào form: '{chosen_bio}'")
                        break

                if not bio_typed:
                    err_msg = f"Không tìm thấy ô nhập Tiểu sử (Bio) trên form Sửa hồ sơ của Acc #{account.id}."
                    AccountStatusManager.set_status(account.id, "ERROR", f"Lỗi Setup: {err_msg}", 0)
                    raise RuntimeError(err_msg)
            else:
                logger.info(f"Acc #{account.id}: Bỏ qua cập nhật Bio theo tùy chọn người dùng.")

            await asyncio.sleep(random.uniform(1.0, 2.0))

            # 4. OPTIONAL USERNAME UPDATE
            username_updated = False
            if override_data.get("username"):
                new_uname = override_data["username"].strip()
                uname_selectors = [
                    "input[placeholder*='Username']",
                    "input[placeholder*='TikTok ID']",
                    "input[data-e2e='edit-username']",
                    "input[name='uniqueId']"
                ]
                for sel in uname_selectors:
                    elem = page.locator(sel).first
                    if await elem.is_visible(timeout=1500):
                        await elem.click()
                        await elem.fill(new_uname)
                        await elem.dispatch_event("input")
                        await elem.dispatch_event("change")
                        account.username = new_uname
                        username_updated = True
                        logger.info(f"Đã cập nhật Username Acc #{account.id} thành '{new_uname}'")
                        break

            # 5. CLICK SAVE BUTTON & VERIFY REAL PERSISTENCE (TUẦN TỰ HÓA QUA LOCK CHỐNG BURST TIKTOK WAF)
            save_selectors = [
                "button[data-e2e='edit-profile-save']:not([disabled])",
                "button:has-text('Lưu'):not([disabled])",
                "button:has-text('Save'):not([disabled])",
                "button[data-e2e='edit-profile-save']",
                "button:has-text('Lưu')",
                "button:has-text('Save')",
                "div:has-text('Lưu')[role='button']"
            ]
            await update_setup_hud_message(page, "💾 Đang xếp hàng bấm Lưu thay đổi hồ sơ...", is_warning=False)

            # Nhả SAVE_PROFILE_LOCK trước khi chờ đóng dialog / captcha 300s để không làm tắc các acc khác!
            save_clicked = False
            api_save_success = False
            api_save_error = None

            async def on_profile_update_response(res):
                nonlocal api_save_success, api_save_error
                if "api/update/profile" in res.url:
                    try:
                        text_resp = await res.text()
                        if text_resp:
                            data_resp = json.loads(text_resp)
                            if data_resp.get("status_code") == 0:
                                api_save_success = True
                            else:
                                api_save_error = data_resp.get("status_msg") or f"Mã lỗi TikTok {data_resp.get('status_code')}"
                    except Exception:
                        pass

            page.on("response", on_profile_update_response)

            async with SAVE_PROFILE_LOCK:
                await asyncio.sleep(random.uniform(1.8, 2.8))
                for sel in save_selectors:
                    btn = page.locator(sel).first
                    if await btn.is_visible(timeout=2000):
                        try:
                            await btn.scroll_into_view_if_needed()
                            await btn.click(timeout=3000)
                            save_clicked = True
                            break
                        except Exception:
                            try:
                                await btn.click(force=True, timeout=2000)
                                save_clicked = True
                                break
                            except Exception:
                                pass

            if not save_clicked:
                err_msg = f"Không thể bấm nút Lưu trên form Sửa hồ sơ của Acc #{account.id}."
                AccountStatusManager.set_status(account.id, "ERROR", f"Lỗi Setup: {err_msg}", 0)
                raise RuntimeError(err_msg)

            # Chờ xác thực đóng dialog hoặc API TikTok trả về thành công (NGOÀI SAVE_PROFILE_LOCK)
            dialog_closed = False
            try:
                try:
                    await dialog_locator.wait_for(state="hidden", timeout=7000)
                    dialog_closed = True
                except Exception:
                    await handle_captcha_pause("sau khi lưu hồ sơ")
                    try:
                        ta_retry = page.locator("div[role='dialog'] textarea, textarea").first
                        if await ta_retry.is_visible(timeout=1000):
                            await ta_retry.focus()
                            await page.keyboard.press("End")
                            await page.keyboard.press("Space")
                            await page.keyboard.press("Backspace")
                            await asyncio.sleep(0.4)
                            header = page.locator("div[role='dialog'] h1, div[role='dialog'] [aria-label*='hồ sơ']").first
                            if await header.is_visible(timeout=500):
                                await header.click()
                            await asyncio.sleep(0.5)

                        for sel in save_selectors:
                            btn = page.locator(sel).first
                            if await btn.is_visible(timeout=1000):
                                await btn.scroll_into_view_if_needed()
                                await btn.click(force=True, timeout=2000)
                                break
                        await dialog_locator.wait_for(state="hidden", timeout=6000)
                        dialog_closed = True
                    except Exception:
                        pass
            finally:
                try:
                    page.remove_listener("response", on_profile_update_response)
                except Exception:
                    pass

            # Kiểm tra trạng thái lưu thực tế trên trang cá nhân (DOM user-bio)
            actual_profile_bio = None
            try:
                bio_elem = page.locator("[data-e2e='user-bio']").first
                if await bio_elem.count() > 0 and await bio_elem.is_visible(timeout=1500):
                    actual_profile_bio = (await bio_elem.inner_text()).strip()
            except Exception:
                pass

            # Tiêu chuẩn xác thực thành công KHÔNG ẢO:
            is_really_saved = dialog_closed or api_save_success or (actual_profile_bio and chosen_bio and chosen_bio in actual_profile_bio)

            # Xác thực cập nhật Bio
            if update_bio:
                if is_really_saved:
                    bio_updated = True
                    account.bio = chosen_bio
                    logger.info(f"Acc #{account.id}: Xác nhận ĐÃ LƯU BIO THÀNH CÔNG: '{chosen_bio}'")
                else:
                    bio_updated = False
                    err_toast = ""
                    try:
                        toasts = await page.locator("div[role='status'], .tiktok-toast, div[class*='error-msg'], div[class*='toast']").all_text_contents()
                        if toasts:
                            err_toast = " - " + "; ".join([t.strip() for t in toasts if t.strip()])
                    except Exception:
                        pass
                    reason = api_save_error or err_toast or "Dialog không đóng và TikTok từ chối lưu"
                    err_msg = f"Lưu Bio thất bại cho Acc #{account.id}: {reason}"
                    account.status = "SETUP_FAILED"
                    AccountStatusManager.set_status(account.id, "ERROR", err_msg, 0)
                    raise RuntimeError(err_msg)

            # Xác thực cập nhật Avatar
            if update_avatar:
                if avatar_updated and is_really_saved:
                    pass
                elif not avatar_updated or not is_really_saved:
                    avatar_updated = False
                    err_msg = f"Lưu Avatar thất bại cho Acc #{account.id}: Form không hoàn tất lưu."
                    account.status = "SETUP_FAILED"
                    AccountStatusManager.set_status(account.id, "ERROR", err_msg, 0)
                    raise RuntimeError(err_msg)

            account.status = "SETUP_DONE"
            if avatar_updated:
                account.has_avatar = True
            if bio_updated:
                account.has_bio = True
            if avatar_updated or bio_updated:
                from datetime import datetime as _dt
                account.profile_checked_at = _dt.utcnow()
            account.credentials_encrypted = await extract_and_save_cookies(context, account.credentials_encrypted)

            finish_msg = f"Setup hoàn tất lúc {time.strftime('%H:%M')}: {account.display_name or 'OK'}"
            AccountStatusManager.set_status(account.id, "IDLE", finish_msg, 100)

            if close_on_finish:
                await update_setup_hud_message(page, "🎉 ĐÃ CẬP NHẬT PROFILE THÀNH CÔNG! Đang hoàn tất và đóng...", is_warning=False)
                await asyncio.sleep(2.0)
            else:
                await update_setup_hud_message(page, "🎉 ĐÃ CẬP NHẬT PROFILE THÀNH CÔNG! (Giữ mở chờ các nick khác)", is_warning=False)

            return {
                "success": True,
                "account_id": account.id,
                "status": "SETUP_DONE",
                "avatar_updated": avatar_updated,
                "name_updated": name_updated,
                "bio_updated": bio_updated,
                "username_updated": username_updated,
                "display_name": account.display_name,
                "bio": account.bio,
                "message": f"Cập nhật hồ sơ tài khoản #{account.id} hoàn tất!"
            }
        except Exception as e:
            AccountStatusManager.set_status(account.id, "ERROR", f"Lỗi Setup: {str(e)[:80]}", 0)
            raise
        finally:
            if not is_manual_session and close_on_finish and provider:
                try:
                    await provider.close_context()
                except Exception:
                    pass
            elif is_manual_session:
                AccountStatusManager.set_status(
                    account.id,
                    "MANUAL_TAKEOVER",
                    "Đã hoàn tất cập nhật Profile trên cửa sổ mở sẵn",
                    100
                )
