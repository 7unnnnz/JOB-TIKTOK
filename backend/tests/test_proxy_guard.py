import pytest
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.db.models.proxy import Proxy
from app.services.proxy_guard import ProxyGuard, ProxyKillSwitchTriggered

@pytest.mark.asyncio
async def test_proxy_guard_kill_switch_dead_proxy():
    proxy = Proxy(
        id=99,
        name="Dead Proxy",
        protocol="HTTP",
        host="127.0.0.1",
        port=59999,
        country_code="VN"
    )

    with patch("app.services.proxy_guard.check_proxy_health", new_callable=AsyncMock) as mock_health:
        mock_health.return_value = {
            "is_alive": False,
            "public_ip": None,
            "country_code": None,
            "is_vn": False,
            "latency_ms": None,
            "status": "DEAD",
            "message": "Connection refused"
        }
        with pytest.raises(ProxyKillSwitchTriggered) as excinfo:
            await ProxyGuard.preflight_proxy_guard(proxy)
        assert "KILL SWITCH" in str(excinfo.value)
        assert proxy.status == "DEAD"

@pytest.mark.asyncio
async def test_proxy_guard_kill_switch_wrong_region():
    proxy = Proxy(
        id=100,
        name="US Proxy",
        protocol="HTTP",
        host="1.2.3.4",
        port=8080,
        country_code="VN"
    )

    with patch("app.services.proxy_guard.check_proxy_health", new_callable=AsyncMock) as mock_health:
        mock_health.return_value = {
            "is_alive": True,
            "public_ip": "1.2.3.4",
            "country_code": "US",
            "is_vn": False,
            "latency_ms": 120,
            "status": "WRONG_REGION",
            "message": "Wrong country"
        }
        with pytest.raises(ProxyKillSwitchTriggered) as excinfo:
            await ProxyGuard.preflight_proxy_guard(proxy)
        assert "không phải Việt Nam" in str(excinfo.value)
        assert proxy.status == "WRONG_REGION"

@pytest.mark.asyncio
async def test_proxy_guard_safe_vn_proxy():
    proxy = Proxy(
        id=101,
        name="VN Safe Proxy",
        protocol="HTTP",
        host="103.152.1.1",
        port=8080,
        country_code="VN"
    )
    ProxyGuard.invalidate_cache(101)

    clean_rep = {
        "ip": "103.152.1.1",
        "fraud_score": 8,
        "grade": "CLEAN",
        "ip_type": "Residential (Dân cư)",
        "isp": "VNPT",
        "flags": {"is_tor": False, "is_datacenter": False, "is_vpn": False, "is_proxy": False},
        "blacklists": {"listed_count": 0, "listed_names": []},
    }

    with patch("app.services.proxy_guard.check_proxy_health", new_callable=AsyncMock) as mock_health, \
         patch.object(ProxyGuard, "get_local_machine_ip", new_callable=AsyncMock) as mock_local_ip, \
         patch("app.services.proxy_guard.check_ip_reputation", new_callable=AsyncMock, return_value=clean_rep):
        mock_health.return_value = {
            "is_alive": True,
            "public_ip": "103.152.1.1",
            "country_code": "VN",
            "is_vn": True,
            "latency_ms": 45,
            "status": "ALIVE",
            "message": "OK"
        }
        mock_local_ip.return_value = "14.161.20.10"  # Different from proxy IP

        result = await ProxyGuard.preflight_proxy_guard(proxy)
        assert result["safe"] is True
        assert result["country_code"] == "VN"
        assert result["fraud_score"] == 8
        assert result["trust_warning"] is False
        assert proxy.status == "ALIVE"


@pytest.mark.asyncio
async def test_proxy_guard_cache_deduplication():
    proxy = Proxy(
        id=202,
        name="Cached Proxy",
        protocol="HTTP",
        host="103.152.1.2",
        port=8080,
        country_code="VN"
    )
    ProxyGuard.invalidate_cache(202)

    clean_rep = {
        "ip": "103.152.1.2",
        "fraud_score": 0,
        "grade": "CLEAN",
        "ip_type": "Residential (Dân cư)",
        "isp": "Viettel",
        "flags": {"is_tor": False, "is_datacenter": False, "is_vpn": False},
        "blacklists": {"listed_count": 0, "listed_names": []},
    }

    with patch("app.services.proxy_guard.check_proxy_health", new_callable=AsyncMock) as mock_health, \
         patch.object(ProxyGuard, "get_local_machine_ip", new_callable=AsyncMock) as mock_local_ip, \
         patch("app.services.proxy_guard.check_ip_reputation", new_callable=AsyncMock, return_value=clean_rep) as mock_rep:
        mock_health.return_value = {
            "is_alive": True,
            "public_ip": "103.152.1.2",
            "country_code": "VN",
            "is_vn": True,
            "latency_ms": 50,
            "status": "ALIVE"
        }
        mock_local_ip.return_value = "14.161.20.10"

        # First call hits mock_health + mock_rep
        res1 = await ProxyGuard.preflight_proxy_guard(proxy)
        assert res1["safe"] is True
        assert mock_health.call_count == 1
        assert mock_rep.call_count == 1

        # Second call uses cache, does NOT call mock_health or mock_rep again!
        res2 = await ProxyGuard.preflight_proxy_guard(proxy)
        assert res2["safe"] is True
        assert mock_health.call_count == 1
        assert mock_rep.call_count == 1


