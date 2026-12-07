import re
from typing import Any, Dict, Optional
from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import (
    decrypt_setting_secret,
    encrypt_setting_secret,
    mask_secret_preview,
    validate_telegram_chat_id,
    validate_telegram_token,
)
from app.db.models.app_setting import AppSetting
from app.db.session import AsyncSessionLocal, get_db
from app.services.audit_service import log_activity
from app.services.telegram_service import telegram_service

router = APIRouter(prefix="/settings", tags=["Settings"])

_BOOL_KEYS = {
    "ffmpeg_use_nvenc",
    "dry_run",
    "auto_upload_daily_enabled",
    "proxy_block_dirty_ip",
    "proxy_block_datacenter",
}
_INT_KEYS = {"max_concurrency", "schedule_jitter_minutes", "proxy_max_fraud_score"}
_FLOAT_KEYS = {"ram_limit_pct", "cpu_limit_pct"}
_TIME_KEYS = {
    "schedule_lunch_start",
    "schedule_lunch_end",
    "schedule_evening_start",
    "schedule_evening_end",
}
_SECRET_SETTING_KEYS = ("telegram_bot_token", "gemini_api_key", "openai_api_key")

_ALLOWED_UPDATE_KEYS = {
    "max_concurrency",
    "ram_limit_pct",
    "cpu_limit_pct",
    "default_browser_engine",
    "proxy_block_dirty_ip",
    "proxy_block_datacenter",
    "proxy_max_fraud_score",
    "ffmpeg_use_nvenc",
    "schedule_lunch_start",
    "schedule_lunch_end",
    "schedule_evening_start",
    "schedule_evening_end",
    "schedule_jitter_minutes",
    "telegram_bot_token",
    "telegram_chat_id",
    "gemini_api_key",
    "openai_api_key",
    "dry_run",
    "auto_upload_daily_enabled",
    "auto_upload_privacy_mode",
}

_INT_BOUNDS = {
    "max_concurrency": (1, 15),
    "schedule_jitter_minutes": (0, 60),
    "proxy_max_fraud_score": (10, 100),
}
_FLOAT_BOUNDS = {
    "ram_limit_pct": (30.0, 99.0),
    "cpu_limit_pct": (30.0, 99.0),
}
_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

_RUNTIME_ATTR_MAP = {
    "max_concurrency": "MAX_CONCURRENCY",
    "ram_limit_pct": "RAM_LIMIT_PCT",
    "cpu_limit_pct": "CPU_LIMIT_PCT",
    "default_browser_engine": "DEFAULT_BROWSER_ENGINE",
    "proxy_block_dirty_ip": "PROXY_BLOCK_DIRTY_IP",
    "proxy_block_datacenter": "PROXY_BLOCK_DATACENTER",
    "proxy_max_fraud_score": "PROXY_MAX_FRAUD_SCORE",
    "ffmpeg_use_nvenc": "FFMPEG_USE_NVENC",
    "schedule_lunch_start": "SCHEDULE_LUNCH_START",
    "schedule_lunch_end": "SCHEDULE_LUNCH_END",
    "schedule_evening_start": "SCHEDULE_EVENING_START",
    "schedule_evening_end": "SCHEDULE_EVENING_END",
    "schedule_jitter_minutes": "SCHEDULE_JITTER_MINUTES",
    "telegram_bot_token": "TELEGRAM_BOT_TOKEN",
    "telegram_chat_id": "TELEGRAM_CHAT_ID",
    "dry_run": "DRY_RUN",
}


