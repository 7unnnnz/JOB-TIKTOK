import pytest
import sys
from pathlib import Path
from unittest.mock import patch

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.services.proxy_service import build_proxy_url, check_proxy_health
from app.db.models.proxy import Proxy

def test_build_proxy_url_special_chars():
    # Password with # and @ and :
    url = build_proxy_url("http", "103.1.1.1", 8080, "my_user", "p@ss#123:")
    assert "p%40ss%23123%3A" in url
    assert url.startswith("http://my_user:p%40ss%23123%3A@103.1.1.1:8080")

def test_build_proxy_url_socks5():
    url = build_proxy_url("SOCKS5", "proxy.domain.vn", 1080)
    assert url == "socks5://proxy.domain.vn:1080"

@pytest.mark.asyncio
async def test_check_proxy_health_cloudflare_success():
    proxy = Proxy(
        id=1,
        name="Test VN Proxy",
        protocol="HTTP",
        host="103.1.1.1",
        port=8080,
        country_code="VN"
    )

    with patch("app.services.proxy_service._sync_probe_single_protocol") as mock_probe:
        mock_probe.return_value = (True, {
            "public_ip": "103.1.1.1",
            "country_code": "VN",
            "latency_ms": 120,
            "provider": "Cloudflare"
        }, "")

        result = await check_proxy_health(proxy)
        assert result["is_alive"] is True
        assert result["is_vn"] is True
        assert result["country_code"] == "VN"
        assert result["public_ip"] == "103.1.1.1"
        assert result["status"] == "ALIVE"
        assert result["detected_protocol"] == "HTTP"

@pytest.mark.asyncio
async def test_check_proxy_health_protocol_fallback():
    # Proxy configured as HTTP, but only SOCKS5 succeeds
    proxy = Proxy(
        id=2,
        name="Misconfigured Proxy",
        protocol="HTTP",
        host="103.1.1.2",
        port=1080,
        country_code="VN"
    )

    call_count = 0
    def side_effect(proto, *args, **kwargs):
        nonlocal call_count
        call_count += 1
        if proto == "HTTP":
            return False, None, "Connection refused"
        elif proto == "SOCKS5":
            return True, {
                "public_ip": "103.1.1.2",
                "country_code": "VN",
                "latency_ms": 250,
                "provider": "Cloudflare"
            }, ""
        return False, None, "Unknown"

    with patch("app.services.proxy_service._sync_probe_single_protocol", side_effect=side_effect):
        result = await check_proxy_health(proxy, try_protocol_fallback=True)
        assert result["is_alive"] is True
        assert result["status"] == "ALIVE"
        assert result["detected_protocol"] == "SOCKS5"
        assert call_count == 2
