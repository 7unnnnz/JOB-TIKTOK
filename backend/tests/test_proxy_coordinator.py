import asyncio
import random
from datetime import datetime
import pytest

from app.services.proxy_coordinator import (
    ProxyCancelledWaitError,
    ProxyRhythmCoordinator,
    build_proxy_safe_shift_schedule,
    build_proxy_safe_waves,
    order_items_proxy_safe,
    partition_into_proxy_tiers,
)


def _make_30_accounts_15_proxies():
    """Tạo đúng phân bổ thực tế: #1-10 -> P1-10, #11-20 -> P1-10, #21-25 -> P11-15, #26-30 -> P11-15."""
    items = []
    for i in range(1, 11):
        items.append({"id": i, "proxy_id": i})
    for i in range(11, 21):
        items.append({"id": i, "proxy_id": i - 10})
    for i in range(21, 26):
        items.append({"id": i, "proxy_id": i - 10})
    for i in range(26, 31):
        items.append({"id": i, "proxy_id": i - 15})
    return items


def test_partition_30_accounts_15_proxies_phase_aligned():
    items = _make_30_accounts_15_proxies()
    first_seen_acc_for_p1 = set()

    for seed in range(25):
        rng = random.Random(seed)
        tiers = partition_into_proxy_tiers(items, lambda a: a["proxy_id"], rng=rng)
        assert len(tiers) == 2
        assert len(tiers[0]) == 15
        assert len(tiers[1]) == 15

        # Trong cùng 1 tầng: 100% proxy khác nhau
        assert len({a["proxy_id"] for a in tiers[0]}) == 15
        assert len({a["proxy_id"] for a in tiers[1]}) == 15

        # Track xem acc nào của Proxy #1 lên Tầng 1 (phải có sự đa dạng qua nhiều seed)
        p1_tier0 = next(a["id"] for a in tiers[0] if a["proxy_id"] == 1)
        first_seen_acc_for_p1.add(p1_tier0)

        # Kiểm tra khoảng cách chỉ số trong danh sách phẳng: luôn >= 13 vị trí cho 15 proxy
        flat = [a for t in tiers for a in t]
        pos_by_proxy = {}
        for idx, a in enumerate(flat):
            pos_by_proxy.setdefault(a["proxy_id"], []).append(idx)
        for pid, positions in pos_by_proxy.items():
            assert len(positions) == 2
            assert positions[1] - positions[0] >= 13, f"Proxy #{pid} quá gần nhau: {positions}"

    assert first_seen_acc_for_p1 == {1, 11}


def test_build_proxy_safe_waves_30_accounts_no_duplicate_proxy_in_wave():
    items = _make_30_accounts_15_proxies()

    for seed in range(20):
        rng = random.Random(seed)
        waves = build_proxy_safe_waves(items, lambda a: a["proxy_id"], min_wave=3, max_wave=4, rng=rng)
        assert sum(len(w) for w in waves) == 30

        wave_idx_by_proxy = {}
        for w_idx, wave in enumerate(waves):
            pids = [a["proxy_id"] for a in wave]
            # Không bao giờ có 2 acc chung proxy trong cùng 1 đợt
            assert len(pids) == len(set(pids)), f"Trùng proxy trong đợt {w_idx}: {pids}"
            for pid in pids:
                wave_idx_by_proxy.setdefault(pid, []).append(w_idx)

        # Với 15 proxy chia đợt 3-4 acc => mỗi tầng 4-5 đợt, khoảng cách giữa 2 đợt cùng proxy >= 3
        for pid, w_indices in wave_idx_by_proxy.items():
            assert len(w_indices) == 2
            assert w_indices[1] - w_indices[0] >= 3, f"Proxy #{pid} lặp đợt quá sớm: {w_indices}"


def test_build_proxy_safe_shift_schedule_hard_90min_gap():
    items = _make_30_accounts_15_proxies()
    acc_ids = [a["id"] for a in items]
    proxy_by_acc = {a["id"]: a["proxy_id"] for a in items}
    target = datetime(2026, 12, 6, 0, 0)

    for seed in range(20):
        rng = random.Random(seed)
        scheduled = build_proxy_safe_shift_schedule(
            account_ids=acc_ids,
            proxy_by_acc=proxy_by_acc,
            start_str="11:00",
            end_str="12:30",
            jitter_minutes=15,
            min_proxy_gap_minutes=90,
            target_date=target,
            rng=rng,
        )
        assert len(scheduled) == 30

        times_by_proxy = {}
        for aid, dt, wave_num in scheduled:
            times_by_proxy.setdefault(proxy_by_acc[aid], []).append((dt, wave_num))

        for pid, entries in times_by_proxy.items():
            assert len(entries) == 2
            entries.sort(key=lambda x: x[0])
            gap_minutes = (entries[1][0] - entries[0][0]).total_seconds() / 60.0
            assert gap_minutes >= 90.0, f"Proxy #{pid} vi phạm giãn cách 90p: {gap_minutes:.1f}p"


