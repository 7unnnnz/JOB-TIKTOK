import pytest
from app.automation.flows.fyp_flow import DEFAULT_FRIENDLY_COMMENTS
from app.services.spintax_service import spintax
from httpx import AsyncClient, ASGITransport
from app.main import app

def test_fyp_spintax_friendly_comments():
    """Verifies that all default FYP friendly comments spin into valid Vietnamese sentences."""
    for tpl in DEFAULT_FRIENDLY_COMMENTS:
        result = spintax.spin(tpl)
        assert len(result) > 5
        assert "{" not in result
        assert "}" not in result
        assert "|" not in result

@pytest.mark.asyncio
async def test_bulk_run_fyp_empty_or_valid():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Request with non-existent IDs should return 400
        res = await client.post("/api/v1/accounts/bulk-run-fyp", json={"account_ids": [999999]})
        assert res.status_code == 400

@pytest.mark.asyncio
async def test_bulk_setup_profile_empty_or_valid():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post("/api/v1/accounts/bulk-setup-profile", json={"account_ids": [999999]})
        assert res.status_code == 400

@pytest.mark.asyncio
async def test_live_status_and_cleanup_endpoints():
    from app.services.status_service import AccountStatusManager
    
    # 1. Test StatusManager updates
    AccountStatusManager.set_status(888, "RUNNING_FYP", "Đang xem video 5/15", 35)
    st = AccountStatusManager.get_status(888)
    assert st["state"] == "RUNNING_FYP"
    assert st["progress"] == 35

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 2. Test GET /live-status
        res = await client.get("/api/v1/accounts/live-status")
        assert res.status_code == 200
        data = res.json()
        assert "888" in data
        assert data["888"]["state"] == "RUNNING_FYP"

        # 3. Test POST /cleanup-locks
        res_clean = await client.post("/api/v1/accounts/cleanup-locks")
        assert res_clean.status_code == 200
        clean_data = res_clean.json()
        assert clean_data["success"] is True
        assert "cleaned_locks" in clean_data

@pytest.mark.asyncio
async def test_stop_fyp_endpoints():
    from app.automation.flows.fyp_flow import FypAutomationFlow, STOP_FYP_ACCOUNTS

    # Test stop_fyp helper
    FypAutomationFlow.stop_fyp(777)
    assert 777 in STOP_FYP_ACCOUNTS

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Test stop single FYP
        res = await client.post("/api/v1/accounts/777/stop-fyp")
        assert res.status_code == 200
        assert res.json()["success"] is True

        # Test stop bulk FYP
        res_bulk = await client.post("/api/v1/accounts/stop-fyp-bulk", json={"account_ids": [777, 888]})
        assert res_bulk.status_code == 200
        assert res_bulk.json()["success"] is True
        assert res_bulk.json()["stopped_count"] == 2
