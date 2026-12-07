import asyncio
import json
import sys
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.automation.browser_factory import get_browser_provider
from app.automation.camoufox_adapter import CamoufoxCppAdapter
from app.automation.patchright_adapter import PatchrightAdapter
from app.db.models.account import Account
from app.db.session import AsyncSessionLocal
from app.main import app
from app.services.fingerprint_generator import (
    auto_fix_hardware_fingerprint,
    generate_hardware_fingerprint,
    validate_hardware_fingerprint,
)
from app.services.sync_service import WindowSyncConfig, WindowSyncService, resolve_spintax_text


async def _start_fp_probe_server():
    html = b"""<!doctype html>
<html>
<head><meta charset="utf-8"><title>FP Probe</title></head>
<body>
<div id="box" style="width:120px;height:40px">Box</div>
<canvas id="c" width="160" height="40"></canvas>
<pre id="out"></pre>
<script>
(async () => {
  const c = document.getElementById('c');
  const ctx = c.getContext('2d');
  ctx.fillStyle = '#0ea5e9';
  ctx.fillRect(4, 4, 100, 24);
  ctx.fillStyle = '#ffffff';
  ctx.font = '14px Arial';
  ctx.fillText('AntidetectShield', 10, 22);

  const url1 = c.toDataURL();
  const url2 = c.toDataURL();

  const hwGetter = Object.getOwnPropertyDescriptor(Navigator.prototype, 'hardwareConcurrency')?.get;
  const hwToString = hwGetter ? Function.prototype.toString.call(hwGetter) : '';

  const rect = document.getElementById('box').getBoundingClientRect();
  const devs = navigator.mediaDevices ? await navigator.mediaDevices.enumerateDevices() : [];

  document.getElementById('out').textContent = JSON.stringify({
    webdriver: navigator.webdriver,
    platform: navigator.platform,
    hw: navigator.hardwareConcurrency,
    mem: navigator.deviceMemory,
    tz: Intl.DateTimeFormat().resolvedOptions().timeZone,
    ua: navigator.userAgent,
    canvasSameOnRepeat: url1 === url2,
    canvasLen: url1.length,
    canvasHead: url1.slice(0, 60) + '|' + url1.slice(-40),
    hwToString,
    rectX: rect.x,
    mediaCount: devs.length,
  });
})();
</script>
</body>
</html>"""

    async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        await reader.read(4096)
        resp = (
            b"HTTP/1.1 200 OK\r\n"
            b"Content-Type: text/html; charset=utf-8\r\n"
            + f"Content-Length: {len(html)}\r\n".encode()
            + b"Connection: close\r\n\r\n"
            + html
        )
        writer.write(resp)
        await writer.drain()
        writer.close()

    srv = await asyncio.start_server(handler, "127.0.0.1", 0)
    return srv, srv.sockets[0].getsockname()[1]


def test_fingerprint_validator_and_autofix():
    fp = generate_hardware_fingerprint(os_type="windows", seed=123456)
    res_clean = validate_hardware_fingerprint(fp, has_proxy=True, proxy_timezone=fp["timezone"])
    assert res_clean["risk_score"] == 0

    # Break coherence deliberately
    fp["platform"] = "MacIntel"
    fp["webgl"]["renderer"] = "ANGLE (Apple, ANGLE Metal Renderer: Apple M2)"
    fp["webrtc"]["block_leak"] = False
    res_bad = validate_hardware_fingerprint(fp, has_proxy=True, proxy_timezone="America/New_York")
    assert res_bad["risk_score"] >= 60
    assert res_bad["status"] == "high_risk"

    fixed = auto_fix_hardware_fingerprint(fp, proxy_geo={"ip": "45.10.20.30", "country_code": "US", "timezone": "America/New_York"})
    res_fixed = validate_hardware_fingerprint(fixed, has_proxy=True, proxy_timezone="America/New_York")
    assert res_fixed["risk_score"] == 0
    assert fixed["webrtc"]["publicIp"] == "45.10.20.30"


