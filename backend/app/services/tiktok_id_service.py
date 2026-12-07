import re
import random
import asyncio
from typing import List, Optional, Dict, Any

from sqlalchemy import select
from app.db.models.account import Account
from app.db.models.proxy import Proxy
from app.db.session import AsyncSessionLocal
from app.core.security import decrypt_data, encrypt_data
from app.core.logging import logger
from app.automation.browser_factory import get_browser_provider
from app.automation.cookie_manager import inject_account_cookies, extract_and_save_cookies
from app.services.proxy_guard import ProxyGuard, ProxyKillSwitchTriggered
from app.services.proxy_coordinator import order_items_proxy_safe, proxy_coordinator
from app.services.window_tiler import calculate_10_grid_bounds
from app.services.status_service import AccountStatusManager

_FIRST_PARTS = [
    "minhanh", "hoangnam", "thuytrang", "quocbao", "lananh",
    "khanhlinh", "tuananh", "ngocmai", "ducanh", "phuongvy",
    "huyhoang", "thaomy", "giahan", "baochau", "anhthu",
]
_SECOND_PARTS = [
    "daily", "clips", "vibes", "story", "notes",
    "life", "mood", "corner", "studio", "reels",
    "hub", "zone", "moments", "diary", "chill",
]


def is_default_user_id(username: Optional[str]) -> bool:
    """Chỉ nhận diện các tài khoản dạng mặc định user<số> (vd: user5760992399697)."""
    if not username:
        return False
    return bool(re.match(r"^user\d{6,}$", username.strip().lower()))


def generate_natural_tiktok_id() -> str:
    """Sinh TikTok ID tự nhiên ngẫu nhiên (chữ thường, dấu chấm/gạch dưới, 2-4 số)."""
    p1 = random.choice(_FIRST_PARTS)
    p2 = random.choice(_SECOND_PARTS)
    sep = random.choice([".", "_"])
    num = random.randint(10, 9999)
    return f"{p1}{sep}{p2}{num}"


