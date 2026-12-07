import pytest
import sys
import json
from pathlib import Path
from datetime import datetime

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from sqlalchemy import select, text
from app.db.session import SyncSessionLocal, sync_engine
from app.db.models import Account, Proxy, Niche, Video, PublishedPost, Job, ActivityLog, AppSetting

def test_db_wal_mode():
    with sync_engine.connect() as conn:
        res = conn.execute(text("PRAGMA journal_mode;")).scalar()
        assert res.lower() == "wal"

def test_crud_proxy_and_account_relationships():
    db = SyncSessionLocal()
    try:
        # 1. Create a VN Proxy
        proxy = Proxy(
            name="VN Static Res 01",
            protocol="HTTP",
            host="103.152.112.50",
            port=8080,
            proxy_type="VN_STATIC_RESIDENTIAL",
            country_code="VN",
            timezone="Asia/Ho_Chi_Minh",
            status="ALIVE"
        )
        db.add(proxy)
        db.commit()
        db.refresh(proxy)
        assert proxy.id is not None
        assert proxy.country_code == "VN"

        # 2. Create a Niche
        niche = Niche(
            name="AmThucVN",
            keywords_json=json.dumps(["ẩm thực đường phố", "món ngon sài gòn"], ensure_ascii=False),
            hashtag_sets_json=json.dumps([["#amthuc", "#monngon"]]),
            caption_templates_json=json.dumps(["{Món này|Món ngon này} cực cuốn! #amthuc"]),
            bio_templates_json=json.dumps(["{Kênh ẩm thực|Chuyên review món ngon} Việt Nam"])
        )
        db.add(niche)
        db.commit()
        db.refresh(niche)
        assert niche.id is not None

        # 3. Create an Account with persistent fingerprint
        fingerprint = {
            "os": "windows",
            "screen": {"width": 1920, "height": 1080},
            "webgl": {"vendor": "Google Inc. (NVIDIA)", "renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 5060 Direct3D11 vs_5_0 ps_5_0)"},
            "hardwareConcurrency": 16,
            "locale": "vi-VN",
            "timezone": "Asia/Ho_Chi_Minh"
        }
        account = Account(
            batch_name="Batch_Nov26",
            niche_id=niche.id,
            proxy_id=proxy.id,
            browser_engine="PATCHRIGHT",
            profile_dir_path=f"data/profiles/acc_test_1",
            fingerprint_config_json=json.dumps(fingerprint, ensure_ascii=False),
            username="amthucviet_test",
            display_name="Ẩm Thực Việt",
            status="NEW",
            cookie_status="UNCHECKED"
        )
        db.add(account)
        db.commit()
        db.refresh(account)
        assert account.id is not None
        assert account.proxy.name == "VN Static Res 01"
        assert account.niche.name == "AmThucVN"

        # 4. Query and verify fingerprint preservation
        loaded = db.scalar(select(Account).where(Account.id == account.id))
        loaded_fp = json.loads(loaded.fingerprint_config_json)
        assert loaded_fp["os"] == "windows"
        assert loaded_fp["screen"]["width"] == 1920

        # Clean up test records
        db.delete(account)
        db.delete(niche)
        db.delete(proxy)
        db.commit()
    finally:
        db.close()
