import re
import asyncio
from typing import Dict, Any, Optional
from datetime import datetime
from playwright.async_api import Page

from app.db.models.account import Account
from app.db.models.proxy import Proxy
from app.automation.browser_factory import get_browser_provider
from app.automation.cookie_manager import inject_account_cookies
from app.services.proxy_guard import ProxyGuard
from app.services.session_service import ACTIVE_MANUAL_SESSIONS
from app.services.telegram_service import telegram_service
from app.core.logging import logger
from app.core.config import settings

from app.services.analytics_service import parse_tiktok_number

class StatsFlow:

    @staticmethod
    async def inspect_profile_avatar_bio(page: Page) -> Dict[str, Any]:
        """Kiểm tra trực tiếp trên DOM trang profile TikTok xem đã có Avatar thật và Bio hay chưa."""
        try:
            info = await page.evaluate(
                """() => {
                    const bioEl = document.querySelector("[data-e2e='user-bio']");
                    const bioText = (bioEl ? bioEl.innerText : "").trim();
                    const emptyBioPatterns = ["no bio yet", "chưa có tiểu sử", "chua co tieu su"];
                    const hasBio = Boolean(bioText) && !emptyBioPatterns.some(p => bioText.toLowerCase().includes(p));

                    const avatarImg =
                        document.querySelector("[data-e2e='user-avatar'] img") ||
                        document.querySelector("div[class*='DivShareLayoutHeader'] img") ||
                        document.querySelector("img[alt*='avatar' i]");
                    const src = avatarImg ? (avatarImg.getAttribute("src") || "") : "";
                    const lowerSrc = src.toLowerCase();
                    const isDefaultAvatar =
                        !src ||
                        lowerSrc.startsWith("data:image") ||
                        lowerSrc.includes("default_avatar") ||
                        lowerSrc.includes("avatar_default") ||
                        lowerSrc.includes("musically-maliva-obj/1594805258216454");

                    return {
                        has_avatar: Boolean(src) && !isDefaultAvatar,
                        has_bio: hasBio,
                        bio_text: hasBio ? bioText : "",
                    };
                }"""
            )
            return info if isinstance(info, dict) else {"has_avatar": False, "has_bio": False, "bio_text": ""}
        except Exception:
            return {"has_avatar": False, "has_bio": False, "bio_text": ""}

    @classmethod
    async def scrape_account_stats(
        cls,
        account: Account,
        proxy: Optional[Proxy] = None,
        headless: bool = True,
        monitor: str = "secondary",
    ) -> Dict[str, Any]:
        """
        Passive scraping of account followers, likes, and recent video views.
        Detects 0-view shadowban patterns and milestone triggers (>= 1.000 followers).
        """
        if not account.username:
            return {"success": False, "message": "Tài khoản chưa có username để kiểm tra."}

        is_manual_session = account.id in ACTIVE_MANUAL_SESSIONS
        if is_manual_session:
            sess = ACTIVE_MANUAL_SESSIONS[account.id]
            context = sess.get("context")
            provider = sess.get("provider")
            page = context.pages[0] if (context and context.pages) else (await context.new_page())
            logger.info(f"Phát hiện Acc #{account.id} đang mở sẵn cửa sổ. Quét chỉ số trực tiếp trên cửa sổ này!")
        else:
            await ProxyGuard.preflight_proxy_guard(proxy)
            provider = get_browser_provider(account.browser_engine)
            from app.services.window_tiler import calculate_10_grid_bounds
            w_bounds = calculate_10_grid_bounds(monitor=monitor, account_id=account.id) if not headless else None
            context = await provider.launch_context(
                account=account,
                proxy=proxy,
                headless=False if settings.DRY_RUN else headless,
                window_bounds=w_bounds,
            )
            await inject_account_cookies(context, account.credentials_encrypted)
            page = context.pages[0] if context.pages else await context.new_page()

        try:
            import html as _html
            from urllib.parse import quote
            safe_u = quote(str(account.username or "").lstrip("@").strip(), safe="")
            profile_url = f"https://www.tiktok.com/@{safe_u}"
            logger.info(f"Đang kiểm tra chỉ số kênh: {profile_url}")
            await page.goto(profile_url, wait_until="domcontentloaded")
            await asyncio.sleep(4.0)

            # 1. Parse counters
            followers = 0
            following = 0
            likes = 0

            # Selector: [data-e2e='followers-count'], [data-e2e='following-count'], [data-e2e='likes-count']
            followers_el = page.locator("[data-e2e='followers-count'], strong[title*='Followers' i]").first
            if await followers_el.is_visible(timeout=3000):
                followers = parse_tiktok_number(await followers_el.inner_text())

            following_el = page.locator("[data-e2e='following-count']").first
            if await following_el.is_visible(timeout=2000):
                following = parse_tiktok_number(await following_el.inner_text())

            likes_el = page.locator("[data-e2e='likes-count']").first
            if await likes_el.is_visible(timeout=2000):
                likes = parse_tiktok_number(await likes_el.inner_text())

            # Update account model
            account.followers_count = followers
            account.following_count = following
            account.total_likes = likes

            # 1b. Check Avatar & Bio thực tế trên hồ sơ TikTok
            asset_info = await cls.inspect_profile_avatar_bio(page)
            account.has_avatar = bool(asset_info.get("has_avatar"))
            account.has_bio = bool(asset_info.get("has_bio"))
            if asset_info.get("bio_text") and not account.bio:
                account.bio = str(asset_info["bio_text"])[:500]
            from app.core.async_utils import now_utc_naive
            account.profile_checked_at = now_utc_naive()

            # 2. Parse recent video views
            recent_views = []
            video_cards = page.locator("[data-e2e='user-post-item']")
            count = await video_cards.count()
            for i in range(min(count, 5)):
                card = video_cards.nth(i)
                view_badge = card.locator("[data-e2e='video-views']").first
                if await view_badge.is_visible(timeout=1000):
                    view_val = parse_tiktok_number(await view_badge.inner_text())
                    recent_views.append(view_val)

            avg_views = sum(recent_views) / len(recent_views) if recent_views else 0.0
            account.avg_recent_views = round(avg_views, 1)

            esc_u = _html.escape(str(account.username or ""))
            # 3. Anomaly detection: Shadowban suspect check
            low_views_count = sum(1 for v in recent_views if v < 50)
            if len(recent_views) >= 2 and low_views_count >= 2:
                account.consecutive_low_view_videos += 1
                if account.consecutive_low_view_videos >= 2:
                    account.status = "SHADOWBAN_SUSPECT"
                    alert_msg = (
                        f"🚨 <b>CẢNH BÁO SHADOWBAN (0 VIEW)</b> 🚨\n"
                        f"Kênh: @{esc_u} (#{account.id})\n"
                        f"Lượt xem gần đây: {recent_views}\n"
                        f"Hệ thống đã tự động tạm dừng lịch đăng tự động để bảo vệ kênh."
                    )
                    await telegram_service.send_alert(alert_msg)
            else:
                account.consecutive_low_view_videos = 0

            # 4. Milestone detection: 1.000 Followers
            if followers >= 1000 and account.status != "TARGET_REACHED":
                account.status = "TARGET_REACHED"
                congrats_msg = (
                    f"🎉 <b>MỤC TIÊU HOÀN THÀNH: ĐẠT {followers:,} FOLLOWERS!</b> 🎉\n"
                    f"Kênh: @{esc_u} (#{account.id})\n"
                    f"Tổng Likes: {likes:,}\n"
                    f"Link: https://www.tiktok.com/@{safe_u}\n"
                    f"Sẵn sàng xuất gói bàn giao (Export Handover Pack)!"
                )
                await telegram_service.send_alert(congrats_msg)

            account.last_active_at = now_utc_naive()

            return {
                "success": True,
                "account_id": account.id,
                "followers": followers,
                "followers_count": followers,
                "following": following,
                "following_count": following,
                "likes": likes,
                "total_likes": likes,
                "total_videos": account.total_videos or len(recent_views),
                "recent_views": recent_views,
                "avg_recent_views": avg_views,
                "status": account.status,
                "has_avatar": account.has_avatar,
                "has_bio": account.has_bio,
            }

        finally:
            if not is_manual_session and provider:
                await provider.close_context()
