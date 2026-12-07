import httpx
import pytest
from pathlib import Path

from app.automation.flows.reset_password_flow import (
    ResetPasswordFlow,
    generate_strong_tiktok_password,
    validate_tiktok_password,
)
from app.core.security import decrypt_data, encrypt_data
from app.db.models.account import Account
from app.db.session import AsyncSessionLocal, init_sqlite_wal
from app.main import app


def test_generate_and_validate_tiktok_password():
    for _ in range(10):
        pw = generate_strong_tiktok_password(12)
        assert len(pw) == 12
        assert validate_tiktok_password(pw) is None

    assert validate_tiktok_password("short1!") is not None
    assert validate_tiktok_password("OnlyLettersNoDigits!") is not None
    assert validate_tiktok_password("NoSpecialChar123") is not None


@pytest.mark.asyncio
async def test_save_new_password_preserves_other_credentials(tmp_path: Path):
    await init_sqlite_wal()
    created_id = None
    try:
        async with AsyncSessionLocal() as db:
            acc = Account(
                username="reset_pw_test_user",
                email="reset_pw_test@outlook.com",
                profile_dir_path=str(tmp_path / "prof_reset_pw"),
                cookie_status="EXPIRED",
                status="ACTIVE",
                credentials_encrypted=encrypt_data({
                    "password": "OldPassword@123",
                    "email": "reset_pw_test@outlook.com",
                    "email_password": "MailPass!99",
                    "2fa": "JBSWY3DPEHPK3PXP",
                }),
            )
            db.add(acc)
            await db.commit()
            await db.refresh(acc)
            created_id = acc.id

        await ResetPasswordFlow._save_new_password(
            account_id=created_id,
            new_password="NewStrong@Pass99",
            context=None,
            mark_live=True,
        )

        async with AsyncSessionLocal() as db:
            updated = await db.get(Account, created_id)
            assert updated is not None
            assert updated.cookie_status == "LIVE"
            creds = decrypt_data(updated.credentials_encrypted, as_json=True)
            assert creds["password"] == "NewStrong@Pass99"
            assert creds["email"] == "reset_pw_test@outlook.com"
            assert creds["email_password"] == "MailPass!99"
            assert creds["2fa"] == "JBSWY3DPEHPK3PXP"
    finally:
        if created_id is not None:
            async with AsyncSessionLocal() as db:
                obj = await db.get(Account, created_id)
                if obj:
                    await db.delete(obj)
                    await db.commit()


@pytest.mark.asyncio
async def test_reset_password_endpoints_status_stop_and_validation():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res_status = await client.get("/api/v1/accounts/reset-password/status")
        assert res_status.status_code == 200
        data = res_status.json()
        assert "running" in data
        assert "succeeded" in data

        res_stop = await client.post("/api/v1/accounts/reset-password/stop")
        assert res_stop.status_code == 200
        assert res_stop.json()["success"] is True

        res_bad = await client.post(
            "/api/v1/accounts/bulk-reset-password",
            json={"account_ids": [1], "new_password": "weak"},
        )
        assert res_bad.status_code == 400
