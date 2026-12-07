from __future__ import annotations

import asyncio
import random
import uuid
from typing import Any, Dict, List, Optional

from sqlalchemy import select

from app.core.async_utils import now_utc_naive, spawn_background_task
from app.core.logging import logger
from app.db.models.account import Account
from app.db.session import AsyncSessionLocal, not_archived_clause
from app.services.audit_service import log_activity
from app.services.proxy_coordinator import (
    order_items_proxy_safe,
    partition_into_proxy_tiers,
    proxy_coordinator,
)
from app.workers.scheduler import execute_account_upload_job


class AsyncBatchPublishManager:
    """
    Process-wide async batch publish orchestrator:
    - Runs in background (returns 202 immediately with `batch_id`) so route changes / refreshes never kill the queue.
    - Uses phase-aligned proxy tiering + ProxyRhythmCoordinator with up to 2 parallel workers.
    - Supports graceful stop (finishes in-flight upload, cancels remaining pending items).
    """

    def __init__(self) -> None:
        self._task: Optional[asyncio.Task[Any]] = None
        self._state: Dict[str, Any] = self._empty_state()

    @staticmethod
    def _empty_state() -> Dict[str, Any]:
        return {
            "batch_id": None,
            "running": False,
            "stop_requested": False,
            "total": 0,
            "proxy_tiers": 0,
            "completed": 0,
            "success_count": 0,
            "failed_count": 0,
            "cancelled_count": 0,
            "started_at": None,
            "finished_at": None,
            "privacy_mode": "PUBLIC",
            "headless": False,
            "items": [],
        }

    def get_status(self) -> Dict[str, Any]:
        return dict(self._state)

    def request_stop(self) -> Dict[str, Any]:
        if not self._state.get("running"):
            return {"success": True, "message": "Không có hàng đợi đăng hàng loạt nào đang chạy.", **self.get_status()}
        self._state["stop_requested"] = True
        spawn_background_task(
            log_activity("BATCH_PUBLISH_STOP", f"Yêu cầu dừng hàng đợi đăng bài batch {self._state.get('batch_id')}"),
            name="audit_batch_stop",
        )
        return {
            "success": True,
            "message": "Đã gửi lệnh dừng an toàn — các kênh chưa bắt đầu sẽ bị hủy, kênh đang bấm Đăng sẽ hoàn tất.",
            **self.get_status(),
        }

    async def shutdown(self) -> None:
        if self._state.get("running"):
            self._state["stop_requested"] = True
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await asyncio.wait_for(self._task, timeout=2.0)
            except Exception:
                pass
        self._state["running"] = False

    async def start_batch(
        self,
        account_ids: List[int],
        *,
        privacy_mode: str = "PUBLIC",
        headless: bool = False,
        monitor: str = "secondary",
        manual_post: bool = False,
        enable_cooldown: bool = True,
        cooldown_min_minutes: float = 3.0,
        cooldown_max_minutes: float = 5.0,
        close_browser_after: bool = True,
        concurrency: int = 2,
    ) -> Dict[str, Any]:
        if self._state.get("running"):
            raise RuntimeError("Đang có một tiến trình đăng bài hàng loạt chạy nền. Hãy đợi hoàn tất hoặc bấm Dừng.")

        if not account_ids:
            raise ValueError("Vui lòng chọn ít nhất 1 kênh để đăng!")

        async with AsyncSessionLocal() as db:
            rows = (
                await db.execute(
                    select(Account.id, Account.slot_number, Account.username, Account.proxy_id)
                    .where(Account.id.in_(account_ids), not_archived_clause(), Account.status != "SHADOWBAN_SUSPECT")
                )
            ).all()

        if not rows:
            raise ValueError("Không tìm thấy kênh hợp lệ (chưa lưu trữ, không shadowban) để đăng!")

        meta_by_acc = {
            int(r[0]): {"slot_number": r[1] or r[0], "username": r[2] or f"acc_{r[0]}", "proxy_id": r[3]}
            for r in rows
        }
        valid_ids = list(meta_by_acc.keys())
        tiers = partition_into_proxy_tiers(valid_ids, lambda aid: meta_by_acc[aid]["proxy_id"])
        ordered_ids = order_items_proxy_safe(valid_ids, lambda aid: meta_by_acc[aid]["proxy_id"])
        batch_id = f"batch_{uuid.uuid4().hex[:8]}"

        items_list: List[Dict[str, Any]] = [
            {
                "account_id": aid,
                "slot_number": meta_by_acc[aid]["slot_number"],
                "username": meta_by_acc[aid]["username"],
                "proxy_id": meta_by_acc[aid]["proxy_id"],
                "status": "PENDING",
                "message": "Đang xếp hàng phân tầng Proxy...",
                "caption_used": None,
                "error": None,
            }
            for aid in ordered_ids
        ]
        item_map = {it["account_id"]: it for it in items_list}

        self._state = {
            "batch_id": batch_id,
            "running": True,
            "stop_requested": False,
            "total": len(ordered_ids),
            "proxy_tiers": len(tiers),
            "completed": 0,
            "success_count": 0,
            "failed_count": 0,
            "cancelled_count": 0,
            "started_at": now_utc_naive().isoformat(),
            "finished_at": None,
            "privacy_mode": privacy_mode,
            "headless": headless,
            "items": items_list,
        }

        await log_activity(
            "BATCH_PUBLISH_START",
            f"Khởi chạy Async Batch Publish ({batch_id}): {len(ordered_ids)} kênh, {len(tiers)} tầng Proxy, {privacy_mode}.",
        )

        max_workers = min(max(1, int(concurrency)), 2, len(ordered_ids))
        pending = list(ordered_ids)
        dispatched_proxies: set[int] = set()
        lock = asyncio.Lock()

        async def _worker(slot_idx: int) -> None:
            if slot_idx > 0:
                await asyncio.sleep(random.uniform(3.0, 8.0))
            while True:
                if self._state.get("stop_requested"):
                    return
                chosen_id: Optional[int] = None
                chosen_proxy: Optional[int] = None
                wait_sec = 0.5

                async with lock:
                    if not pending or self._state.get("stop_requested"):
                        return
                    candidates = [
                        (idx, aid)
                        for idx, aid in enumerate(pending)
                        if meta_by_acc[aid]["proxy_id"] is None or meta_by_acc[aid]["proxy_id"] not in dispatched_proxies
                    ]
                    if candidates:
                        ready_rel, wait_sec = proxy_coordinator.pick_next_ready_index(
                            [aid for _, aid in candidates],
                            get_account_id=lambda aid: aid,
                            get_proxy_id=lambda aid: meta_by_acc[aid]["proxy_id"],
                            task_type="PUBLISH",
                        )
                        if ready_rel is not None:
                            orig_idx, chosen_id = candidates[ready_rel]
                            pending.pop(orig_idx)
                            chosen_proxy = meta_by_acc[chosen_id]["proxy_id"]
                            if chosen_proxy is not None:
                                dispatched_proxies.add(chosen_proxy)
                        elif not dispatched_proxies:
                            best_orig_idx, best_aid = min(
                                candidates,
                                key=lambda pair: proxy_coordinator.remaining_cooldown_seconds(
                                    meta_by_acc[pair[1]]["proxy_id"], pair[1], task_type="PUBLISH"
                                )[0],
                            )
                            pending.pop(best_orig_idx)
                            chosen_id = best_aid
                            chosen_proxy = meta_by_acc[chosen_id]["proxy_id"]
                            if chosen_proxy is not None:
                                dispatched_proxies.add(chosen_proxy)
                    else:
                        wait_sec = 1.0

                if chosen_id is None:
                    await asyncio.sleep(min(2.0, max(0.5, wait_sec)))
                    continue

                it = item_map[chosen_id]
                rem_cd, _ = proxy_coordinator.remaining_cooldown_seconds(chosen_proxy, chosen_id, task_type="PUBLISH")
                it["status"] = "WAITING_COOLDOWN" if rem_cd > 0 else "RUNNING"
                it["message"] = (
                    f"Chờ giãn nhịp Proxy #{chosen_proxy} (~{max(1, int((rem_cd + 59) // 60))}p)..."
                    if rem_cd > 0
                    else f"Worker #{slot_idx + 1} đang đăng bài..."
                )

                try:
                    res = await execute_account_upload_job(
                        account_id=chosen_id,
                        privacy_mode=privacy_mode,
                        skip_cooldown=not enable_cooldown,
                        headless=headless,
                        monitor=monitor,
                        manual_post=manual_post,
                        enable_cooldown=enable_cooldown,
                        cooldown_min_minutes=cooldown_min_minutes,
                        cooldown_max_minutes=cooldown_max_minutes,
                        close_browser_after=close_browser_after,
                        slot_index=slot_idx if max_workers == 2 else None,
                        slot_total=max_workers,
                    )
                    if res.get("success"):
                        it["status"] = "SUCCESS"
                        it["caption_used"] = res.get("caption_used")
                        it["message"] = "Đăng bài thành công!"
                        self._state["success_count"] += 1
                    else:
                        it["status"] = "FAILED"
                        it["error"] = res.get("error") or "Lỗi đăng bài"
                        it["message"] = it["error"][:120]
                        self._state["failed_count"] += 1
                except Exception as exc:
                    it["status"] = "FAILED"
                    it["error"] = str(exc)
                    it["message"] = str(exc)[:120]
                    self._state["failed_count"] += 1
                finally:
                    self._state["completed"] += 1
                    if chosen_proxy is not None:
                        async with lock:
                            dispatched_proxies.discard(chosen_proxy)

        async def _orchestrate() -> None:
            try:
                await asyncio.gather(*[_worker(i) for i in range(max_workers)], return_exceptions=True)
                # Đánh dấu các kênh còn lại chưa kịp chạy là CANCELLED nếu user bấm Dừng
                for rem_aid in pending:
                    rem_it = item_map[rem_aid]
                    if rem_it["status"] == "PENDING":
                        rem_it["status"] = "CANCELLED"
                        rem_it["message"] = "Đã dừng theo yêu cầu người dùng."
                        self._state["cancelled_count"] += 1
                        self._state["completed"] += 1
            finally:
                self._state["running"] = False
                self._state["finished_at"] = now_utc_naive().isoformat()
                logger.info(
                    f"[ASYNC-BATCH:{batch_id}] Hoàn tất: "
                    f"{self._state['success_count']} thành công, "
                    f"{self._state['failed_count']} lỗi, "
                    f"{self._state['cancelled_count']} hủy."
                )

        self._task = spawn_background_task(_orchestrate(), name=f"async_publish_{batch_id}")
        return self.get_status()


batch_publish_manager = AsyncBatchPublishManager()
