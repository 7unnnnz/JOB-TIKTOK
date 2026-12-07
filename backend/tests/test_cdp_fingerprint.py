import sys
from pathlib import Path
backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

import pytest
from httpx import AsyncClient, ASGITransport
from app.main import app
from app.services.fingerprint_generator import generate_hardware_fingerprint
from app.automation.stealth.cdp_fingerprint import build_cdp_fingerprint_script
from app.db.session import AsyncSessionLocal
from app.db.models.account import Account


def test_generate_hardware_fingerprint_deep():
    fp = generate_hardware_fingerprint(account_id=5)
    assert fp["debug_port"] == 9227
    assert "canvasNoiseSeed" in fp
    assert "audioNoiseSeed" in fp
    assert "webgl" in fp
    assert "vendor" in fp["webgl"]
    assert "renderer" in fp["webgl"]
    assert fp["hardwareConcurrency"] in [8, 12, 16, 20]
    assert fp["deviceMemory"] in [4, 8]
    assert fp["screen"]["width"] > 1000
    assert fp["webrtc"]["block_leak"] is True


def test_build_cdp_fingerprint_script():
    fp = generate_hardware_fingerprint(account_id=1)
    script = build_cdp_fingerprint_script(fp)
    assert "makeNative" in script
    assert "[native code]" in script
    assert "getParameter" in script
    assert "UNMASKED_RENDERER_WEBGL" in script
    assert "getImageData" in script
    assert "toDataURL" in script
    assert "getChannelData" in script
    assert "hardwareConcurrency" in script
    assert "deviceMemory" in script


@pytest.mark.asyncio
async def test_recreate_profiles_deep_api():
    from app.core.config import PROFILES_DIR
    import shutil

    prof_dir = PROFILES_DIR / "acc_test_999"
    test_id = None
    try:
        async with AsyncSessionLocal() as session:
            test_acc = Account(
                username="test_deep_fp_user",
                batch_name="TestBatch",
                browser_engine="PATCHRIGHT",
                cookie_status="VALID",
                status="IDLE",
                profile_dir_path=str(prof_dir),
            )
            session.add(test_acc)
            await session.commit()
            await session.refresh(test_acc)
            test_id = test_acc.id

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post("/api/v1/accounts/recreate-profiles-deep", json={"account_ids": [test_id]})
            assert res.status_code == 200
            data = res.json()
            assert data["success"] is True
            assert len(data["accounts"]) == 1
            acc_info = data["accounts"][0]
            assert acc_info["debug_port"] == 9222 + test_id
            assert "webgl_renderer" in acc_info
            assert "canvas_seed" in acc_info

        async with AsyncSessionLocal() as session:
            acc_db = await session.get(Account, test_id)
            assert acc_db.cookie_status == "EMPTY"
            assert acc_db.browser_engine == "PATCHRIGHT"
            assert acc_db.fingerprint_config_json is not None
    finally:
        if test_id is not None:
            async with AsyncSessionLocal() as session:
                acc_db = await session.get(Account, test_id)
                if acc_db is not None:
                    await session.delete(acc_db)
                    await session.commit()
        shutil.rmtree(prof_dir, ignore_errors=True)