@pytest.mark.asyncio
async def test_real_chromium_deep_canvas_toString_and_cdp_overrides(tmp_path: Path):
    srv, port = await _start_fp_probe_server()
    url = f"http://127.0.0.1:{port}/"
    p1 = PatchrightAdapter()
    p2 = PatchrightAdapter()
    try:
        fp1 = generate_hardware_fingerprint(os_type="windows", seed=111111)
        fp1["timezone"] = "America/New_York"
        fp1["hardwareConcurrency"] = 12

        fp2 = generate_hardware_fingerprint(os_type="windows", seed=999999)
        fp2["canvasNoiseSeed"] = 0.008811

        ctx1 = await p1.launch_custom(profile_path=tmp_path / "p1", fingerprint=fp1, headless=True)
        pg1 = ctx1.pages[0] if ctx1.pages else await ctx1.new_page()
        await pg1.goto(url, wait_until="load")
        await pg1.wait_for_function("document.getElementById('out').textContent.length > 10")
        probe1 = json.loads(await pg1.text_content("#out") or "{}")

        assert probe1.get("webdriver") in (None, False)
        assert probe1["hw"] == 12
        assert probe1["tz"] == "America/New_York"
        assert probe1["canvasSameOnRepeat"] is True
        assert "[native code]" in probe1["hwToString"]
        assert probe1["mediaCount"] >= 5

        ctx2 = await p2.launch_custom(profile_path=tmp_path / "p2", fingerprint=fp2, headless=True)
        pg2 = ctx2.pages[0] if ctx2.pages else await ctx2.new_page()
        await pg2.goto(url, wait_until="load")
        await pg2.wait_for_function("document.getElementById('out').textContent.length > 10")
        probe2 = json.loads(await pg2.text_content("#out") or "{}")

        # Different canvas seeds must yield distinct canvas hashes
        assert probe1["canvasHead"] != probe2["canvasHead"]
    finally:
        await p1.close_context()
        await p2.close_context()
        srv.close()


@pytest.mark.asyncio
async def test_camoufox_cpp_adapter_real_launch_and_legacy_factory(tmp_path: Path):
    # Legacy alias stays PatchrightAdapter
    assert isinstance(get_browser_provider("CAMOUFOX"), PatchrightAdapter)
    # Explicit CAMOUFOX_CPP returns C++-patched Firefox adapter
    cpp_provider = get_browser_provider("CAMOUFOX_CPP")
    assert isinstance(cpp_provider, CamoufoxCppAdapter)

    fp = generate_hardware_fingerprint(os_type="windows", engine="CAMOUFOX_CPP", seed=222222)
    try:
        ctx = await cpp_provider.launch_custom(profile_path=tmp_path / "fox", fingerprint=fp, headless=True)
        assert ctx is not None
        cookies = await cpp_provider.get_cookies()
        assert isinstance(cookies, list)
    finally:
        await cpp_provider.close_context()


@pytest.mark.asyncio
async def test_account_fingerprint_api_and_zip_roundtrip(tmp_path: Path):
    import shutil
    import uuid
    from app.core.config import PROFILES_DIR

    created_ids = []
    acc_prof = (PROFILES_DIR / f"test_acc_fp_{uuid.uuid4().hex[:8]}").resolve()
    async with AsyncSessionLocal() as db:
        acc = Account(
            username="test_fp_zip_acc",
            batch_name="TestDeep",
            browser_engine="PATCHRIGHT",
            profile_dir_path=str(acc_prof),
            fingerprint_config_json=json.dumps(generate_hardware_fingerprint(seed=33333)),
            status="IDLE",
            cookie_status="EMPTY",
        )
        (acc_prof / "chromium" / "Default").mkdir(parents=True, exist_ok=True)
        (acc_prof / "chromium" / "Default" / "Preferences").write_text('{"ok":true}', encoding="utf-8")
        db.add(acc)
        await db.commit()
        await db.refresh(acc)
        created_ids.append(acc.id)

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r_get = await client.get(f"/api/v1/accounts/{created_ids[0]}/fingerprint")
            assert r_get.status_code == 200
            assert r_get.json()["validation"]["risk_score"] == 0

            r_rand = await client.post(f"/api/v1/accounts/{created_ids[0]}/fingerprint/randomize?os_type=macos&engine=CAMOUFOX_CPP")
            assert r_rand.status_code == 200
            assert r_rand.json()["browser_engine"] == "CAMOUFOX_CPP"
            assert r_rand.json()["fingerprint"]["os"] == "macos"

            r_fix = await client.post(f"/api/v1/accounts/{created_ids[0]}/fingerprint/autofix")
            assert r_fix.status_code == 200
            assert r_fix.json()["validation"]["risk_score"] == 0

            r_zip = await client.get(f"/api/v1/accounts/{created_ids[0]}/export-zip")
            assert r_zip.status_code == 200 and len(r_zip.content) > 100

            r_imp = await client.post(
                "/api/v1/accounts/import-zip",
                files={"file": ("backup.zip", r_zip.content, "application/zip")},
            )
            assert r_imp.status_code == 200
            imp_id = r_imp.json()["account_id"]
            created_ids.append(imp_id)
    finally:
        async with AsyncSessionLocal() as db:
            for aid in created_ids:
                row = await db.get(Account, aid)
                if row:
                    pdir = Path(row.profile_dir_path)
                    await db.delete(row)
                    if pdir.exists() and ("acc_" in pdir.name or "acc_fp" in pdir.name):
                        import shutil
                        shutil.rmtree(pdir, ignore_errors=True)
            await db.commit()
        from app.core.config import DATA_DIR
        exports_dir = DATA_DIR / "exports"
        if exports_dir.exists():
            for aid in created_ids:
                for zf in exports_dir.glob(f"profile_acc_{aid}_*.zip"):
                    zf.unlink(missing_ok=True)


