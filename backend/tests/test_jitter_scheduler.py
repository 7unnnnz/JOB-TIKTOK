import pytest
import sys
from datetime import datetime
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.workers.scheduler import calculate_schedule_times_for_shift

def test_calculate_schedule_times_jitter():
    account_ids = list(range(1, 16))  # 15 accounts
    now = datetime(2026, 11, 20, 10, 0, 0)
    scheduled = calculate_schedule_times_for_shift(
        account_ids=account_ids,
        start_str="11:15",
        end_str="13:15",
        jitter_minutes=15,
        target_date=now
    )

    assert len(scheduled) == 15

    window_start = datetime(2026, 11, 20, 11, 15, 0)
    window_end = datetime(2026, 11, 20, 13, 15, 0)

    times = [t for _, t in scheduled]
    for t in times:
        assert window_start <= t <= window_end

    # Check that accounts are not all stacked on the exact same second
    unique_times = set(times)
    assert len(unique_times) >= 10
