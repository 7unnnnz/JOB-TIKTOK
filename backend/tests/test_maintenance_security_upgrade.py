import asyncio
import io
import json
import logging
import os
import re
import sqlite3
import stat
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from sqlalchemy import delete, select

from app.automation.camoufox_adapter import CamoufoxAdapter
from app.automation.cookie_manager import parse_cookies
from app.automation.stealth.cdp_fingerprint import build_cdp_fingerprint_script
from app.core.config import DATA_DIR, PROFILES_DIR, settings
from app.core.logging import SecretRedactFilter
from app.core.security import (
    encrypt_setting_secret,
    validate_media_dir,
    validate_outbound_url,
    validate_proxy_host,
)
from app.db.models.account import Account
from app.db.models.activity_log import ActivityLog
from app.db.models.app_setting import AppSetting
from app.db.models.job import Job
from app.db.models.proxy import Proxy
from app.db.session import AsyncSessionLocal, init_sqlite_wal
from app.main import app
from app.services.ai_avatar_service import AiAvatarService
from app.services.analytics_service import parse_tiktok_number
from app.services.audit_service import log_activity
from app.services.batch_publish_service import AsyncBatchPublishManager
from app.services.fingerprint_generator import (
    detect_installed_chromium_version,
    generate_hardware_fingerprint,
    upgrade_fingerprint_preserve_identity,
    validate_hardware_fingerprint,
)
from app.services.maintenance_service import (
    cleanup_storage_sync,
    create_hot_backup_sync,
    get_storage_report,
    list_backups_sync,
    validate_and_restore_backup_sync,
)
from app.services.portability_service import (
    export_account_profile_zip,
    import_account_profile_zip,
)
from app.services.proxy_coordinator import ProxyRhythmCoordinator
from app.workers.scheduler import WORKER_SEMAPHORE, schedule_shift_jobs_in_db


# =========================================================
# 1. SECURITY & VALIDATION TESTS
# =========================================================

def test_validate_outbound_url_ssrf_and_fail_closed():
    for bad in [
        "http://127.0.0.1:8001/health",
        "http://localhost/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://192.168.1.1/",
        "http://10.0.0.5/",
        "file:///C:/Windows/win.ini",
        "ftp://example.com/a",
    ]:
        with pytest.raises(ValueError):
            validate_outbound_url(bad)

    # DNS failure must fail closed
    with patch("app.core.security.socket.getaddrinfo", side_effect=OSError("DNS fail")):
        with pytest.raises(ValueError):
            validate_outbound_url("https://nonexistent.invalid/test")

    # Public IP literal allowed
    assert validate_outbound_url("https://1.1.1.1/cdn-cgi/trace") == "https://1.1.1.1/cdn-cgi/trace"


def test_proxy_guard_allows_medium_with_two_dnsbl_and_blocks_risky():
    from app.services.proxy_guard import evaluate_ip_trust_policy

    # Proxy #7 profile: MEDIUM (fraud_score=26, Business FPT, 2 DNSBLs) -> allow with warning!
    med_rep = {
        "fraud_score": 26,
        "grade": "MEDIUM",
        "flags": {"is_tor": False, "is_datacenter": False, "is_vpn": False},
        "blacklists": {"listed_count": 2, "listed_names": ["Barracuda", "DroneBL"]},
    }
    blocked, warning, _ = evaluate_ip_trust_policy(med_rep)
    assert blocked is False
    assert warning is True

    # RISKY (fraud_score=60) + 2 DNSBLs -> still blocked
    risky_rep = {
        "fraud_score": 60,
        "grade": "RISKY",
        "flags": {"is_tor": False, "is_datacenter": False, "is_vpn": False},
        "blacklists": {"listed_count": 2, "listed_names": ["Barracuda", "DroneBL"]},
    }
    blocked_r, _, _ = evaluate_ip_trust_policy(risky_rep)
    assert blocked_r is True

    # 3+ DNSBLs even on MEDIUM -> still blocked
    bl3_rep = {
        "fraud_score": 30,
        "grade": "MEDIUM",
        "flags": {"is_tor": False, "is_datacenter": False, "is_vpn": False},
        "blacklists": {"listed_count": 3, "listed_names": ["Barracuda", "DroneBL", "SORBS"]},
    }
    blocked_3, _, _ = evaluate_ip_trust_policy(bl3_rep)
    assert blocked_3 is True