class TikTokIdService:
    """Tự động đổi TikTok ID (username) trên trình duyệt cho các nick user... và lưu vào DB."""

    @classmethod
    async def randomize_single_account_id(
        cls,
        account_id: int,
        headless: bool = False,
        monitor: str = "secondary",
    ) -> Dict[str, Any]:
        async with AsyncSessionLocal() as db:
            account = await db.get(Account, account_id)
            if not account:
                return {"success": False, "account_id": account_id, "message": "Không tìm thấy tài khoản."}
            if not is_default_user_id(account.username):
                return {
                    "success": False,
                    "account_id": account_id,
                    "skipped": True,
                    "message": f"Bỏ qua @{account.username} (không phải dạng user...)."
                }
            proxy = await db.get(Proxy, account.proxy_id) if account.proxy_id else None
            try:
                await ProxyGuard.preflight_proxy_guard(proxy)
                await db.commit()
            except ProxyKillSwitchTriggered as ks_err:
                await db.commit()
                AccountStatusManager.set_status(account_id, "ERROR", str(ks_err)[:80], 0)
                return {"success": False, "account_id": account_id, "message": str(ks_err)}
            old_username = account.username

        provider = get_browser_provider(account.browser_engine)
        bounds = calculate_10_grid_bounds(monitor=monitor, account_id=account_id) if not headless else None
        context = None
        try:
            AccountStatusManager.set_status(account_id, "RUNNING", f"Đang mở trình duyệt đổi TikTok ID cho @{old_username}...", 30)
            context = await provider.launch_context(
                account=account,
                proxy=proxy,
                headless=headless,
                window_bounds=bounds,
            )
            await inject_account_cookies(context, account.credentials_encrypted)
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto(f"https://www.tiktok.com/@{old_username}", wait_until="domcontentloaded", timeout=35000)
            await asyncio.sleep(random.uniform(2.5, 4.0))

            edit_selectors = [
                "[data-e2e='edit-profile-entrance']",
                "[data-e2e='edit-profile']",
                "button:has-text('Chỉnh sửa hồ sơ')",
                "button:has-text('Sửa hồ sơ')",
                "button:has-text('Edit profile')",
                "div[role='button']:has-text('Sửa hồ sơ')",
                "div[role='button']:has-text('Edit profile')",
            ]
            edit_btn = None
            for sel in edit_selectors:
                cand_btn = page.locator(sel).first
                if await cand_btn.is_visible(timeout=2000):
                    edit_btn = cand_btn
                    break
            if not edit_btn:
                return {"success": False, "account_id": account_id, "message": "Không thấy nút Sửa hồ sơ / Edit profile (có thể chưa đăng nhập)."}
            await edit_btn.click()
            await asyncio.sleep(random.uniform(1.8, 2.8))

            username_selectors = [
                "input[data-e2e='edit-username']",
                "input[placeholder*='TikTok ID']",
                "input[placeholder*='Username']",
                "input[name='username']",
                "input[aria-label*='Username']",
            ]
            username_input = None
            for sel in username_selectors:
                cand_inp = page.locator(sel).first
                if await cand_inp.is_visible(timeout=2000):
                    username_input = cand_inp
                    break
            if not username_input:
                return {"success": False, "account_id": account_id, "message": "Không tìm thấy ô nhập TikTok ID (Username)."}

            new_id = None
            for _ in range(4):
                cand = generate_natural_tiktok_id()
                await username_input.click()
                await username_input.fill("")
                await asyncio.sleep(0.4)
                await username_input.fill(cand)
                await asyncio.sleep(random.uniform(2.2, 3.2))

                save_btn = page.locator(
                    "button[data-e2e='edit-profile-save']:not([disabled]), "
                    "button:has-text('Lưu'):not([disabled]), "
                    "button:has-text('Save'):not([disabled])"
                ).last
                if await save_btn.is_visible(timeout=1500) and await save_btn.is_enabled():
                    await save_btn.click()
                    await asyncio.sleep(random.uniform(1.5, 2.5))
                    confirm_btn = page.locator(
                        "button:has-text('Đặt TikTok ID'), "
                        "button:has-text('Set username'), "
                        "button:has-text('Xác nhận'), "
                        "button:has-text('Confirm')"
                    ).last
                    if await confirm_btn.is_visible(timeout=3000):
                        await confirm_btn.click()
                        await asyncio.sleep(2.5)
                    new_id = cand
                    break

            if not new_id:
                return {"success": False, "account_id": account_id, "message": "Không thể lưu TikTok ID mới (nút Lưu không khả dụng)."}

            latest_enc = await extract_and_save_cookies(context, account.credentials_encrypted)
            async with AsyncSessionLocal() as db:
                acc = await db.get(Account, account_id)
                if acc:
                    creds = decrypt_data(latest_enc or acc.credentials_encrypted, as_json=True) or {}
                    creds["username"] = new_id
                    acc.credentials_encrypted = encrypt_data(creds)
                    acc.username = new_id
                    acc.notes = f"Đã đổi TikTok ID từ {old_username} -> {new_id}"
                    await db.commit()

            AccountStatusManager.set_status(account_id, "IDLE", f"Đã đổi TikTok ID thành @{new_id}", 100)
            logger.info(f"Acc #{account_id}: Đã đổi TikTok ID {old_username} -> {new_id}")
            return {"success": True, "account_id": account_id, "old_username": old_username, "new_username": new_id}
        except Exception as e:
            logger.error(f"Acc #{account_id}: Lỗi đổi TikTok ID: {e}")
            return {"success": False, "account_id": account_id, "message": str(e)}
        finally:
            if context:
                try:
                    await provider.close_context()
                except Exception:
                    pass

    @classmethod
    async def randomize_bulk_user_ids(
        cls,
        account_ids: Optional[List[int]] = None,
        headless: bool = False,
        monitor: str = "secondary",
    ) -> Dict[str, Any]:
        async with AsyncSessionLocal() as db:
            stmt = select(Account).order_by(Account.id.asc())
            if account_ids:
                stmt = stmt.where(Account.id.in_(account_ids))
            accounts = list((await db.execute(stmt)).scalars().all())

        targets = order_items_proxy_safe(
            [a for a in accounts if is_default_user_id(a.username)],
            lambda a: a.proxy_id,
        )
        if not targets:
            return {"success": True, "total_processed": 0, "results": [], "message": "Không có tài khoản dạng user... nào cần đổi ID."}

        sem = asyncio.Semaphore(3)
        results = []

        async def _worker(idx: int, acc_obj: Account):
            async with proxy_coordinator.acquire_proxy_slot(
                proxy_id=acc_obj.proxy_id,
                account_id=acc_obj.id,
                task_type="MIXED",
                min_gap_override=20.0,
            ):
                if idx > 0 and not headless:
                    await asyncio.sleep(random.uniform(4.0, 12.0))
                async with sem:
                    res = await cls.randomize_single_account_id(acc_obj.id, headless=headless, monitor=monitor)
                    results.append(res)

        await asyncio.gather(*[_worker(i, a) for i, a in enumerate(targets)], return_exceptions=True)
        ok_cnt = sum(1 for r in results if isinstance(r, dict) and r.get("success"))
        return {
            "success": True,
            "total_processed": len(targets),
            "success_count": ok_cnt,
            "results": results,
            "message": f"Đã xử lý đổi TikTok ID cho {len(targets)} tài khoản user... ({ok_cnt} thành công).",
        }
