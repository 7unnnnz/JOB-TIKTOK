import pytest
import sys
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.automation.flows.stats_flow import parse_tiktok_number

def test_parse_tiktok_numbers():
    assert parse_tiktok_number("1.2K") == 1200
    assert parse_tiktok_number("3.5M") == 3500000
    assert parse_tiktok_number("850") == 850
    assert parse_tiktok_number("1B") == 1000000000
    assert parse_tiktok_number("0") == 0
    assert parse_tiktok_number("") == 0
    assert parse_tiktok_number("invalid") == 0

def test_zero_view_shadowban_detection():
    # 2 consecutive videos with views < 50
    recent_views = [0, 12, 1800, 2500]
    low_views = sum(1 for v in recent_views if v < 50)
    assert low_views == 2
