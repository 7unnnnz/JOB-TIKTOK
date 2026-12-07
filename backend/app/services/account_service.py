import re
import base64
import json
from typing import List, Dict, Any, Optional

def is_header_line(line: str) -> bool:
    """Detects header lines like '# ID | USERNAME | PASSWORD | EMAIL | ...' or without '#'."""
    clean = line.strip().upper()
    if clean.startswith("#"):
        return True
    if "USERNAME" in clean and ("PASSWORD" in clean or "COOKIE" in clean or "SESSION_ID" in clean or "EMAIL" in clean):
        return True
    return False

def extract_sessionid_from_raw(cookie_raw: Any) -> Optional[str]:
    """Extracts sessionid from cookie string, JSON array, or list of dicts."""
    if not cookie_raw:
        return None
    if isinstance(cookie_raw, list):
        for item in cookie_raw:
            if isinstance(item, dict) and item.get("name") == "sessionid":
                return str(item.get("value", "")).strip()
        return None

    cookie_str = str(cookie_raw).strip()
    if cookie_str.startswith("["):
        try:
            items = json.loads(cookie_str)
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict) and item.get("name") == "sessionid":
                        return str(item.get("value", "")).strip()
        except Exception:
            pass

    m = re.search(r'(?:^|;\s*|\b)sessionid=([^;\s\r\n]+)', cookie_str)
    if m:
        return m.group(1).strip('"\' ')
    return None

def normalize_account_text(text: str) -> List[str]:
    """Splits raw account text even when lines are glued together without newline."""
    if not text:
        return []
    # Replace glued lines when previous line ends with cookie/JSON delimiter (; or } or ] or ") followed by \d+|user...
    cleaned = re.sub(r'([};\]"])\s*(\d+\|[a-zA-Z]\w*\|)', r'\1\n\2', text.strip())
    # Replace glued usernames like ...smvmail.comuser7520875236258| with newline
    cleaned = re.sub(r'([a-zA-Z0-9_.-]+)(user\d+\|)', r'\1\n\2', cleaned)

    lines = []
    for line in cleaned.splitlines():
        line_clean = line.strip()
        if not line_clean or is_header_line(line_clean):
            continue
        lines.append(line_clean)
    return lines

