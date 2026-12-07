import json
import time
import random
import asyncio
from typing import Dict, Any, Optional
from datetime import datetime
from playwright.async_api import Page

from app.db.models.account import Account
from app.db.models.niche import Niche
from app.db.models.proxy import Proxy
from app.automation.browser_factory import get_browser_provider
from app.automation.cookie_manager import inject_account_cookies, extract_and_save_cookies
from app.automation.human_actions import (
    human_mouse_move, human_type, human_scroll, random_watch_duration
)
from app.services.proxy_guard import ProxyGuard
from app.services.spintax_service import spintax
from app.core.logging import logger
from app.core.config import settings

class WarmupFlow:

    @classmethod
    async def run_warmup_session(
        cls,
        account: Account,
        niche: Optional[Niche] = None,
        proxy: Optional[Proxy] = None,
        force_day: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        Executes Day 1, Day 2, or Day 3 Warm-up according to account status.
        """
        # Determine day
        current_status = account.status
        day = force_day
        if day is None:
            if current_status in ["NEW", "UNCHECKED"]:
                day = 1
            elif current_status == "WARMING_D1":
                day = 2
            elif current_status == "WARMING_D2":
                day = 3
            else:
                day = 1

        logger.info(f"Bắt đầu quy trình Warm-up Ngày {day} cho tài khoản #{account.id} ({account.username})")

        # 1. Proxy Guard Pre-flight
        await ProxyGuard.preflight_proxy_guard(proxy)

        # 2. Launch browser context
        provider = get_browser_provider(account.browser_engine)
        context = await provider.launch_context(account=account, proxy=proxy, headless=False if settings.DRY_RUN else True)

        try:
            # 3. Inject cookies
            await inject_account_cookies(context, account.credentials_encrypted)

            page = context.pages[0] if context.pages else await context.new_page()

            # Set timeout
            page.set_default_timeout(30000)

            # Navigate to TikTok
            await page.goto("https://www.tiktok.com", wait_until="domcontentloaded")
            await asyncio.sleep(random.uniform(3.0, 6.0))

            results = {}
            if day == 1:
                results = await cls._execute_day_1(page, account)
                account.status = "WARMING_D1"
                if not account.warmup_started_at:
                    account.warmup_started_at = datetime.utcnow()

            elif day == 2:
                results = await cls._execute_day_2(page, account, niche)
                account.status = "WARMING_D2"

            elif day == 3:
                results = await cls._execute_day_3(page, account, niche)
                account.status = "READY_SETUP"
                account.warmup_completed_at = datetime.utcnow()

            # Save updated cookies
            account.credentials_encrypted = await extract_and_save_cookies(context, account.credentials_encrypted)
            account.last_active_at = datetime.utcnow()

            return {
                "success": True,
                "day": day,
                "account_id": account.id,
                "status": account.status,
                "details": results
            }

        finally:
            await provider.close_context()

    @classmethod
    async def _execute_day_1(cls, page: Page, account: Account) -> Dict[str, Any]:
        """
        Day 1: Passive FYP browsing, 15-25 videos, like 2-4 videos.
        No profile modifications, no follow/comment spam.
        """
        video_count = random.randint(15, 25) if not settings.DRY_RUN else 3
        likes_target = random.randint(2, 4) if not settings.DRY_RUN else 1
        liked = 0

        logger.info(f"[Day 1] Lướt FYP xem {video_count} video, mục tiêu like {likes_target} video.")

        for i in range(video_count):
            # Watch video: either skip quickly (2-4s) or watch longer (10-25s)
            is_engaged = random.random() < 0.4
            watch_sec = random_watch_duration(10, 25) if is_engaged else random.uniform(2.5, 5.0)

            await asyncio.sleep(watch_sec)

            # Natural like
            if is_engaged and liked < likes_target:
                try:
                    like_btn = page.locator("[data-e2e='like-icon']").first
                    if await like_btn.is_visible(timeout=1500):
                        await like_btn.click()
                        liked += 1
                        logger.info(f"Đã like video ({liked}/{likes_target})")
                        await asyncio.sleep(random.uniform(1.0, 2.5))
                except Exception:
                    pass

            # Scroll to next video
            await human_scroll(page, direction="down", distance=random.randint(500, 750))
            await asyncio.sleep(random.uniform(1.2, 2.5))

        return {"videos_watched": video_count, "likes_given": liked}

    @classmethod
    async def _execute_day_2(cls, page: Page, account: Account, niche: Optional[Niche]) -> Dict[str, Any]:
        """
        Day 2: Niche priming via search keywords, watch top results, then FYP, like 4-8, bookmark 1-2, read comments.
        """
        keywords = []
        if niche and niche.keywords_json:
            try:
                keywords = json.loads(niche.keywords_json)
            except Exception:
                pass

        search_kw = random.choice(keywords) if keywords else "ẩm thực việt nam"
        logger.info(f"[Day 2] Tìm kiếm từ khóa ngách VN: '{search_kw}'")

        # 1. Search keyword
        try:
            search_input = page.locator("input[type='search'], input[data-e2e='search-user-input']").first
            if await search_input.is_visible(timeout=3000):
                await human_type(page, "input[type='search'], input[data-e2e='search-user-input']", search_kw)
                await page.keyboard.press("Enter")
                await asyncio.sleep(random.uniform(3.0, 5.0))
                
                # Watch 2-3 top result videos
                for _ in range(2 if not settings.DRY_RUN else 1):
                    await human_scroll(page, "down", distance=400)
                    await asyncio.sleep(random.uniform(4.0, 8.0))
        except Exception as e:
            logger.warning(f"Lỗi tìm kiếm từ khóa ngách: {e}")

        # Return to FYP
        await page.goto("https://www.tiktok.com", wait_until="domcontentloaded")
        await asyncio.sleep(random.uniform(2.0, 4.0))

        # FYP engagement
        likes_target = random.randint(4, 8) if not settings.DRY_RUN else 1
        bookmarks_target = random.randint(1, 2) if not settings.DRY_RUN else 1
        liked = 0
        bookmarked = 0

        for _ in range(15 if not settings.DRY_RUN else 3):
            watch_sec = random_watch_duration(6, 20)
            await asyncio.sleep(watch_sec)

            # Random like
            if liked < likes_target and random.random() < 0.5:
                try:
                    like_btn = page.locator("[data-e2e='like-icon']").first
                    if await like_btn.is_visible(timeout=1000):
                        await like_btn.click()
                        liked += 1
                except Exception:
                    pass

            # Random scroll comments
            if random.random() < 0.3:
                try:
                    comment_icon = page.locator("[data-e2e='comment-icon']").first
                    if await comment_icon.is_visible(timeout=1000):
                        await comment_icon.click()
                        await asyncio.sleep(random.uniform(2.0, 4.0))
                        await human_scroll(page, "down", distance=300)
                        await asyncio.sleep(random.uniform(1.5, 3.0))
                        # Close comment pane if open
                        await page.keyboard.press("Escape")
                except Exception:
                    pass

            await human_scroll(page, direction="down", distance=random.randint(500, 750))
            await asyncio.sleep(random.uniform(1.2, 2.5))

        return {"search_keyword": search_kw, "likes": liked, "bookmarks": bookmarked}

    @classmethod
    async def _execute_day_3(cls, page: Page, account: Account, niche: Optional[Niche]) -> Dict[str, Any]:
        """
        Day 3: Final trust warm-up, natural like 5-10, bookmark 1-2, short spintax comment.
        """
        likes_target = random.randint(5, 10) if not settings.DRY_RUN else 1
        liked = 0

        for _ in range(15 if not settings.DRY_RUN else 3):
            watch_sec = random_watch_duration(8, 25)
            await asyncio.sleep(watch_sec)

            if liked < likes_target and random.random() < 0.6:
                try:
                    like_btn = page.locator("[data-e2e='like-icon']").first
                    if await like_btn.is_visible(timeout=1000):
                        await like_btn.click()
                        liked += 1
                except Exception:
                    pass

            await human_scroll(page, direction="down", distance=random.randint(500, 750))
            await asyncio.sleep(random.uniform(1.5, 3.0))

        return {"likes": liked, "status": "READY_FOR_SETUP"}
