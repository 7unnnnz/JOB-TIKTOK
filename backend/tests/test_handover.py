import pytest
import sys
import json
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.db.models.account import Account
from app.services.handover_service import HandoverService
from app.db.session import AsyncSessionLocal
from app.core.security import encrypt_data

@pytest.mark.asyncio
async def test_handover_export():
    async with AsyncSessionLocal() as db:
        acc = Account(
            username="handover_test_user",
            display_name="Kênh Đạt 1K",
            status="TARGET_REACHED",
            followers_count=1250,
            total_likes=5600,
            profile_dir_path="data/profiles/acc_test_handover",
            fingerprint_config_json=json.dumps({"os": "windows"}),
            credentials_encrypted=encrypt_data({"cookie": [{"name": "sid", "value": "xyz"}]})
        )
        db.add(acc)
        await db.commit()
        await db.refresh(acc)

        result = await HandoverService.export_handover_pack(acc, db)
        assert result["success"] is True
        export_file = Path(result["file_path"])
        assert export_file.exists()

        with open(export_file, "r", encoding="utf-8") as f:
            data = json.load(f)
            assert data["channel_summary"]["username"] == "handover_test_user"
            assert data["channel_summary"]["followers_count"] == 1250
            assert len(data["session_cookies"]) == 1

        # Clean up
        await db.delete(acc)
        await db.commit()
        if export_file.exists():
            export_file.unlink()