def test_spintax_and_sync_config():
    for _ in range(10):
        res = resolve_spintax_text("{A|B} {1|2}")
        assert res in ("A 1", "A 2", "B 1", "B 2")
    svc = WindowSyncService()
    assert svc.status()["active"] is False
    cfg = WindowSyncConfig(master_id="s1", slave_ids=["s2"], mode="cdp_dom")
    assert cfg.mode == "cdp_dom"


def test_upgrade_fingerprint_preserve_identity_and_proxy_sync():
    from app.services.fingerprint_generator import upgrade_fingerprint_preserve_identity

    legacy_fp = {
        "os": "windows",
        "platform": "Win32",
        "debug_port": 9255,
        "canvasNoiseSeed": 0.004321,
        "audioNoiseSeed": 0.001234,
        "hardwareConcurrency": 12,
        "deviceMemory": 16,
        "screen": {"width": 1600, "height": 900},
        "webgl": {
            "vendor": "Google Inc. (NVIDIA)",
            "renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Direct3D11 vs_5_0 ps_5_0, D3D11)",
        },
        "webrtc": {"block_leak": True},
    }
    upgraded, changed = upgrade_fingerprint_preserve_identity(
        legacy_fp,
        account_id=33,
        engine="PATCHRIGHT",
        proxy_geo={"ip": "113.161.10.20", "country_code": "VN", "timezone": "Asia/Ho_Chi_Minh"},
    )
    assert changed is True
    assert upgraded["debug_port"] == 9255
    assert upgraded["canvasNoiseSeed"] == 0.004321
    assert upgraded["audioNoiseSeed"] == 0.001234
    assert "RTX 4060" in upgraded["webgl"]["renderer"]
    assert "Chrome/" in upgraded["userAgent"]
    assert upgraded["secChUa"]["platform"] == "Windows"
    assert upgraded["clientRectsNoiseSeed"] > 0
    assert len(upgraded["mediaDevices"]) == 5
    assert upgraded["webrtc"]["publicIp"] == "113.161.10.20"
    assert upgraded["timezone"] == "Asia/Ho_Chi_Minh"

    # Idempotent on second call
    upgraded2, changed2 = upgrade_fingerprint_preserve_identity(
        upgraded,
        account_id=33,
        engine="PATCHRIGHT",
        proxy_geo={"ip": "113.161.10.20", "country_code": "VN", "timezone": "Asia/Ho_Chi_Minh"},
    )
    assert changed2 is False
    assert upgraded2 == upgraded


