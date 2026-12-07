import pytest
import sys
from pathlib import Path

# Add backend directory to sys.path
backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.core.security import encrypt_data, decrypt_data

def test_string_encryption_roundtrip():
    secret_text = "my_super_secret_proxy_password_123456"
    encrypted = encrypt_data(secret_text)
    assert encrypted != secret_text
    decrypted = decrypt_data(encrypted)
    assert decrypted == secret_text

def test_json_cookie_encryption_roundtrip():
    cookie_payload = [
        {"name": "sessionid", "value": "xyz987654321", "domain": ".tiktok.com", "path": "/"},
        {"name": "ttwid", "value": "1%7Cabcde", "domain": ".tiktok.com", "path": "/"}
    ]
    encrypted = encrypt_data(cookie_payload)
    assert isinstance(encrypted, str)
    decrypted = decrypt_data(encrypted, as_json=True)
    assert decrypted == cookie_payload
    assert decrypted[0]["name"] == "sessionid"

def test_empty_or_none():
    assert encrypt_data(None) == ""
    assert decrypt_data(None) == ""
    assert decrypt_data("", as_json=True) is None
