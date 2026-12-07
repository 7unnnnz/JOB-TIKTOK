import logging
from pathlib import Path
from unittest.mock import MagicMock, patch
import httpx
import pytest
from sqlalchemy import delete

from app.core.logging import SecretRedactFilter
from app.core.security import (
    decrypt_setting_secret,
    encrypt_setting_secret,
    mask_secret_preview,
    sanitize_filename_component,
    validate_outbound_url,
)
from app.db.models.account import Account
from app.db.session import AsyncSessionLocal, init_sqlite_wal
from app.main import app


def test_secret_redact_filter_masks_bot_token_query_key_and_proxy():
    f = SecretRedactFilter()
    rec = logging.LogRecord(
        name="test",
        level=logging.ERROR,
        pathname="x.py",
        lineno=1,
        msg="Failed https://api.telegram.org/bot123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ123/sendMessage?key=AIzaSySecretKey123 via socks5://user1:SuperPass@1.2.3.4:1080",
        args=(),
        exc_info=None,
    )
    assert f.filter(rec) is True
    assert "ABCDEFGHIJKLMNOPQRSTUVWXYZ123" not in rec.msg
    assert "AIzaSySecretKey123" not in rec.msg
    assert "SuperPass" not in rec.msg
    assert "bot<REDACTED>" in rec.msg
    assert "<REDACTED>" in rec.msg


def test_setting_secret_encryption_and_backwards_compatibility():
    enc = encrypt_setting_secret("my_super_secret_key_999")
    assert enc.startswith("enc:")
    assert decrypt_setting_secret(enc) == "my_super_secret_key_999"
    # Backwards-compat: plaintext value stored before upgrade still decrypts cleanly
    assert decrypt_setting_secret("legacy_plain_token") == "legacy_plain_token"
    masked = mask_secret_preview(enc)
    assert "••••" in masked
    assert "my_super_secret_key_999" not in masked


def test_sanitize_filename_blocks_path_traversal():
    assert sanitize_filename_component("../../etc/passwd") == "etc_passwd"
    assert sanitize_filename_component("..\\..\\evil") == "evil"
    assert sanitize_filename_component("") == "channel"


def test_validate_outbound_url_blocks_ssrf_targets():
    with pytest.raises(ValueError):
        validate_outbound_url("http://127.0.0.1:8001/api/v1/accounts/export", allow_private=False)
    with pytest.raises(ValueError):
        validate_outbound_url("http://169.254.169.254/latest/meta-data/", allow_private=False)
    with pytest.raises(ValueError):
        validate_outbound_url("file:///C:/Windows/System32/drivers/etc/hosts", allow_private=False)
    assert validate_outbound_url("https://example.com/rotate", allow_private=False).startswith("https://example.com")


def test_kill_processes_using_profile_respects_boundary(tmp_path: Path):
    from app.automation.camoufox_adapter import kill_processes_using_profile

    p1 = tmp_path / "profiles" / "acc_1"
    p1.mkdir(parents=True, exist_ok=True)

    fake_acc10 = MagicMock()
    fake_acc10.pid = 99910
    fake_acc10.info = {
        "pid": 99910,
        "name": "chrome.exe",
        "cmdline": ["chrome.exe", f"--user-data-dir={tmp_path / 'profiles' / 'acc_10' / 'chromium'}"],
    }
    fake_acc1001 = MagicMock()
    fake_acc1001.pid = 99901
    fake_acc1001.info = {
        "pid": 99901,
        "name": "chrome.exe",
        "cmdline": ["chrome.exe", f"--user-data-dir={tmp_path / 'profiles' / 'acc_1001' / 'chromium'}"],
    }

    with patch("app.automation.camoufox_adapter.psutil.process_iter", return_value=[fake_acc10, fake_acc1001]), \
         patch("app.automation.camoufox_adapter.psutil.Process") as mock_proc:
        kill_processes_using_profile(p1)
        mock_proc.assert_not_called()


def test_parse_account_line_does_not_leak_email_password_into_notes():
    from app.services.account_service import parse_account_line

    parsed = parse_account_line(
        "testuser|TikPass123|sessionid=abcdef1234567890|user@hotmail.com|MailSecret999|JBSWY3DPEHPK3PXP"
    )
    assert parsed is not None
    notes = parsed.get("notes") or ""
    assert "MailSecret999" not in notes
    assert "JBSWY3DPEHPK3PXP" not in notes
    assert "abcdef123456" not in notes


@pytest.mark.asyncio
async def test_archived_accounts_excluded_from_overview_publish_vault_and_csv_sanitized(tmp_path: Path):
    await init_sqlite_wal()
    created_ids: list[int] = []
    try:
        async with AsyncSessionLocal() as db:
            a_arch = Account(
                username="=CMD|' /C calc'!A0",
                profile_dir_path=str(tmp_path / "prof_csv_arch"),
                cookie_status="LIVE",
                status="ACTIVE",
                is_archived=True,
                slot_number=999,
            )
            db.add(a_arch)
            await db.commit()
            await db.refresh(a_arch)
            created_ids.append(a_arch.id)

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Vault & Publish channels exclude archived account by default
            v_res = await client.get("/api/v1/accounts/vault")
            assert v_res.status_code == 200
            assert a_arch.id not in {x["id"] for x in v_res.json()["accounts"]}

            p_res = await client.get("/api/v1/publish/channels")
            assert p_res.status_code == 200
            assert a_arch.id not in {x["id"] for x in p_res.json()["channels"]}

            # 2. CSV export neutralizes Excel formula injection
            csv_res = await client.get(f"/api/v1/accounts/export?format=csv&account_ids={a_arch.id}")
            assert csv_res.status_code == 200
            assert "'=CMD|" in csv_res.text

            # 3. Security headers present on responses
            assert csv_res.headers.get("x-content-type-options") == "nosniff"
            assert csv_res.headers.get("x-frame-options") == "DENY"
    finally:
        if created_ids:
            async with AsyncSessionLocal() as db:
                await db.execute(delete(Account).where(Account.id.in_(created_ids)))
                await db.commit()