@pytest.mark.asyncio
async def test_accounts_antidetect_sync_and_settings_policy_api(tmp_path: Path):
    from app.core.config import settings
    from app.core.security import encrypt_data
    from app.db.models.app_setting import AppSetting
    from app.db.models.proxy import Proxy
    from sqlalchemy import select

    created_acc_ids = []
    created_proxy_id = None
    orig_block_dirty = settings.PROXY_BLOCK_DIRTY_IP
    orig_max_fraud = settings.PROXY_MAX_FRAUD_SCORE
    touched_keys = ["proxy_block_dirty_ip", "proxy_max_fraud_score"]

    async with AsyncSessionLocal() as db:
        backup_settings = {
            r.key: r.value
            for r in (await db.execute(select(AppSetting).where(AppSetting.key.in_(touched_keys)))).scalars().all()
        }
        px = Proxy(
            name="Test_Sync_VN",
            protocol="HTTP",
            host="103.10.10.10",
            port=8080,
            last_checked_ip="113.161.55.66",
            country_code="VN",
            timezone="Asia/Ho_Chi_Minh",
            status="ALIVE",
        )
        db.add(px)
        await db.flush()
        created_proxy_id = px.id

        enc = encrypt_data({"cookie": "sessionid=keep_me_intact"})
        acc = Account(
            username="test_sync_preserve_acc",
            batch_name="TestSync",
            proxy_id=px.id,
            browser_engine="PATCHRIGHT",
            profile_dir_path=str((tmp_path / "sync_p").resolve()),
            fingerprint_config_json=json.dumps({"os": "windows", "canvasNoiseSeed": 0.007777}),
            credentials_encrypted=enc,
            status="IDLE",
            cookie_status="VALID",
        )
        db.add(acc)
        await db.commit()
        await db.refresh(acc)
        created_acc_ids.append(acc.id)

    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r_sync = await client.post(
                "/api/v1/accounts/antidetect-sync",
                json={"account_ids": created_acc_ids, "preserve_identity": True},
            )
            assert r_sync.status_code == 200
            d = r_sync.json()
            assert d["clean_count"] == 1
            assert d["details"][0]["webrtc_ip"] == "113.161.55.66"

            r_fx = await client.post(
                "/api/v1/accounts/antidetect-sync",
                json={"account_ids": created_acc_ids, "engine": "CAMOUFOX_CPP", "preserve_identity": True},
            )
            assert r_fx.status_code == 200
            assert r_fx.json()["details"][0]["browser_engine"] == "CAMOUFOX_CPP"

            r_set = await client.put(
                "/api/v1/settings",
                json={"proxy_block_dirty_ip": True, "proxy_max_fraud_score": 60},
            )
            assert r_set.status_code == 200
            assert settings.PROXY_MAX_FRAUD_SCORE == 60

        async with AsyncSessionLocal() as db:
            refreshed = await db.get(Account, created_acc_ids[0])
            assert refreshed is not None
            assert refreshed.cookie_status == "VALID"
            fp_saved = json.loads(refreshed.fingerprint_config_json or "{}")
            assert fp_saved["canvasNoiseSeed"] == 0.007777
            assert "Firefox/" in fp_saved["userAgent"]
    finally:
        settings.PROXY_BLOCK_DIRTY_IP = orig_block_dirty
        settings.PROXY_MAX_FRAUD_SCORE = orig_max_fraud
        async with AsyncSessionLocal() as db:
            for aid in created_acc_ids:
                row = await db.get(Account, aid)
                if row:
                    await db.delete(row)
            if created_proxy_id:
                prow = await db.get(Proxy, created_proxy_id)
                if prow:
                    await db.delete(prow)
            for k in touched_keys:
                srow = await db.get(AppSetting, k)
                if k in backup_settings:
                    if srow:
                        srow.value = backup_settings[k]
                elif srow:
                    await db.delete(srow)
            await db.commit()


@pytest.mark.asyncio
async def test_health_check_respects_dirty_proxy_kill_switch(tmp_path: Path):
    from unittest.mock import AsyncMock, patch
    from app.db.models.proxy import Proxy
    from app.services.health_check_service import AccountHealthCheckService
    from app.services.proxy_guard import ProxyKillSwitchTriggered

    created_acc_id = None
    created_proxy_id = None
    async with AsyncSessionLocal() as db:
        px = Proxy(name="Dirty_Health", protocol="HTTP", host="103.5.5.5", port=8080, status="ALIVE")
        db.add(px)
        await db.flush()
        created_proxy_id = px.id
        acc = Account(
            username="test_health_ks_acc",
            proxy_id=px.id,
            profile_dir_path=str((tmp_path / "ks_p").resolve()),
            status="IDLE",
            cookie_status="VALID",
        )
        db.add(acc)
        await db.commit()
        await db.refresh(acc)
        created_acc_id = acc.id

    try:
        with patch(
            "app.services.health_check_service.ProxyGuard.preflight_proxy_guard",
            new_callable=AsyncMock,
            side_effect=ProxyKillSwitchTriggered("[KILL SWITCH IP BẨN] Blocked in test"),
        ), patch("app.services.health_check_service.get_browser_provider") as mock_prov:
            res = await AccountHealthCheckService.check_single_account(created_acc_id, headless=True)
            assert res["status"] == "NET_ERROR"
            assert "KILL SWITCH" in res["detail"]
            mock_prov.assert_not_called()
    finally:
        async with AsyncSessionLocal() as db:
            if created_acc_id:
                row = await db.get(Account, created_acc_id)
                if row:
                    await db.delete(row)
            if created_proxy_id:
                prow = await db.get(Proxy, created_proxy_id)
                if prow:
                    await db.delete(prow)
            await db.commit()
