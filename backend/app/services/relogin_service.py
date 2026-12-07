import asyncio
import random
from typing import List, Optional, Dict, Any
from sqlalchemy import select

from app.db.models.account import Account
from app.db.session import AsyncSessionLocal
from app.automation.flows.login_flow import AutoLoginFlow
from app.services.proxy_coordinator import order_items_proxy_safe, proxy_coordinator
from app.services.window_tiler import calculate_10_grid_bounds
from app.core.logging import logger


class ReloginService:
    """
    Orchestration service to auto-relogin accounts when expired:
    - Supports 'direct' (headful tiled across monitor) or 'background' (headless).
    - Concurrency control with semaphore and staggered 1.5s launch intervals.
    - Updates DB and Live Status.
    """

    @classmethod
    async def relogin_single_account(
        cls,
        account_id: int,
        headless: bool = False,
        monitor: str = "primary"
    ) -> Dict[str, Any]:
        """Auto-relogins a single account."""
        return await AutoLoginFlow.execute_login(
            account_id=account_id,
            headless=headless,
            monitor=monitor
        )

    @classmethod
    async def relogin_bulk_expired(
        cls,
        account_ids: Optional[List[int]] = None,
        headless: bool = False,
        monitor: str = "primary",
        concurrency: int = 3
    ) -> Dict[str, Any]:
        """
        Finds all accounts marked EXPIRED (or the specified account_ids)
        and runs auto-relogin with concurrency control.
        """
        async with AsyncSessionLocal() as db:
            stmt = select(Account.id, Account.proxy_id)
            if account_ids and len(account_ids) > 0:
                stmt = stmt.where(Account.id.in_(account_ids))
            else:
                stmt = stmt.where(Account.cookie_status == "EXPIRED")
            stmt = stmt.order_by(Account.id.asc())

            res = await db.execute(stmt)
            raw_targets = [(int(row[0]), row[1]) for row in res.fetchall()]

        if not raw_targets:
            return {
                "success": True,
                "total_processed": 0,
                "success_count": 0,
                "failed_count": 0,
                "message": "Không có tài khoản nào bị EXPIRED cần đăng nhập lại.",
                "results": []
            }

        ordered_targets = order_items_proxy_safe(raw_targets, lambda t: t[1])
        target_ids = [aid for aid, _ in ordered_targets]
        total_cnt = len(ordered_targets)
        mode_str = "Chạy ngầm (Headless)" if headless else f"Trực tiếp trên {monitor} monitor"
        logger.info(f"Bắt đầu đăng nhập lại an toàn Proxy cho {total_cnt} nick EXPIRED [{mode_str}, luồng: {concurrency}]: {target_ids}")

        sem = asyncio.Semaphore(max(1, min(concurrency, 3)))
        results = []
        success_count = 0
        failed_count = 0

        async def _relogin_worker(idx: int, aid: int, pid: Optional[int]):
            nonlocal success_count, failed_count
            bounds = calculate_10_grid_bounds(index=idx, total=total_cnt, monitor=monitor, account_id=aid) if not headless else None

            async with proxy_coordinator.acquire_proxy_slot(
                proxy_id=pid,
                account_id=aid,
                task_type="MIXED",
                min_gap_override=120.0,
            ):
                if idx > 0:
                    await asyncio.sleep(random.uniform(4.0, 12.0))
                async with sem:
                    res = await AutoLoginFlow.execute_login(
                        account_id=aid,
                        headless=headless,
                        monitor=monitor,
                        window_bounds=bounds
                    )
                    results.append(res)
                    if res.get("success"):
                        success_count += 1
                    else:
                        failed_count += 1

        tasks = [_relogin_worker(i, aid, pid) for i, (aid, pid) in enumerate(ordered_targets)]
        await asyncio.gather(*tasks, return_exceptions=True)

        summary_msg = f"Đã xử lý xong {total_cnt} nick EXPIRED: {success_count} thành công, {failed_count} thất bại."
        logger.info(summary_msg)

        return {
            "success": success_count > 0,
            "total_processed": total_cnt,
            "success_count": success_count,
            "failed_count": failed_count,
            "message": summary_msg,
            "results": results
        }
