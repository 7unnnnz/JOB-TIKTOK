import sys
from pathlib import Path
backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

import pytest
from httpx import AsyncClient, ASGITransport
from app.main import app
from app.services.ip_trust_service import compute_unified_trust_score


def test_unified_trust_score_clean_residential():
    rep = compute_unified_trust_score(
        ip="171.236.170.59",
        scamalytics={"available": True, "score": 1, "risk": "low"},
        proxycheck={"available": True, "proxy": False, "type": "Residential", "risk": 0, "provider": "Viettel Group"},
        ip_api={"available": True, "hosting": False, "proxy": False, "mobile": False, "country_code": "VN"},
        dnsbl={"checked": 12, "listed_count": 0, "listed_names": [], "details": []},
    )
    assert rep["fraud_score"] == 1
    assert rep["grade"] == "CLEAN"
    assert rep["is_clean"] is True
    assert "Residential" in rep["ip_type"]


def test_unified_trust_score_risky_datacenter_blacklisted():
    rep = compute_unified_trust_score(
        ip="103.1.2.3",
        scamalytics={"available": True, "score": 35, "server": True, "public_proxy": True},
        proxycheck={"available": True, "proxy": True, "type": "Hosting", "risk": 40},
        ip_api={"available": True, "hosting": True, "proxy": True, "mobile": False},
        dnsbl={"checked": 12, "listed_count": 2, "listed_names": ["Barracuda", "SpamCop"], "details": []},
    )
    assert rep["fraud_score"] >= 76
    assert rep["grade"] == "SPAM"
    assert rep["is_clean"] is False
    assert rep["flags"]["is_datacenter"] is True
    assert rep["flags"]["is_proxy"] is True


@pytest.mark.asyncio
async def test_check_ip_trust_api_empty_rejected():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post("/api/v1/proxies/check-ip-trust", json={"ip": "   "})
        assert res.status_code == 400
