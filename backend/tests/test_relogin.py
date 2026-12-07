import pytest
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.automation.flows.login_flow import generate_totp_code, AutoLoginFlow
from app.services.email_otp_service import EmailOtpService


def test_is_microsoft_token():
    assert EmailOtpService.is_microsoft_token("M.C502_BAY.0.U.MsaArtifacts123456") is True
    assert EmailOtpService.is_microsoft_token("M.randomtokenhere") is True
    assert EmailOtpService.is_microsoft_token("A" * 85) is True
    assert EmailOtpService.is_microsoft_token("JBSWY3DPEHPK3PXP") is False
    assert EmailOtpService.is_microsoft_token("") is False
    assert EmailOtpService.is_microsoft_token(None) is False


@pytest.mark.asyncio
async def test_email_otp_fetch_success():
    from datetime import datetime, timezone
    now_iso = datetime.now(timezone.utc).isoformat()
    with patch("app.services.email_otp_service.EmailOtpService.get_access_token_from_refresh_token", new_callable=AsyncMock) as mock_get_token:
        mock_get_token.return_value = "fake_access_token"
        with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {
                "value": [
                    {
                        "id": "msg_001",
                        "subject": "654321 là mã gồm 6 chữ số của bạn",
                        "from": {"emailAddress": {"address": "noreply@account.tiktok.com"}},
                        "bodyPreview": "Mã xác minh TikTok của bạn là 654321",
                        "receivedDateTime": now_iso
                    }
                ]
            }
            mock_get.return_value = mock_resp

            code = await EmailOtpService.fetch_latest_tiktok_otp(
                refresh_token="M.test_token",
                wait_seconds=5,
                poll_interval=0.1
            )
            assert code == "654321"


@pytest.mark.asyncio
async def test_email_otp_exclude_existing_ids():
    with patch("app.services.email_otp_service.EmailOtpService.get_access_token_from_refresh_token", new_callable=AsyncMock) as mock_get_token:
        mock_get_token.return_value = "fake_access_token"
        with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {
                "value": [
                    {
                        "id": "msg_old_already_seen",
                        "subject": "111222 là mã gồm 6 chữ số của bạn",
                        "from": {"emailAddress": {"address": "noreply@account.tiktok.com"}},
                        "bodyPreview": "",
                        "receivedDateTime": "2026-11-21T12:00:00Z"
                    }
                ]
            }
            mock_get.return_value = mock_resp

            # If msg_old_already_seen is excluded, it should skip it and return None after timeout
            code = await EmailOtpService.fetch_latest_tiktok_otp(
                refresh_token="M.test_token",
                wait_seconds=0.3,
                poll_interval=0.1,
                exclude_msg_ids={"msg_old_already_seen"}
            )
            assert code is None


def test_generate_totp_code():
    # Test RFC 6238 TOTP with known standard secret
    secret = "JBSWY3DPEHPK3PXP"
    code = generate_totp_code(secret)
    assert code is not None
    assert len(code) == 6
    assert code.isdigit()


def test_generate_totp_empty_or_invalid():
    assert generate_totp_code("") is None
    assert generate_totp_code(None) is None
    # Invalid characters in base32
    assert generate_totp_code("1234567890!@#$%") is None


@pytest.mark.asyncio
async def test_execute_login_missing_password():
    with patch("app.automation.flows.login_flow.AsyncSessionLocal") as mock_db_cls:
        mock_db = AsyncMock()
        mock_account = MagicMock()
        mock_account.id = 999
        mock_account.username = "test_user"
        mock_account.proxy_id = None
        mock_account.credentials_encrypted = None
        mock_db.get.return_value = mock_account
        mock_db_cls.return_value.__aenter__.return_value = mock_db

        result = await AutoLoginFlow.execute_login(999)
        assert result["success"] is False
        assert "mật khẩu" in result["message"].lower()