def _coerce_setting_value(key: str, raw_val: Any, *, strict: bool = False) -> Any:
    if key in _BOOL_KEYS:
        if isinstance(raw_val, bool):
            return raw_val
        s = str(raw_val).strip().lower()
        if s in ("true", "1", "yes", "on"):
            return True
        if s in ("false", "0", "no", "off"):
            return False
        if strict:
            raise ValueError(f"Giá trị boolean không hợp lệ cho '{key}'.")
        return False

    if key in _INT_KEYS:
        if isinstance(raw_val, bool):
            if strict:
                raise ValueError(f"Giá trị số nguyên không hợp lệ cho '{key}'.")
            return _INT_BOUNDS[key][0]
        try:
            iv = int(float(str(raw_val).strip()))
        except (ValueError, TypeError):
            if strict:
                raise ValueError(f"Giá trị số nguyên không hợp lệ cho '{key}'.")
            return getattr(settings, _RUNTIME_ATTR_MAP.get(key, ""), 1)
        lo, hi = _INT_BOUNDS.get(key, (-10**9, 10**9))
        if strict and not (lo <= iv <= hi):
            raise ValueError(f"'{key}' phải nằm trong khoảng [{lo}, {hi}].")
        return max(lo, min(hi, iv))

    if key in _FLOAT_KEYS:
        if isinstance(raw_val, bool):
            if strict:
                raise ValueError(f"Giá trị số thực không hợp lệ cho '{key}'.")
            return _FLOAT_BOUNDS[key][0]
        try:
            fv = float(str(raw_val).strip())
        except (ValueError, TypeError):
            if strict:
                raise ValueError(f"Giá trị số thực không hợp lệ cho '{key}'.")
            return getattr(settings, _RUNTIME_ATTR_MAP.get(key, ""), 80.0)
        lo, hi = _FLOAT_BOUNDS.get(key, (0.0, 100.0))
        if strict and not (lo <= fv <= hi):
            raise ValueError(f"'{key}' phải nằm trong khoảng [{lo}, {hi}].")
        return max(lo, min(hi, fv))

    s_val = str(raw_val).strip()
    if key in _TIME_KEYS and strict and not _HHMM_RE.match(s_val):
        raise ValueError(f"'{key}' phải có định dạng HH:MM (00:00–23:59).")
    if key == "default_browser_engine":
        up = s_val.upper()
        if strict and up not in ("PATCHRIGHT", "CAMOUFOX_CPP"):
            raise ValueError("default_browser_engine chỉ hỗ trợ 'PATCHRIGHT' hoặc 'CAMOUFOX_CPP'.")
        return up
    if key == "auto_upload_privacy_mode":
        up = s_val.upper()
        if strict and up not in ("PUBLIC", "PRIVATE"):
            raise ValueError("auto_upload_privacy_mode chỉ hỗ trợ 'PUBLIC' hoặc 'PRIVATE'.")
        return up
    if key == "telegram_chat_id" and s_val and strict:
        return validate_telegram_chat_id(s_val)
    return s_val


def _apply_runtime_setting(key: str, val: Any) -> None:
    attr = _RUNTIME_ATTR_MAP.get(key)
    if attr:
        runtime_val = decrypt_setting_secret(val) if key in _SECRET_SETTING_KEYS else val
        setattr(settings, attr, runtime_val)
    if key == "max_concurrency":
        try:
            from app.workers.scheduler import WORKER_SEMAPHORE
            if hasattr(WORKER_SEMAPHORE, "set_limit"):
                WORKER_SEMAPHORE.set_limit(int(val))
        except Exception:
            pass
    if key == "ffmpeg_use_nvenc":
        try:
            from app.media.video_processor import video_processor
            from app.services.resource_guard import check_nvenc_available
            video_processor.use_nvenc = bool(val) and check_nvenc_available()
        except Exception:
            pass


async def hydrate_runtime_settings_from_db() -> int:
    """
    Nạp toàn bộ AppSetting từ SQLite vào runtime `settings` ngay khi backend khởi động
    (đồng thời tự động nâng cấp secret plaintext cũ lên tiền tố `enc:`).
    """
    count = 0
    migrated = False
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(AppSetting))).scalars().all()
        for item in rows:
            if item.key in _SECRET_SETTING_KEYS:
                raw_stored = (item.value or "").strip()
                plain = decrypt_setting_secret(raw_stored)
                if raw_stored and not raw_stored.startswith("enc:") and plain:
                    item.value = encrypt_setting_secret(plain)
                    migrated = True
                _apply_runtime_setting(item.key, plain)
                count += 1
            elif item.key in _ALLOWED_UPDATE_KEYS:
                coerced = _coerce_setting_value(item.key, item.value, strict=False)
                _apply_runtime_setting(item.key, coerced)
                count += 1
        if migrated:
            await db.commit()
    return count


@router.get("")
async def get_all_settings(db: AsyncSession = Depends(get_db)):
    db_settings = (await db.execute(select(AppSetting))).scalars().all()
    raw_secrets: Dict[str, str] = {
        "telegram_bot_token": settings.TELEGRAM_BOT_TOKEN or "",
        "gemini_api_key": "",
        "openai_api_key": "",
    }
    result: Dict[str, Any] = {
        "max_concurrency": settings.MAX_CONCURRENCY,
        "ram_limit_pct": settings.RAM_LIMIT_PCT,
        "cpu_limit_pct": settings.CPU_LIMIT_PCT,
        "default_browser_engine": settings.DEFAULT_BROWSER_ENGINE,
        "proxy_block_dirty_ip": settings.PROXY_BLOCK_DIRTY_IP,
        "proxy_block_datacenter": settings.PROXY_BLOCK_DATACENTER,
        "proxy_max_fraud_score": settings.PROXY_MAX_FRAUD_SCORE,
        "ffmpeg_use_nvenc": settings.FFMPEG_USE_NVENC,
        "schedule_lunch_start": settings.SCHEDULE_LUNCH_START,
        "schedule_lunch_end": settings.SCHEDULE_LUNCH_END,
        "schedule_evening_start": settings.SCHEDULE_EVENING_START,
        "schedule_evening_end": settings.SCHEDULE_EVENING_END,
        "schedule_jitter_minutes": settings.SCHEDULE_JITTER_MINUTES,
        "telegram_bot_token": "",
        "telegram_chat_id": settings.TELEGRAM_CHAT_ID,
        "dry_run": settings.DRY_RUN,
    }
    for item in db_settings:
        if item.key in _SECRET_SETTING_KEYS:
            plain = decrypt_setting_secret(item.value)
            raw_secrets[item.key] = plain
            _apply_runtime_setting(item.key, plain)
        elif item.key in _ALLOWED_UPDATE_KEYS:
            coerced = _coerce_setting_value(item.key, item.value, strict=False)
            result[item.key] = coerced
            _apply_runtime_setting(item.key, coerced)

    for sk in _SECRET_SETTING_KEYS:
        plain = raw_secrets.get(sk, "")
        result[f"has_{sk}"] = bool(plain)
        result[sk] = mask_secret_preview(plain) if plain else ""
    return result


