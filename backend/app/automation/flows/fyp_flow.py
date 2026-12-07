import time
import random
import asyncio
import re
import gc
from typing import Dict, Any, Optional, Tuple, List
from datetime import datetime
from playwright.async_api import Page

from app.db.models.account import Account
from app.db.models.proxy import Proxy
from app.automation.browser_factory import get_browser_provider
from app.automation.cookie_manager import inject_account_cookies, extract_and_save_cookies
from app.automation.human_actions import (
    human_mouse_move, human_type, human_scroll, random_watch_duration
)
from app.services.proxy_guard import ProxyGuard
from app.services.spintax_service import spintax
from app.services.status_service import AccountStatusManager
from app.services.session_service import ACTIVE_MANUAL_SESSIONS, SessionService
from app.core.logging import logger
from app.core.config import settings


DEFAULT_FRIENDLY_COMMENTS = [
    "{Hay quá|Đẹp quá|Đỉnh chóp|Quá xịn luôn|Tuyệt vời|Mê chữ ê kéo dài|Dễ thương ghê|Thích quá} {ạ|nè|luôn á|quá trời|nhé}! {❤️|🔥|👍|🥰|👏}",
    "{Video chất lượng ghê|Coi cuốn thật sự|Mê góc quay này quá|Nội dung hay quá} {ạ|luôn|ạ shop|nha}! {✨|🙌|💯}",
    "{Ủng hộ kênh nè|Thả tim nha|Tương tác chéo nhé|Cùng phát triển nha} {bạn ơi|cả nhà|ạ}! {🌸|🍀|💪}",
]

STOP_FYP_ACCOUNTS: set[int] = set()
ACTIVE_FYP_ACCOUNTS: set[int] = set()
CANCEL_BULK_FYP_ROTATION: bool = False