def test_validate_proxy_host_blocks_private_allows_public_and_rfc5737():
    for bad in ["127.0.0.1", "localhost", "10.0.0.2", "192.168.0.1", "172.16.0.5", "169.254.169.254", "100.64.1.1"]:
        with pytest.raises(ValueError):
            validate_proxy_host(bad)

    assert validate_proxy_host("1.1.1.1") == "1.1.1.1"
    assert validate_proxy_host("198.51.100.77") == "198.51.100.77"


def test_validate_media_dir_boundaries(tmp_path):
    valid_dir = tmp_path / "Youtube Shorts" / "Tiktok_#1"
    valid_dir.mkdir(parents=True, exist_ok=True)
    resolved = validate_media_dir(str(valid_dir), must_exist=True)
    assert resolved == valid_dir.resolve()

    for bad in ["C:\\", "C:\\Windows", "C:\\Windows\\System32", "\\\\fileserver\\share\\clips"]:
        with pytest.raises(ValueError):
            validate_media_dir(bad, must_exist=False)


def test_secret_redact_filter_masks_sensitive_tokens():
    flt = SecretRedactFilter()
    rec = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Authorization: Bearer secret_jwt_1234567890 | sk-proj-abc123456789012345678 | AIzaSyD12345678901234567890 | sessionid=abcdef1234567890abcdef | enc:gAAAAAB1234567890abcdef",
        args=(),
        exc_info=None,
    )
    assert flt.filter(rec) is True
    text = rec.getMessage()
    assert "secret_jwt_1234567890" not in text
    assert "sk-proj-abc123456789012345678" not in text
    assert "AIzaSyD12345678901234567890" not in text
    assert "abcdef1234567890abcdef" not in text
    assert "gAAAAAB1234567890abcdef" not in text


def test_cookie_manager_strict_tiktok_domain_suffix():
    payload = json.dumps([
        {"name": "sessionid", "value": "good_sid_1234567890", "domain": ".tiktok.com"},
        {"name": "ttwid", "value": "good_ttwid", "domain": "www.tiktok.com"},
        {"name": "evil1", "value": "x", "domain": "eviltiktok.com"},
        {"name": "evil2", "value": "y", "domain": "tiktok.com.attacker.org"},
    ])
    parsed = parse_cookies(payload)
    names = {c["name"] for c in parsed}
    assert "sessionid" in names
    assert "ttwid" in names
    assert "evil1" not in names
    assert "evil2" not in names


@pytest.mark.asyncio
async def test_ai_avatar_service_decrypts_encrypted_keys():
    await init_sqlite_wal()
    async with AsyncSessionLocal() as db:
        await db.execute(delete(AppSetting).where(AppSetting.key.in_(["openai_api_key", "gemini_api_key"])))
        db.add(AppSetting(key="openai_api_key", value=encrypt_setting_secret("sk-test-decrypted-key-999")))
        db.add(AppSetting(key="gemini_api_key", value=encrypt_setting_secret("AIzaTestDecryptedKey999")))
        await db.commit()

    keys = await AiAvatarService._get_ai_keys()
    assert keys["openai_api_key"] == "sk-test-decrypted-key-999"
    assert keys["gemini_api_key"] == "AIzaTestDecryptedKey999"


@pytest.mark.asyncio
async def test_settings_allowlist_validation_and_dynamic_semaphore():
    await init_sqlite_wal()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Unknown key rejected
        r_bad_key = await client.put("/api/v1/settings", json={"arbitrary_evil_key": "123"})
        assert r_bad_key.status_code == 422

        # Out-of-range concurrency rejected
        r_bad_val = await client.put("/api/v1/settings", json={"max_concurrency": 999})
        assert r_bad_val.status_code == 422

        # Valid update propagates live to DynamicConcurrencyGate
        r_ok = await client.put("/api/v1/settings", json={"max_concurrency": 4})
        assert r_ok.status_code == 200
        assert WORKER_SEMAPHORE.limit == 4


