import io
import logging
import re
import sys
from logging.handlers import RotatingFileHandler
from app.core.config import LOGS_DIR


class SecretRedactFilter(logging.Filter):
    """Tự động che các chuỗi nhạy cảm (Telegram bot token, API key, Bearer, sessionid, Fernet, OTP, proxy credentials) trước khi ghi log."""

    _PATTERNS = [
        (re.compile(r"bot\d+:[A-Za-z0-9_-]{20,}"), "bot<REDACTED>"),
        (re.compile(r"([?&](?:key|api_key|token|apikey|access_token|refresh_token)=)[^&\s'\"]+", re.IGNORECASE), r"\1<REDACTED>"),
        (re.compile(r"((?:https?|socks5h?)://[^:@\s]+:)[^@\s]+(@)", re.IGNORECASE), r"\1<REDACTED>\2"),
        (re.compile(r"(\bBearer\s+)[A-Za-z0-9._\-~+/=]{8,}", re.IGNORECASE), r"\1<REDACTED>"),
        (re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,}|gAAAAAB[A-Za-z0-9_-]{20,})\b"), "<REDACTED>"),
        (re.compile(r"\benc:gAAAAAB[A-Za-z0-9_-]{10,}\b"), "enc:<REDACTED>"),
        (re.compile(r"(sessionid(?:_ss)?=)[^;\s'\"]+", re.IGNORECASE), r"\1<REDACTED>"),
        (re.compile(r"(OTP[^0-9\n]{0,30})\b(\d{6})\b", re.IGNORECASE), r"\1<REDACTED>"),
    ]

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            redacted = self.redact_text(msg)
            if redacted != msg:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass
        return True

    @classmethod
    def redact_text(cls, text: str) -> str:
        out = str(text or "")
        for pat, repl in cls._PATTERNS:
            out = pat.sub(repl, out)
        return out


def _get_utf8_console_stream():
    """Ensure stdout never throws UnicodeEncodeError ('charmap') on Windows pipes/consoles."""
    stream = sys.stdout
    try:
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
            return stream
    except Exception:
        pass
    try:
        if hasattr(stream, "buffer") and stream.buffer is not None:
            return io.TextIOWrapper(stream.buffer, encoding="utf-8", errors="replace", line_buffering=True)
    except Exception:
        pass
    return stream


def _install_global_redaction(redact_filter: SecretRedactFilter) -> None:
    """Attach SecretRedactFilter to root/uvicorn/httpx loggers so third-party logs never leak tokens."""
    for lname in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "httpx", "httpcore"):
        lg = logging.getLogger(lname)
        if not any(isinstance(f, SecretRedactFilter) for f in lg.filters):
            lg.addFilter(redact_filter)
        for h in lg.handlers:
            if not any(isinstance(f, SecretRedactFilter) for f in h.filters):
                h.addFilter(redact_filter)


def setup_logger(name: str = "app") -> logging.Logger:
    logger_obj = logging.getLogger(name)
    if logger_obj.handlers:
        return logger_obj

    logger_obj.setLevel(logging.INFO)
    redact_filter = SecretRedactFilter()
    formatter = logging.Formatter(
        "[%(asctime)s] [%(levelname)s] [%(name)s:%(lineno)d] - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console_handler = logging.StreamHandler(_get_utf8_console_stream())
    console_handler.setFormatter(formatter)
    console_handler.addFilter(redact_filter)
    logger_obj.addHandler(console_handler)

    log_file = LOGS_DIR / "system.log"
    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=10 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(redact_filter)
    logger_obj.addHandler(file_handler)

    _install_global_redaction(redact_filter)
    return logger_obj


logger = setup_logger("tiktok_auto")
