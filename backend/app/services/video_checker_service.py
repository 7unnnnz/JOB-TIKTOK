import asyncio
import json
import random
import re
import shutil
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from playwright.async_api import BrowserContext, Page
from sqlalchemy import select

from app.automation.cookie_manager import extract_and_save_cookies, inject_account_cookies
from app.automation.flows.login_flow import generate_totp_code
from app.automation.human_actions import human_type
from app.automation.patchright_adapter import PatchrightAdapter
from app.core.config import DATA_DIR, PROFILES_DIR
from app.core.logging import logger
from app.core.security import decrypt_data, encrypt_data
from app.db.models.checker import CheckerAccount, VideoCheckRecord
from app.db.session import AsyncSessionLocal
from app.media.video_processor import video_processor
from app.services.email_otp_service import EmailOtpService
from app.services.fingerprint_generator import upgrade_fingerprint_preserve_identity, build_proxy_geo_dict
from app.services.health_check_service import AccountHealthCheckService
from app.services.proxy_guard import ProxyGuard
from app.services.window_tiler import get_screen_work_area

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm"}

VIOLATION_KEYWORDS = (
    "không đủ điều kiện",
    "hạn chế khả năng hiển thị",
    "đã hạn chế",
    "không phải là nguyên tác",
    "không phải nguyên tác",
    "chất lượng thấp",
    "chứa mã qr",
    "bị tắt tiếng",
    "vi phạm bản quyền",
    "vi phạm nguyên tắc",
    "not eligible for the for you",
    "not eligible",
    "unoriginal",
    "low-quality",
    "qr code",
    "copyright",
    "muted",
    "restricted",
    "community guidelines violation",
)

# Trạng thái live & phiên thủ công tách biệt hoàn toàn với dàn 20 nick chính
CHECKER_LIVE_STATES: Dict[int, Dict[str, Any]] = {}
CHECKER_STOP_FLAGS: set[int] = set()
ACTIVE_CHECKER_MANUAL_SESSIONS: Dict[int, Dict[str, Any]] = {}


def parse_custom_proxy_string(raw: Optional[str]) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """
    Phân tích chuỗi proxy riêng của Acc Clone CHECK.
    Hỗ trợ: host:port, host:port:user:pass, http://user:pass@host:port, socks5://user:pass@host:port.
    Trả về (display_str_without_password, structured_dict).
    """
    if not raw or not raw.strip():
        return None, None
    s = raw.strip()
    protocol = "HTTP"
    host = ""
    port = 0
    username = ""
    password = ""

    if "://" in s:
        parsed = urlparse(s)
        protocol = (parsed.scheme or "http").upper()
        host = parsed.hostname or ""
        port = int(parsed.port or 0)
        username = parsed.username or ""
        password = parsed.password or ""
    else:
        parts = s.split(":")
        if len(parts) == 2:
            host, port_s = parts
            port = int(port_s) if port_s.isdigit() else 0
        elif len(parts) >= 4:
            host, port_s, username = parts[0], parts[1], parts[2]
            password = ":".join(parts[3:])
            port = int(port_s) if port_s.isdigit() else 0
        else:
            raise ValueError("Định dạng Proxy không hợp lệ. Dùng host:port hoặc host:port:user:pass hoặc http://user:pass@host:port")

    if not host or port <= 0:
        raise ValueError("Thiếu host hoặc port hợp lệ cho Proxy riêng.")

    display = f"{protocol.lower()}://{host}:{port}" + (" (auth)" if username else "")
    data = {
        "protocol": protocol,
        "host": host,
        "port": port,
        "username": username or None,
        "password": password or None,
    }
    return display, data


def build_proxy_object(checker: CheckerAccount) -> Optional[SimpleNamespace]:
    """Tạo đối tượng Proxy tương thích PatchrightAdapter.launch_custom (hoặc None nếu DIRECT)."""
    if (checker.proxy_mode or "DIRECT").upper() != "CUSTOM" or not checker.custom_proxy_encrypted:
        return None
    data = decrypt_data(checker.custom_proxy_encrypted, as_json=True)
    if not isinstance(data, dict) or not data.get("host") or not data.get("port"):
        return None
    pwd_enc = encrypt_data(data["password"]) if data.get("password") else None
    return SimpleNamespace(
        id=9500 + int(checker.id or 0),
        name=f"CheckerProxy_{checker.id}",
        protocol=data.get("protocol", "HTTP"),
        host=data["host"],
        port=int(data["port"]),
        username=data.get("username"),
        password_encrypted=pwd_enc,
        proxy_type="VN_STATIC_RESIDENTIAL",
        rotate_url=None,
        country_code="VN",
        timezone="Asia/Ho_Chi_Minh",
        last_checked_ip=None,
        latency_ms=None,
        status="UNCHECKED",
    )


def _parse_view_number(raw_text: str) -> int:
    """Chuyển đổi chuỗi lượt xem TikTok (vd: '1.2K', '45', '3,2K', '1.5M') về số nguyên."""
    if not raw_text:
        return 0
    txt = raw_text.strip().upper().replace(" ", "")
    m = re.search(r"(\d+(?:[.,]\d+)?)([KMB])?", txt)
    if not m:
        return 0
    num_str = m.group(1).replace(",", ".")
    unit = m.group(2)
    try:
        val = float(num_str)
    except ValueError:
        return 0
    if unit == "K":
        return int(val * 1_000)
    if unit == "M":
        return int(val * 1_000_000)
    if unit == "B":
        return int(val * 1_000_000_000)
    return int(val)


