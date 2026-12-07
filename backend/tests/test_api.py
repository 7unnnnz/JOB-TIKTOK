import pytest
import sys
from pathlib import Path
import httpx

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.main import app

@pytest.mark.asyncio
async def test_health_endpoint():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"

@pytest.mark.asyncio
async def test_system_overview_and_metrics():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/system/overview")
        assert response.status_code == 200
        data = response.json()
        assert "total_accounts" in data
        assert "system_metrics" in data
        assert "ram_percent" in data["system_metrics"]

@pytest.mark.asyncio
async def test_crud_accounts_api():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Create
        create_payload = {
            "batch_name": "API_Test_Batch",
            "username": "api_test_user",
            "cookie_raw": "[{\"name\":\"sid\",\"value\":\"123\"}]",
            "browser_engine": "PATCHRIGHT"
        }
        res = await client.post("/api/v1/accounts", json=create_payload)
        assert res.status_code == 200
        acc_data = res.json()
        acc_id = acc_data["id"]
        assert acc_data["username"] == "api_test_user"
        assert acc_data["cookie_status"] == "VALID"
        assert acc_data["fingerprint_config_json"] is not None

        # Read
        get_res = await client.get(f"/api/v1/accounts/{acc_id}")
        assert get_res.status_code == 200
        assert get_res.json()["id"] == acc_id

        # Update
        update_res = await client.put(f"/api/v1/accounts/{acc_id}", json={"display_name": "New Name"})
        assert update_res.status_code == 200
        assert update_res.json()["display_name"] == "New Name"

        # Delete
        del_res = await client.delete(f"/api/v1/accounts/{acc_id}")
        assert del_res.status_code == 200
        assert del_res.json()["success"] is True

@pytest.mark.asyncio
async def test_crud_proxies_api():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post("/api/v1/proxies", json={
            "name": "Proxy Test VN",
            "protocol": "HTTP",
            "host": "103.1.2.3",
            "port": 8888,
            "country_code": "VN"
        })
        assert res.status_code == 200
        proxy = res.json()
        proxy_id = proxy["id"]

        del_res = await client.delete(f"/api/v1/proxies/{proxy_id}")
        assert del_res.status_code == 200
