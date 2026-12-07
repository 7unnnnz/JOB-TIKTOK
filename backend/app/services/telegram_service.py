import httpx
from pathlib import Path
from typing import Optional
from app.core.config import settings
from app.core.logging import logger

class TelegramService:

    @staticmethod
    async def send_alert(
        message: str,
        screenshot_path: Optional[str] = None,
        bot_token: Optional[str] = None,
        chat_id: Optional[str] = None,
    ) -> bool:
        """
        Sends an alert notification to Telegram via Bot API.
        Supports optional per-call bot_token/chat_id overrides without mutating global settings.
        """
        token = ((bot_token if bot_token is not None else settings.TELEGRAM_BOT_TOKEN) or "").strip()
        target_chat_id = str((chat_id if chat_id is not None else settings.TELEGRAM_CHAT_ID) or "").strip()

        if not token or not target_chat_id:
            logger.info(f"[Telegram Alert (Disabled)]: {message}")
            return False

        from app.core.security import validate_telegram_token, validate_telegram_chat_id
        try:
            token = validate_telegram_token(token, strict_format=False)
            target_chat_id = validate_telegram_chat_id(target_chat_id, strict_format=False)
        except ValueError as e:
            logger.warning(f"Bỏ qua gửi Telegram do cấu hình không hợp lệ: {e}")
            return False

        base_url = f"https://api.telegram.org/bot{token}"

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                if screenshot_path and Path(screenshot_path).exists():
                    url = f"{base_url}/sendPhoto"
                    with open(screenshot_path, "rb") as photo_file:
                        files = {"photo": photo_file}
                        data = {"chat_id": target_chat_id, "caption": message, "parse_mode": "HTML"}
                        res = await client.post(url, data=data, files=files)
                        return res.status_code == 200
                else:
                    url = f"{base_url}/sendMessage"
                    payload = {"chat_id": target_chat_id, "text": message, "parse_mode": "HTML"}
                    res = await client.post(url, json=payload)
                    return res.status_code == 200
        except Exception as e:
            logger.error(f"Lỗi khi gửi cảnh báo Telegram ({type(e).__name__})")
            return False

telegram_service = TelegramService()
