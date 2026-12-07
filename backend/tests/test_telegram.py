import pytest
import sys
from unittest.mock import AsyncMock, patch
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.services.telegram_service import TelegramService
from app.core.config import settings

@pytest.mark.asyncio
async def test_telegram_alert_disabled_when_empty_token():
    with patch.object(settings, "TELEGRAM_BOT_TOKEN", ""), \
         patch.object(settings, "TELEGRAM_CHAT_ID", ""):
        sent = await TelegramService.send_alert("Test alert message")
        assert sent is False

@pytest.mark.asyncio
async def test_telegram_alert_send_success():
    with patch.object(settings, "TELEGRAM_BOT_TOKEN", "mock_token_123"), \
         patch.object(settings, "TELEGRAM_CHAT_ID", "mock_chat_456"):
        
        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value.status_code = 200
            sent = await TelegramService.send_alert("🚨 Cảnh báo mốc 1.000 followers!")
            assert sent is True
