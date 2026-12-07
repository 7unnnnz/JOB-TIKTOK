import sys
from pathlib import Path
backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

import pytest
from httpx import AsyncClient, ASGITransport
from app.main import app
from app.services.analytics_service import (
    parse_tiktok_number,
    parse_studio_content_lines,
    evaluate_channel_health,
    build_diagnostics,
)


def test_parse_tiktok_number():
    assert parse_tiktok_number("2,240") == 2240
    assert parse_tiktok_number("1.5K") == 1500
    assert parse_tiktok_number("2.3M") == 2300000
    assert parse_tiktok_number("0") == 0
    assert parse_tiktok_number("-") == 0


def test_parse_studio_content_lines():
    sample = """
    Tải lên
    Hành động
    00:56
    Cú đánh không tưởng #caulong
    26 tháng 11, 12:53 CH
    Mọi người
    132
    9
    0
    Không có mô tả
    15 tháng 10, 4:47 CH
    Chỉ mình tôi
    0
    0
    0
    """
    videos = parse_studio_content_lines(sample)
    assert len(videos) == 2
    assert videos[0]["duration"] == "00:56"
    assert videos[0]["is_public"] is True
    assert videos[0]["views"] == 132
    assert videos[0]["likes"] == 9
    assert videos[1]["is_public"] is False
    assert videos[1]["views"] == 0


def test_build_diagnostics_detects_zero_view_proxy():
    channels = [
        {"id": 2, "proxy": "222.255.180.198:37424", "total_views": 0, "max_views": 0, "scanned_at": "2026-11-26"},
        {"id": 7, "proxy": "222.255.180.198:37424", "total_views": 0, "max_views": 0, "scanned_at": "2026-11-26"},
        {"id": 10, "proxy": "103.82.21.97:32150", "total_views": 2372, "max_views": 2240, "scanned_at": "2026-11-26"},
    ]
    alerts = build_diagnostics(channels)
    titles = [a["title"] for a in alerts]
    assert any("0 view 100%" in t for t in titles)
    assert any("đề xuất tốt" in t for t in titles)


@pytest.mark.asyncio
async def test_analytics_report_endpoint():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/analytics/report")
        assert res.status_code == 200
        data = res.json()
        assert "summary" in data
        assert "diagnostics" in data
        assert "channels" in data


@pytest.mark.asyncio
async def test_sweep_and_hide_virtualized_list_no_misses(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock
    from app.services.analytics_service import AnalyticsService

    monkeypatch.setattr("app.services.analytics_service.asyncio.sleep", AsyncMock())

    # Mô phỏng 10 clip trong virtualized list (mỗi viewport chỉ hiển thị tối đa 4 clip)
    # gồm cả 2 clip trùng tiêu đề nhưng khác ngày đăng, và 2 clip lazy-load thêm khi chạm đáy lần 1.
    all_items = [
        {"title": f"Clip #{i}", "created_at": f"1 thg 12, 10:0{i}", "duration": f"00:1{i}", "is_public": True, "views": 10}
        for i in range(1, 7)
    ] + [
        {"title": "Clip trung ten", "created_at": "2 thg 12, 09:00", "duration": "00:21", "is_public": True, "views": 5},
        {"title": "Clip trung ten", "created_at": "2 thg 12, 11:00", "duration": "00:22", "is_public": True, "views": 8},
    ]
    lazy_batch = [
        {"title": "Clip lazy 9", "created_at": "3 thg 12, 08:00", "duration": "00:30", "is_public": True, "views": 0},
        {"title": "Clip lazy 10", "created_at": "3 thg 12, 09:00", "duration": "00:31", "is_public": True, "views": 15},
    ]
    state = {"offset": 0, "lazy_loaded": False}

    async def fake_scroll(page, action="step"):
        if action == "top":
            state["offset"] = 0
            return {"moved": False, "at_bottom": False, "scroll_top": 0, "scroll_height": len(all_items) * 100, "client_height": 400}
        max_offset = max(0, len(all_items) - 4)
        if state["offset"] < max_offset:
            state["offset"] = min(max_offset, state["offset"] + 2)
            moved = True
        else:
            moved = False
            if not state["lazy_loaded"]:
                all_items.extend(lazy_batch)
                state["lazy_loaded"] = True
        at_bottom = state["offset"] >= max(0, len(all_items) - 4)
        return {
            "moved": moved,
            "at_bottom": at_bottom,
            "scroll_top": state["offset"] * 100,
            "scroll_height": len(all_items) * 100,
            "client_height": 400,
        }

    async def fake_extract(page):
        window = all_items[state["offset"] : state["offset"] + 4]
        rows = []
        for idx, it in enumerate(window):
            rows.append({
                "scan_idx": idx,
                "row_key": f"{it['title'][:40].lower()}|{it['created_at'].lower()}|{it['duration']}",
                "raw": f"{it['title']} {'Mọi người' if it['is_public'] else 'Chỉ mình tôi'}",
                "duration": it["duration"],
                "title": it["title"],
                "created_at": it["created_at"],
                "visibility": "Mọi người" if it["is_public"] else "Chỉ mình tôi",
                "is_public": it["is_public"],
                "views": it["views"],
                "likes": 0,
                "comments": 0,
                "is_unoriginal": False,
                "is_restricted": False,
                "restriction_reason": "",
            })
        return rows

    async def fake_set_row_private(page, target_row, initial_row_text, video_title, account_id):
        # Đánh dấu đúng item trong viewport hiện tại đã chuyển sang Riêng tư
        window = all_items[state["offset"] : state["offset"] + 4]
        for it in window:
            if it["title"] == video_title and it["is_public"]:
                it["is_public"] = False
                return True, "Đã chuyển sang Chỉ mình tôi"
        return False, "Not found"

    monkeypatch.setattr(AnalyticsService, "_scroll_studio_container", staticmethod(fake_scroll))
    monkeypatch.setattr(AnalyticsService, "_extract_visible_studio_rows", staticmethod(fake_extract))
    monkeypatch.setattr(AnalyticsService, "_set_row_private_in_studio", staticmethod(fake_set_row_private))
    monkeypatch.setattr(AnalyticsService, "_advance_studio_content_page", staticmethod(AsyncMock(return_value=False)))

    page = MagicMock()
    page.locator = MagicMock(return_value=MagicMock(first=MagicMock()))
    page.evaluate = AsyncMock(return_value="")

    res = await AnalyticsService._sweep_and_hide_studio_videos(
        page=page,
        account_id=2,
        mode="all",
    )

    assert len(res["hidden_titles"]) == 10
    assert res["failed_count"] == 0
    assert all(not it["is_public"] for it in all_items)

