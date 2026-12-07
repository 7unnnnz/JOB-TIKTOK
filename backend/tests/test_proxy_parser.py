import pytest
import sys
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.services.proxy_service import parse_proxy_line, parse_bulk_proxies

def test_parse_ip_port():
    res = parse_proxy_line("103.152.164.12:8080")
    assert res is not None
    assert res["host"] == "103.152.164.12"
    assert res["port"] == 8080
    assert res["username"] is None
    assert res["password"] is None
    assert res["protocol"] == "HTTP"

def test_parse_ip_port_user_pass():
    res = parse_proxy_line("103.152.164.12:8080:admin:secret123")
    assert res is not None
    assert res["host"] == "103.152.164.12"
    assert res["port"] == 8080
    assert res["username"] == "admin"
    assert res["password"] == "secret123"

def test_parse_user_pass_at_ip_port():
    res = parse_proxy_line("admin:secret123@103.152.164.12:8080")
    assert res is not None
    assert res["host"] == "103.152.164.12"
    assert res["port"] == 8080
    assert res["username"] == "admin"
    assert res["password"] == "secret123"

def test_parse_domain_port_user_pass():
    res = parse_proxy_line("proxy.vietnam.vn:1080:myuser:mypass")
    assert res is not None
    assert res["host"] == "proxy.vietnam.vn"
    assert res["port"] == 1080
    assert res["username"] == "myuser"
    assert res["password"] == "mypass"

def test_parse_user_pass_at_domain_port():
    res = parse_proxy_line("socks5://myuser:mypass@proxy.vietnam.vn:1080")
    assert res is not None
    assert res["host"] == "proxy.vietnam.vn"
    assert res["port"] == 1080
    assert res["username"] == "myuser"
    assert res["password"] == "mypass"
    assert res["protocol"] == "SOCKS5"

def test_parse_bulk_proxies_mixed():
    raw_text = """
    # Danh sach proxy
    103.152.164.12:8080
    103.152.164.13:8080:user1:pass1
    user2:pass2@103.152.164.14:8080
    proxy.vietnam.vn:1080:user3:pass3
    socks5://user4:pass4@proxy.vietnam.vn:1080
    """
    items = parse_bulk_proxies(raw_text)
    assert len(items) == 5
    assert items[0]["host"] == "103.152.164.12"
    assert items[1]["username"] == "user1"
    assert items[2]["username"] == "user2"
    assert items[3]["host"] == "proxy.vietnam.vn"
    assert items[4]["protocol"] == "SOCKS5"