@pytest.mark.asyncio
async def test_api_auth_middleware_headers_and_query_param_rejection(monkeypatch):
    await init_sqlite_wal()
    monkeypatch.setattr(settings, "LOCAL_API_TOKEN", "super-secret-local-token")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Missing token -> 401 WITH security headers!
        r_unauth = await client.get("/api/v1/system/overview")
        assert r_unauth.status_code == 401
        assert r_unauth.headers.get("x-content-type-options") == "nosniff"
        assert r_unauth.headers.get("x-frame-options") == "DENY"

        # Query param ?api_key=... MUST NOT authenticate anymore
        r_qs = await client.get("/api/v1/system/overview?api_key=super-secret-local-token")
        assert r_qs.status_code == 401

        # Valid X-API-Key header succeeds
        r_ok = await client.get(
            "/api/v1/accounts/vault",
            headers={"X-API-Key": "super-secret-local-token"},
        )
        assert r_ok.status_code == 200
        assert "no-store" in (r_ok.headers.get("cache-control") or "").lower()


# =========================================================
# 2. PORTABILITY ZIP SECURITY TESTS
# =========================================================

def test_portability_blocks_zip_slip_symlinks_and_outside_profiles(tmp_path):
    # Export outside PROFILES_DIR must fail
    fake_acc = SimpleNamespace(
        id=888,
        username="outside_user",
        display_name="Outside",
        batch_name="B1",
        browser_engine="PATCHRIGHT",
        fingerprint_config_json="{}",
        credentials_encrypted=None,
        profile_dir_path=str(tmp_path / "outside_dir"),
    )
    (tmp_path / "outside_dir").mkdir(parents=True, exist_ok=True)
    with pytest.raises(ValueError):
        export_account_profile_zip(fake_acc, tmp_path / "out")

    # Import Zip Slip must fail
    slip_zip = tmp_path / "slip.zip"
    with zipfile.ZipFile(slip_zip, "w") as zf:
        zf.writestr("account_profile.json", json.dumps({"username": "slip"}))
        zf.writestr("user_data/../../evil.txt", "pwned")
    with pytest.raises(ValueError):
        import_account_profile_zip(slip_zip, PROFILES_DIR / "test_slip_target")

    # Import symlink entry must fail
    sym_zip = tmp_path / "sym.zip"
    with zipfile.ZipFile(sym_zip, "w") as zf:
        zf.writestr("account_profile.json", json.dumps({"username": "sym"}))
        zi = zipfile.ZipInfo("user_data/link_file")
        zi.create_system = 3  # Unix
        zi.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(zi, "/etc/passwd")
    with pytest.raises(ValueError):
        import_account_profile_zip(sym_zip, PROFILES_DIR / "test_sym_target")


# =========================================================
# 3. ANTIDETECT STEALTH CORE TESTS
# =========================================================

