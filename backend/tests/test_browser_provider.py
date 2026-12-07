import pytest
import sys
import json
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.db.models.account import Account
from app.automation.browser_factory import get_browser_provider
from app.automation.patchright_adapter import PatchrightAdapter

def test_browser_factory():
    provider = get_browser_provider()
    assert isinstance(provider, PatchrightAdapter)

    provider_from_any = get_browser_provider("CAMOUFOX")
    assert isinstance(provider_from_any, PatchrightAdapter)

@pytest.mark.asyncio
async def test_patchright_launch_and_close():
    account = Account(
        id=999,
        profile_dir_path="data/profiles/acc_test_patchright",
        fingerprint_config_json=json.dumps({
            "os": "windows",
            "locale": "vi-VN",
            "timezone": "Asia/Ho_Chi_Minh",
            "screen": {"width": 1440, "height": 900}
        }),
        browser_engine="PATCHRIGHT"
    )
    provider = PatchrightAdapter()
    context = await provider.launch_context(account, headless=True)
    assert context is not None
    cookies = await provider.get_cookies()
    assert isinstance(cookies, list)
    await provider.close_context()
