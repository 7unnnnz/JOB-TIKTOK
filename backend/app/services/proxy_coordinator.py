"""
Proxy Rhythm Coordinator & Anti-Overlap Partitioning Engine (Persistent SQLite Edition).

Bảo vệ dàn tài khoản dùng chung Proxy (ví dụ 30 tài khoản chia sẻ 15 Proxy VN):
1. Per-Proxy + Exit-IP Exclusive Lock: không bao giờ cho phép 2 tài khoản dùng chung 1 Proxy/Exit-IP cùng lúc.
2. Persistent Cross-Account Cooldown (SQLite `proxy_leases`): sống sót qua restart/cập nhật app; không giữ
   `proxy_lock` suốt 18 phút chờ cooldown; không bao giờ hạ thấp `cooldown_until` đã có.
3. Phase-Aligned Tiering (`partition_into_proxy_tiers`): phân tầng 2 acc chung proxy cách xa tối đa.
4. Shift-Level Hard Gap (`build_proxy_safe_shift_schedule`): ép tối thiểu 90 phút giữa 2 acc chung proxy.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, TypeVar

from sqlalchemy import text

from app.core.async_utils import spawn_background_task
from app.core.logging import logger

T = TypeVar("T")

# Khoảng giãn nhịp an toàn (giây) giữa 2 TÀI KHOẢN KHÁC NHAU dùng chung 1 Proxy
PUBLISH_CROSS_ACCOUNT_COOLDOWN_SEC = 18 * 60   # 18 phút (cộng jitter 0-3p => 18-21 phút)
FYP_CROSS_ACCOUNT_COOLDOWN_SEC = 12 * 60       # 12 phút (cộng jitter 0-2p => 12-14 phút)
MIXED_CROSS_ACCOUNT_COOLDOWN_SEC = 10 * 60     # 10 phút khi tác vụ khác nhau
SAME_ACCOUNT_COOLDOWN_SEC = 10                 # 10 giây nếu chính tài khoản đó chạy tiếp


class ProxyCancelledWaitError(Exception):
    """Raised when an account is stopped/cancelled while waiting for its shared proxy slot."""


@dataclass
class ProxySlotLease:
    """Handle yielded from acquire_proxy_slot allowing callers to opt-out of cooldown recording on early pre-browser failure."""
    proxy_id: Optional[int]
    account_id: int
    task_type: str
    exit_ip: Optional[str] = None
    record_cooldown: bool = True


def _cross_account_gap_seconds(prev_task: str, next_task: str) -> float:
    p = (prev_task or "").upper()
    n = (next_task or "").upper()
    if p in ("PUBLISH", "UPLOAD") or n in ("PUBLISH", "UPLOAD"):
        return float(PUBLISH_CROSS_ACCOUNT_COOLDOWN_SEC)
    if p == "FYP" and n == "FYP":
        return float(FYP_CROSS_ACCOUNT_COOLDOWN_SEC)
    return float(MIXED_CROSS_ACCOUNT_COOLDOWN_SEC)


def _cooldown_jitter_seconds(task_type: str) -> float:
    t = (task_type or "").upper()
    if t == "PUBLISH":
        return random.uniform(0.0, 180.0)
    if t == "FYP":
        return random.uniform(0.0, 120.0)
    return random.uniform(0.0, 60.0)


def partition_into_proxy_tiers(
    items: Sequence[T],
    get_proxy_id: Callable[[T], Optional[int]],
    rng: Optional[random.Random] = None,
) -> List[List[T]]:
    """Phân chia danh sách tài khoản thành các TẦNG (tiers) tách biệt hoàn toàn theo proxy_id."""
    if not items:
        return []
    r = rng or random.Random()
    by_proxy: Dict[Any, List[T]] = defaultdict(list)
    direct_items: List[T] = []

    for item in items:
        pid = get_proxy_id(item)
        if pid is None:
            direct_items.append(item)
        else:
            by_proxy[pid].append(item)

    proxy_keys = list(by_proxy.keys())
    r.shuffle(proxy_keys)

    max_depth = max((len(v) for v in by_proxy.values()), default=0)
    for pid in proxy_keys:
        r.shuffle(by_proxy[pid])

    if max_depth == 0:
        r.shuffle(direct_items)
        return [direct_items]

    tiers: List[List[T]] = [[] for _ in range(max_depth)]
    for tier_idx in range(max_depth):
        for pid in proxy_keys:
            bucket = by_proxy[pid]
            if tier_idx < len(bucket):
                tiers[tier_idx].append(bucket[tier_idx])

    r.shuffle(direct_items)
    for idx, d_item in enumerate(direct_items):
        tiers[idx % max_depth].append(d_item)

    return [t for t in tiers if t]


def order_items_proxy_safe(
    items: Sequence[T],
    get_proxy_id: Callable[[T], Optional[int]],
    rng: Optional[random.Random] = None,
) -> List[T]:
    tiers = partition_into_proxy_tiers(items, get_proxy_id, rng=rng)
    ordered: List[T] = []
    for tier in tiers:
        ordered.extend(tier)
    return ordered


def build_proxy_safe_waves(
    items: Sequence[T],
    get_proxy_id: Callable[[T], Optional[int]],
    min_wave: int = 3,
    max_wave: int = 4,
    rng: Optional[random.Random] = None,
) -> List[List[T]]:
    r = rng or random.Random()
    lo = max(1, int(min_wave))
    hi = max(lo, int(max_wave))
    tiers = partition_into_proxy_tiers(items, get_proxy_id, rng=r)
    waves: List[List[T]] = []

    for tier in tiers:
        idx = 0
        n = len(tier)
        while idx < n:
            size = r.randint(lo, hi)
            waves.append(tier[idx : idx + size])
            idx += size

    return waves


def build_proxy_safe_shift_schedule(
    account_ids: Sequence[int],
    proxy_by_acc: Dict[int, Optional[int]],
    start_str: str,
    end_str: str,
    jitter_minutes: int = 15,
    min_proxy_gap_minutes: int = 90,
    target_date: Optional[datetime] = None,
    rng: Optional[random.Random] = None,
) -> List[Tuple[int, datetime, int]]:
    """Tính lịch đăng bài theo ca với bảo vệ 2 lớp chống trùng IP Proxy."""
    if not account_ids:
        return []

    r = rng or random.Random()
    now = target_date or datetime.now()
    sh, sm = map(int, start_str.split(":"))
    eh, em = map(int, end_str.split(":"))

    start_dt = now.replace(hour=sh, minute=sm, second=0, microsecond=0)
    end_dt = now.replace(hour=eh, minute=em, second=0, microsecond=0)
    if end_dt <= start_dt:
        end_dt += timedelta(days=1)

    total_sec = max(60.0, (end_dt - start_dt).total_seconds())
    tiers = partition_into_proxy_tiers(account_ids, lambda aid: proxy_by_acc.get(aid), rng=r)

    scheduled: List[Tuple[int, datetime, int]] = []
    last_time_by_proxy: Dict[int, datetime] = {}
    gap_floor_sec = max(0, int(min_proxy_gap_minutes)) * 60

    for tier_idx, tier_accs in enumerate(tiers):
        n = len(tier_accs)
        tier_base_offset = timedelta(minutes=tier_idx * max(0, int(min_proxy_gap_minutes)))
        tier_start = start_dt + tier_base_offset
        step_sec = total_sec / max(1, n)
        max_jitter_sec = min(int(jitter_minutes) * 60, int(step_sec * 0.45))

        for pos, acc_id in enumerate(tier_accs):
            base_offset_sec = step_sec * pos + r.uniform(0.0, max(1.0, step_sec * 0.35))
            jitter_sec = r.randint(-max_jitter_sec, max_jitter_sec) if max_jitter_sec > 0 else 0
            raw_sec = max(0.0, min(total_sec - 15.0, base_offset_sec + jitter_sec))
            run_dt = tier_start + timedelta(seconds=raw_sec)

            pid = proxy_by_acc.get(acc_id)
            if pid is not None and pid in last_time_by_proxy and gap_floor_sec > 0:
                min_allowed = last_time_by_proxy[pid] + timedelta(seconds=gap_floor_sec + r.randint(60, 420))
                if run_dt < min_allowed:
                    run_dt = min_allowed

            if pid is not None:
                last_time_by_proxy[pid] = run_dt
            scheduled.append((acc_id, run_dt, tier_idx + 1))

    scheduled.sort(key=lambda x: x[1])
    return scheduled


class ProxyRhythmCoordinator:
    """
    Bộ điều phối Proxy toàn cục (Process-wide + Persistent SQLite `proxy_leases`):
    1. Per-Proxy & Per-Exit-IP Exclusive Lock.
    2. Cross-Account Cooldown bền vững qua restart, không giữ lock suốt 18 phút chờ,
       không bao giờ hạ thấp cooldown_until đã có.
    3. Smart Queue Picker + Realtime Snapshot (active, waiting, cooldown).
    """

    def __init__(self, clock: Callable[[], float] = time.time, *, persist: bool = False):
        self._clock = clock
        self._persist = persist
        self._proxy_locks: Dict[int, asyncio.Lock] = {}
        self._ip_locks: Dict[str, asyncio.Lock] = {}
        self._active_owner: Dict[int, Dict[str, Any]] = {}
        self._active_by_ip: Dict[str, Dict[str, Any]] = {}
        self._waiting_accounts: Dict[int, Dict[int, Dict[str, Any]]] = defaultdict(dict)
        self._last_usage: Dict[int, Dict[str, Any]] = {}
        self._last_usage_by_ip: Dict[str, Dict[str, Any]] = {}

    def _get_proxy_lock(self, proxy_id: int) -> asyncio.Lock:
        lock = self._proxy_locks.get(proxy_id)
        if lock is None:
            lock = asyncio.Lock()
            self._proxy_locks[proxy_id] = lock
        return lock

    def _get_ip_lock(self, exit_ip: str) -> asyncio.Lock:
        lock = self._ip_locks.get(exit_ip)
        if lock is None:
            lock = asyncio.Lock()
            self._ip_locks[exit_ip] = lock
        return lock

    def reset(self) -> None:
        """Dùng cho unit test hoặc reset trạng thái trong memory."""
        self._proxy_locks.clear()
        self._ip_locks.clear()
        self._active_owner.clear()
        self._active_by_ip.clear()
        self._waiting_accounts.clear()
        self._last_usage.clear()
        self._last_usage_by_ip.clear()

    async def hydrate_from_db(self) -> int:
        """Khôi phục trạng thái cooldown proxy từ SQLite `proxy_leases` sau khi restart backend."""
        from app.db.session import AsyncSessionLocal
        loaded = 0
        now = self._clock()
        try:
            async with AsyncSessionLocal() as db:
                rows = (
                    await db.execute(
                        text(
                            "SELECT proxy_id, exit_ip, owner_account_id, task_type, "
                            "last_finished_epoch, jitter_sec, cooldown_until_epoch "
                            "FROM proxy_leases WHERE cooldown_until_epoch > :now"
                        ),
                        {"now": now},
                    )
                ).all()
                for row in rows:
                    pid, exit_ip, acc_id, ttype, finished_at, jitter, until_ts = row
                    rec = {
                        "account_id": int(acc_id),
                        "task_type": str(ttype or "PUBLISH").upper(),
                        "finished_at": float(finished_at),
                        "jitter_sec": float(jitter or 0.0),
                        "cooldown_until": float(until_ts or 0.0),
                        "exit_ip": str(exit_ip) if exit_ip else None,
                    }
                    self._last_usage[int(pid)] = rec
                    if exit_ip:
                        self._last_usage_by_ip[str(exit_ip)] = rec
                    loaded += 1
            if loaded:
                logger.info(f"[PROXY-RHYTHM] Đã khôi phục {loaded} bản ghi giãn nhịp Proxy còn hiệu lực từ SQLite.")
        except Exception as e:
            logger.debug(f"Bỏ qua hydrate proxy_leases: {type(e).__name__}: {e}")
        return loaded

    async def persist_lease_to_db(self, proxy_id: int, rec: Dict[str, Any]) -> None:
        """Ghi bền vững trạng thái cooldown xuống SQLite `proxy_leases`."""
        from app.db.session import AsyncSessionLocal
        try:
            async with AsyncSessionLocal() as db:
                await db.execute(
                    text(
                        """
                        INSERT INTO proxy_leases
                            (proxy_id, exit_ip, owner_account_id, task_type, last_finished_epoch, jitter_sec, cooldown_until_epoch, updated_at)
                        VALUES
                            (:pid, :ip, :aid, :tt, :fin, :jit, :until, CURRENT_TIMESTAMP)
                        ON CONFLICT(proxy_id) DO UPDATE SET
                            exit_ip = COALESCE(excluded.exit_ip, proxy_leases.exit_ip),
                            owner_account_id = excluded.owner_account_id,
                            task_type = excluded.task_type,
                            last_finished_epoch = excluded.last_finished_epoch,
                            jitter_sec = excluded.jitter_sec,
                            cooldown_until_epoch = MAX(proxy_leases.cooldown_until_epoch, excluded.cooldown_until_epoch),
                            updated_at = CURRENT_TIMESTAMP
                        """
                    ),
                    {
                        "pid": int(proxy_id),
                        "ip": rec.get("exit_ip"),
                        "aid": int(rec["account_id"]),
                        "tt": str(rec["task_type"]),
                        "fin": float(rec["finished_at"]),
                        "jit": float(rec.get("jitter_sec") or 0.0),
                        "until": float(rec.get("cooldown_until") or 0.0),
                    },
                )
                await db.commit()
        except Exception as e:
            logger.debug(f"Lỗi ghi proxy_leases cho Proxy #{proxy_id}: {type(e).__name__}")

    def mark_manual_active(self, proxy_id: Optional[int], account_id: int, exit_ip: Optional[str] = None) -> None:
        """Đánh dấu proxy đang có cửa sổ thủ công mở để Scheduler/FYP không chạy đè IP."""
        if proxy_id is None:
            return
        info = {
            "account_id": account_id,
            "task_type": "MANUAL",
            "started_at": self._clock(),
            "exit_ip": exit_ip,
        }
        self._active_owner[proxy_id] = info
        if exit_ip:
            self._active_by_ip[exit_ip] = info

    def release_manual_active(self, proxy_id: Optional[int], account_id: int, exit_ip: Optional[str] = None) -> None:
        """Nhả đánh dấu manual khi đóng cửa sổ và ghi giãn nhịp nhẹ (MIXED)."""
        if proxy_id is None:
            return
        cur = self._active_owner.get(proxy_id)
        if cur and cur.get("account_id") == account_id and cur.get("task_type") == "MANUAL":
            self._active_owner.pop(proxy_id, None)
            if cur.get("exit_ip"):
                self._active_by_ip.pop(cur["exit_ip"], None)
            self.record_proxy_finished(proxy_id, account_id, task_type="MIXED", exit_ip=exit_ip or cur.get("exit_ip"))

    def is_proxy_busy(self, proxy_id: Optional[int], exit_ip: Optional[str] = None) -> bool:
        if proxy_id is not None and proxy_id in self._active_owner:
            return True
        if exit_ip and exit_ip in self._active_by_ip:
            return True
        return False

    def remaining_cooldown_seconds(
        self,
        proxy_id: Optional[int],
        account_id: int,
        task_type: str = "PUBLISH",
        min_gap_override: Optional[float] = None,
        exit_ip: Optional[str] = None,
    ) -> Tuple[float, Optional[int]]:
        """Trả về (số giây cần chờ thêm, account_id vừa dùng proxy/exit_ip đó)."""
        if proxy_id is None and not exit_ip:
            return 0.0, None

        records = []
        if proxy_id is not None and proxy_id in self._last_usage:
            records.append(self._last_usage[proxy_id])
        if exit_ip and exit_ip in self._last_usage_by_ip:
            records.append(self._last_usage_by_ip[exit_ip])
        if not records:
            return 0.0, None

        now = self._clock()
        best_rem = 0.0
        best_acc: Optional[int] = None

        for last in records:
            last_acc = last["account_id"]
            finished_at = float(last["finished_at"])

            if last_acc == account_id:
                rem = (finished_at + SAME_ACCOUNT_COOLDOWN_SEC) - now
            else:
                base_gap = (
                    float(min_gap_override)
                    if min_gap_override is not None
                    else _cross_account_gap_seconds(last.get("task_type", ""), task_type)
                )
                jitter = float(last.get("jitter_sec", 0.0)) if min_gap_override is None else 0.0
                computed_until = finished_at + base_gap + jitter
                stored_until = float(last.get("cooldown_until") or 0.0) if min_gap_override is None else 0.0
                target_until = max(computed_until, stored_until)
                rem = target_until - now

            if rem > best_rem:
                best_rem = rem
                best_acc = last_acc

        return (best_rem, best_acc) if best_rem > 0 else (0.0, None)

    def pick_next_ready_index(
        self,
        pending_items: Sequence[T],
        get_account_id: Callable[[T], int],
        get_proxy_id: Callable[[T], Optional[int]],
        task_type: str = "PUBLISH",
        min_gap_override: Optional[float] = None,
    ) -> Tuple[Optional[int], float]:
        min_wait = float("inf")
        for idx, item in enumerate(pending_items):
            pid = get_proxy_id(item)
            if self.is_proxy_busy(pid):
                continue
            rem, _ = self.remaining_cooldown_seconds(
                pid,
                get_account_id(item),
                task_type=task_type,
                min_gap_override=min_gap_override,
            )
            if rem <= 0.0:
                return idx, 0.0
            if rem < min_wait:
                min_wait = rem

        if min_wait == float("inf"):
            return None, 1.0
        return None, min_wait

    def record_proxy_finished(
        self,
        proxy_id: Optional[int],
        account_id: int,
        task_type: str = "PUBLISH",
        jitter_sec: Optional[float] = None,
        exit_ip: Optional[str] = None,
    ) -> None:
        if proxy_id is None:
            return
        now = self._clock()
        norm_task = (task_type or "PUBLISH").upper()
        jit = _cooldown_jitter_seconds(norm_task) if jitter_sec is None else float(jitter_sec)
        new_until = now + _cross_account_gap_seconds(norm_task, norm_task) + jit

        prev = self._last_usage.get(proxy_id)
        prev_until = float(prev.get("cooldown_until") or 0.0) if prev else 0.0
        # Không bao giờ hạ thấp cooldown_until hiện có (vd: tác vụ nhẹ sau khi vừa PUBLISH)
        effective_until = max(prev_until, new_until)
        effective_ip = exit_ip or (prev.get("exit_ip") if prev else None)

        rec = {
            "account_id": account_id,
            "task_type": norm_task,
            "finished_at": now,
            "jitter_sec": jit,
            "cooldown_until": effective_until,
            "exit_ip": effective_ip,
        }
        self._last_usage[proxy_id] = rec
        if effective_ip:
            self._last_usage_by_ip[effective_ip] = rec

        if self._persist:
            try:
                asyncio.get_running_loop()
                spawn_background_task(self.persist_lease_to_db(proxy_id, rec), name=f"persist_lease_{proxy_id}")
            except RuntimeError:
                pass

    @asynccontextmanager
    async def acquire_proxy_slot(
        self,
        proxy_id: Optional[int],
        account_id: int,
        task_type: str = "PUBLISH",
        stop_check: Optional[Callable[[], bool]] = None,
        on_wait: Optional[Callable[[float, Optional[int]], None]] = None,
        min_gap_override: Optional[float] = None,
        poll_interval_sec: float = 2.0,
        exit_ip: Optional[str] = None,
    ):
        """
        Giữ khóa độc quyền trên `proxy_id` (và `exit_ip` nếu có) cho `account_id`.
        Chờ cooldown NGOÀI proxy_lock để không chặn tài khoản cùng ID hoặc làm sai is_proxy_busy().
        """
        lease = ProxySlotLease(proxy_id=proxy_id, account_id=account_id, task_type=(task_type or "PUBLISH").upper(), exit_ip=exit_ip)
        if proxy_id is None and not exit_ip:
            yield lease
            return

        proxy_lock = self._get_proxy_lock(proxy_id) if proxy_id is not None else None
        ip_lock = self._get_ip_lock(exit_ip) if exit_ip else None
        logged_wait = False

        try:
            while True:
                if stop_check and stop_check():
                    raise ProxyCancelledWaitError(f"Acc #{account_id} đã dừng trong khi chờ Proxy #{proxy_id}.")

                # 1. Nếu proxy/exit_ip đang bận (kể cả manual session) -> chờ ngoài lock
                busy_owner = (self._active_owner.get(proxy_id) if proxy_id is not None else None) or (
                    self._active_by_ip.get(exit_ip) if exit_ip else None
                )
                if busy_owner and busy_owner.get("account_id") != account_id:
                    if proxy_id is not None:
                        self._waiting_accounts[proxy_id][account_id] = {
                            "account_id": account_id,
                            "task_type": lease.task_type,
                            "reason": "BUSY",
                            "remaining_sec": 0.0,
                            "blocked_by_account_id": busy_owner.get("account_id"),
                        }
                    if on_wait:
                        on_wait(0.0, busy_owner.get("account_id"))
                    await asyncio.sleep(min(poll_interval_sec, 1.5))
                    continue

                # 2. Nếu đang trong cooldown chéo -> chờ NGOÀI proxy_lock
                rem, last_acc = self.remaining_cooldown_seconds(
                    proxy_id,
                    account_id,
                    task_type=task_type,
                    min_gap_override=min_gap_override,
                    exit_ip=exit_ip,
                )
                if rem > 0.0:
                    if proxy_id is not None:
                        self._waiting_accounts[proxy_id][account_id] = {
                            "account_id": account_id,
                            "task_type": lease.task_type,
                            "reason": "COOLDOWN",
                            "remaining_sec": round(rem, 1),
                            "blocked_by_account_id": last_acc,
                        }
                    if not logged_wait:
                        logger.info(
                            f"[PROXY-GUARD] Acc #{account_id} ({lease.task_type}) tạm chờ {rem / 60:.1f} phút "
                            f"để giãn nhịp Proxy #{proxy_id} (vừa chạy Acc #{last_acc})."
                        )
                        logged_wait = True
                    if on_wait:
                        on_wait(rem, last_acc)
                    await asyncio.sleep(min(poll_interval_sec, rem))
                    continue

                # 3. Nếu lock đang giữ bởi coroutine khác -> chờ ngắn
                if (proxy_lock and proxy_lock.locked()) or (ip_lock and ip_lock.locked()):
                    await asyncio.sleep(min(poll_interval_sec, 0.25))
                    continue

                # 4. Acquire lock(s) và re-check cooldown atomic bên trong
                if proxy_lock:
                    await proxy_lock.acquire()
                try:
                    if ip_lock:
                        await ip_lock.acquire()
                    try:
                        if stop_check and stop_check():
                            raise ProxyCancelledWaitError(f"Acc #{account_id} đã dừng trước khi vào Proxy #{proxy_id}.")
                        rem2, last_acc2 = self.remaining_cooldown_seconds(
                            proxy_id,
                            account_id,
                            task_type=task_type,
                            min_gap_override=min_gap_override,
                            exit_ip=exit_ip,
                        )
                        if rem2 > 0.0:
                            # Một worker khác vừa nhả proxy trong tích tắc -> nhả lock và quay lại vòng chờ ngoài lock
                            continue

                        # Chính thức chiếm quyền sở hữu proxy slot
                        if proxy_id is not None:
                            self._waiting_accounts.get(proxy_id, {}).pop(account_id, None)
                            owner_info = {
                                "account_id": account_id,
                                "task_type": lease.task_type,
                                "started_at": self._clock(),
                                "exit_ip": exit_ip,
                            }
                            self._active_owner[proxy_id] = owner_info
                            if exit_ip:
                                self._active_by_ip[exit_ip] = owner_info

                        try:
                            yield lease
                        finally:
                            if proxy_id is not None:
                                self._active_owner.pop(proxy_id, None)
                            if exit_ip:
                                self._active_by_ip.pop(exit_ip, None)
                            if lease.record_cooldown and proxy_id is not None:
                                self.record_proxy_finished(
                                    proxy_id,
                                    account_id,
                                    task_type=lease.task_type,
                                    exit_ip=lease.exit_ip or exit_ip,
                                )
                        return
                    finally:
                        if ip_lock and ip_lock.locked():
                            ip_lock.release()
                finally:
                    if proxy_lock and proxy_lock.locked():
                        proxy_lock.release()
        finally:
            if proxy_id is not None:
                self._waiting_accounts.get(proxy_id, {}).pop(account_id, None)

    def get_snapshot(self) -> Dict[str, Any]:
        """Trả về trạng thái realtime của các Proxy đang hoạt động, đang chờ hoặc đang giãn nhịp."""
        now = self._clock()
        active = {
            str(pid): {
                "account_id": info["account_id"],
                "task_type": info["task_type"],
                "exit_ip": info.get("exit_ip"),
                "elapsed_sec": round(max(0.0, now - info["started_at"]), 1),
            }
            for pid, info in self._active_owner.items()
        }
        waiting = []
        for pid, acc_map in self._waiting_accounts.items():
            for _aid, winfo in acc_map.items():
                waiting.append({"proxy_id": pid, **winfo})

        cooldowns = {}
        for pid, info in self._last_usage.items():
            elapsed = max(0.0, now - info["finished_at"])
            stored_until = float(info.get("cooldown_until") or 0.0)
            pub_rem = max(0.0, max(info["finished_at"] + PUBLISH_CROSS_ACCOUNT_COOLDOWN_SEC + info.get("jitter_sec", 0.0), stored_until) - now)
            fyp_rem = max(0.0, (info["finished_at"] + FYP_CROSS_ACCOUNT_COOLDOWN_SEC + info.get("jitter_sec", 0.0)) - now)
            if pub_rem > 0 or fyp_rem > 0:
                cooldowns[str(pid)] = {
                    "last_account_id": info["account_id"],
                    "last_task_type": info["task_type"],
                    "exit_ip": info.get("exit_ip"),
                    "elapsed_sec": round(elapsed, 1),
                    "publish_remaining_sec": round(pub_rem, 1),
                    "fyp_remaining_sec": round(fyp_rem, 1),
                }
        return {
            "persisted": self._persist,
            "active_proxies": active,
            "waiting_accounts": waiting,
            "cooldown_proxies": cooldowns,
        }


proxy_coordinator = ProxyRhythmCoordinator(persist=True)