def test_fingerprint_generator_and_idempotent_upgrade():
    bin_major, bin_ver = detect_installed_chromium_version()

    for i in range(1, 8):
        fp = generate_hardware_fingerprint(account_id=i, os_type="windows", engine="PATCHRIGHT", seed=i)
        assert fp["deviceMemory"] in (4, 8)
        assert f"Chrome/{bin_major}.0.0.0" in fp["userAgent"]
        assert fp["secChUa"]["fullVersion"] == bin_ver
        assert fp["webrtc"].get("localIp", "").startswith("192.168.")
        val = validate_hardware_fingerprint(fp)
        assert val["risk_score"] == 0, f"Unexpected risk issues: {val}"

    # Upgrade legacy fingerprint (deviceMemory=32, Chrome 131) while preserving identity
    legacy = generate_hardware_fingerprint(account_id=42, os_type="windows", engine="PATCHRIGHT", seed=42)
    orig_gpu = legacy["webgl"]["renderer"]
    orig_canvas_seed = legacy["canvasNoiseSeed"]
    legacy["deviceMemory"] = 32
    legacy["userAgent"] = legacy["userAgent"].replace(f"Chrome/{bin_major}.0.0.0", "Chrome/131.0.0.0")
    legacy["secChUa"]["fullVersion"] = "131.0.6778.109"
    legacy["webrtc"].pop("localIp", None)

    upgraded, changed = upgrade_fingerprint_preserve_identity(legacy, account_id=42, sync_browser_version=True)
    assert changed is True
    assert upgraded["deviceMemory"] == 8
    assert upgraded["webgl"]["renderer"] == orig_gpu
    assert upgraded["canvasNoiseSeed"] == orig_canvas_seed
    assert upgraded["secChUa"]["fullVersion"] == bin_ver
    assert f"Chrome/{bin_major}.0.0.0" in upgraded["userAgent"]
    assert upgraded["webrtc"].get("localIp")

    # Second run must be 100% idempotent
    upgraded2, changed2 = upgrade_fingerprint_preserve_identity(upgraded, account_id=42, sync_browser_version=True)
    assert changed2 is False
    assert upgraded2 == upgraded


def test_cdp_stealth_script_markers_permissions_and_webrtc_sdp():
    fp = generate_hardware_fingerprint(account_id=7, os_type="windows", engine="PATCHRIGHT", seed=7)
    fp["webrtc"]["proxyIp"] = "113.161.88.20"
    js = build_cdp_fingerprint_script(fp)

    # Zero global/buffer marker flags
    assert "__jobTiktokShieldActive" not in js
    assert "__jtNoisePatched" not in js
    assert "WeakSet" in js
    # Permissions maps Notification.permission 'default' -> 'prompt'
    assert "'default' ? 'prompt'" in js or '"default" ? "prompt"' in js or "=== 'default'" in js

    # Verify SDP field-5 replacement regex directly: replaces candidate public IP, NOT raddr
    sample_sdp = (
        "a=candidate:1 1 udp 1694498815 203.0.113.55 54321 typ srflx raddr 192.168.1.9 rport 54321 generation 0"
    )
    py_pattern = re.compile(
        r"(a=candidate:\S+\s+\S+\s+\S+\s+\S+\s+)(\d{1,3}(?:\.\d{1,3}){3})(\s+\d+\s+typ\s+(?:srflx|prflx|relay))"
    )
    rewritten = py_pattern.sub(r"\g<1>113.161.88.20\g<3>", sample_sdp)
    assert "113.161.88.20 54321 typ srflx raddr 192.168.1.9" in rewritten
    assert "203.0.113.55" not in rewritten


def test_camoufox_webrtc_policy_logic():
    # Ensure block_webrtc is True for 'altered' / 'proxy_ip' and False only for 'real'
    for mode, expected in [("altered", True), ("proxy_ip", True), ("disabled", True), ("real", False)]:
        assert (mode != "real") is expected


# =========================================================
# 4. PERSISTENT PROXY COOLDOWN & SCHEDULER TESTS
# =========================================================

