import pytest
import sys
from pathlib import Path
backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.services.window_tiler import (
    calculate_10_grid_bounds,
    get_screen_work_area
)

def test_calculate_10_grid_bounds_layout():
    """
    Verifies that calculate_10_grid_bounds partitions the screen area into 5x2 grid
    without overlap and calculates correct (x, y, w, h).
    """
    total = 10
    cols = 5
    rows = 2
    
    left, top, screen_w, screen_h = get_screen_work_area()
    expected_w = screen_w // cols
    expected_h = screen_h // rows

    tiles = []
    for i in range(total):
        b = calculate_10_grid_bounds(index=i, total=total, cols=cols, rows=rows)
        tiles.append(b)
        assert b["width"] == expected_w
        assert b["height"] == expected_h
        assert b["col"] == i % cols
        assert b["row"] == i // cols
        assert b["x"] == left + (b["col"] * expected_w)
        assert b["y"] == top + (b["row"] * expected_h)

    # Verify 10 distinct coordinates
    positions = [(t["x"], t["y"]) for t in tiles]
    assert len(positions) == 10
    assert len(set(positions)) == 10, "Each tile position must be unique in grid"

    # Verify top row and bottom row
    top_row = [t for t in tiles if t["row"] == 0]
    bottom_row = [t for t in tiles if t["row"] == 1]
    assert len(top_row) == 5
    assert len(bottom_row) == 5

    # Check horizontal alignment in top row
    for col_idx in range(5):
        assert top_row[col_idx]["col"] == col_idx
        assert top_row[col_idx]["y"] == top

def test_calculate_10_grid_bounds_monitor_choice():
    # Primary monitor (X >= 0)
    primary_b = calculate_10_grid_bounds(index=0, total=10, cols=5, rows=2, monitor="primary")
    assert primary_b["x"] >= 0

    # Secondary monitor
    secondary_b = calculate_10_grid_bounds(index=0, total=10, cols=5, rows=2, monitor="secondary")
    assert "x" in secondary_b
    assert "width" in secondary_b
