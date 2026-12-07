import json
import re
from typing import List, Dict, Any, Optional, Tuple
from playwright.async_api import BrowserContext

from app.core.security import encrypt_data, decrypt_data
from app.core.logging import logger

TIKTOK_DOMAIN = ".tiktok.com"
CORE_SESSION_KEYS = {"sessionid", "sid_tt", "ttwid"}

def parse_cookies(raw: str) -> List[Dict[str, Any]]:
    """
    Parses cookies from:
    1. JSON Array (Cookie-Editor, EditThisCookie)
    2. Netscape format (tab-separated lines)
    3. HTTP Header string (name=val; name2=val2)
    """
    if not raw or not raw.strip():
        return []

    raw = raw.strip()

    # 1. Try JSON Array format
    if (raw.startswith("[") and raw.endswith("]")) or (raw.startswith("{") and raw.endswith("}")):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                parsed = [parsed]
            if isinstance(parsed, list):
                return normalize_cookie_list(parsed)
        except Exception:
            pass

    # 2. Try Netscape format (lines with tabs)
    lines = [line.strip() for line in raw.splitlines() if line.strip() and not line.startswith("#")]
    if lines and "\t" in lines[0]:
        cookies = []
        for line in lines:
            parts = line.split("\t")
            if len(parts) >= 7:
                # domain, flag, path, secure, expiration, name, value
                domain, _, path, secure, expiration, name, value = parts[:7]
                try:
                    exp = float(expiration) if expiration and expiration != "0" else None
                except ValueError:
                    exp = None
                cookies.append({
                    "name": name,
                    "value": value,
                    "domain": domain if domain.startswith(".") else f".{domain}",
                    "path": path or "/",
                    "expires": exp,
                    "secure": secure.lower() == "true",
                    "httpOnly": True if name in ["sessionid", "sid_tt"] else False,
                    "sameSite": "Lax"
                })
        if cookies:
            return normalize_cookie_list(cookies)

    # 3. Try HTTP Header string: name=value; name2=value2
    if "=" in raw:
        cookies = []
        pairs = re.split(r";\s*", raw)
        for pair in pairs:
            if "=" in pair:
                k, v = pair.split("=", 1)
                k = k.strip()
                v = v.strip()
                if k:
                    cookies.append({
                        "name": k,
                        "value": v,
                        "domain": TIKTOK_DOMAIN,
                        "path": "/",
                        "secure": True,
                        "httpOnly": True if k in ["sessionid", "sid_tt"] else False,
                        "sameSite": "Lax"
                    })
        return normalize_cookie_list(cookies)

    return []

def normalize_cookie_list(cookies: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Standardize cookie dictionary keys for Playwright/Camoufox compatibility."""
    normalized = []
    for c in cookies:
        name = c.get("name")
        value = c.get("value")
        if not name or value is None:
            continue

        explicit_domain = str(c.get("domain") or "").strip().lower().lstrip(".")
        if explicit_domain:
            if explicit_domain != "tiktok.com" and not explicit_domain.endswith(".tiktok.com"):
                continue
            domain = f".{explicit_domain}"
        else:
            domain = TIKTOK_DOMAIN

        same_site = c.get("sameSite", "Lax")
        if same_site not in ["Strict", "Lax", "None"]:
            same_site = "Lax"

        item = {
            "name": str(name),
            "value": str(value),
            "domain": domain,
            "path": c.get("path", "/"),
            "secure": bool(c.get("secure", True)),
            "httpOnly": bool(c.get("httpOnly", False)),
            "sameSite": same_site
        }
        if "expirationDate" in c and c["expirationDate"]:
            item["expires"] = float(c["expirationDate"])
        elif "expires" in c and c["expires"]:
            item["expires"] = float(c["expires"])

        normalized.append(item)
    return normalized

def validate_core_session_keys(cookies: List[Dict[str, Any]]) -> Tuple[bool, List[str]]:
    """Check whether mandatory TikTok authentication cookies are present."""
    present_keys = {c["name"] for c in cookies}
    missing = [k for k in ["sessionid"] if k not in present_keys]
    is_valid = len(missing) == 0
    return is_valid, list(present_keys.intersection(CORE_SESSION_KEYS))

async def inject_account_cookies(context: BrowserContext, credentials_encrypted: Optional[str]) -> bool:
    """Decrypts credentials and injects cookies into browser context."""
    if not credentials_encrypted:
        return False
    creds = decrypt_data(credentials_encrypted, as_json=True) or {}
    cookie_raw = creds.get("cookie", "")
    session_id = creds.get("sessionid", "")

    if not cookie_raw and session_id:
        cookie_raw = f"sessionid={session_id}; sid_tt={session_id};"

    if not cookie_raw:
        return False

    cookies = parse_cookies(cookie_raw) if isinstance(cookie_raw, str) else normalize_cookie_list(cookie_raw)

    # Ensure sessionid is injected if available in creds but missing in cookies list
    if session_id:
        if not any(c.get("name") == "sessionid" for c in cookies):
            cookies.append({
                "name": "sessionid",
                "value": session_id,
                "domain": TIKTOK_DOMAIN,
                "path": "/",
                "secure": True,
                "httpOnly": True,
                "sameSite": "Lax"
            })
        if not any(c.get("name") == "sid_tt" for c in cookies):
            cookies.append({
                "name": "sid_tt",
                "value": session_id,
                "domain": TIKTOK_DOMAIN,
                "path": "/",
                "secure": True,
                "httpOnly": True,
                "sameSite": "Lax"
            })

    if not cookies:
        return False

    try:
        await context.add_cookies(cookies)
        logger.info(f"Đã nạp thành công {len(cookies)} cookies vào browser context.")
        return True
    except Exception as e:
        logger.error(f"Lỗi khi tiêm cookie vào context: {str(e)}")
        return False

async def extract_and_save_cookies(context: BrowserContext, credentials_encrypted: Optional[str]) -> str:
    """
    Extracts the latest cookies from context and re-encrypts into credentials JSON.
    Safety Guard: Only updates if context contains a valid TikTok sessionid, 
    preventing guest/logged-out pages from destroying existing valid credentials.
    """
    current_cookies = await context.cookies()
    creds = decrypt_data(credentials_encrypted, as_json=True) or {}
    
    # Kiểm tra xem context hiện tại có mang session đăng nhập thật không
    new_sid = None
    for c in current_cookies:
        if isinstance(c, dict) and c.get("name") == "sessionid" and c.get("value"):
            if len(c.get("value", "")) >= 20: # Valid TikTok sessionid is 32 chars hex
                new_sid = c.get("value")
                break

    if new_sid:
        creds["cookie"] = current_cookies
        creds["sessionid"] = new_sid
    else:
        logger.warning("Trình duyệt không chứa sessionid hợp lệ (có thể đang ở trang logout). Bỏ qua việc lưu đè cookie.")

    return encrypt_data(creds)