def parse_account_line(line: str) -> Optional[Dict[str, Any]]:
    """
    Parses a single account line supporting multiple formats:

    Format 1 (8-column with ID):
    # ID | USERNAME | PASSWORD | EMAIL | EMAIL_PASS | 2FA_TOKEN | SESSION_ID | FULL_COOKIE

    Format 2 (7-column without ID):
    USERNAME | PASSWORD | EMAIL | EMAIL_PASS | 2FA_TOKEN | SESSION_ID | FULL_COOKIE

    Format 3 (Legacy 10-11 column):
    username|password|cookie(or base64)|email|email_pwd|2fa|uuid|recovery_email|country|note|device_id
    """
    if not line or is_header_line(line):
        return None

    parts = [p.strip() for p in line.strip().split("|")]
    if len(parts) < 3:
        return None

    # Check for Format 1 (8 columns with ID at parts[0])
    is_format_8_col = False
    if len(parts) >= 8 and parts[0].isdigit():
        p2 = parts[2]
        p3 = parts[3]
        p6 = parts[6]
        p7 = parts[7]
        # In 8-col format, col 2 is password (not cookie), col 3 is email (@), col 6 is sessionid (20+ hex chars), or col 7 is cookie
        if "@" in p3 or len(p6) >= 20 or "sessionid" in p7.lower() or p7.startswith("[") or not ("sessionid=" in p2 or "msToken=" in p2):
            is_format_8_col = True

    # Check for Format 2 (7 columns without ID, email is at parts[2])
    is_format_7_col = False
    if not is_format_8_col and len(parts) >= 7:
        p2 = parts[2]
        if "@" in p2 and not ("sessionid=" in p2 or "msToken=" in p2):
            is_format_7_col = True

    if is_format_8_col:
        # Col 0: ID
        # Col 1: USERNAME
        # Col 2: PASSWORD
        # Col 3: EMAIL
        # Col 4: EMAIL_PASS
        # Col 5: 2FA_TOKEN / REFRESH_TOKEN
        # Col 6: SESSION_ID
        # Col 7+: FULL_COOKIE
        username = parts[1]
        password = parts[2]
        email = parts[3] if len(parts) > 3 and parts[3] else None
        email_pwd = parts[4] if len(parts) > 4 and parts[4] else None
        two_fa = parts[5] if len(parts) > 5 and parts[5] else None
        session_id = parts[6] if len(parts) > 6 and parts[6] else None
        raw_cookie = "|".join(parts[7:]).strip() if len(parts) > 7 else ""
        recovery_email = None

    elif is_format_7_col:
        # Col 0: USERNAME
        # Col 1: PASSWORD
        # Col 2: EMAIL
        # Col 3: EMAIL_PASS
        # Col 4: 2FA_TOKEN / REFRESH_TOKEN
        # Col 5: SESSION_ID
        # Col 6+: FULL_COOKIE
        username = parts[0]
        password = parts[1]
        email = parts[2] if len(parts) > 2 and parts[2] else None
        email_pwd = parts[3] if len(parts) > 3 and parts[3] else None
        two_fa = parts[4] if len(parts) > 4 and parts[4] else None
        session_id = parts[5] if len(parts) > 5 and parts[5] else None
        raw_cookie = "|".join(parts[6:]).strip() if len(parts) > 6 else ""
        recovery_email = None

    else:
        # Legacy Format: username|password|cookie(or base64)|email|email_pwd|2fa|uuid|recovery_email|country|note|device_id
        username = parts[0]
        password = parts[1]
        raw_cookie = parts[2]
        email = parts[3] if len(parts) > 3 and parts[3] else None
        email_pwd = parts[4] if len(parts) > 4 and parts[4] else None
        two_fa = parts[5] if len(parts) > 5 and parts[5] else None
        uuid_client = parts[6] if len(parts) > 6 and parts[6] else None
        recovery_email = parts[7] if len(parts) > 7 and parts[7] else None
        country = parts[8] if len(parts) > 8 and parts[8] else None
        status_note = parts[9] if len(parts) > 9 and parts[9] else None
        session_id = None

    # Handle Base64 cookie decoding if needed
    if raw_cookie and not ("sessionid=" in raw_cookie or "msToken=" in raw_cookie or raw_cookie.startswith("[")) and len(raw_cookie) > 40:
        try:
            padded = raw_cookie + "=" * ((4 - len(raw_cookie) % 4) % 4)
            decoded = base64.b64decode(padded).decode("utf-8", errors="ignore")
            if "sessionid=" in decoded or "msToken=" in decoded or "sid_tt=" in decoded or decoded.startswith("["):
                raw_cookie = decoded
        except Exception:
            pass

    # Clean session_id
    if session_id:
        session_id = session_id.strip('"\'; ')

    # If session_id is not given explicitly, try to extract it from raw_cookie
    if not session_id and raw_cookie:
        session_id = extract_sessionid_from_raw(raw_cookie)

    # Ensure raw_cookie has sessionid if session_id is available
    if session_id:
        if not raw_cookie:
            raw_cookie = f"sessionid={session_id}; sid_tt={session_id};"
        elif raw_cookie.startswith("["):
            try:
                parsed_json = json.loads(raw_cookie)
                if isinstance(parsed_json, list):
                    has_sid = any(c.get("name") == "sessionid" for c in parsed_json if isinstance(c, dict))
                    if not has_sid:
                        parsed_json.append({
                            "name": "sessionid",
                            "value": session_id,
                            "domain": ".tiktok.com",
                            "path": "/",
                            "secure": True,
                            "httpOnly": True,
                            "sameSite": "Lax"
                        })
                    has_sid_tt = any(c.get("name") == "sid_tt" for c in parsed_json if isinstance(c, dict))
                    if not has_sid_tt:
                        parsed_json.append({
                            "name": "sid_tt",
                            "value": session_id,
                            "domain": ".tiktok.com",
                            "path": "/",
                            "secure": True,
                            "httpOnly": True,
                            "sameSite": "Lax"
                        })
                    raw_cookie = json.dumps(parsed_json)
            except Exception:
                pass
        else:
            if "sessionid=" not in raw_cookie:
                raw_cookie = f"sessionid={session_id}; sid_tt={session_id}; {raw_cookie}"

    # Build human-readable notes (TUYỆT ĐỐI không lưu plaintext mật khẩu email hay 2FA secret vào cột notes)
    note_details = []
    if email:
        note_details.append(f"Email: {email}")
    if email_pwd:
        note_details.append("EmailPwd: [Encrypted]")
    if session_id:
        note_details.append("SessionID: [Configured]")
    if two_fa:
        note_details.append("2FA: [Configured]")
    if recovery_email:
        note_details.append(f"Recovery: {recovery_email}")

    return {
        "username": username,
        "password": password,
        "cookie_raw": raw_cookie,
        "session_id": session_id,
        "email": email,
        "email_password": email_pwd,
        "two_factor_secret": two_fa,
        "two_factor_token": two_fa,
        "recovery_email": recovery_email,
        "notes": " | ".join(note_details) if note_details else None
    }

def parse_bulk_accounts(text: str) -> List[Dict[str, Any]]:
    lines = normalize_account_text(text)
    accounts = []
    for line in lines:
        parsed = parse_account_line(line)
        if parsed:
            accounts.append(parsed)
    return accounts
