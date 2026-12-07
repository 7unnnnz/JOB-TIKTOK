import pytest
import sys
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.automation.human_actions import bezier_curve, random_watch_duration

def test_bezier_curve():
    p0 = (0.0, 0.0)
    p1 = (20.0, 50.0)
    p2 = (80.0, 50.0)
    p3 = (100.0, 100.0)

    # Start point at t=0
    start = bezier_curve(p0, p1, p2, p3, 0.0)
    assert start == (0.0, 0.0)

    # End point at t=1
    end = bezier_curve(p0, p1, p2, p3, 1.0)
    assert end == (100.0, 100.0)

    # Mid point at t=0.5
    mid = bezier_curve(p0, p1, p2, p3, 0.5)
    assert 0.0 < mid[0] < 100.0
    assert 0.0 < mid[1] < 100.0

def test_random_watch_duration():
    for _ in range(50):
        dur = random_watch_duration(min_sec=4.0, max_sec=30.0)
        assert 4.0 <= dur <= 30.0
