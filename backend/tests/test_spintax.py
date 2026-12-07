import pytest
import sys
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.services.spintax_service import spintax

def test_simple_spintax():
    template = "{Chào bạn|Xin chào|Hello}"
    for _ in range(20):
        result = spintax.spin(template)
        assert result in ["Chào bạn", "Xin chào", "Hello"]

def test_nested_spintax_vietnamese():
    template = "{Chào {bạn|anh chị}|Xin chào {cả nhà|mọi người}}! {Hôm nay ăn gì|Món ngon mỗi ngày}?"
    valid_starts = [
        "Chào bạn", "Chào anh chị", "Xin chào cả nhà", "Xin chào mọi người"
    ]
    valid_ends = [
        "Hôm nay ăn gì?", "Món ngon mỗi ngày?"
    ]
    for _ in range(30):
        res = spintax.spin(template)
        assert any(res.startswith(s) for s in valid_starts)
        assert any(res.endswith(e) for e in valid_ends)

def test_plain_text():
    assert spintax.spin("Không có spintax") == "Không có spintax"
    assert spintax.spin("") == ""
