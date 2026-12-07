import pytest
import sys
from pathlib import Path
import httpx

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.main import app
from app.services.antidetect_service import AntidetectService, ACTIVE_ANTIDETECT_SESSIONS
from app.services.fingerprint_generator import generate_hardware_fingerprint


@pytest.mark.asyncio
async def test_fingerprint_generator_structure():
    """Verify hardware fingerprint generator produces all required stealth fields."""
    fp = generate_hardware_fingerprint()
    assert fp["os"] == "windows"
    assert fp["platform"] == "Win32"
    assert "screen" in fp and fp["screen"]["width"] > 0
    assert "webgl" in fp and "vendor" in fp["webgl"] and "renderer" in fp["webgl"]
    assert "canvasNoiseSeed" in fp
    assert "audioNoiseSeed" in fp
    assert fp["hardwareConcurrency"] in [8, 12, 16, 20]
    assert fp["deviceMemory"] in [4, 8]
    assert fp["webrtc"]["block_leak"] is True


@pytest.mark.asyncio
async def test_antidetect_api_endpoints():
    """Verify antidetect REST API endpoints."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Test get sessions (should be empty initially)
        res = await client.get("/api/v1/antidetect/sessions")
        assert res.status_code == 200
        data = res.json()
        assert data["success"] is True
        assert "sessions" in data

        # 2. Test get presets
        res_presets = await client.get("/api/v1/antidetect/quick-presets")
        assert res_presets.status_code == 200
        preset_data = res_presets.json()
        assert "url_presets" in preset_data
        assert len(preset_data["url_presets"]) >= 4
        assert "proxies" in preset_data

        # 3. Test close all when empty
        res_close_all = await client.post("/api/v1/antidetect/close-all")
        assert res_close_all.status_code == 200
        assert res_close_all.json()["success"] is True

        # 4. Test tile when empty
        res_tile = await client.post("/api/v1/antidetect/tile")
        assert res_tile.status_code == 200
        assert res_tile.json()["success"] is False  # No sessions to tile

        # 5. Launch a test headless browser
        launch_payload = {
            "initial_url": "about:blank",
            "is_disposable": True,
            "custom_name": "PyTest Browser",
            "auto_tile": False,
            "headless": True
        }
        res_launch = await client.post("/api/v1/antidetect/launch", json=launch_payload)
        assert res_launch.status_code == 200
        launch_data = res_launch.json()
        assert launch_data["success"] is True
        session_id = launch_data["session_id"]
        assert session_id in ACTIVE_ANTIDETECT_SESSIONS

        # 6. Verify it shows up in active sessions
        res_active = await client.get("/api/v1/antidetect/sessions")
        assert res_active.status_code == 200
        active_list = res_active.json()["sessions"]
        assert any(s["session_id"] == session_id for s in active_list)

        # 7. Close the session
        res_close = await client.post(f"/api/v1/antidetect/sessions/{session_id}/close")
        assert res_close.status_code == 200
        assert session_id not in ACTIVE_ANTIDETECT_SESSIONS

        # 8. Preview, Validate & Auto-fix Fingerprint endpoints
        res_fp = await client.post(
            "/api/v1/antidetect/generate-fingerprint",
            json={"os_type": "windows", "engine": "PATCHRIGHT"},
        )
        assert res_fp.status_code == 200
        fp_body = res_fp.json()
        assert fp_body["success"] is True
        assert fp_body["validation"]["risk_score"] == 0

        res_val = await client.post(
            "/api/v1/antidetect/validate-fingerprint",
            json={"fingerprint": fp_body["fingerprint"]},
        )
        assert res_val.status_code == 200
        assert res_val.json()["risk_score"] == 0

        res_fix = await client.post(
            "/api/v1/antidetect/autofix-fingerprint",
            json={"fingerprint": fp_body["fingerprint"]},
        )
        assert res_fix.status_code == 200
        assert res_fix.json()["validation"]["risk_score"] == 0

        # 9. SSRF initial_url blocked upfront with HTTP 400 and zero leaked sessions
        res_ssrf = await client.post(
            "/api/v1/antidetect/launch",
            json={"initial_url": "http://127.0.0.1:8001/api/v1/settings", "headless": True},
        )
        assert res_ssrf.status_code == 400
        assert len(ACTIVE_ANTIDETECT_SESSIONS) == 0

        # 10. Persistent profile lifecycle: launch -> close -> list -> rename -> reopen -> delete
        res_persist = await client.post(
            "/api/v1/antidetect/launch",
            json={
                "initial_url": "about:blank",
                "is_disposable": False,
                "custom_name": "PyTest Persistent Profile",
                "auto_tile": False,
                "headless": True,
            },
        )
        assert res_persist.status_code == 200
        pid = res_persist.json()["session_id"]
        try:
            assert (await client.post(f"/api/v1/antidetect/sessions/{pid}/close")).status_code == 200
            res_list = await client.get("/api/v1/antidetect/profiles")
            assert res_list.status_code == 200
            assert any(p["profile_id"] == pid for p in res_list.json()["profiles"])

            res_upd = await client.put(
                f"/api/v1/antidetect/profiles/{pid}",
                json={"name": "PyTest Renamed Profile", "notes": "Reusable"},
            )
            assert res_upd.status_code == 200
            assert res_upd.json()["name"] == "PyTest Renamed Profile"

            res_reopen = await client.post(
                f"/api/v1/antidetect/profiles/{pid}/launch",
                json={"initial_url": "about:blank", "headless": True, "auto_tile": False},
            )
            assert res_reopen.status_code == 200
            assert res_reopen.json()["session_id"] == pid
        finally:
            res_del = await client.delete(f"/api/v1/antidetect/profiles/{pid}")
            assert res_del.status_code == 200
