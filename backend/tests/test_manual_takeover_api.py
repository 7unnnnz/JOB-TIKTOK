import pytest
from httpx import AsyncClient, ASGITransport
from app.main import app
from app.services.session_service import ACTIVE_MANUAL_SESSIONS

@pytest.mark.asyncio
async def test_manual_takeover_active_endpoint():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Initially empty or whatever is active
        res = await client.get("/api/v1/accounts/manual-takeover/active")
        assert res.status_code == 200
        data = res.json()
        assert "active_account_ids" in data
        assert "count" in data
        assert isinstance(data["active_account_ids"], list)

@pytest.mark.asyncio
async def test_manual_takeover_bulk_close_endpoint():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Calling close when none open
        res = await client.post("/api/v1/accounts/manual-takeover/bulk-close", json={})
        assert res.status_code == 200
        data = res.json()
        assert data["success"] is True
        assert data["closed_count"] == 0

@pytest.mark.asyncio
async def test_session_reuse_in_manual_takeover():
    from unittest.mock import AsyncMock, MagicMock
    from app.services.health_check_service import AccountHealthCheckService

    mock_page = MagicMock()
    mock_page.url = "https://www.tiktok.com/@testuser"
    mock_page.title = AsyncMock(return_value="TikTok - Real")
    def make_locator(sel):
        loc = MagicMock()
        loc.first = loc
        loc.count = AsyncMock(return_value=0)
        # Only profile/live selectors are visible
        is_live_sel = any(k in sel for k in ["profile", "upload", "inbox"])
        loc.is_visible = AsyncMock(return_value=is_live_sel)
        loc.get_attribute = AsyncMock(return_value="/@testuser")
        return loc

    mock_page.locator = MagicMock(side_effect=make_locator)
    mock_page.frames = []

    mock_context = MagicMock()
    mock_context.pages = [mock_page]
    mock_context.cookies = AsyncMock(return_value=[{"name": "sessionid", "value": "a" * 32}])
    mock_page.context = MagicMock(return_value=mock_context)

    ACTIVE_MANUAL_SESSIONS[9999] = {
        "context": mock_context,
        "provider": MagicMock(),
        "opened_at": 123456,
        "real_ip": "1.2.3.4",
        "country": "VN"
    }

    try:
        res = await AccountHealthCheckService.check_single_account(9999)
        assert res["source"] == "manual_window"
        assert res["status"] == "LIVE"
    finally:
        ACTIVE_MANUAL_SESSIONS.pop(9999, None)

@pytest.mark.asyncio
async def test_session_logged_out_with_follow_button():
    from unittest.mock import AsyncMock, MagicMock
    from app.services.health_check_service import AccountHealthCheckService

    mock_page = MagicMock()
    mock_page.url = "https://www.tiktok.com/@otheruser"
    mock_page.title = AsyncMock(return_value="TikTok - Public Profile")
    def make_locator(sel):
        loc = MagicMock()
        loc.first = loc
        loc.count = AsyncMock(return_value=0)
        # Follow button is visible, but NO edit-profile button
        is_follow_sel = "follow" in sel.lower() or "theo dõi" in sel.lower()
        loc.is_visible = AsyncMock(return_value=is_follow_sel)
        return loc

    mock_page.locator = MagicMock(side_effect=make_locator)
    mock_page.frames = []

    mock_context = MagicMock()
    mock_context.pages = [mock_page]
    mock_context.cookies = AsyncMock(return_value=[])
    mock_page.context = MagicMock(return_value=mock_context)

    ACTIVE_MANUAL_SESSIONS[9998] = {
        "context": mock_context,
        "provider": MagicMock(),
        "opened_at": 123456,
        "real_ip": "1.2.3.4",
        "country": "VN"
    }

    try:
        res = await AccountHealthCheckService.check_single_account(9998)
        assert res["source"] == "manual_window"
        assert res["status"] == "EXPIRED"
    finally:
        ACTIVE_MANUAL_SESSIONS.pop(9998, None)


@pytest.mark.asyncio
async def test_navigate_manual_takeover_falls_back_on_http_error(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock
    from app.services.session_service import SessionService

    monkeypatch.setattr("app.services.session_service.asyncio.sleep", AsyncMock())

    visited = []

    async def fake_goto(url, **kwargs):
        visited.append(url)
        if "@" in url:
            raise Exception("Page.goto: net::ERR_HTTP_RESPONSE_CODE_FAILURE at " + url)

    page = MagicMock()
    page.is_closed = MagicMock(return_value=False)
    page.goto = AsyncMock(side_effect=fake_goto)

    await SessionService._navigate_manual_takeover_page(page, "https://www.tiktok.com/@.m.khuyn4031", 10)
    assert visited == ["https://www.tiktok.com/@.m.khuyn4031", "https://www.tiktok.com"]


@pytest.mark.asyncio
async def test_navigate_manual_takeover_keeps_open_if_home_also_errors(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock
    from app.services.session_service import SessionService

    monkeypatch.setattr("app.services.session_service.asyncio.sleep", AsyncMock())

    page = MagicMock()
    page.is_closed = MagicMock(return_value=False)
    page.goto = AsyncMock(side_effect=Exception("Page.goto: net::ERR_HTTP_RESPONSE_CODE_FAILURE"))

    # Must not raise when browser window is still open
    await SessionService._navigate_manual_takeover_page(page, "https://www.tiktok.com/@user", 9)
    assert page.goto.await_count == 2


@pytest.mark.asyncio
async def test_navigate_manual_takeover_raises_if_page_closed():
    from unittest.mock import AsyncMock, MagicMock
    from app.services.session_service import SessionService

    page = MagicMock()
    page.is_closed = MagicMock(return_value=True)
    page.goto = AsyncMock(side_effect=Exception("Target closed"))

    with pytest.raises(Exception, match="Target closed"):
        await SessionService._navigate_manual_takeover_page(page, "https://www.tiktok.com/@user", 9)