@router.put("")
async def update_settings(payload: Dict[str, Any], db: AsyncSession = Depends(get_db)):
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="Payload cài đặt phải là JSON object.")

    unknown_keys = [k for k in payload.keys() if not k.startswith("has_") and k not in _ALLOWED_UPDATE_KEYS]
    if unknown_keys:
        raise HTTPException(
            status_code=422,
            detail=f"Từ chối khóa cài đặt không hợp lệ: {', '.join(unknown_keys[:5])}",
        )

    updated_keys = []
    for key, val in payload.items():
        if val is None or key.startswith("has_"):
            continue
        if key in _SECRET_SETTING_KEYS:
            val_str = str(val).strip()
            if not val_str or "••••" in val_str or val_str == "******":
                continue
            if key == "telegram_bot_token":
                try:
                    val_str = validate_telegram_token(val_str)
                except ValueError as ve:
                    raise HTTPException(status_code=422, detail=str(ve))
            stored_str = encrypt_setting_secret(val_str)
            coerced = val_str
        else:
            try:
                coerced = _coerce_setting_value(key, val, strict=True)
            except ValueError as ve:
                raise HTTPException(status_code=422, detail=str(ve))
            stored_str = (
                "true" if (isinstance(coerced, bool) and coerced)
                else ("false" if isinstance(coerced, bool) else str(coerced))
            )

        existing = await db.get(AppSetting, key)
        if existing:
            existing.value = stored_str
        else:
            db.add(AppSetting(key=key, value=stored_str))
        _apply_runtime_setting(key, coerced)
        updated_keys.append(key)

    if updated_keys:
        await log_activity(
            "SETTINGS_UPDATE",
            f"Cập nhật cài đặt hệ thống: {', '.join(updated_keys)}",
            db=db,
        )
    await db.commit()
    return {"success": True, "updated": updated_keys}


@router.post("/test-telegram")
async def test_telegram_notification(
    payload: Optional[Dict[str, Any]] = Body(default=None),
    db: AsyncSession = Depends(get_db),
):
    """Gửi tin nhắn kiểm tra tới Telegram Bot (không đột biến global settings khi test tạm)."""
    token = settings.TELEGRAM_BOT_TOKEN or ""
    chat_id = settings.TELEGRAM_CHAT_ID or ""

    row_tok = await db.get(AppSetting, "telegram_bot_token")
    if row_tok and row_tok.value:
        token = decrypt_setting_secret(row_tok.value)
    row_chat = await db.get(AppSetting, "telegram_chat_id")
    if row_chat and row_chat.value:
        chat_id = str(row_chat.value).strip()

    if payload:
        p_tok = str(payload.get("telegram_bot_token") or "").strip()
        if p_tok and "••••" not in p_tok and p_tok != "******":
            token = p_tok
        p_chat = str(payload.get("telegram_chat_id") or "").strip()
        if p_chat:
            chat_id = p_chat

    if not token or not chat_id:
        raise HTTPException(status_code=400, detail="Chưa cấu hình Telegram Bot Token hoặc Chat ID.")

    try:
        token = validate_telegram_token(token)
        chat_id = validate_telegram_chat_id(chat_id)
    except ValueError as ve:
        raise HTTPException(status_code=422, detail=str(ve))

    ok = await telegram_service.send_alert(
        "✅ <b>TikTok Local Automation v2.0</b>: Kết nối cảnh báo Telegram hoạt động bình thường!",
        bot_token=token,
        chat_id=chat_id,
    )
    if not ok:
        raise HTTPException(status_code=502, detail="Không thể gửi tin nhắn tới Telegram. Hãy kiểm tra lại Bot Token và Chat ID.")
    return {"success": True, "message": "Đã gửi tin nhắn kiểm tra tới Telegram thành công!"}
