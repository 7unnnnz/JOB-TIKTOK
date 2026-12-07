import pytest
import sys
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.automation.cookie_manager import (
    parse_cookies, normalize_cookie_list, validate_core_session_keys
)

def test_parse_json_cookie():
    json_raw = '[{"name": "sessionid", "value": "test_session_123", "domain": ".tiktok.com"}, {"name": "ttwid", "value": "123"}]'
    cookies = parse_cookies(json_raw)
    assert len(cookies) == 2
    assert cookies[0]["name"] == "sessionid"
    assert cookies[0]["value"] == "test_session_123"
    assert cookies[0]["domain"] == ".tiktok.com"

def test_parse_netscape_cookie():
    netscape_raw = (
        "# Netscape HTTP Cookie File\n"
        ".tiktok.com\tTRUE\t/\tTRUE\t1750000000\tsessionid\tnetscape_val_abc\n"
        ".tiktok.com\tTRUE\t/\tTRUE\t1750000000\tsid_tt\tsid_val_xyz\n"
    )
    cookies = parse_cookies(netscape_raw)
    assert len(cookies) == 2
    assert cookies[0]["name"] == "sessionid"
    assert cookies[0]["value"] == "netscape_val_abc"
    assert cookies[0]["expires"] == 1750000000.0

def test_parse_header_cookie():
    header_raw = "sessionid=header_val_999; sid_tt=sid_val_888; ttwid=tt_val_777"
    cookies = parse_cookies(header_raw)
    assert len(cookies) == 3
    assert cookies[0]["name"] == "sessionid"
    assert cookies[0]["value"] == "header_val_999"

def test_validate_core_keys():
    valid_cookies = [{"name": "sessionid", "value": "abc"}]
    is_valid, keys = validate_core_session_keys(valid_cookies)
    assert is_valid is True
    assert "sessionid" in keys

    invalid_cookies = [{"name": "other_key", "value": "123"}]
    is_valid, keys = validate_core_session_keys(invalid_cookies)
    assert is_valid is False
