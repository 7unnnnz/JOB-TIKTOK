import sys
from pathlib import Path
backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

import pytest
from httpx import AsyncClient, ASGITransport
from app.main import app
from app.db.session import AsyncSessionLocal
from app.db.models.account import Account


@pytest.mark.asyncio
async def test_get_publish_channels():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/publish/channels")
        assert res.status_code == 200
        data = res.json()
        assert "channels" in data
        assert isinstance(data["channels"], list)
        if len(data["channels"]) > 0:
            first = data["channels"][0]
            assert "id" in first
            assert "username" in first
            assert "available_videos" in first
            assert "has_folder" in first


@pytest.mark.asyncio
async def test_get_publish_history():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/publish/history")
        assert res.status_code == 200
        data = res.json()
        assert "history" in data
        assert isinstance(data["history"], list)


@pytest.mark.asyncio
async def test_publish_single_nonexistent_account():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post("/api/v1/publish/run-single", json={"account_id": 99999, "privacy_mode": "PRIVATE"})
        assert res.status_code == 404


def test_publish_and_fyp_concurrency_defaults():
    from app.api.v1.publish import RunBatchPublishRequest, RunSinglePublishRequest
    from app.schemas.account import BulkRunFypRequest

    single_req = RunSinglePublishRequest(account_id=1)
    assert single_req.manual_post is False

    batch_req = RunBatchPublishRequest(account_ids=[1, 2])
    assert batch_req.manual_post is False
    assert batch_req.concurrency == 2

    fyp_req = BulkRunFypRequest()
    assert fyp_req.concurrency == 4
