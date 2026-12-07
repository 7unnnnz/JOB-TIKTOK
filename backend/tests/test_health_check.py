import pytest
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.services.health_check_service import AccountHealthCheckService


@pytest.mark.asyncio
async def test_evaluate_page_net_error_url():
    page = AsyncMock()
    page.url = "about:neterror?e=connectionFailure"
    page.title = AsyncMock(return_value="Sự cố khi tải trang")

    result = await AccountHealthCheckService.evaluate_page_status(page)
    assert result["status"] == "NET_ERROR"


@pytest.mark.asyncio
async def test_evaluate_page_captcha():
    page = AsyncMock()
    page.url = "https://www.tiktok.com/foryou"
    page.title = AsyncMock(return_value="TikTok - Make Your Day")

    # Net error count = 0
    net_err_loc = AsyncMock()
    net_err_loc.count = AsyncMock(return_value=0)

    # Captcha locator visible
    captcha_loc = MagicMock()
    captcha_first = AsyncMock()
    captcha_first.is_visible = AsyncMock(return_value=True)
    captcha_loc.first = captcha_first

    def locator_side_effect(selector):
        if "ghép hình" in selector:
            return captcha_loc
        loc = MagicMock()
        first_mock = AsyncMock()
        first_mock.is_visible = AsyncMock(return_value=False)
        loc.first = first_mock
        loc.count = AsyncMock(return_value=0)
        return loc

    page.locator = MagicMock(side_effect=locator_side_effect)

    result = await AccountHealthCheckService.evaluate_page_status(page)
    assert result["status"] == "CAPTCHA"


@pytest.mark.asyncio
async def test_evaluate_page_live():
    page = AsyncMock()
    page.url = "https://www.tiktok.com/foryou"
    page.title = AsyncMock(return_value="TikTok - Make Your Day")

    profile_loc = MagicMock()
    profile_first = AsyncMock()
    profile_first.is_visible = AsyncMock(return_value=True)
    profile_first.get_attribute = AsyncMock(return_value="/@channel_review_vietnam")
    profile_loc.first = profile_first

    def locator_side_effect(selector):
        if "a[href*='/@']" in selector:
            return profile_loc
        loc = MagicMock()
        first_mock = AsyncMock()
        first_mock.is_visible = AsyncMock(return_value=False)
        loc.first = first_mock
        loc.count = AsyncMock(return_value=0)
        return loc

    page.locator = MagicMock(side_effect=locator_side_effect)

    result = await AccountHealthCheckService.evaluate_page_status(page)
    assert result["status"] == "LIVE"
    assert result["username"] == "channel_review_vietnam"


@pytest.mark.asyncio
async def test_evaluate_page_expired_login_button():
    page = AsyncMock()
    page.url = "https://www.tiktok.com/foryou"
    page.title = AsyncMock(return_value="TikTok - Make Your Day")

    login_loc = MagicMock()
    login_first = AsyncMock()
    login_first.is_visible = AsyncMock(return_value=True)
    login_loc.first = login_first

    def locator_side_effect(selector):
        if "Đăng nhập" in selector or "Log in" in selector:
            return login_loc
        loc = MagicMock()
        first_mock = AsyncMock()
        first_mock.is_visible = AsyncMock(return_value=False)
        loc.first = first_mock
        loc.count = AsyncMock(return_value=0)
        return loc

    page.locator = MagicMock(side_effect=locator_side_effect)

    result = await AccountHealthCheckService.evaluate_page_status(page)
    assert result["status"] == "EXPIRED"


@pytest.mark.asyncio
async def test_evaluate_page_window_1_signup_dialog():
    """Window 1 in user's report: Title 'Đăng ký | TikTok' and 'Bạn muốn xem gì trên TikTok?' dialog"""
    page = AsyncMock()
    page.url = "https://www.tiktok.com/"
    page.title = AsyncMock(return_value="Đăng ký | TikTok")

    modal_loc = MagicMock()
    modal_first = AsyncMock()
    modal_first.is_visible = AsyncMock(return_value=True)
    modal_loc.first = modal_first

    def locator_side_effect(selector):
        if "Bạn muốn xem gì trên TikTok" in selector or "Đăng nhập" in selector:
            return modal_loc
        loc = MagicMock()
        first_mock = AsyncMock()
        first_mock.is_visible = AsyncMock(return_value=False)
        loc.first = first_mock
        loc.count = AsyncMock(return_value=0)
        return loc

    page.locator = MagicMock(side_effect=locator_side_effect)

    result = await AccountHealthCheckService.evaluate_page_status(page)
    assert result["status"] == "EXPIRED"


@pytest.mark.asyncio
async def test_evaluate_page_window_2_firefox_cannot_connect():
    """Window 2 in user's report: Title '(1) Sự cố khi tải trang' and 'Không thể kết nối'"""
    page = AsyncMock()
    page.url = "https://www.tiktok.com/"
    page.title = AsyncMock(return_value="(1) Sự cố khi tải trang")

    err_loc = MagicMock()
    err_loc.count = AsyncMock(return_value=1)

    def locator_side_effect(selector):
        if "Không thể kết nối" in selector or "errorPageContainer" in selector:
            return err_loc
        loc = MagicMock()
        first_mock = AsyncMock()
        first_mock.is_visible = AsyncMock(return_value=False)
        loc.first = first_mock
        loc.count = AsyncMock(return_value=0)
        return loc

    page.locator = MagicMock(side_effect=locator_side_effect)

    result = await AccountHealthCheckService.evaluate_page_status(page)
    assert result["status"] == "NET_ERROR"


@pytest.mark.asyncio
async def test_evaluate_page_iframe_captcha():
    page = AsyncMock()
    page.url = "https://www.tiktok.com/@user123"
    page.title = AsyncMock(return_value="TikTok")

    loc_mock = MagicMock()
    loc_mock.count = AsyncMock(return_value=0)
    first_mock = AsyncMock()
    first_mock.is_visible = AsyncMock(return_value=False)
    loc_mock.first = first_mock
    page.locator = MagicMock(return_value=loc_mock)

    frame1 = MagicMock()
    frame1.url = "https://verification-sg.tiktok.com/captcha_verify"
    page.frames = [frame1]

    result = await AccountHealthCheckService.evaluate_page_status(page)
    assert result["status"] == "CAPTCHA"


@pytest.mark.asyncio
async def test_check_active_manual_sessions_empty():
    result = await AccountHealthCheckService.check_active_manual_sessions()
    assert result["success"] is True
    assert "live_count" in result
    assert "expired_count" in result
    assert "captcha_count" in result
    assert "net_error_count" in result
    assert result["total_checked"] == 0

