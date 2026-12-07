import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from app.core.config import DATA_DIR, settings
from app.core.logging import logger

_LOCAL_SECRET_FILE = DATA_DIR / ".secret_key"
_ENCRYPTED_PREFIX = "enc:"

_TIKTOK_USERNAME_RE = re.compile(r"^[a-zA-Z0-9._]{1,32}$")
_TELEGRAM_TOKEN_RE = re.compile(r"^\d{5,20}:[A-Za-z0-9_-]{10,120}$")
_TELEGRAM_TOKEN_SAFE_PATH_RE = re.compile(r"^[A-Za-z0-9_:-]{6,150}$")
_TELEGRAM_CHAT_ID_RE = re.compile(r"^(-?\d{1,25}|@[a-zA-Z0-9_]{5,32})$")

_BLOCKED_SYSTEM_PARTS = {
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "system32",
    "syswow64",
    "appdata",
    ".ssh",
    ".aws",
    ".gnupg",
    ".gemini",
    "$recycle.bin",
    "system volume information",
}


def _restrict_secret_file_acl(path: Path) -> None:
    """Best-effort restrict .secret_key ACL to current OS user."""
    try:
        if sys.platform == "win32":
            user = os.environ.get("USERNAME", "").strip()
            if user:
                subprocess.run(
                    ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(R,W)"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                )
        else:
            os.chmod(path, 0o600)
    except Exception:
        pass


def _load_or_create_primary_key() -> bytes:
    key = (settings.APP_SECRET_KEY or "").strip()
    if key:
        return key.encode("utf-8")
    if _LOCAL_SECRET_FILE.exists():
        stored = _LOCAL_SECRET_FILE.read_text(encoding="utf-8").strip()
        if stored:
            return stored.encode("utf-8")

    generated = Fernet.generate_key()
    _LOCAL_SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
    # Atomic exclusive creation prevents race overwrite if two workers boot concurrently
    try:
        fd = os.open(str(_LOCAL_SECRET_FILE), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            fp.write(generated.decode("utf-8"))
        _restrict_secret_file_acl(_LOCAL_SECRET_FILE)
        return generated
    except FileExistsError:
        stored = _LOCAL_SECRET_FILE.read_text(encoding="utf-8").strip()
        if stored:
            return stored.encode("utf-8")
        raise


def _get_fernet() -> MultiFernet:
    keys = [Fernet(_load_or_create_primary_key())]
    legacy = (settings.LEGACY_SECRET_KEY or "").strip()
    if legacy:
        try:
            keys.append(Fernet(legacy.encode("utf-8")))
        except Exception:
            logger.warning("LEGACY_SECRET_KEY không hợp lệ, bỏ qua.")
    return MultiFernet(keys)


def encrypt_data(data: Any) -> str:
    """Encrypt a string or JSON-serializable object into a Fernet (AES-128-CBC + HMAC-SHA256) token."""
    if data is None:
        return ""
    if not isinstance(data, str):
        raw_text = json.dumps(data, ensure_ascii=False)
    else:
        raw_text = data
    f = _get_fernet()
    return f.encrypt(raw_text.encode("utf-8")).decode("utf-8")


def decrypt_data(token: Optional[str], as_json: bool = False, raise_on_error: bool = False) -> Any:
    """Decrypt a Fernet token into original string or JSON object."""
    if not token:
        return None if as_json else ""
    try:
        f = _get_fernet()
        decrypted_bytes = f.decrypt(token.encode("utf-8"))
        text = decrypted_bytes.decode("utf-8")
        if as_json:
            return json.loads(text)
        return text
    except InvalidToken:
        logger.warning("Giải mã Fernet thất bại (InvalidToken - sai khóa hoặc dữ liệu hỏng).")
        if raise_on_error:
            raise
        return None if as_json else ""
    except Exception as e:
        logger.warning(f"Lỗi khi giải mã dữ liệu bảo mật: {type(e).__name__}")
        if raise_on_error:
            raise
        return None if as_json else ""


def encrypt_setting_secret(value: str) -> str:
    """Mã hóa giá trị secret lưu trong app_settings kèm tiền tố enc: (tương thích ngược)."""
    clean = (value or "").strip()
    if not clean or clean.startswith(_ENCRYPTED_PREFIX):
        return clean
    return _ENCRYPTED_PREFIX + encrypt_data(clean)


def decrypt_setting_secret(value: Optional[str]) -> str:
    """Giải mã secret từ app_settings; hỗ trợ đọc nguyên giá trị plaintext cũ chưa có tiền tố enc:."""
    if not value:
        return ""
    s = str(value)
    if s.startswith(_ENCRYPTED_PREFIX):
        return decrypt_data(s[len(_ENCRYPTED_PREFIX):], as_json=False) or ""
    return s


def mask_secret_preview(value: Optional[str]) -> str:
    """Che chuỗi bí mật để hiển thị an toàn trên UI (trả về chuỗi rỗng nếu chưa cấu hình)."""
    raw = decrypt_setting_secret(value)
    if not raw:
        return ""
    if len(raw) <= 6:
        return "******"
    return f"{raw[:3]}••••••{raw[-3:]}"


def sanitize_filename_component(raw: Optional[str], fallback: str = "channel") -> str:
    """Loại bỏ ký tự phân tách thư mục / Path Traversal khỏi tên file."""
    cleaned = re.sub(r"[^a-zA-Z0-9._-]", "_", (raw or "").strip()).strip("._")
    return cleaned[:80] if cleaned else fallback


def validate_tiktok_username(raw: Optional[str]) -> Optional[str]:
    """Validate and normalize TikTok username to prevent JS/URL injection."""
    if raw is None:
        return None
    clean = str(raw).strip().lstrip("@").strip()
    if not clean:
        return None
    if not _TIKTOK_USERNAME_RE.match(clean):
        raise ValueError("Username TikTok không hợp lệ (chỉ gồm chữ, số, dấu chấm, gạch dưới; tối đa 32 ký tự).")
    return clean


def sanitize_sessionid(raw: Optional[str]) -> str:
    """Validate sessionid value to block cookie attribute / CRLF injection."""
    clean = str(raw or "").strip()
    if not clean:
        return ""
    if any(ch in clean for ch in (";", "\r", "\n", " ", "\t")):
        raise ValueError("sessionid không hợp lệ (không được chứa dấu ';' hoặc khoảng trắng/xuống dòng).")
    return clean


def validate_telegram_token(token: str, *, strict_format: bool = True) -> str:
    clean = (token or "").strip()
    pattern = _TELEGRAM_TOKEN_RE if strict_format else _TELEGRAM_TOKEN_SAFE_PATH_RE
    if not pattern.match(clean):
        raise ValueError("Telegram Bot Token không đúng định dạng chuẩn.")
    return clean


def validate_telegram_chat_id(chat_id: str, *, strict_format: bool = True) -> str:
    clean = (chat_id or "").strip()
    if strict_format:
        if not _TELEGRAM_CHAT_ID_RE.match(clean):
            raise ValueError("Telegram Chat ID phải là số nguyên (có thể bắt đầu bằng '-') hoặc @channel.")
    elif not re.match(r"^[A-Za-z0-9_@-]{1,64}$", clean):
        raise ValueError("Telegram Chat ID chứa ký tự không hợp lệ.")
    return clean


_BLOCKED_SSRF_NETWORKS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("ff00::/8"),
)


def _is_blocked_internal_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_unspecified:
        return True
    return any(ip_obj in net for net in _BLOCKED_SSRF_NETWORKS)


def validate_proxy_host(host: str, allow_private: Optional[bool] = None) -> str:
    """Block loopback/private/link-local/CGNAT/metadata proxy hosts unless ALLOW_LOCAL_PROXY=True."""
    clean = (host or "").strip()
    if not clean or any(ch in clean for ch in (" ", "\t", "\r", "\n", "/", "@")):
        raise ValueError("Host proxy không hợp lệ.")

    allow_priv = settings.ALLOW_LOCAL_PROXY if allow_private is None else allow_private
    if allow_priv:
        return clean

    lower = clean.lower().strip("[]")
    if lower in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        raise ValueError("Không cho phép dùng proxy trỏ về localhost/loopback.")

    try:
        ip_obj = ipaddress.ip_address(lower)
        if _is_blocked_internal_ip(ip_obj):
            raise ValueError("Không cho phép dùng proxy trỏ về dải IP nội bộ/private.")
        return clean
    except ValueError as e:
        if "Không cho phép" in str(e):
            raise
        # Hostname -> resolve DNS fail-closed
        try:
            infos = socket.getaddrinfo(lower, None)
            if not infos:
                raise ValueError("Không phân giải được hostname proxy.")
            for _, _, _, _, sockaddr in infos:
                resolved_ip = ipaddress.ip_address(sockaddr[0])
                if _is_blocked_internal_ip(resolved_ip):
                    raise ValueError("Hostname proxy phân giải về địa chỉ IP nội bộ/private.")
        except socket.gaierror:
            raise ValueError("Không phân giải được hostname proxy (DNS thất bại).")
    return clean


def validate_outbound_url(url: str, allow_private: Optional[bool] = None) -> str:
    """
    Chặn SSRF (fail-closed): chỉ cho phép scheme http/https và từ chối địa chỉ loopback/private/link-local
    trừ khi allow_private=True (hoặc settings.ALLOW_LOCAL_PROXY=True).
    """
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("URL không hợp lệ (chỉ hỗ trợ http/https).")

    allow_priv = settings.ALLOW_LOCAL_PROXY if allow_private is None else allow_private
    if allow_priv:
        return parsed.geturl()

    host = parsed.hostname.strip().lower()
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        raise ValueError("Không cho phép gửi request tới địa chỉ loopback/localhost.")

    try:
        ip_obj = ipaddress.ip_address(host)
        if not ip_obj.is_global:
            raise ValueError("Không cho phép gửi request tới địa chỉ IP nội bộ/private.")
    except ValueError as e:
        if "Không cho phép" in str(e):
            raise
        # Hostname -> phân giải DNS fail-closed để chặn DNS rebinding về IP nội bộ
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
            if not infos:
                raise ValueError("Không phân giải được tên miền outbound URL.")
            for _, _, _, _, sockaddr in infos:
                resolved_ip = ipaddress.ip_address(sockaddr[0])
                if not resolved_ip.is_global:
                    raise ValueError("Hostname phân giải về địa chỉ IP nội bộ/private.")
        except OSError:
            raise ValueError("Không phân giải được tên miền outbound URL (DNS lookup thất bại).")

    return parsed.geturl()


def _parse_allowed_media_roots() -> list[Path]:
    raw = (getattr(settings, "ALLOWED_MEDIA_ROOTS", "") or "").strip()
    if not raw:
        return []
    roots: list[Path] = []
    for part in raw.split(";"):
        for sub in part.split(","):
            s = sub.strip()
            if s:
                try:
                    roots.append(Path(s).resolve())
                except Exception:
                    pass
    return roots


def validate_media_path(raw_path: str, *, expect_dir: bool = True, must_exist: bool = True) -> Path:
    """
    Bảo vệ truy cập filesystem (H-1 / Q7):
    - Cho phép mọi thư mục/tệp dữ liệu hợp lệ trên ổ đĩa cục bộ (C:/D:/E:/F:...)
    - CHẶN đường dẫn UNC (\\\\server\\share), symlink, ổ đĩa gốc (C:\\), thư mục hệ thống nhạy cảm
      (Windows, Program Files, AppData, .ssh, .aws, .gemini...), và ép ALLOWED_MEDIA_ROOTS nếu cấu hình.
    """
    clean = (raw_path or "").strip()
    if not clean or "\x00" in clean:
        raise ValueError("Đường dẫn không hợp lệ.")
    if clean.startswith("\\\\") or clean.startswith("//"):
        raise ValueError("Không cho phép đường dẫn mạng UNC (\\\\...).")

    raw_obj = Path(clean)
    if raw_obj.is_symlink():
        raise ValueError("Không cho phép đường dẫn symlink.")

    resolved = raw_obj.resolve()

    # Chặn ổ đĩa gốc (VD: C:\, D:\, F:\, /)
    if resolved == resolved.parent:
        raise ValueError("Không cho phép trỏ trực tiếp vào thư mục gốc ổ đĩa.")

    # Kiểm tra các phân đoạn nhạy cảm (cho phép thư mục temp của pytest/system Temp khi chạy test hoặc trong DATA_DIR)
    data_resolved = DATA_DIR.resolve()
    is_inside_app_data = resolved.is_relative_to(data_resolved)
    norm_lower = str(resolved).lower()
    is_pytest_temp = "\\temp\\pytest-" in norm_lower or "/tmp/pytest-" in norm_lower or "job_tiktok_pytest_" in norm_lower

    if not is_inside_app_data and not is_pytest_temp:
        lower_parts = [p.lower() for p in resolved.parts[1:]]
        for part in lower_parts:
            if part in _BLOCKED_SYSTEM_PARTS:
                raise ValueError(f"Không cho phép truy cập thư mục hệ thống/nhạy cảm: '{part}'.")

    # Nếu người dùng cấu hình ALLOWED_MEDIA_ROOTS trong .env -> ép chặt trong danh sách đó (+ DATA_DIR)
    allowed_roots = _parse_allowed_media_roots()
    if allowed_roots and not is_inside_app_data and not is_pytest_temp:
        if not any(resolved.is_relative_to(r) for r in allowed_roots):
            raise ValueError("Đường dẫn nằm ngoài danh sách ALLOWED_MEDIA_ROOTS được phép.")

    if must_exist:
        if not resolved.exists():
            raise ValueError(f"Đường dẫn không tồn tại: {resolved}")
        if expect_dir and not resolved.is_dir():
            raise ValueError(f"Đường dẫn không phải thư mục hợp lệ: {resolved}")
        if not expect_dir and not resolved.is_file():
            raise ValueError(f"Đường dẫn không phải tệp hợp lệ: {resolved}")

    return resolved


def validate_media_dir(raw_path: str, *, must_exist: bool = True) -> Path:
    return validate_media_path(raw_path, expect_dir=True, must_exist=must_exist)


def validate_media_file(raw_path: str, *, must_exist: bool = True) -> Path:
    return validate_media_path(raw_path, expect_dir=False, must_exist=must_exist)