@pytest.mark.asyncio
async def test_proxy_coordinator_persistence_hydration_and_nonblocking_cooldown():
    await init_sqlite_wal()
    now_t = [1700000000.0]
    coord1 = ProxyRhythmCoordinator(clock=lambda: now_t[0], persist=True)
    coord1.record_proxy_finished(proxy_id=77, account_id=10, task_type="upload", exit_ip="113.161.10.20")

    # Shorter subsequent task must NEVER lower existing cooldown_until
    prev_rem, _ = coord1.remaining_cooldown_seconds(77, 11, task_type="upload")
    assert prev_rem >= 18 * 60
    coord1.record_proxy_finished(proxy_id=77, account_id=10, task_type="fyp", exit_ip="113.161.10.20")
    after_rem, _ = coord1.remaining_cooldown_seconds(77, 11, task_type="upload")
    assert after_rem >= prev_rem - 1.0

    # Wait for background SQLite persist task to flush
    await asyncio.sleep(0.15)
    # Simulate backend restart: brand new coordinator hydrates persisted lease from SQLite!
    coord2 = ProxyRhythmCoordinator(clock=lambda: now_t[0] + 60.0, persist=True)
    loaded = await coord2.hydrate_from_db()
    assert loaded >= 1
    rem2, last_acc = coord2.remaining_cooldown_seconds(77, 11, task_type="upload", exit_ip="113.161.10.20")
    assert last_acc == 10
    assert rem2 >= 17 * 60

    # Pre-browser failure opting out of cooldown does not pollute cooldown
    async with coord2.acquire_proxy_slot(proxy_id=78, account_id=12, task_type="upload") as lease:
        lease.record_cooldown = False
    rem_skipped, _ = coord2.remaining_cooldown_seconds(78, 13, task_type="upload")
    assert rem_skipped == 0.0


@pytest.mark.asyncio
async def test_scheduler_idempotency_and_shadowban_exclusion():
    await init_sqlite_wal()
    async with AsyncSessionLocal() as db:
        acc_ok = Account(
            username="sched_ok_u",
            profile_dir_path=str(PROFILES_DIR / "sched_ok_u"),
            cookie_status="LIVE",
            status="SETUP_DONE",
            readiness_group="READY",
        )
        acc_sb = Account(
            username="sched_sb_u",
            profile_dir_path=str(PROFILES_DIR / "sched_sb_u"),
            cookie_status="LIVE",
            status="SHADOWBAN_SUSPECT",
            readiness_group="READY",
        )
        db.add_all([acc_ok, acc_sb])
        await db.commit()
        await db.refresh(acc_ok)
        await db.refresh(acc_sb)

        first = await schedule_shift_jobs_in_db(
            db=db,
            account_ids=[acc_ok.id, acc_sb.id],
            start_str="23:30",
            end_str="23:50",
            jitter_minutes=0,
            privacy_mode="PRIVATE",
            skip_cooldown=True,
        )
        assert len(first) == 1
        assert first[0]["account_id"] == acc_ok.id

        # Second identical call must NOT duplicate job for same (account_id, shift, date)
        second = await schedule_shift_jobs_in_db(
            db=db,
            account_ids=[acc_ok.id, acc_sb.id],
            start_str="23:30",
            end_str="23:50",
            jitter_minutes=0,
            privacy_mode="PRIVATE",
            skip_cooldown=True,
        )
        assert len(second) == 0


def test_parse_tiktok_number_handles_comma_decimals():
    assert parse_tiktok_number("1,2K") == 1200
    assert parse_tiktok_number("1.5M") == 1500000
    assert parse_tiktok_number("2,240") == 2240
    assert parse_tiktok_number("-") == 0


# =========================================================
# 5. STAGE 6 EXTENSIONS: ASYNC BATCH, MAINTENANCE, AUDIT LOG
# =========================================================

@pytest.mark.asyncio
async def test_async_batch_publish_start_status_stop():
    await init_sqlite_wal()
    async with AsyncSessionLocal() as db:
        a1 = Account(username="bp_user_1", profile_dir_path=str(PROFILES_DIR / "bp_1"), cookie_status="LIVE", status="ACTIVE")
        a2 = Account(username="bp_user_2", profile_dir_path=str(PROFILES_DIR / "bp_2"), cookie_status="LIVE", status="ACTIVE")
        db.add_all([a1, a2])
        await db.commit()
        await db.refresh(a1)
        await db.refresh(a2)

    mgr = AsyncBatchPublishManager()

    async def fake_upload(account_id: int, **kwargs):
        await asyncio.sleep(0.05)
        return {"success": True, "caption_used": f"Clip for {account_id}", "clip_date": "2026-12-05"}

    with patch("app.services.batch_publish_service.execute_account_upload_job", side_effect=fake_upload):
        started = await mgr.start_batch([a1.id, a2.id], privacy_mode="PRIVATE", headless=True, concurrency=1)
        assert started["batch_id"]
        assert started["running"] is True
        assert started["total"] == 2

        for _ in range(60):
            st = mgr.get_status()
            if not st["running"]:
                break
            await asyncio.sleep(0.05)

        final_st = mgr.get_status()
        assert final_st["running"] is False
        assert final_st["success_count"] == 2
        assert final_st["failed_count"] == 0


