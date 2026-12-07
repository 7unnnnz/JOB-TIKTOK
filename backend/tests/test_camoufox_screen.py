import pytest
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch, MagicMock

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.automation.patchright_adapter import PatchrightAdapter
from app.db.models.account import Account
from app.db.models.proxy import Proxy

@pytest.mark.asyncio
async def test_patchright_adapter_options_and_cdp():
    adapter = PatchrightAdapter()
    account = Account(
        id=10,
        username="user_test",
        profile_dir_path="data/profiles/acc_10",
        fingerprint_config_json='{"screen": {"width": 1920, "height": 1080}, "locale": "vi-VN", "debug_port": 9232}'
    )
    proxy = Proxy(
        id=2,
        name="Test VN Proxy",
        protocol="HTTP",
        host="103.82.192.193",
        port=17698
    )

    with patch("app.automation.patchright_adapter.async_playwright") as mock_pw:
        mock_playwright = AsyncMock()
        mock_chromium = AsyncMock()
        mock_context = AsyncMock()
        mock_chromium.launch_persistent_context.return_value = mock_context
        mock_playwright.chromium = mock_chromium
        mock_pw.return_value.start = AsyncMock(return_value=mock_playwright)

        bounds = {"x": -1920, "y": 0, "width": 384, "height": 516}
        ctx = await adapter.launch_context(account, proxy=proxy, headless=False, window_bounds=bounds)

        assert mock_chromium.launch_persistent_context.called
        kwargs = mock_chromium.launch_persistent_context.call_args[1]

        # Verify CDP port in launch args
        args = kwargs["args"]
        assert any("--remote-debugging-port=9232" in a for a in args)
        assert any("--window-position=-1920,0" in a for a in args)
        assert mock_context.add_init_script.called

def test_force_cleanup_safeguards_personal_browser():
    from app.automation.camoufox_adapter import force_cleanup_all_camoufox

    mock_personal_chrome = MagicMock()
    mock_personal_chrome.info = {
        "name": "chrome.exe",
        "cmdline": ["C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", "http://localhost:3000"]
    }
    mock_personal_chrome.pid = 1111

    mock_bot_chrome = MagicMock()
    mock_bot_chrome.info = {
        "name": "chrome.exe",
        "cmdline": ["chrome.exe", "--user-data-dir=C:\\JOB-TIKTOK\\data\\profiles\\acc_1", "--remote-debugging-port=9223"]
    }
    mock_bot_chrome.pid = 2222

    with patch("psutil.process_iter", return_value=[mock_personal_chrome, mock_bot_chrome]):
        with patch("psutil.Process") as mock_ps_proc:
            force_cleanup_all_camoufox()
            # Personal chrome (pid 1111) must NOT be killed
            mock_personal_chrome.kill.assert_not_called()
            # Bot chrome (pid 2222) MUST be targeted
            mock_ps_proc.assert_called_with(2222)