def _move_file_safely(src: Path, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / src.name
    if target.exists():
        stem = src.stem
        suffix = src.suffix
        target = dest_dir / f"{stem}_{int(time.time())}{suffix}"
    shutil.move(str(src), str(target))
    return target


def _mark_checker_file_posted(video_path: Path) -> str:
    """Đổi tên file video (và .txt đi kèm nếu có) thêm tiền tố [POSTED]_ sau khi đăng công khai lên Acc Clone."""
    if not video_path.exists():
        return str(video_path)
    if video_path.name.startswith("[POSTED]_"):
        return str(video_path)

    target_vid = video_path.with_name(f"[POSTED]_{video_path.name}")
    if target_vid.exists():
        ts = int(time.time())
        target_vid = video_path.with_name(f"[POSTED]_{ts}_{video_path.name}")

    shutil.move(str(video_path), str(target_vid))
    paired_txt = video_path.with_suffix(".txt")
    if paired_txt.exists():
        target_txt = target_vid.with_suffix(".txt")
        if not target_txt.exists():
            shutil.move(str(paired_txt), str(target_txt))
    return str(target_vid)


def _move_video_and_txt(video_path: Path, source_folder: Path, passed: bool) -> str:
    """Di chuyển file video (và file .txt cùng tên nếu có) vào _PASSED/ hoặc _FAILED/."""
    dest_dir = source_folder / ("_PASSED" if passed else "_FAILED")
    moved_video = _move_file_safely(video_path, dest_dir)
    paired_txt = video_path.with_suffix(".txt")
    if paired_txt.exists():
        try:
            _move_file_safely(paired_txt, dest_dir)
        except Exception as e:
            logger.warning(f"Không thể di chuyển file txt kèm theo {paired_txt.name}: {e}")
    return str(moved_video)


class VideoCheckerService:
    """
    Engine kiểm duyệt video Reup bằng Acc Clone TikTok (5-7 năm tuổi):
    - Quản lý đăng nhập tự động hoặc thủ công (profile & IP độc lập với dàn 20 nick chính)
    - Vòng 1: Bật 'Kiểm tra bản quyền nhạc' + 'Kiểm tra nội dung nhanh' trên TikTok Studio -> FAIL sớm nếu dính cảnh báo
    - Vòng 2: Đăng Công khai -> Chờ 10-15p -> Quét TikTok Studio Content kiểm tra cảnh báo nguyên tác & lượt xem -> Tự xóa bài
    - Tự phân loại file vào _PASSED/ hoặc _FAILED/
    """

    @staticmethod
    def set_live_state(checker_id: int, state: str, message: str, progress: int = 0, extra: Optional[Dict[str, Any]] = None):
        payload: Dict[str, Any] = {
            "checker_account_id": checker_id,
            "state": state,
            "message": message,
            "progress": progress,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        if extra:
            payload.update(extra)
        CHECKER_LIVE_STATES[checker_id] = payload

    @staticmethod
    def get_all_live_states() -> Dict[int, Dict[str, Any]]:
        return dict(CHECKER_LIVE_STATES)

    @staticmethod
    def stop_checker(checker_id: int) -> bool:
        CHECKER_STOP_FLAGS.add(checker_id)
        VideoCheckerService.set_live_state(checker_id, "STOPPING", "Đang nhận lệnh dừng phiên CHECK...", 99)
        return True

    @staticmethod
    def scan_source_folder(folder_path: str) -> Dict[str, Any]:
        root = Path(folder_path.strip())
        if not root.exists() or not root.is_dir():
            raise FileNotFoundError(f"Thư mục không tồn tại: {folder_path}")

        files = []
        posted_count = 0
        resolved_root = root.resolve()
        for entry in sorted(resolved_root.rglob("*"), key=lambda p: str(p.relative_to(resolved_root)).lower()):
            if not entry.is_file() or entry.suffix.lower() not in VIDEO_EXTENSIONS:
                continue
            rel_parts = entry.relative_to(resolved_root).parts
            if any(part in ("_PASSED", "_FAILED") for part in rel_parts[:-1]):
                continue
            if entry.name.startswith("[POSTED]_"):
                posted_count += 1
                continue
            stat = entry.stat()
            rel_path = str(entry.relative_to(resolved_root))
            files.append({
                "filename": entry.name,
                "rel_path": rel_path,
                "subfolder": str(entry.parent.relative_to(resolved_root)) if entry.parent != resolved_root else "",
                "full_path": str(entry.resolve()),
                "size_mb": round(stat.st_size / (1024 * 1024), 2),
                "has_txt": entry.with_suffix(".txt").exists(),
            })

        passed_dir = root / "_PASSED"
        failed_dir = root / "_FAILED"
        passed_count = len([p for p in passed_dir.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS]) if passed_dir.exists() else 0
        failed_count = len([p for p in failed_dir.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS]) if failed_dir.exists() else 0

        return {
            "folder_path": str(root.resolve()),
            "pending_count": len(files),
            "posted_count": posted_count,
            "passed_count": passed_count,
            "failed_count": failed_count,
            "files": files,
        }

    @classmethod
    async def _launch_checker_context(
        cls,
        checker: CheckerAccount,
        headless: bool = False,
        monitor: str = "secondary",
    ) -> Tuple[PatchrightAdapter, BrowserContext]:
        provider = PatchrightAdapter()
        fp = {}
        if checker.fingerprint_config_json:
            try:
                fp = json.loads(checker.fingerprint_config_json)
            except Exception:
                fp = {}
        debug_port = int(fp.get("debug_port", 9500 + checker.id))
        proxy_obj = build_proxy_object(checker)
        if proxy_obj is not None:
            await ProxyGuard.preflight_proxy_guard(proxy_obj)
        fp, _ = upgrade_fingerprint_preserve_identity(
            fp,
            account_id=9500 + int(checker.id or 0),
            engine="PATCHRIGHT",
            proxy_geo=build_proxy_geo_dict(proxy_obj),
        )
        debug_port = int(fp.get("debug_port", debug_port))

        window_bounds = None
        if not headless:
            left, top, w, h = get_screen_work_area(monitor=monitor)
            window_bounds = {
                "x": left + 40,
                "y": top + 40,
                "width": min(1280, max(960, int(w * 0.72))),
                "height": min(920, max(720, int(h * 0.88))),
            }

        profile_path = Path(checker.profile_dir_path).resolve() / "chromium"
        context = await provider.launch_custom(
            profile_path=profile_path,
            fingerprint=fp,
            proxy=proxy_obj,
            headless=headless,
            window_bounds=window_bounds,
            debug_port=debug_port,
            session_label=f"Checker #{checker.id}",
        )
        return provider, context

    @classmethod
    async def open_manual_browser(cls, checker_id: int, monitor: str = "secondary") -> Dict[str, Any]:
        """Mở trình duyệt thủ công cho Acc Clone CHECK (tiện đăng nhập QR / SĐT rồi bấm Lưu Cookie)."""
        if checker_id in ACTIVE_CHECKER_MANUAL_SESSIONS:
            return {"success": True, "message": f"Trình duyệt của Acc Clone #{checker_id} đang mở sẵn."}

        async with AsyncSessionLocal() as db:
            checker = await db.get(CheckerAccount, checker_id)
            if not checker:
                return {"success": False, "message": "Không tìm thấy Acc Clone CHECK."}
            checker.status = "MANUAL_OPEN"
            await db.commit()

        try:
            provider, context = await cls._launch_checker_context(checker, headless=False, monitor=monitor)
            if checker.credentials_encrypted:
                await inject_account_cookies(context, checker.credentials_encrypted)

            page = context.pages[0] if context.pages else await context.new_page()
            try:
                await page.goto("https://www.tiktok.com/tiktokstudio/upload", wait_until="domcontentloaded", timeout=30000)
            except Exception:
                try:
                    await page.goto("https://www.tiktok.com/login", wait_until="domcontentloaded", timeout=30000)
                except Exception:
                    pass
        except Exception:
            if "provider" in locals() and provider is not None:
                try:
                    await provider.close_context()
                except Exception:
                    pass
            async with AsyncSessionLocal() as db:
                chk = await db.get(CheckerAccount, checker_id)
                if chk and chk.status == "MANUAL_OPEN":
                    chk.status = "IDLE"
                    await db.commit()
            raise

        ACTIVE_CHECKER_MANUAL_SESSIONS[checker_id] = {
            "provider": provider,
            "context": context,
            "opened_at": datetime.now(timezone.utc).isoformat(),
        }

        def _on_manual_closed():
            ACTIVE_CHECKER_MANUAL_SESSIONS.pop(checker_id, None)
            cls.set_live_state(checker_id, "IDLE", "Trình duyệt thủ công đã đóng", 0)
            async def _cleanup_and_reset():
                try:
                    await provider.close_context()
                except Exception:
                    pass
                try:
                    async with AsyncSessionLocal() as db:
                        chk = await db.get(CheckerAccount, checker_id)
                        if chk and chk.status == "MANUAL_OPEN":
                            chk.status = "IDLE"
                            await db.commit()
                except Exception:
                    pass
            from app.core.async_utils import spawn_background_task
            spawn_background_task(_cleanup_and_reset(), name=f"checker_manual_close_{checker_id}")

        context.on("close", lambda: _on_manual_closed())
        cls.set_live_state(checker_id, "MANUAL_OPEN", "Trình duyệt đang mở thủ công — Đăng nhập xong bấm 'Lưu Cookie & Đóng'", 50)
        return {"success": True, "message": f"Đã mở trình duyệt cho Acc Clone #{checker_id} trên màn hình {monitor}."}

    @classmethod
    async def save_and_close_manual_browser(cls, checker_id: int) -> Dict[str, Any]:
        """Trích xuất cookie mới nhất từ cửa sổ thủ công của Acc Clone, cập nhật trạng thái LIVE và đóng trình duyệt."""
        sess = ACTIVE_CHECKER_MANUAL_SESSIONS.pop(checker_id, None)
        if not sess:
            return {"success": False, "message": f"Acc Clone #{checker_id} không có trình duyệt thủ công nào đang mở."}

        provider: PatchrightAdapter = sess["provider"]
        context: BrowserContext = sess["context"]
        page = context.pages[0] if context.pages else None

        is_live = False
        detected_username = None
        if page:
            try:
                eval_res = await AccountHealthCheckService.evaluate_page_status(page)
                is_live = eval_res.get("status") == "LIVE"
                detected_username = eval_res.get("username")
            except Exception:
                pass

        async with AsyncSessionLocal() as db:
            checker = await db.get(CheckerAccount, checker_id)
            if checker:
                new_enc = await extract_and_save_cookies(context, checker.credentials_encrypted)
                checker.credentials_encrypted = new_enc
                creds = decrypt_data(new_enc, as_json=True) or {}
                has_sid = bool(creds.get("sessionid"))
                checker.cookie_status = "LIVE" if (is_live or has_sid) else "EXPIRED"
                checker.status = "IDLE"
                if detected_username and not checker.username:
                    checker.username = detected_username
                await db.commit()
                final_cookie_status = checker.cookie_status
            else:
                final_cookie_status = "UNKNOWN"

        try:
            await provider.close_context()
        except Exception:
            pass

        cls.set_live_state(checker_id, "IDLE", f"Đã lưu phiên Acc Clone (Cookie: {final_cookie_status})", 100)
        return {
            "success": True,
            "cookie_status": final_cookie_status,
            "message": f"Đã lưu cookie Acc Clone #{checker_id} ({final_cookie_status}) và đóng trình duyệt.",
        }

    @classmethod
    async def auto_login_checker(
        cls,
        checker_id: int,
        headless: bool = False,
        monitor: str = "secondary",
        timeout_seconds: int = 180,
    ) -> Dict[str, Any]:
        """Tự động đăng nhập Acc Clone CHECK bằng Username/Email + Password + 2FA TOTP / Email OTP."""
        async with AsyncSessionLocal() as db:
            checker = await db.get(CheckerAccount, checker_id)
            if not checker:
                return {"success": False, "message": "Không tìm thấy Acc Clone CHECK."}
            creds = decrypt_data(checker.credentials_encrypted, as_json=True) or {}
            password = creds.get("password")
            email_cand = checker.email or creds.get("email")
            user_cand = checker.username or creds.get("username")
            two_fa_secret = creds.get("2fa") or creds.get("two_factor_secret") or creds.get("token")
            email_password = creds.get("email_password") or creds.get("email_pwd")
            login_identity = email_cand if (email_cand and "@" in email_cand) else (user_cand or "")

            if not login_identity or not password:
                return {"success": False, "message": "Thiếu Username/Email hoặc Mật khẩu để tự động đăng nhập. Hãy dùng nút 'Mở trình duyệt' đăng nhập thủ công."}

            checker.status = "RUNNING_LOGIN"
            await db.commit()

        cls.set_live_state(checker_id, "RUNNING_LOGIN", f"Đang mở trình duyệt đăng nhập {login_identity}...", 15)
        provider, context = await cls._launch_checker_context(checker, headless=headless, monitor=monitor)

        try:
            if checker.credentials_encrypted:
                await inject_account_cookies(context, checker.credentials_encrypted)

            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto("https://www.tiktok.com/login/phone-or-email/email", wait_until="domcontentloaded", timeout=35000)
            await asyncio.sleep(2.5)

            # Kiểm tra nếu cookie cũ vẫn đang LIVE
            eval_now = await AccountHealthCheckService.evaluate_page_status(page)
            if eval_now.get("status") != "LIVE":
                cls.set_live_state(checker_id, "RUNNING_LOGIN", "Đang điền tài khoản và mật khẩu...", 35)
                user_input = page.locator("input[name='username'], input[placeholder*='Email'], input[type='text']").first
                if await user_input.is_visible(timeout=8000):
                    await user_input.click()
                    await human_type(page, user_input, login_identity)
                    await asyncio.sleep(0.8)

                pwd_input = page.locator("input[type='password']").first
                if await pwd_input.is_visible(timeout=5000):
                    await pwd_input.click()
                    await human_type(page, pwd_input, password)
                    await asyncio.sleep(0.8)

                submit_btn = page.locator("button[type='submit'], button[data-e2e='login-button']").first
                if await submit_btn.is_visible(timeout=4000):
                    await submit_btn.click()

            start_t = time.time()
            totp_filled = False
            email_otp_started = False
            otp_task: Optional[asyncio.Task] = None
            is_oauth_ms = EmailOtpService.is_microsoft_token(two_fa_secret)
            can_email_otp = is_oauth_ms or (EmailOtpService.is_microsoft_email(email_cand) and bool(email_password))

            while time.time() - start_t < timeout_seconds:
                eval_res = await AccountHealthCheckService.evaluate_page_status(page)
                if eval_res.get("status") == "LIVE":
                    if otp_task and not otp_task.done():
                        otp_task.cancel()
                    await asyncio.sleep(1.5)
                    async with AsyncSessionLocal() as db:
                        chk = await db.get(CheckerAccount, checker_id)
                        if chk:
                            chk.credentials_encrypted = await extract_and_save_cookies(context, chk.credentials_encrypted)
                            chk.cookie_status = "LIVE"
                            chk.status = "IDLE"
                            if eval_res.get("username") and not chk.username:
                                chk.username = eval_res["username"]
                            await db.commit()
                    cls.set_live_state(checker_id, "IDLE", "Đăng nhập Acc Clone thành công! Cookie LIVE", 100)
                    return {"success": True, "cookie_status": "LIVE", "message": f"Acc Clone #{checker_id} đã đăng nhập thành công!"}

                # Bấm nút Email nếu gặp popup "Xác minh đó là bạn"
                if can_email_otp:
                    for fr in [page] + list(page.frames):
                        try:
                            vm = fr.locator("div:has-text('Xác minh đó là bạn'), div:has-text('Verify your identity')").first
                            if await vm.is_visible():
                                em_opt = fr.locator("div[role='button']:has-text('Email'), span:has-text('@outlook.com'), span:has-text('@hotmail.com')").last
                                if await em_opt.is_visible(timeout=1000):
                                    await em_opt.click(force=True)
                                    await asyncio.sleep(2.0)
                                break
                        except Exception:
                            continue

                # Kiểm tra ô nhập mã 6 số (2FA TOTP hoặc Email OTP)
                code_inp = page.locator("input[placeholder*='mã'], input[placeholder*='code'], input[maxlength='6']").first
                if await code_inp.is_visible():
                    if two_fa_secret and not is_oauth_ms and not totp_filled:
                        code = generate_totp_code(two_fa_secret)
                        if code:
                            await code_inp.fill(code)
                            totp_filled = True
                            cls.set_live_state(checker_id, "RUNNING_LOGIN", "Đã tự điền mã 2FA TOTP...", 75)
                            next_btn = page.locator("button[type='submit'], button:has-text('Tiếp'), button:has-text('Next'), button:has-text('Đăng nhập')").last
                            if await next_btn.is_visible(timeout=1500):
                                await next_btn.click()
                    elif can_email_otp and not email_otp_started:
                        email_otp_started = True
                        cls.set_live_state(checker_id, "RUNNING_LOGIN", "Đang tự động đọc OTP từ Email...", 70)
                        otp_task = asyncio.create_task(
                            EmailOtpService.fetch_tiktok_otp_smart(
                                refresh_token=two_fa_secret if is_oauth_ms else None,
                                email_addr=email_cand,
                                email_password=email_password,
                                context=context,
                                wait_seconds=60,
                            )
                        )
                    elif otp_task and otp_task.done():
                        code = otp_task.result()
                        if code:
                            await code_inp.fill(code)
                            otp_task = None
                            next_btn = page.locator("button[type='submit'], button:has-text('Tiếp'), button:has-text('Next')").last
                            if await next_btn.is_visible(timeout=1500):
                                await next_btn.click()

                if await page.locator(".secsdk_captcha_modal, div:has-text('Kéo thanh trượt')").first.is_visible():
                    cls.set_live_state(checker_id, "PAUSED_HUMAN", "Dính Captcha — Vui lòng kéo thanh trượt trên màn hình!", 60)

                await asyncio.sleep(2.0)

            async with AsyncSessionLocal() as db:
                chk = await db.get(CheckerAccount, checker_id)
                if chk:
                    chk.status = "IDLE"
                    await db.commit()
            cls.set_live_state(checker_id, "ERROR", "Hết thời gian chờ đăng nhập (180s).", 0)
            return {"success": False, "message": "Quá thời gian chờ đăng nhập (180s)."}
        except Exception as e:
            async with AsyncSessionLocal() as db:
                chk = await db.get(CheckerAccount, checker_id)
                if chk:
                    chk.status = "IDLE"
                    await db.commit()
            cls.set_live_state(checker_id, "ERROR", f"Lỗi login Acc Clone: {str(e)[:90]}", 0)
            return {"success": False, "message": str(e)}
        finally:
            try:
                await provider.close_context()
            except Exception:
                pass

    @staticmethod
    async def _dismiss_studio_popups(page: Page, accept_auto_check: bool = True) -> None:
        """Xử lý các popup trên TikTok Studio ('Bật kiểm tra nội dung tự động?' & 'Bổ sung tính năng chỉnh sửa mới')."""
        try:
            if await page.get_by_text("Bật kiểm tra nội dung tự động").first.is_visible(timeout=500):
                btn_text = "Bật" if accept_auto_check else "Hủy"
                btn = page.locator(f"button:has-text('{btn_text}')").last
                if await btn.is_visible(timeout=600):
                    await btn.click(force=True)
                    await asyncio.sleep(0.8)
        except Exception:
            pass

        for sel in (
            "button:has-text('Đã hiểu')",
            "button:has-text('Got it')",
            "div[role='dialog'] button[aria-label='Close']",
            "div[role='dialog'] button[aria-label='Đóng']",
            "div.TUXModal-closeButton",
        ):
            try:
                loc = page.locator(sel).first
                if await loc.is_visible(timeout=500):
                    await loc.click(force=True)
                    await asyncio.sleep(0.6)
            except Exception:
                pass

    @staticmethod
    async def _ensure_public_privacy(page: Page) -> None:
        """Đảm bảo quyền riêng tư bài đăng trên TikTok Studio là Công khai (Mọi người / Everyone)."""
        try:
            dropdown = page.locator(
                "[data-e2e='privacy_select'], "
                "div.TUXSelect:has-text('Mọi người'), "
                "div.TUXSelect:has-text('Chỉ mình'), "
                "div.TUXSelect:has-text('Everyone'), "
                "div.TUXSelect:has-text('Only you')"
            ).first
            if not await dropdown.is_visible(timeout=2000):
                return
            current_txt = (await dropdown.inner_text()).lower()
            if "mọi người" in current_txt or "everyone" in current_txt or "công khai" in current_txt:
                return
            await dropdown.click()
            await asyncio.sleep(0.8)
            pub_opt = page.locator(
                "div[role='option']:has-text('Mọi người'), "
                "div[role='option']:has-text('Everyone'), "
                "li:has-text('Mọi người'), "
                "li:has-text('Everyone')"
            ).first
            if await pub_opt.is_visible(timeout=2000):
                await pub_opt.click()
                await asyncio.sleep(0.6)
        except Exception as e:
            logger.debug(f"Checker ensure public privacy warning: {e}")

    @staticmethod
    async def _run_stage1_studio_checks(page: Page, checker_id: int) -> Tuple[str, str, str]:
        """
        Bật 2 công tắc 'Kiểm tra bản quyền nhạc' và 'Kiểm tra nội dung nhanh' trên TikTok Studio Upload,
        chờ chạy xong và đọc kết quả (music_status, content_status, detail_text).
        """
        async def _toggle_switch_by_label(label_keywords: Tuple[str, ...]) -> bool:
            for kw in label_keywords:
                try:
                    # Tìm container gần nhất chứa tiêu đề và switch
                    row = page.locator(f"div:has-text('{kw}')").filter(has=page.locator("input[type='checkbox'], [role='switch']")).last
                    if await row.count() == 0:
                        continue
                    sw = row.locator("[role='switch'], input[type='checkbox']").first
                    if not await sw.is_visible(timeout=1500):
                        continue
                    await sw.scroll_into_view_if_needed()
                    aria_checked = await sw.get_attribute("aria-checked")
                    is_checked = aria_checked == "true"
                    if aria_checked is None:
                        try:
                            is_checked = await sw.is_checked()
                        except Exception:
                            is_checked = False
                    if not is_checked:
                        await sw.click(force=True)
                        await asyncio.sleep(1.0)
                    return True
                except Exception:
                    continue
            return False

        music_toggled = await _toggle_switch_by_label(("Kiểm tra bản quyền nhạc", "Music copyright check", "Copyright check"))
        content_toggled = await _toggle_switch_by_label(("Kiểm tra nội dung nhanh", "Content check lite", "Content check"))

        # Xử lý modal xác nhận nếu TikTok hỏi "Bật kiểm tra..."
        try:
            turn_on = page.locator("div[role='dialog'] button:has-text('Bật'), div[role='dialog'] button:has-text('Turn on')").first
            if await turn_on.is_visible(timeout=1500):
                await turn_on.click(force=True)
                await asyncio.sleep(1.0)
        except Exception:
            pass

        if not music_toggled and not content_toggled:
            return "SKIPPED", "SKIPPED", "Không tìm thấy công tắc Kiểm tra trên giao diện TikTok Studio."

        # Chờ tối đa 75s cho trình kiểm tra chạy xong
        music_status = "CLEAN" if not music_toggled else "CHECKING"
        content_status = "CLEAN" if not content_toggled else "CHECKING"
        detail_notes: List[str] = []

        for _ in range(30):
            if checker_id in CHECKER_STOP_FLAGS:
                break
            try:
                section = page.locator("div:has-text('Kiểm tra bản quyền nhạc'), div:has-text('Kiểm tra nội dung nhanh'), div:has-text('Content check lite')").last
                sec_text = (await section.inner_text()) if await section.count() > 0 else (await page.inner_text("body"))
            except Exception:
                sec_text = ""

            low = sec_text.lower()
            still_checking = any(k in low for k in ("đang kiểm tra", "checking", "đang chạy kiểm tra", "in progress"))

            has_warning = any(k in low for k in (
                "phát hiện vấn đề",
                "có thể không đủ điều kiện",
                "không đủ điều kiện",
                "tắt tiếng",
                "bản quyền âm thanh",
                "vi phạm",
                "issues found",
                "may not be eligible",
                "copyright issue",
                "will be muted",
            ))
            has_clean = any(k in low for k in (
                "không tìm thấy vấn đề",
                "no issues found",
                "đủ điều kiện",
                "checks passed",
            ))

            if has_warning:
                if "nhạc" in low or "âm thanh" in low or "music" in low or "muted" in low:
                    music_status = "WARNING"
                if "đề xuất" in low or "nguyên tác" in low or "nội dung" in low or "eligible" in low or "content" in low:
                    content_status = "WARNING"
                if music_status != "WARNING" and content_status != "WARNING":
                    content_status = "WARNING"
                # Trích đoạn ngắn chứa cảnh báo
                snippet = " ".join(sec_text.split())[:280]
                detail_notes.append(snippet)
                break

            if has_clean and not still_checking:
                if music_toggled:
                    music_status = "CLEAN"
                if content_toggled:
                    content_status = "CLEAN"
                detail_notes.append("Vòng 1 sạch: TikTok Studio báo không tìm thấy vấn đề.")
                break

            await asyncio.sleep(2.5)

        if music_status == "CHECKING":
            music_status = "UNKNOWN"
        if content_status == "CHECKING":
            content_status = "UNKNOWN"

        return music_status, content_status, " | ".join(detail_notes) if detail_notes else "Đã hoàn tất chờ Vòng 1."

    @staticmethod
    async def _inspect_and_delete_on_studio_content(
        page: Page,
        caption_marker: str,
        auto_delete: bool = True,
    ) -> Tuple[int, Optional[str], bool]:
        """
        Mở https://www.tiktok.com/tiktokstudio/content, tìm bài đăng chứa caption_marker,
        đọc lượt xem + cảnh báo hạn chế hiển thị / không phải nguyên tác, rồi xóa bài nếu auto_delete=True.
        Trả về (views, violation_text, deleted).
        """
        await page.goto("https://www.tiktok.com/tiktokstudio/content", wait_until="domcontentloaded", timeout=35000)
        await asyncio.sleep(5.0)

        # Tìm hàng (row) chứa caption_marker hoặc đoạn tiêu đề; hỗ trợ cả table row lẫn div row mới của TikTok Studio
        target_row = None
        for r_sel in ("tr", "[role='row']", "div[class*='row']"):
            loc = page.locator(r_sel).filter(has_text=caption_marker).first
            try:
                if await loc.count() > 0 and await loc.is_visible(timeout=1500):
                    target_row = loc
                    break
            except Exception:
                continue

        if target_row is None:
            # Không fallback chọn nhầm hàng đầu tiên để tránh xóa nhầm clip khác của kênh!
            return 0, f"Không tìm thấy bài đăng khớp marker '{caption_marker}' trên TikTok Studio Content.", False

        row_text = ""
        try:
            row_text = await target_row.inner_text()
        except Exception:
            row_text = ""

        low_row = row_text.lower()
        found_violations = [kw for kw in VIOLATION_KEYWORDS if kw in low_row]
        violation_text: Optional[str] = None
        if found_violations:
            violation_text = f"Phát hiện cảnh báo trên TikTok Studio: {', '.join(found_violations)} ({' '.join(row_text.split())[:180]})"

        # Trích xuất số lượt xem từ các ô/cột hoặc aria-label trong hàng
        views = 0
        try:
            cells = target_row.locator("td, [role='cell']")
            cell_count = await cells.count()
            # Thường cột Views nằm ở cột số 3-5 (sau tiêu đề và quyền riêng tư)
            numeric_candidates: List[int] = []
            for idx in range(1, cell_count):
                c_txt = (await cells.nth(idx).inner_text()).strip()
                if re.fullmatch(r"\d+(?:[.,]\d+)?\s*[KMBkmb]?", c_txt):
                    numeric_candidates.append(_parse_view_number(c_txt))
            if numeric_candidates:
                views = numeric_candidates[0]
        except Exception:
            pass

        # Nếu vẫn chưa tìm ra, thử quét số đứng sau quyền riêng tư (vd: "Mọi người\n7\n0\n0")
        if views == 0:
            m_priv = re.search(r"(?:Mọi người|Chỉ mình bạn|Chỉ mình tôi|Bạn bè|Everyone|Only you|Friends)\s+(\d+(?:[.,]\d+)?[KMB]?)", row_text, re.I)
            if m_priv:
                views = _parse_view_number(m_priv.group(1))
        if views == 0:
            m_v = re.search(r"(\d+(?:[.,]\d+)?[KMB]?)\s*(?:lượt xem|views?)", row_text, re.I)
            if m_v:
                views = _parse_view_number(m_v.group(1))

        # Nâng cấp: Bấm vào nút Phân tích / Chi tiết (Analytics) của chính hàng đó để kiểm tra cờ "Không đủ điều kiện / Nguyên tác"
        if not violation_text:
            try:
                analytics_btn = target_row.locator(
                    "a[href*='/analytics'], "
                    "button[aria-label*='Analytics'], "
                    "button[aria-label*='Phân tích'], "
                    "button[aria-label*='Số liệu']"
                ).first
                if await analytics_btn.count() == 0:
                    # Trong bảng TikTok Studio Content, 4 nút hành động ở cuối hàng lần lượt là: Sửa, Phân tích (📊), Bình luận, Thêm (...)
                    action_btns = target_row.locator("button, a[role='button']")
                    btn_cnt = await action_btns.count()
                    if btn_cnt >= 4:
                        analytics_btn = action_btns.nth(btn_cnt - 3)

                if await analytics_btn.count() > 0 and await analytics_btn.is_visible(timeout=1500):
                    await analytics_btn.click(force=True)
                    await asyncio.sleep(3.5)
                    detail_text = await page.inner_text("body")
                    low_detail = detail_text.lower()
                    detail_violations = [kw for kw in VIOLATION_KEYWORDS if kw in low_detail]
                    if detail_violations:
                        violation_text = (
                            f"Phát hiện cảnh báo trong trang Phân tích Video: {', '.join(detail_violations)} "
                            f"({' '.join(detail_text.split())[:220]})"
                        )
                    # Quay lại danh sách Content để sẵn sàng kiểm tra tiếp
                    if "/tiktokstudio/content" not in (page.url or "").lower():
                        await page.goto("https://www.tiktok.com/tiktokstudio/content", wait_until="domcontentloaded", timeout=35000)
                        await asyncio.sleep(3.0)
            except Exception as an_err:
                logger.debug(f"Không đọc được trang Phân tích chi tiết của {caption_marker}: {an_err}")

        # Tự động xóa bài đăng khỏi Acc Clone (chỉ chạy khi bật auto_delete=True)
        deleted = False
        if auto_delete:
            try:
                await target_row.hover()
                await asyncio.sleep(0.8)
                more_btn = target_row.locator(
                    "button[aria-label*='More'], "
                    "button[aria-label*='Thêm'], "
                    "button[data-e2e*='more'], "
                    "button:has(svg)"
                ).last
                if await more_btn.is_visible(timeout=2500):
                    await more_btn.click(force=True)
                    await asyncio.sleep(1.0)

                del_opt = page.locator(
                    "div[role='menuitem']:has-text('Xóa'), "
                    "div[role='menuitem']:has-text('Delete'), "
                    "button:has-text('Xóa'), "
                    "button:has-text('Delete'), "
                    "span:has-text('Xóa'), "
                    "span:has-text('Delete')"
                ).last
                if await del_opt.is_visible(timeout=2500):
                    await del_opt.click(force=True)
                    await asyncio.sleep(1.0)

                    confirm_del = page.locator(
                        "div[role='dialog'] button:has-text('Xóa'), "
                        "div[role='dialog'] button:has-text('Delete')"
                    ).last
                    if await confirm_del.is_visible(timeout=3000):
                        await confirm_del.click(force=True)
                        await asyncio.sleep(2.5)
                        deleted = True
            except Exception as e:
                logger.warning(f"Không thể tự động xóa bài {caption_marker} trên Acc Clone: {e}")

        return views, violation_text, deleted

    @staticmethod
    async def _scan_system_notifications(page: Page) -> Optional[str]:
        """
        Mở mục Thông báo / System Notifications trên tiktok.com để bắt cảnh báo
        'Không đủ điều kiện / Nội dung không phải là nguyên tác' mà TikTok ẩn trên Studio Web.
        """
        try:
            await page.goto("https://www.tiktok.com", wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(3.0)

            notif_selectors = (
                "[data-e2e='nav-notifications']",
                "button[aria-label*='Thông báo']",
                "button[aria-label*='Notifications']",
                "button[aria-label*='Hộp thư']",
                "button[aria-label*='Inbox']",
            )
            opened = False
            for sel in notif_selectors:
                loc = page.locator(sel).first
                if await loc.count() > 0 and await loc.is_visible(timeout=1500):
                    await loc.click(force=True)
                    opened = True
                    await asyncio.sleep(2.5)
                    break

            if not opened:
                return None

            # Thử bấm tab 'Thông báo hệ thống' / 'System notifications' nếu có
            for sys_sel in (
                "div:has-text('Thông báo hệ thống')",
                "span:has-text('Thông báo hệ thống')",
                "div:has-text('System notifications')",
                "span:has-text('System notifications')",
                "div:has-text('Cập nhật tài khoản')",
                "div:has-text('Account updates')",
            ):
                loc = page.locator(sys_sel).last
                try:
                    if await loc.count() > 0 and await loc.is_visible(timeout=1000):
                        await loc.click(force=True)
                        await asyncio.sleep(2.0)
                        break
                except Exception:
                    pass

            notif_text = await page.inner_text("body")
            low_notif = notif_text.lower()
            hits = [kw for kw in VIOLATION_KEYWORDS if kw in low_notif]
            if hits:
                return f"Cảnh báo từ Thông báo hệ thống TikTok: {', '.join(hits)}"
        except Exception as e:
            logger.debug(f"Lỗi quét thông báo hệ thống TikTok: {e}")
        return None

    @classmethod
    async def check_published_on_clone(
        cls,
        checker_account_id: int,
        auto_delete: bool = False,
        min_views: int = 5,
        headless: bool = False,
        monitor: str = "secondary",
    ) -> Dict[str, Any]:
        """
        Khâu CHECK riêng: mở TikTok Studio Content của Acc Clone để đọc lại toàn bộ bài đã đăng
        (view, cảnh báo nguyên tác/hạn chế hiển thị), đối chiếu cập nhật các bản ghi đang chờ/lỗi và xóa nếu chọn.
        """
        async with AsyncSessionLocal() as db:
            checker = await db.get(CheckerAccount, checker_account_id)
            if not checker:
                return {"success": False, "message": "Không tìm thấy Acc Clone CHECK."}
            rec_res = await db.execute(
                select(VideoCheckRecord)
                .where(VideoCheckRecord.checker_account_id == checker_account_id)
                .order_by(VideoCheckRecord.id.desc())
                .limit(20)
            )
            recent_records = list(rec_res.scalars().all())

        cls.set_live_state(checker_account_id, "CHECKING", "Đang mở TikTok Studio Content (Khâu CHECK riêng)...", 30)
        provider, context = await cls._launch_checker_context(checker, headless=headless, monitor=monitor)
        updated_count = 0
        items_summary: List[Dict[str, Any]] = []

        try:
            if checker.credentials_encrypted:
                await inject_account_cookies(context, checker.credentials_encrypted)

            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto("https://www.tiktok.com/tiktokstudio/content", wait_until="domcontentloaded", timeout=35000)
            await asyncio.sleep(5.0)

            if "/login" in (page.url or "").lower():
                return {"success": False, "message": "Acc Clone bị hết hạn phiên (EXPIRED), vui lòng đăng nhập lại."}

            body_text = await page.inner_text("body")
            for rec in recent_records:
                marker = rec.post_caption_marker or ""
                title_prefix = Path(rec.original_filename).stem[:24].strip()
                matched_term = None
                if marker and marker in body_text:
                    matched_term = marker
                elif title_prefix and title_prefix in body_text:
                    matched_term = title_prefix
                if not matched_term:
                    continue

                views, violation_text, deleted = await cls._inspect_and_delete_on_studio_content(
                    page=page,
                    caption_marker=matched_term,
                    auto_delete=auto_delete,
                )
                new_verdict = "FAIL" if (violation_text or views < min_views) else "PASS"
                new_reason = violation_text or (
                    f"CHECK riêng: Đạt {views} view, không có cảnh báo nguyên tác."
                    if new_verdict == "PASS"
                    else f"CHECK riêng: Chỉ đạt {views} view (< tối thiểu {min_views} view)."
                )
                async with AsyncSessionLocal() as db:
                    db_rec = await db.get(VideoCheckRecord, rec.id)
                    if db_rec:
                        db_rec.stage2_views = views
                        db_rec.stage2_violation_text = violation_text
                        db_rec.post_deleted_from_clone = deleted or db_rec.post_deleted_from_clone
                        db_rec.verdict = new_verdict
                        db_rec.verdict_reason = new_reason
                        await db.commit()
                updated_count += 1
                items_summary.append({"record_id": rec.id, "filename": rec.original_filename, "views": views, "verdict": new_verdict})

            # Quét thêm Hộp thông báo hệ thống trên tiktok.com để phát hiện cảnh báo nguyên tác/hạn chế hiển thị
            sys_warning = await cls._scan_system_notifications(page)
            if sys_warning and recent_records:
                latest_rec = recent_records[0]
                async with AsyncSessionLocal() as db:
                    db_rec = await db.get(VideoCheckRecord, latest_rec.id)
                    if db_rec and db_rec.verdict != "FAIL":
                        db_rec.stage2_violation_text = sys_warning
                        db_rec.verdict = "FAIL"
                        db_rec.verdict_reason = sys_warning
                        await db.commit()

            cls.set_live_state(checker_account_id, "IDLE", f"Hoàn tất CHECK riêng: đã cập nhật {updated_count} bài đăng", 100)
            return {
                "success": True,
                "updated_count": updated_count,
                "items": items_summary,
                "message": f"Đã kiểm tra lại Studio Content và cập nhật {updated_count} video trên Acc Clone #{checker_account_id}.",
            }
        except Exception as e:
            cls.set_live_state(checker_account_id, "ERROR", f"Lỗi CHECK riêng: {str(e)[:80]}", 0)
            return {"success": False, "message": f"Lỗi khi CHECK riêng: {e}"}
        finally:
            try:
                await provider.close_context()
            except Exception:
                pass

    @classmethod
    async def hide_all_videos_private(
        cls,
        checker_account_id: int,
        headless: bool = False,
        monitor: str = "secondary",
    ) -> Dict[str, Any]:
        """Mở trực tiếp TikTok Studio Content của Acc Clone và chuyển toàn bộ clip Công khai sang Riêng tư."""
        async with AsyncSessionLocal() as db:
            checker = await db.get(CheckerAccount, checker_account_id)
            if not checker:
                return {"success": False, "message": "Không tìm thấy Acc Clone CHECK."}
            if checker.status == "CHECKING":
                return {"success": False, "message": f"Acc Clone #{checker_account_id} đang chạy tác vụ khác. Hãy chờ xong hoặc bấm Dừng."}
            checker.status = "CHECKING"
            await db.commit()

        CHECKER_STOP_FLAGS.discard(checker_account_id)
        cls.set_live_state(
            checker_account_id,
            "CHECKING",
            "Đang mở TikTok Studio Content để ẩn toàn bộ clip sang Riêng tư...",
            5,
            extra={"total": 0, "current_index": 0, "action": "hide_all_private"},
        )
        asyncio.create_task(
            cls._execute_hide_all_private_worker(
                checker_account_id=checker_account_id,
                headless=False if headless is None else headless,
                monitor=monitor,
            )
        )
        return {
            "success": True,
            "message": f"Đã mở trình duyệt ẩn toàn bộ clip Công khai sang Riêng tư cho Acc Clone #{checker_account_id}.",
        }

    @classmethod
    async def _execute_hide_all_private_worker(
        cls,
        checker_account_id: int,
        headless: bool,
        monitor: str,
    ) -> None:
        from app.services.analytics_service import AnalyticsService

        provider: Optional[PatchrightAdapter] = None
        context: Optional[BrowserContext] = None
        hidden_count = 0
        failed_count = 0

        try:
            async with AsyncSessionLocal() as db:
                checker = await db.get(CheckerAccount, checker_account_id)
                if not checker:
                    return

            provider, context = await cls._launch_checker_context(checker, headless=headless, monitor=monitor)
            if checker.credentials_encrypted:
                await inject_account_cookies(context, checker.credentials_encrypted)

            page = context.pages[0] if context.pages else await context.new_page()
            page.set_default_timeout(25000)

            await page.goto("https://www.tiktok.com/tiktokstudio/content", wait_until="domcontentloaded", timeout=35000)
            ready_state = await AnalyticsService._wait_for_studio_content_ready(page, checker_account_id, timeout_sec=22.0)

            if ready_state == "EXPIRED" or "/login" in (page.url or "").lower():
                async with AsyncSessionLocal() as db:
                    chk = await db.get(CheckerAccount, checker_account_id)
                    if chk:
                        chk.cookie_status = "EXPIRED"
                        await db.commit()
                cls.set_live_state(
                    checker_account_id,
                    "ERROR",
                    "Cookie Acc Clone hết hạn (EXPIRED), vui lòng đăng nhập lại.",
                    0,
                )
                return

            if ready_state == "EMPTY":
                cls.set_live_state(
                    checker_account_id,
                    "IDLE",
                    "Acc Clone chưa có bài đăng nào trên TikTok Studio Content.",
                    100,
                )
                return

            def _on_hide_progress(ev: Dict[str, Any]) -> None:
                total_f = max(1, int(ev.get("total_found") or 1))
                done_cnt = int(ev.get("hidden_count") or 0) + int(ev.get("failed_count") or 0)
                title = str(ev.get("title") or "")
                cls.set_live_state(
                    checker_account_id,
                    "CHECKING",
                    f"[Trang {ev.get('page_num', 1)} • Lượt {ev.get('pass_num', 1)} • Đã ẩn {ev.get('hidden_count', 0)}/{total_f}] Đang ẩn: {title[:38]}...",
                    min(92, 10 + int(done_cnt / total_f * 80)),
                    extra={
                        "total": total_f,
                        "current_index": done_cnt + 1,
                        "current_file": title[:60],
                        "action": "hide_all_private",
                    },
                )

            sweep_res = await AnalyticsService._sweep_and_hide_studio_videos(
                page=page,
                account_id=checker_account_id,
                mode="all",
                stop_check=lambda: checker_account_id in CHECKER_STOP_FLAGS,
                on_progress=_on_hide_progress,
            )
            hidden_count = len(sweep_res["hidden_titles"])
            failed_count = int(sweep_res["failed_count"])
            total_found_public = max(int(sweep_res["total_matched"]), hidden_count + failed_count)

            latest_cookie_enc = await extract_and_save_cookies(context, checker.credentials_encrypted)
            async with AsyncSessionLocal() as db:
                chk = await db.get(CheckerAccount, checker_account_id)
                if chk:
                    chk.credentials_encrypted = latest_cookie_enc
                    chk.cookie_status = "LIVE"
                    chk.status = "IDLE"
                    await db.commit()

            if total_found_public == 0:
                summary = "Không có clip công khai nào cần ẩn (toàn bộ đã ở Riêng tư)."
            else:
                summary = f"Hoàn tất ẩn riêng tư: {hidden_count}/{total_found_public} clip"
                if failed_count > 0:
                    summary += f" (lỗi {failed_count})"
                if checker_account_id in CHECKER_STOP_FLAGS:
                    summary = f"Đã dừng ẩn riêng tư: {hidden_count}/{total_found_public} clip"

            cls.set_live_state(
                checker_account_id,
                "IDLE",
                summary,
                100,
                extra={"total": total_found_public, "current_index": hidden_count + failed_count, "action": "hide_all_private"},
            )
        except Exception as exc:
            logger.error(f"Checker #{checker_account_id} lỗi ẩn riêng tư full clip: {exc}")
            cls.set_live_state(checker_account_id, "ERROR", f"Lỗi ẩn riêng tư: {str(exc)[:100]}", 0)
        finally:
            CHECKER_STOP_FLAGS.discard(checker_account_id)
            if provider:
                try:
                    await provider.close_context()
                except Exception:
                    pass
            async with AsyncSessionLocal() as db:
                chk = await db.get(CheckerAccount, checker_account_id)
                if chk and chk.status == "CHECKING":
                    chk.status = "IDLE"
                    await db.commit()

    @staticmethod
    async def _advance_studio_content_page(page: Page, next_page_num: int) -> bool:
        """Tìm và bấm nút sang trang tiếp theo / Xem thêm trên TikTok Studio Content nếu còn."""
        next_selectors = (
            "button:has-text('Xem thêm')",
            "button:has-text('Tải thêm')",
            "button:has-text('Load more')",
            "button[aria-label*='Next' i]",
            "button[aria-label*='Trang tiếp' i]",
            "button[aria-label*='Sau' i]",
            "[class*='pagination' i] button:last-of-type",
            f"[class*='pagination' i] button:text-is('{next_page_num}')",
            f"nav button:text-is('{next_page_num}')",
        )
        for sel in next_selectors:
            try:
                btn = page.locator(sel).last
                if await btn.count() > 0 and await btn.is_visible(timeout=500):
                    disabled_attr = await btn.get_attribute("disabled")
                    aria_disabled = await btn.get_attribute("aria-disabled")
                    if disabled_attr is not None or aria_disabled == "true" or not await btn.is_enabled():
                        continue
                    await btn.scroll_into_view_if_needed()
                    await btn.click()
                    return True
            except Exception:
                continue
        return False

    @classmethod
    async def run_check_batch(
        cls,
        checker_account_id: int,
        source_folder: str,
        selected_files: Optional[List[str]] = None,
        publish_only: bool = True,
        interval_min_seconds: int = 60,
        interval_max_seconds: int = 120,
        use_ffmpeg_render: bool = False,
        enable_stage1_checks: bool = False,
        wait_minutes: float = 12.0,
        min_views: int = 5,
        auto_delete_after_check: bool = False,
        move_files_to_folders: bool = False,
        headless: bool = False,
        monitor: str = "secondary",
    ) -> Dict[str, Any]:
        """Khởi chạy hàng đợi đăng/CHECK lần lượt từng video trên Acc Clone ở background task."""
        scan = cls.scan_source_folder(source_folder)
        all_files = scan["files"]
        if selected_files:
            wanted = set(selected_files)
            target_files = [
                f for f in all_files
                if f.get("rel_path") in wanted or f["filename"] in wanted
            ]
        else:
            target_files = all_files

        if not target_files:
            return {"success": False, "message": "Không tìm thấy file video nào phù hợp trong thư mục nguồn."}

        async with AsyncSessionLocal() as db:
            checker = await db.get(CheckerAccount, checker_account_id)
            if not checker:
                return {"success": False, "message": "Không tìm thấy Acc Clone CHECK."}
            if checker.status == "CHECKING":
                return {"success": False, "message": f"Acc Clone #{checker_account_id} đang chạy CHECK dở. Hãy chờ xong hoặc bấm Dừng."}
            checker.status = "CHECKING"
            await db.commit()

        CHECKER_STOP_FLAGS.discard(checker_account_id)
        cls.set_live_state(
            checker_account_id,
            "CHECKING",
            f"Bắt đầu đăng công khai {len(target_files)} video..." if publish_only else f"Bắt đầu kiểm tra {len(target_files)} video...",
            5,
            extra={
                "total": len(target_files),
                "current_index": 0,
                "current_file": target_files[0]["filename"],
                "source_folder": scan["folder_path"],
            },
        )

        asyncio.create_task(
            cls._execute_batch_worker(
                checker_account_id=checker_account_id,
                source_folder=Path(scan["folder_path"]),
                target_files=target_files,
                publish_only=publish_only,
                interval_min_seconds=min(interval_min_seconds, interval_max_seconds),
                interval_max_seconds=max(interval_min_seconds, interval_max_seconds),
                use_ffmpeg_render=use_ffmpeg_render,
                enable_stage1_checks=enable_stage1_checks,
                wait_minutes=wait_minutes,
                min_views=min_views,
                auto_delete_after_check=auto_delete_after_check,
                move_files_to_folders=move_files_to_folders,
                headless=headless,
                monitor=monitor,
            )
        )

        return {
            "success": True,
            "total_queued": len(target_files),
            "message": f"Đã khởi chạy đăng công khai {len(target_files)} video (giãn cách 1-2 phút) trên Acc Clone #{checker_account_id}.",
        }

    @classmethod
    async def _execute_batch_worker(
        cls,
        checker_account_id: int,
        source_folder: Path,
        target_files: List[Dict[str, Any]],
        publish_only: bool,
        interval_min_seconds: int,
        interval_max_seconds: int,
        use_ffmpeg_render: bool,
        enable_stage1_checks: bool,
        wait_minutes: float,
        min_views: int,
        auto_delete_after_check: bool,
        move_files_to_folders: bool,
        headless: bool,
        monitor: str,
    ) -> None:
        provider: Optional[PatchrightAdapter] = None
        context: Optional[BrowserContext] = None
        passed_total = 0
        failed_total = 0

        try:
            async with AsyncSessionLocal() as db:
                checker = await db.get(CheckerAccount, checker_account_id)
                if not checker:
                    return

            provider, context = await cls._launch_checker_context(checker, headless=headless, monitor=monitor)
            if checker.credentials_encrypted:
                await inject_account_cookies(context, checker.credentials_encrypted)

            page = context.pages[0] if context.pages else await context.new_page()
            temp_dir = DATA_DIR / "temp_check"
            temp_dir.mkdir(parents=True, exist_ok=True)

            for idx, f_info in enumerate(target_files, start=1):
                if checker_account_id in CHECKER_STOP_FLAGS:
                    break

                filename = f_info["filename"]
                orig_path = Path(f_info["full_path"])
                if not orig_path.exists():
                    continue

                marker = f"chk{uuid.uuid4().hex[:6]}"

                # Tạo bản ghi VideoCheckRecord ở trạng thái RUNNING
                async with AsyncSessionLocal() as db:
                    rec = VideoCheckRecord(
                        checker_account_id=checker_account_id,
                        source_folder=str(source_folder),
                        original_filename=filename,
                        original_path=str(orig_path),
                        used_ffmpeg_render=use_ffmpeg_render,
                        post_caption_marker=marker,
                        wait_minutes=wait_minutes,
                        min_views_required=min_views,
                        verdict="RUNNING",
                        verdict_reason="Đang chuẩn bị tải video lên TikTok Studio...",
                    )
                    db.add(rec)
                    await db.commit()
                    await db.refresh(rec)
                    record_id = rec.id

                temp_rendered: Optional[Path] = None
                try:
                    cls.set_live_state(
                        checker_account_id,
                        "CHECKING",
                        f"[{idx}/{len(target_files)}] Đang chuẩn bị file {filename}...",
                        int((idx - 1) / len(target_files) * 100) + 5,
                        extra={
                            "total": len(target_files),
                            "current_index": idx,
                            "current_file": f_info.get("rel_path") or filename,
                            "source_folder": str(orig_path.parent),
                        },
                    )

                    upload_path = orig_path
                    if use_ffmpeg_render:
                        temp_rendered = temp_dir / f"check_{marker}_{filename}"
                        await asyncio.to_thread(video_processor.process_video_for_upload, orig_path, temp_rendered)
                        upload_path = temp_rendered

                    await page.goto("https://www.tiktok.com/tiktokstudio/upload", wait_until="domcontentloaded", timeout=35000)
                    await asyncio.sleep(3.0)

                    # Kiểm tra xem có bị văng ra trang login không
                    if "/login" in (page.url or "").lower():
                        raise RuntimeError("Acc Clone đã bị hết hạn phiên đăng nhập (EXPIRED). Hãy đăng nhập lại trước khi CHECK.")

                    # Đóng các popup trước khi upload ("Bật kiểm tra nội dung tự động?" & "Bổ sung tính năng chỉnh sửa mới")
                    await cls._dismiss_studio_popups(page, enable_stage1_checks)

                    # Upload file vào input
                    file_input = page.locator("input[type='file']").first
                    await file_input.set_input_files(str(upload_path.resolve()))
                    cls.set_live_state(
                        checker_account_id,
                        "CHECKING",
                        f"[{idx}/{len(target_files)}] Đang tải lên TikTok Studio: {filename}...",
                        25,
                        extra={
                            "total": len(target_files),
                            "current_index": idx,
                            "current_file": f_info.get("rel_path") or filename,
                            "source_folder": str(orig_path.parent),
                        },
                    )
                    await asyncio.sleep(5.0)
                    # Đóng lại các popup nếu TikTok bật lên sau khi chọn file
                    await cls._dismiss_studio_popups(page, enable_stage1_checks)

                    # Điền caption: ưu tiên nội dung từ file .txt đi kèm, fallback tên file
                    caption_text = orig_path.stem[:55] if publish_only else f"#{marker} {orig_path.stem[:55]}"
                    paired_txt = orig_path.with_suffix(".txt")
                    if paired_txt.exists():
                        try:
                            txt_raw = paired_txt.read_text(encoding="utf-8", errors="ignore").strip()
                            if txt_raw:
                                caption_text = txt_raw[:150] if publish_only else f"#{marker} {txt_raw[:80]}"
                        except Exception:
                            pass

                    caption_box = page.locator("div[contenteditable='true']").first
                    if await caption_box.is_visible(timeout=12000):
                        await caption_box.click()
                        await page.keyboard.press("Control+A")
                        await page.keyboard.press("Backspace")
                        await page.keyboard.type(caption_text, delay=25)
                        await asyncio.sleep(1.0)

                    # Luôn đảm bảo chế độ Công khai (Everyone / Mọi người)
                    await cls._ensure_public_privacy(page)

                    # --- VÒNG 1 (chỉ chạy khi tắt chế độ tối giản publish_only) ---
                    s1_music, s1_content, s1_detail = "SKIPPED", "SKIPPED", "Chế độ đăng thẳng công khai."
                    if not publish_only and enable_stage1_checks:
                        cls.set_live_state(
                            checker_account_id,
                            "CHECKING",
                            f"[{idx}/{len(target_files)}] Vòng 1: Đang chạy Kiểm tra bản quyền & nội dung nhanh...",
                            40,
                            extra={"total": len(target_files), "current_index": idx, "current_file": filename},
                        )
                        s1_music, s1_content, s1_detail = await cls._run_stage1_studio_checks(page, checker_account_id)

                    if not publish_only and (s1_music == "WARNING" or s1_content == "WARNING"):
                        final_path = _move_video_and_txt(orig_path, source_folder, passed=False) if move_files_to_folders else str(orig_path)
                        failed_total += 1
                        async with AsyncSessionLocal() as db:
                            r = await db.get(VideoCheckRecord, record_id)
                            if r:
                                r.stage1_music_status = s1_music
                                r.stage1_content_status = s1_content
                                r.stage1_detail = s1_detail
                                r.posted_public = False
                                r.verdict = "FAIL"
                                r.verdict_reason = f"Dính cảnh báo ngay Vòng 1 (Nhạc: {s1_music} | Nội dung: {s1_content}) — Đã hủy không đăng."
                                r.final_path = final_path
                            chk = await db.get(CheckerAccount, checker_account_id)
                            if chk:
                                chk.total_checked_videos = (chk.total_checked_videos or 0) + 1
                                chk.last_checked_at = datetime.now(timezone.utc)
                            await db.commit()
                        continue

                    # --- VÒNG 2: Đăng Công khai -> Chờ wait_minutes -> Quét TikTok Studio Content -> Xóa bài ---
                    cls.set_live_state(
                        checker_account_id,
                        "CHECKING",
                        f"[{idx}/{len(target_files)}] Qua Vòng 1! Đang bấm Đăng Công khai lên Acc Clone...",
                        55,
                        extra={"total": len(target_files), "current_index": idx, "current_file": filename},
                    )
                    posted = False
                    post_selectors = (
                        "[data-e2e='post_video_button']",
                        "button:has-text('Đăng'):not([disabled])",
                        "button:has-text('Post'):not([disabled])",
                    )
                    for _ in range(35):
                        if checker_account_id in CHECKER_STOP_FLAGS:
                            break
                        for p_sel in post_selectors:
                            btn = page.locator(p_sel).first
                            try:
                                if await btn.is_visible(timeout=500) and await btn.is_enabled():
                                    await btn.scroll_into_view_if_needed()
                                    await btn.click()
                                    posted = True
                                    break
                            except Exception:
                                pass
                        if posted:
                            break
                        await asyncio.sleep(2.0)

                    if not posted:
                        raise RuntimeError("Không thể bấm nút Đăng trên TikTok Studio (quá thời gian chờ).")

                    # Bấm xác nhận phụ nếu TikTok hỏi "Đăng ngay" / "Post now"
                    await asyncio.sleep(2.0)
                    for m_sel in ("div[role='dialog'] button:has-text('Đăng ngay')", "div[role='dialog'] button:has-text('Post now')"):
                        try:
                            mb = page.locator(m_sel).last
                            if await mb.is_visible(timeout=1500):
                                await mb.click()
                                break
                        except Exception:
                            pass

                    if publish_only:
                        # Bắt buộc xác nhận đã đăng xong từ TikTok Studio (tối đa ~24s) trước khi đánh dấu [POSTED]_
                        confirmed_pub = False
                        for _ in range(12):
                            cur_u = (page.url or "").lower()
                            if "/tiktokstudio/content" in cur_u or "/manage" in cur_u:
                                confirmed_pub = True
                                break
                            try:
                                if await page.locator("text='Manage your posts', text='Quản lý bài đăng', text='Video của bạn đã được tải lên', text='Video của bạn đang được tải lên'").first.is_visible(timeout=600):
                                    confirmed_pub = True
                                    break
                            except Exception:
                                pass
                            await asyncio.sleep(2.0)

                        if not confirmed_pub:
                            raise RuntimeError("Không nhận được xác nhận đăng thành công từ TikTok Studio sau 24s (không đánh dấu [POSTED]_).")

                        marked_path = _mark_checker_file_posted(orig_path)
                        passed_total += 1
                        async with AsyncSessionLocal() as db:
                            r = await db.get(VideoCheckRecord, record_id)
                            if r:
                                r.stage1_music_status = "SKIPPED"
                                r.stage1_content_status = "SKIPPED"
                                r.posted_public = True
                                r.verdict = "POSTED"
                                r.verdict_reason = "Đã đăng Công khai lên Acc Clone và đánh dấu [POSTED]_."
                                r.final_path = marked_path
                            chk = await db.get(CheckerAccount, checker_account_id)
                            if chk:
                                latest_cookie_enc = await extract_and_save_cookies(context, chk.credentials_encrypted)
                                chk.credentials_encrypted = latest_cookie_enc
                                checker.credentials_encrypted = latest_cookie_enc
                                chk.cookie_status = "LIVE"
                                chk.total_checked_videos = (chk.total_checked_videos or 0) + 1
                                chk.last_checked_at = datetime.now(timezone.utc)
                            await db.commit()

                        cls.set_live_state(
                            checker_account_id,
                            "CHECKING",
                            f"[{idx}/{len(target_files)}] Đã đăng Công khai xong: {filename}",
                            int((idx / len(target_files)) * 90),
                            extra={
                                "total": len(target_files),
                                "current_index": idx,
                                "current_file": filename,
                                "source_folder": str(source_folder),
                            },
                        )

                        if idx < len(target_files) and checker_account_id not in CHECKER_STOP_FLAGS:
                            wait_sec = random.randint(max(5, interval_min_seconds), max(5, interval_max_seconds))
                            for elapsed in range(0, wait_sec, 5):
                                if checker_account_id in CHECKER_STOP_FLAGS:
                                    break
                                rem_sec = max(0, wait_sec - elapsed)
                                rem_m, rem_s = divmod(rem_sec, 60)
                                cls.set_live_state(
                                    checker_account_id,
                                    "CHECKING",
                                    f"[{idx}/{len(target_files)}] Giãn cách trước clip tiếp theo: còn {rem_m:02d}:{rem_s:02d}...",
                                    int((idx / len(target_files)) * 90),
                                    extra={
                                        "total": len(target_files),
                                        "current_index": idx,
                                        "current_file": filename,
                                        "remaining_seconds": rem_sec,
                                        "source_folder": str(source_folder),
                                    },
                                )
                                await asyncio.sleep(min(5, rem_sec))
                        continue

                    # Cập nhật DB là đã đăng công khai
                    async with AsyncSessionLocal() as db:
                        r = await db.get(VideoCheckRecord, record_id)
                        if r:
                            r.stage1_music_status = s1_music
                            r.stage1_content_status = s1_content
                            r.stage1_detail = s1_detail
                            r.posted_public = True
                            r.verdict_reason = f"Đã đăng Công khai (#{marker}), đang chờ {wait_minutes:.0f} phút để TikTok quét sâu..."
                            await db.commit()

                    # Đếm ngược chờ TikTok AI quét sâu & phân phối view (có thể dừng bất kỳ lúc nào)
                    total_wait_sec = int(wait_minutes * 60)
                    for elapsed in range(0, total_wait_sec, 5):
                        if checker_account_id in CHECKER_STOP_FLAGS:
                            break
                        rem_sec = max(0, total_wait_sec - elapsed)
                        rem_m, rem_s = divmod(rem_sec, 60)
                        cls.set_live_state(
                            checker_account_id,
                            "CHECKING",
                            f"[{idx}/{len(target_files)}] Đang chờ TikTok quét Vòng 2 ({filename}): còn {rem_m:02d}:{rem_s:02d}...",
                            55 + int((elapsed / max(1, total_wait_sec)) * 30),
                            extra={"total": len(target_files), "current_index": idx, "current_file": filename, "remaining_seconds": rem_sec},
                        )
                        await asyncio.sleep(min(5, rem_sec))

                    if checker_account_id in CHECKER_STOP_FLAGS:
                        async with AsyncSessionLocal() as db:
                            r = await db.get(VideoCheckRecord, record_id)
                            if r:
                                r.verdict = "CANCELLED"
                                r.verdict_reason = "Đã dừng theo yêu cầu người dùng trong lúc chờ Vòng 2."
                                await db.commit()
                        break

                    # Quét kết quả Vòng 2 & Tự động Xóa bài trên Acc Clone
                    cls.set_live_state(
                        checker_account_id,
                        "CHECKING",
                        f"[{idx}/{len(target_files)}] Đang đọc cảnh báo & lượt xem Vòng 2 rồi xóa bài khỏi Acc Clone...",
                        90,
                        extra={"total": len(target_files), "current_index": idx, "current_file": filename},
                    )
                    views, violation_text, deleted = await cls._inspect_and_delete_on_studio_content(
                        page=page,
                        caption_marker=marker,
                        auto_delete=auto_delete_after_check,
                    )
                    if not violation_text:
                        violation_text = await cls._scan_system_notifications(page)

                    if violation_text:
                        verdict = "FAIL"
                        verdict_reason = violation_text
                        failed_total += 1
                    elif views < min_views:
                        verdict = "FAIL"
                        verdict_reason = f"Chỉ đạt {views} view sau {wait_minutes:.0f} phút (< tối thiểu {min_views} view — nghi hạn chế đề xuất/reup ngầm)."
                        failed_total += 1
                    else:
                        verdict = "PASS"
                        verdict_reason = f"Sạch Vòng 1 & Vòng 2 — Đạt {views} view sau {wait_minutes:.0f} phút, không có cảnh báo nguyên tác."
                        passed_total += 1

                    final_path = _move_video_and_txt(orig_path, source_folder, passed=(verdict == "PASS")) if move_files_to_folders else str(orig_path)

                    # Cập nhật kết quả DB & lưu cookie mới nhất của Acc Clone
                    latest_cookie_enc = await extract_and_save_cookies(context, checker.credentials_encrypted)
                    async with AsyncSessionLocal() as db:
                        r = await db.get(VideoCheckRecord, record_id)
                        if r:
                            r.stage2_views = views
                            r.stage2_violation_text = violation_text
                            r.post_deleted_from_clone = deleted
                            r.verdict = verdict
                            r.verdict_reason = verdict_reason
                            r.final_path = final_path
                        chk = await db.get(CheckerAccount, checker_account_id)
                        if chk:
                            chk.credentials_encrypted = latest_cookie_enc
                            chk.cookie_status = "LIVE"
                            chk.total_checked_videos = (chk.total_checked_videos or 0) + 1
                            chk.last_checked_at = datetime.now(timezone.utc)
                        await db.commit()

                except Exception as item_err:
                    logger.error(f"Checker #{checker_account_id} lỗi trên video {filename}: {item_err}")
                    async with AsyncSessionLocal() as db:
                        r = await db.get(VideoCheckRecord, record_id)
                        if r:
                            r.verdict = "ERROR"
                            r.verdict_reason = str(item_err)[:300]
                            await db.commit()
                    if "EXPIRED" in str(item_err):
                        async with AsyncSessionLocal() as db:
                            chk = await db.get(CheckerAccount, checker_account_id)
                            if chk:
                                chk.cookie_status = "EXPIRED"
                                await db.commit()
                        break
                finally:
                    if temp_rendered and temp_rendered.exists():
                        try:
                            temp_rendered.unlink()
                        except Exception:
                            pass

                # Nghỉ ngẫu nhiên 10-20s giữa 2 clip để Acc Clone không bị spam rate-limit
                if idx < len(target_files) and checker_account_id not in CHECKER_STOP_FLAGS:
                    await asyncio.sleep(random.uniform(10.0, 20.0))

            if publish_only:
                summary = f"Hoàn tất đăng công khai: {passed_total}/{len(target_files)} clip"
                if checker_account_id in CHECKER_STOP_FLAGS:
                    summary = f"Đã dừng: đã đăng {passed_total}/{len(target_files)} clip"
            else:
                summary = f"Hoàn tất CHECK: {passed_total} PASS | {failed_total} FAIL"
                if checker_account_id in CHECKER_STOP_FLAGS:
                    summary = f"Đã dừng CHECK: {passed_total} PASS | {failed_total} FAIL"
            cls.set_live_state(checker_account_id, "IDLE", summary, 100)

        except Exception as e:
            logger.error(f"Lỗi nghiêm trọng trong Checker batch #{checker_account_id}: {e}")
            cls.set_live_state(checker_account_id, "ERROR", f"Lỗi CHECK: {str(e)[:100]}", 0)
        finally:
            CHECKER_STOP_FLAGS.discard(checker_account_id)
            if provider:
                try:
                    await provider.close_context()
                except Exception:
                    pass
            async with AsyncSessionLocal() as db:
                chk = await db.get(CheckerAccount, checker_account_id)
                if chk and chk.status == "CHECKING":
                    chk.status = "IDLE"
                    await db.commit()