@pytest.mark.asyncio
async def test_coordinator_exclusive_lock_and_cross_account_cooldown():
    coord = ProxyRhythmCoordinator()
    timeline = []
    waits = []

    async def worker(acc_id: int, proxy_id: int, hold_sec: float, gap: float):
        async with coord.acquire_proxy_slot(
            proxy_id=proxy_id,
            account_id=acc_id,
            task_type="PUBLISH",
            on_wait=lambda rem, last: waits.append((acc_id, round(rem, 2), last)),
            min_gap_override=gap,
            poll_interval_sec=0.05,
        ):
            t_start = asyncio.get_running_loop().time()
            timeline.append(("start", acc_id, proxy_id, t_start))
            await asyncio.sleep(hold_sec)
            t_end = asyncio.get_running_loop().time()
            timeline.append(("end", acc_id, proxy_id, t_end))

    # Acc #1 và Acc #11 dùng CHUNG Proxy #1, trong khi Acc #2 dùng Proxy #2 (phải chạy song song ngay)
    await asyncio.gather(
        worker(1, 1, hold_sec=0.12, gap=0.20),
        worker(11, 1, hold_sec=0.05, gap=0.20),
        worker(2, 2, hold_sec=0.10, gap=0.20),
    )

    p1_events = [(ev, aid, ts) for ev, aid, pid, ts in timeline if pid == 1]
    assert len(p1_events) == 4
    # Phải theo thứ tự start(A) -> end(A) -> start(B) -> end(B)
    assert p1_events[0][0] == "start" and p1_events[1][0] == "end"
    assert p1_events[0][1] == p1_events[1][1]
    assert p1_events[2][0] == "start" and p1_events[3][0] == "end"
    assert p1_events[2][1] == p1_events[3][1]
    assert p1_events[0][1] != p1_events[2][1]

    # Khoảng cách từ lúc Acc A kết thúc đến lúc Acc B bắt đầu phải >= ~0.18s (gap=0.20s)
    actual_gap = p1_events[2][2] - p1_events[1][2]
    assert actual_gap >= 0.18, f"Khoảng giãn nhịp trên Proxy #1 quá ngắn: {actual_gap:.3f}s"
    assert any(w[2] == p1_events[0][1] for w in waits)


@pytest.mark.asyncio
async def test_coordinator_cancel_during_cooldown_wait():
    coord = ProxyRhythmCoordinator()
    coord.record_proxy_finished(proxy_id=5, account_id=5, task_type="FYP", jitter_sec=0.0)

    cancelled = False

    def _stop():
        return cancelled

    async def _cancel_soon():
        nonlocal cancelled
        await asyncio.sleep(0.08)
        cancelled = True

    cancel_task = asyncio.create_task(_cancel_soon())
    with pytest.raises(ProxyCancelledWaitError):
        async with coord.acquire_proxy_slot(
            proxy_id=5,
            account_id=15,
            task_type="FYP",
            stop_check=_stop,
            min_gap_override=60.0,
            poll_interval_sec=0.03,
        ):
            pass
    await cancel_task


def test_pick_next_ready_index_skips_cooling_proxy():
    now = [1000.0]
    coord = ProxyRhythmCoordinator(clock=lambda: now[0])
    # Proxy #1 vừa chạy xong bởi Acc #1 lúc t=1000
    coord.record_proxy_finished(proxy_id=1, account_id=1, task_type="PUBLISH", jitter_sec=0.0)

    pending = [
        {"id": 11, "proxy_id": 1},  # Đang cooldown do Acc #1 vừa dùng Proxy #1
        {"id": 2, "proxy_id": 2},   # Proxy #2 rảnh & nguội
    ]
    idx, wait_sec = coord.pick_next_ready_index(
        pending,
        get_account_id=lambda a: a["id"],
        get_proxy_id=lambda a: a["proxy_id"],
        task_type="PUBLISH",
    )
    assert idx == 1
    assert wait_sec == 0.0

    # Nếu chỉ còn Acc #11 (Proxy #1 đang cooldown) -> trả về None + thời gian chờ > 0
    idx2, wait_sec2 = coord.pick_next_ready_index(
        [pending[0]],
        get_account_id=lambda a: a["id"],
        get_proxy_id=lambda a: a["proxy_id"],
        task_type="PUBLISH",
    )
    assert idx2 is None
    assert wait_sec2 > 1000.0