@pytest.mark.asyncio
async def test_proxy_guard_blocks_dirty_ip_and_warns_medium_risk():
    proxy_dc = Proxy(id=301, name="Dirty DC", protocol="HTTP", host="103.1.1.1", port=8080, country_code="VN")
    ProxyGuard.invalidate_cache(301)

    dirty_rep = {
        "ip": "103.1.1.1",
        "fraud_score": 88,
        "grade": "SPAM",
        "ip_type": "Datacenter",
        "isp": "Cloud DC",
        "flags": {"is_tor": False, "is_datacenter": True, "is_vpn": False},
        "blacklists": {"listed_count": 2, "listed_names": ["SpamCop", "Barracuda"]},
    }
    with patch("app.services.proxy_guard.check_proxy_health", new_callable=AsyncMock) as mock_h, \
         patch.object(ProxyGuard, "get_local_machine_ip", new_callable=AsyncMock, return_value="14.1.1.1"), \
         patch("app.services.proxy_guard.check_ip_reputation", new_callable=AsyncMock, return_value=dirty_rep):
        mock_h.return_value = {"is_alive": True, "public_ip": "103.1.1.1", "country_code": "VN", "is_vn": True, "latency_ms": 30, "status": "ALIVE"}
        with pytest.raises(ProxyKillSwitchTriggered) as exc:
            await ProxyGuard.preflight_proxy_guard(proxy_dc)
        assert "IP BẨN" in str(exc.value)
        assert proxy_dc.status == "DIRTY_IP"
        assert proxy_dc.last_fraud_score == 88

    # Score 62 (between 51 and 75, non-DC/non-Tor, 1 DNSBL) -> allowed with yellow warning
    proxy_med = Proxy(id=302, name="Risky Medium", protocol="HTTP", host="103.1.1.2", port=8080, country_code="VN")
    ProxyGuard.invalidate_cache(302)
    med_rep = {
        "ip": "103.1.1.2",
        "fraud_score": 62,
        "grade": "RISKY",
        "ip_type": "Residential (Dân cư)",
        "isp": "FPT",
        "flags": {"is_tor": False, "is_datacenter": False, "is_vpn": False},
        "blacklists": {"listed_count": 1, "listed_names": ["Barracuda"]},
    }
    with patch("app.services.proxy_guard.check_proxy_health", new_callable=AsyncMock) as mock_h, \
         patch.object(ProxyGuard, "get_local_machine_ip", new_callable=AsyncMock, return_value="14.1.1.1"), \
         patch("app.services.proxy_guard.check_ip_reputation", new_callable=AsyncMock, return_value=med_rep):
        mock_h.return_value = {"is_alive": True, "public_ip": "103.1.1.2", "country_code": "VN", "is_vn": True, "latency_ms": 40, "status": "ALIVE"}
        res = await ProxyGuard.preflight_proxy_guard(proxy_med)
        assert res["safe"] is True
        assert res["trust_warning"] is True
        assert proxy_med.status == "ALIVE"


@pytest.mark.asyncio
async def test_proxy_guard_4g_auto_rotates_dirty_ip():
    proxy_4g = Proxy(
        id=303,
        name="4G VN",
        protocol="HTTP",
        host="103.2.2.1",
        port=8080,
        country_code="VN",
        proxy_type="VN_MOBILE_4G_ROTATING",
        rotate_url="https://example.com/rotate",
    )
    ProxyGuard.invalidate_cache(303)

    rep_dirty = {
        "ip": "103.2.2.1",
        "fraud_score": 90,
        "grade": "SPAM",
        "ip_type": "Mobile 4G/5G",
        "flags": {"is_tor": False, "is_datacenter": False},
        "blacklists": {"listed_count": 3, "listed_names": ["A", "B", "C"]},
    }
    rep_clean = {
        "ip": "103.2.2.99",
        "fraud_score": 5,
        "grade": "CLEAN",
        "ip_type": "Mobile 4G/5G",
        "isp": "Viettel",
        "flags": {"is_tor": False, "is_datacenter": False},
        "blacklists": {"listed_count": 0, "listed_names": []},
    }
    with patch("app.services.proxy_guard.check_proxy_health", new_callable=AsyncMock) as mock_h, \
         patch.object(ProxyGuard, "get_local_machine_ip", new_callable=AsyncMock, return_value="14.1.1.1"), \
         patch.object(ProxyGuard, "rotate_4g_proxy", new_callable=AsyncMock, return_value="103.2.2.99") as mock_rot, \
         patch("app.services.proxy_guard.check_ip_reputation", new_callable=AsyncMock, side_effect=[rep_dirty, rep_clean]):
        mock_h.return_value = {"is_alive": True, "public_ip": "103.2.2.1", "country_code": "VN", "is_vn": True, "latency_ms": 50, "status": "ALIVE"}
        res = await ProxyGuard.preflight_proxy_guard(proxy_4g)
        assert mock_rot.called
        assert res["ip"] == "103.2.2.99"
        assert res["safe"] is True
        assert proxy_4g.status == "ALIVE"