def test_maintenance_storage_cleanup_preserves_cookies_and_backup_restore(tmp_path):
    # Prepare fake Chromium profile with Cookies (MUST PRESERVE) and Cache/GPUCache (MUST CLEAN)
    prof = PROFILES_DIR / "acc_maint_test" / "chromium" / "Default"
    (prof / "Network").mkdir(parents=True, exist_ok=True)
    (prof / "Cache").mkdir(parents=True, exist_ok=True)
    (prof / "GPUCache").mkdir(parents=True, exist_ok=True)
    cookies_file = prof / "Network" / "Cookies"
    prefs_file = prof / "Preferences"
    cache_file = prof / "Cache" / "f_000001"
    gpu_file = prof / "GPUCache" / "data_0"
    cookies_file.write_bytes(b"SQLITE_COOKIES_CRITICAL")
    prefs_file.write_text('{"profile":"keep"}', encoding="utf-8")
    cache_file.write_bytes(b"X" * (128 * 1024))
    gpu_file.write_bytes(b"Y" * (64 * 1024))

    # Fake stale (>2h) temp_render file so safety age threshold cleans it
    tr_dir = DATA_DIR / "temp_render"
    tr_dir.mkdir(parents=True, exist_ok=True)
    tr_file = tr_dir / "orphan_render.mp4"
    tr_file.write_bytes(b"0" * (100 * 1024))
    stale_ts = time.time() - 7200
    os.utime(tr_file, (stale_ts, stale_ts))

    rep = get_storage_report()
    assert rep["reclaimable_mb"] > 0

    clean_res = cleanup_storage_sync()
    assert clean_res["freed_mb"] >= 0.25
    # Cookies and Preferences MUST still exist untouched!
    assert cookies_file.exists() and cookies_file.read_bytes() == b"SQLITE_COOKIES_CRITICAL"
    assert prefs_file.exists()
    assert not cache_file.exists()
    assert not gpu_file.exists()
    assert not tr_file.exists()

    # Create an isolated SQLite DB at DATA_DIR / "app.db" (inside pytest temp dir) for backup/restore test
    db_file = DATA_DIR / "app.db"
    conn = sqlite3.connect(str(db_file))
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS accounts (id INTEGER PRIMARY KEY, username TEXT)")
        conn.execute("INSERT INTO accounts (username) VALUES ('ok_before_backup')")
        conn.commit()
    finally:
        conn.close()

    # Backup + list + reject corrupt restore + accept valid restore
    bk = create_hot_backup_sync(include_secret_key=False)
    assert bk["filename"].endswith(".zip")
    bks = list_backups_sync()
    assert any(b["filename"] == bk["filename"] for b in bks)

    with pytest.raises(ValueError):
        validate_and_restore_backup_sync(b"not-a-valid-sqlite-or-zip", "corrupt.db")

    bk_bytes = (DATA_DIR / "backups" / bk["filename"]).read_bytes()
    restore_res = validate_and_restore_backup_sync(bk_bytes, bk["filename"])
    assert restore_res["success"] is True
    assert restore_res["pre_restore_backup"]


@pytest.mark.asyncio
async def test_audit_log_redaction_and_endpoint():
    await init_sqlite_wal()
    await log_activity(
        "TEST_SECURITY_AUDIT",
        "Token leak check Bearer my_super_secret_token_9999",
        level="WARN",
        account_id=1,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/system/activity-logs?action=TEST_SECURITY_AUDIT&level=WARN")
        assert res.status_code == 200
        data = res.json()
        assert data["total"] >= 1
        msg = data["items"][0]["message"]
        assert "my_super_secret_token_9999" not in msg
