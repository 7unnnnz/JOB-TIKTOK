import sys
from pathlib import Path
backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

import pytest
from httpx import AsyncClient, ASGITransport
from app.main import app
from app.services.proxy_service import normalize_proxy_raw


def test_normalize_proxy_raw():
    assert normalize_proxy_raw("  \ufeff1. 103.1.2.3:8080  ") == "103.1.2.3:8080"
    assert normalize_proxy_raw("• 103.1.2.3:8080:user:pass") == "103.1.2.3:8080:user:pass"
    assert normalize_proxy_raw("http://103.1.2.3:8080") == "103.1.2.3:8080"
    assert normalize_proxy_raw("socks5://user:pass@103.1.2.3:8080") == "user:pass@103.1.2.3:8080"


@pytest.mark.asyncio
async def test_live_check_batch_empty_and_invalid():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Empty
        res = await client.post("/api/v1/proxies/live-check-batch", json={"proxies": []})
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True
        assert data["total"] == 0

        # Invalid format
        res2 = await client.post("/api/v1/proxies/live-check-batch", json={"proxies": ["invalid_proxy_string_without_port"]})
        assert res2.status_code == 200
        data2 = res2.json()
        assert data2["total"] == 1
        assert data2["data"][0]["live"] is False
        assert "không hợp lệ" in data2["data"][0]["error"]


@pytest.mark.asyncio
async def test_auto_assign_channels_empty():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post("/api/v1/proxies/auto-assign-channels", json={"live_proxies": []})
        assert res.status_code == 400


@pytest.mark.asyncio
async def test_export_raw_proxies_list():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/proxies/export-raw-list")
        assert res.status_code == 200
        data = res.json()
        assert "total" in data
        assert "raw_text" in data
        assert "proxies" in data
        assert isinstance(data["proxies"], list)