class FypAutomationFlow:
    """
    Automates natural For You Page (FYP) feed browsing and engagement.
    Simulates real human behavior with retention curves, safe engagement rates,
    and anti-ban micro-delays to build high account trust without shadowban risk.
    Supports continuous browsing until user triggers stop.
    """

    @classmethod
    async def _interruptible_sleep(cls, duration: float, account_id: int, step: float = 0.4) -> bool:
        """
        Sleeps in micro-intervals to immediately break if a stop signal is received.
        Returns False if stop was triggered, True if sleep completed normally.
        """
        elapsed = 0.0
        while elapsed < duration:
            if account_id in STOP_FYP_ACCOUNTS:
                return False
            slice_time = min(step, duration - elapsed)
            await asyncio.sleep(slice_time)
            elapsed += slice_time
        return account_id not in STOP_FYP_ACCOUNTS

    @classmethod
    def stop_fyp(cls, account_id: int) -> bool:
        """Signals an account's running FYP session to stop immediately."""
        STOP_FYP_ACCOUNTS.add(account_id)
        AccountStatusManager.set_status(account_id, "RUNNING_FYP", "Đang nhận lệnh dừng, dọn dẹp trình duyệt...", 99)
        logger.info(f"Đã kích hoạt cờ DỪNG FYP cho Acc #{account_id}")
        return True

    @classmethod
    def stop_bulk_fyp(cls, account_ids: Optional[List[int]] = None) -> int:
        """Signals multiple or all active FYP sessions to stop."""
        global CANCEL_BULK_FYP_ROTATION
        CANCEL_BULK_FYP_ROTATION = True
        count = 0
        statuses = AccountStatusManager.get_all_statuses()
        target_ids = account_ids or [int(k) for k, v in statuses.items() if v.get("state") == "RUNNING_FYP"]
        for aid in target_ids:
            STOP_FYP_ACCOUNTS.add(aid)
            AccountStatusManager.set_status(aid, "RUNNING_FYP", "Đang nhận lệnh dừng, dọn dẹp trình duyệt...", 99)
            count += 1
        logger.info(f"Đã kích hoạt cờ DỪNG FYP cho {count} tài khoản")
        return count

    @classmethod
    async def run_fyp_session(
        cls,
        account: Account,
        proxy: Optional[Proxy] = None,
        video_count: Optional[int] = None,
        continuous: bool = True,
        headless: bool = False,
        window_bounds: Optional[Dict[str, int]] = None,
        duration_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Executes a natural FYP interaction session for the account.
        If continuous is True, browses indefinitely until user clicks Stop.
        """
        start_time = time.time()
        # Đảm bảo xóa cờ dừng cũ và đăng ký phiên FYP đang hoạt động
        STOP_FYP_ACCOUNTS.discard(account.id)
        ACTIVE_FYP_ACCOUNTS.add(account.id)

        # 0. Kiểm tra nếu tài khoản đang mở can thiệp thủ công (manual takeover)
        is_manual_session = account.id in ACTIVE_MANUAL_SESSIONS
        total_videos = video_count or (15 if not settings.DRY_RUN else 3)
        mode_desc = "liên tục đến khi dừng" if continuous else f"mục tiêu {total_videos} video"

        provider = None
        context = None
        likes_count = 0
        comments_count = 0
        bookmarks_count = 0
        reposts_count = 0
        comments_read_count = 0
        videos_watched = 0
        stopped_by_user = False

        try:
            if is_manual_session:
                sess = ACTIVE_MANUAL_SESSIONS[account.id]
                context = sess.get("context")
                provider = sess.get("provider")
                page = context.pages[0] if (context and context.pages) else (await context.new_page())
                logger.info(f"Phát hiện Acc #{account.id} đang mở sẵn cửa sổ. Lướt FYP TRỰC TIẾP trên cửa sổ hiện tại ({mode_desc})!")
                AccountStatusManager.set_status(account.id, "RUNNING_FYP", f"Lướt FYP trực tiếp trên cửa sổ ({mode_desc})...", 10)
            else:
                AccountStatusManager.set_status(account.id, "RUNNING_FYP", "Kiểm tra Proxy Guard...", 5)
                await ProxyGuard.preflight_proxy_guard(proxy)

                logger.info(f"Bắt đầu phiên lướt FYP cho Acc #{account.id} ({account.username or 'NoName'}), chế độ: {mode_desc}.")
                AccountStatusManager.set_status(account.id, "RUNNING_FYP", f"Khởi động trình duyệt ({mode_desc})...", 8)

                provider = get_browser_provider(account.browser_engine)
                context = await provider.launch_context(
                    account=account,
                    proxy=proxy,
                    headless=headless if not settings.DRY_RUN else True,
                    window_bounds=window_bounds if not headless else None,
                )

                AccountStatusManager.set_status(account.id, "RUNNING_FYP", "Nạp cookie phiên đăng nhập...", 12)
                await inject_account_cookies(context, account.credentials_encrypted)
                page = context.pages[0] if context.pages else await context.new_page()

            page.set_default_timeout(30000)

            # Chỉ chặn tracker quảng cáo bên thứ 3; giữ nguyên telemetry chính chủ TikTok để luồng giống người thật
            telemetry_regex = re.compile(
                r"https?://[^/]*(google-analytics\.com|googletagmanager\.com|doubleclick\.net|facebook\.net)"
            )
            async def _abort_telemetry(route):
                try:
                    await route.abort()
                except Exception:
                    pass
            try:
                await page.route(telemetry_regex, _abort_telemetry)
            except Exception:
                pass

            # 4. Navigate to TikTok Feeds (có retry 3 lần chống lỗi HTTP/Proxy chập chờn khi mở nhiều luồng)
            AccountStatusManager.set_status(account.id, "RUNNING_FYP", "Đang mở TikTok Feeds...", 15)
            cur_url = (page.url or "").rstrip("/")
            if cur_url != "https://www.tiktok.com" and not cur_url.endswith("/foryou"):
                target_urls = [
                    "https://www.tiktok.com/foryou",
                    "https://www.tiktok.com",
                    "https://www.tiktok.com/explore",
                ]
                last_goto_err = None
                for attempt_idx, t_url in enumerate(target_urls):
                    try:
                        await page.goto(t_url, wait_until="domcontentloaded", timeout=35000)
                        last_goto_err = None
                        break
                    except Exception as goto_err:
                        last_goto_err = goto_err
                        logger.warning(f"Acc #{account.id}: Lỗi mở {t_url} (lần {attempt_idx + 1}/3): {goto_err}")
                        try:
                            if await page.locator("video").count() > 0:
                                last_goto_err = None
                                break
                        except Exception:
                            pass
                        if not await cls._interruptible_sleep(random.uniform(3.0, 5.0), account.id):
                            stopped_by_user = True
                            break
                if last_goto_err and not stopped_by_user:
                    raise last_goto_err
            if not await cls._interruptible_sleep(random.uniform(2.5, 4.0), account.id):
                stopped_by_user = True

            # Optional: Simulate initial mouse movement
            if not stopped_by_user:
                try:
                    await human_mouse_move(page, target_x=random.uniform(400, 700), target_y=random.uniform(200, 500))
                except Exception:
                    pass

            idx = 0
            while not stopped_by_user:
                # Kiểm tra cờ dừng
                if account.id in STOP_FYP_ACCOUNTS:
                    stopped_by_user = True
                    break

                # Nếu không phải continuous và đã đủ video thì dừng
                if not continuous and idx >= total_videos:
                    break

                # Nếu có giới hạn thời gian phiên (vd: 10-15 phút) và đã đủ thời gian thì dừng để đóng browser
                if duration_seconds is not None and (time.time() - start_time) >= duration_seconds:
                    logger.info(f"Acc #{account.id}: Đã hoàn thành đủ thời gian lướt FYP ({int(duration_seconds // 60)} phút), chuẩn bị đóng trình duyệt...")
                    break

                videos_watched += 1
                idx += 1

                # 0. Kiểm tra Captcha trước khi lướt video tiếp theo
                async def is_fyp_captcha_active():
                    try:
                        c_url = (page.url or "").lower()
                        if any(x in c_url for x in ["/verify/", "/passport/web/auth", "captcha"]):
                            return True
                        for frame in page.frames:
                            furl = (frame.url or "").lower()
                            if any(k in furl for k in ["verification-sg.tiktok.com", "rc-captcha", "secsdk", "/verify/"]):
                                return True
                        main_selectors = [
                            "iframe[src*='verification']", "iframe[src*='captcha']", "iframe[src*='secsdk']",
                            "#tiktok-verify-ele", "#captcha_container", ".captcha-verify-container",
                            ".secsdk_captcha_modal", "[data-e2e='captcha']"
                        ]
                        for sel in main_selectors:
                            loc = page.locator(sel).first
                            if await loc.count() > 0 and await loc.is_visible(timeout=100):
                                return True
                    except Exception:
                        pass
                    return False

                if await is_fyp_captcha_active():
                    logger.warning(f"Acc #{account.id}: Dính Captcha xoay/ghép hình lúc lướt FYP! Tạm dừng để người dùng giải...")
                    AccountStatusManager.set_status(
                        account.id,
                        "PAUSED_HUMAN",
                        "🟡 Dính Captcha - Vui lòng kéo xoay hình trên màn hình!",
                        progress_pct if 'progress_pct' in locals() else 50
                    )
                    start_wait = time.time()
                    solved = False
                    while time.time() - start_wait < 300:
                        await asyncio.sleep(1.0)
                        if account.id in STOP_FYP_ACCOUNTS:
                            stopped_by_user = True
                            break
                        if not await is_fyp_captcha_active():
                            await asyncio.sleep(1.5)
                            if not await is_fyp_captcha_active():
                                solved = True
                                logger.info(f"Acc #{account.id}: Đã giải xong Captcha! Tự động tiếp tục lướt FYP...")
                                break
                    if not solved:
                        logger.warning(f"Acc #{account.id}: Hết 300s chờ giải Captcha, tạm dừng phiên.")
                        stopped_by_user = True
                        break

                # 1. Thu hồi các phần tử DOM của video cũ đã trôi khỏi màn hình để giải phóng RAM của DOM
                if idx % 3 == 0:
                    try:
                        await page.evaluate("""() => {
                            const videos = document.querySelectorAll('video');
                            if (videos.length > 3) {
                                for (let i = 0; i < videos.length - 2; i++) {
                                    const v = videos[i];
                                    try {
                                        v.pause();
                                        v.removeAttribute('src');
                                        v.load();
                                    } catch(e){}
                                    const card = v.closest('[data-e2e="feed-video"], [data-e2e="recommend-list-item-container"], .tiktok-web-player');
                                    if (card && card.parentNode) {
                                        card.parentNode.removeChild(card);
                                    }
                                }
                            }
                        }""")
                    except Exception:
                        pass

                # 2. Thu hồi rác Python mỗi 5 video
                if idx % 5 == 0:
                    gc.collect()

                # 3. Tái tạo tab mới sau mỗi 25 video để triệt tiêu 100% rò rỉ RAM (Memory Leak)
                if idx > 0 and idx % 25 == 0:
                    logger.info(f"Acc #{account.id}: Đã lướt qua {idx} video, tái tạo tab mới để giải phóng triệt để RAM...")
                    AccountStatusManager.set_status(account.id, "RUNNING_FYP", f"Thu hồi bộ nhớ sau {idx} video...", progress_pct if 'progress_pct' in locals() else 50)
                    try:
                        old_page = page
                        page = await context.new_page()
                        page.set_default_timeout(30000)
                        try:
                            await page.route(telemetry_regex, lambda route: route.abort())
                        except Exception:
                            pass
                        await old_page.close()
                        await page.goto("https://www.tiktok.com", wait_until="domcontentloaded", timeout=35000)
                        await asyncio.sleep(random.uniform(2.5, 4.0))
                    except Exception as e:
                        logger.debug(f"Lỗi khi tái tạo tab: {e}")
                    gc.collect()

                stats_str = f" [❤️ {likes_count} | 💬 {comments_count}]" if (likes_count or comments_count) else ""
                if continuous:
                    progress_pct = min(95, 15 + ((videos_watched * 7) % 80))
                    status_text = f"Đang lướt liên tục: Video #{videos_watched}{stats_str}"
                else:
                    progress_pct = int(15 + (idx / total_videos) * 80)
                    status_text = f"Xem video {idx}/{total_videos}{stats_str}"

                AccountStatusManager.set_status(
                    account.id,
                    "RUNNING_FYP",
                    status_text,
                    progress_pct,
                    extra={
                        "watched": videos_watched,
                        "continuous": continuous,
                        "likes": likes_count,
                        "comments": comments_count
                    }
                )
                logger.info(f"Acc #{account.id}: {status_text}")

                # 40% Fast Skip (2.5 - 5.0s) vs 60% Deep Watch (12 - 32s)
                is_deep_watch = random.random() < 0.60
                watch_sec = random_watch_duration(12.0, 32.0) if is_deep_watch else random.uniform(2.5, 5.0)

                if not await cls._interruptible_sleep(watch_sec, account.id):
                    stopped_by_user = True
                    break

                # Interactions only trigger on deep watched videos
                if is_deep_watch and not stopped_by_user:
                    # 1. Like (25% probability)
                    if random.random() < 0.25:
                        liked = await cls._try_like(page)
                        if liked:
                            likes_count += 1
                            AccountStatusManager.set_status(
                                account.id,
                                "RUNNING_FYP",
                                f"Video #{videos_watched}: Đã thả tim ❤️",
                                progress_pct
                            )
                            if not await cls._interruptible_sleep(random.uniform(1.2, 2.5), account.id):
                                stopped_by_user = True
                                break

                    # 2. Read Comments (20% probability)
                    if not stopped_by_user and random.random() < 0.20:
                        read_ok = await cls._try_read_comments(page)
                        if read_ok:
                            comments_read_count += 1
                            if not await cls._interruptible_sleep(random.uniform(1.0, 2.2), account.id):
                                stopped_by_user = True
                                break

                    # 3. Bookmark / Favorite (8% probability)
                    if not stopped_by_user and random.random() < 0.08:
                        bookmarked = await cls._try_bookmark(page)
                        if bookmarked:
                            bookmarks_count += 1
                            AccountStatusManager.set_status(
                                account.id,
                                "RUNNING_FYP",
                                f"Video #{videos_watched}: Đã lưu video ⭐",
                                progress_pct
                            )
                            if not await cls._interruptible_sleep(random.uniform(1.0, 2.0), account.id):
                                stopped_by_user = True
                                break

                    # 4. Comment Spintax (3% - 5% safe rate, max 2 comments per 20 videos)
                    if not stopped_by_user and (comments_count < max(2, videos_watched // 10)) and random.random() < 0.04:
                        commented = await cls._try_comment(page)
                        if commented:
                            comments_count += 1
                            AccountStatusManager.set_status(
                                account.id,
                                "RUNNING_FYP",
                                f"Video #{videos_watched}: Đã bình luận 💬",
                                progress_pct
                            )
                            if not await cls._interruptible_sleep(random.uniform(2.0, 3.5), account.id):
                                stopped_by_user = True
                                break

                    # 5. Repost (2% - 3% probability)
                    if not stopped_by_user and reposts_count < max(1, videos_watched // 15) and random.random() < 0.03:
                        reposted = await cls._try_repost(page)
                        if reposted:
                            reposts_count += 1
                            if not await cls._interruptible_sleep(random.uniform(1.5, 2.8), account.id):
                                stopped_by_user = True
                                break

                # Occasional random Bézier mouse jitter (15% chance)
                if not stopped_by_user and random.random() < 0.15:
                    try:
                        await human_mouse_move(page, target_x=random.uniform(300, 800), target_y=random.uniform(300, 700))
                    except Exception:
                        pass

                # Scroll smoothly to next video
                if not stopped_by_user:
                    await human_scroll(page, direction="down", distance=random.randint(550, 780), steps=random.randint(8, 12))
                    if not await cls._interruptible_sleep(random.uniform(1.5, 3.0), account.id):
                        stopped_by_user = True
                        break

            # 5. Extract and update session cookies
            AccountStatusManager.set_status(account.id, "RUNNING_FYP", "Đồng bộ cookie & đóng trình duyệt...", 98)
            account.credentials_encrypted = await extract_and_save_cookies(context, account.credentials_encrypted)
            account.last_active_at = datetime.utcnow()

            duration = round(time.time() - start_time, 1)
            stop_reason = "Đã dừng lướt FYP" if stopped_by_user else "Hoàn thành lướt FYP"
            finish_msg = f"{stop_reason} lúc {datetime.now().strftime('%H:%M')}: {videos_watched} video, {likes_count} tim, {comments_count} cmt ({duration}s)"
            AccountStatusManager.set_status(account.id, "IDLE", finish_msg, 100)
            logger.info(f"{finish_msg} cho Acc #{account.id}")

            return {
                "success": True,
                "account_id": account.id,
                "stopped_by_user": stopped_by_user,
                "videos_watched": videos_watched,
                "likes_given": likes_count,
                "comments_given": comments_count,
                "bookmarks_given": bookmarks_count,
                "reposts_given": reposts_count,
                "comments_read": comments_read_count,
                "duration_seconds": duration,
                "status": account.status
            }
        except Exception as e:
            AccountStatusManager.set_status(account.id, "ERROR", f"Lỗi FYP: {str(e)[:80]}", 0)
            raise
        finally:
            STOP_FYP_ACCOUNTS.discard(account.id)
            ACTIVE_FYP_ACCOUNTS.discard(account.id)
            if not is_manual_session and provider:
                try:
                    await provider.close_context()
                except Exception:
                    pass
            elif is_manual_session:
                AccountStatusManager.set_status(
                    account.id,
                    "MANUAL_TAKEOVER",
                    "Đã hoàn tất lướt FYP trên cửa sổ mở sẵn",
                    100
                )

    @classmethod
    async def _try_like(cls, page: Page) -> bool:
        """Attempts to click like button safely if not already liked."""
        try:
            like_selectors = [
                "[data-e2e='like-icon']",
                "span[data-e2e='like-icon']",
                "button[aria-label*='Thích']",
                "button[aria-label*='Like']"
            ]
            for sel in like_selectors:
                btn = page.locator(sel).first
                if await btn.is_visible(timeout=1000):
                    await btn.click()
                    logger.debug("Đã thả tim (Like) video thành công.")
                    return True
        except Exception:
            pass
        return False

    @classmethod
    async def _try_read_comments(cls, page: Page) -> bool:
        """Opens comment section, scrolls through a few comments, and closes it."""
        try:
            comment_icon_selectors = [
                "[data-e2e='comment-icon']",
                "span[data-e2e='comment-icon']",
                "button[aria-label*='Bình luận']",
                "button[aria-label*='Comment']"
            ]
            for sel in comment_icon_selectors:
                btn = page.locator(sel).first
                if await btn.is_visible(timeout=1000):
                    await btn.click()
                    await asyncio.sleep(random.uniform(1.8, 3.5))
                    # Scroll through comments naturally
                    await human_scroll(page, direction="down", distance=random.randint(250, 450), steps=6)
                    await asyncio.sleep(random.uniform(1.5, 3.0))
                    # Press Escape or click close
                    await page.keyboard.press("Escape")
                    await asyncio.sleep(random.uniform(0.5, 1.2))
                    return True
        except Exception:
            pass
        return False

    @classmethod
    async def _try_bookmark(cls, page: Page) -> bool:
        """Clicks bookmark / favorite button."""
        try:
            bookmark_selectors = [
                "[data-e2e='undefined-icon']",
                "[data-e2e='favorite-icon']",
                "button[aria-label*='Yêu thích']",
                "button[aria-label*='Favorite']",
                "button[aria-label*='Lưu']"
            ]
            for sel in bookmark_selectors:
                btn = page.locator(sel).first
                if await btn.is_visible(timeout=1000):
                    await btn.click()
                    logger.debug("Đã lưu (Bookmark) video vào mục yêu thích.")
                    return True
        except Exception:
            pass
        return False

    @classmethod
    async def _try_comment(cls, page: Page, custom_text: Optional[str] = None) -> bool:
        """Enters and submits a friendly spintax comment."""
        try:
            # First open comments pane if not open
            comment_input_selectors = [
                "[data-e2e='comment-input']",
                "div[contenteditable='true'][data-e2e='comment-input']",
                "div[contenteditable='true']",
                "textarea[placeholder*='Thêm bình luận']",
                "input[placeholder*='Thêm bình luận']"
            ]

            input_elem = None
            for sel in comment_input_selectors:
                elem = page.locator(sel).first
                if await elem.is_visible(timeout=1200):
                    input_elem = elem
                    break

            if not input_elem:
                # Click comment icon to reveal input
                comment_icon = page.locator("[data-e2e='comment-icon']").first
                if await comment_icon.is_visible(timeout=1000):
                    await comment_icon.click()
                    await asyncio.sleep(random.uniform(1.5, 2.5))
                    for sel in comment_input_selectors:
                        elem = page.locator(sel).first
                        if await elem.is_visible(timeout=1500):
                            input_elem = elem
                            break

            if not input_elem:
                return False

            # Generate spintax comment
            template = custom_text or random.choice(DEFAULT_FRIENDLY_COMMENTS)
            comment_str = spintax.spin(template)

            # Type text naturally
            await input_elem.click()
            await asyncio.sleep(random.uniform(0.3, 0.6))
            for char in comment_str:
                await page.keyboard.type(char)
                await asyncio.sleep(random.uniform(0.06, 0.16))

            await asyncio.sleep(random.uniform(0.8, 1.8))

            # Submit comment: Either press Enter or click Post button
            post_btn = page.locator("[data-e2e='comment-post'], button:has-text('Đăng'), div:has-text('Đăng')").first
            if await post_btn.is_visible(timeout=1000):
                await post_btn.click()
            else:
                await page.keyboard.press("Enter")

            logger.info(f"Đã bình luận thành công: '{comment_str}'")
            await asyncio.sleep(random.uniform(1.5, 2.5))
            # Close comment pane to return to video feed
            await page.keyboard.press("Escape")
            return True

        except Exception as e:
            logger.debug(f"Không thể bình luận: {e}")
            return False

    @classmethod
    async def _try_repost(cls, page: Page) -> bool:
        """Attempts to repost the video."""
        try:
            share_btn = page.locator("[data-e2e='share-icon'], button[aria-label*='Chia sẻ'], button[aria-label*='Share']").first
            if await share_btn.is_visible(timeout=1000):
                await share_btn.click()
                await asyncio.sleep(random.uniform(1.0, 2.0))

                repost_btn = page.locator(
                    "[data-e2e='repost-icon'], div:has-text('Đăng lại'), span:has-text('Đăng lại'), span:has-text('Repost')"
                ).first
                if await repost_btn.is_visible(timeout=1500):
                    await repost_btn.click()
                    logger.info("Đã đăng lại (Repost) video thành công.")
                    await asyncio.sleep(random.uniform(1.0, 1.8))
                    return True
                else:
                    await page.keyboard.press("Escape")
        except Exception:
            pass
        return False
