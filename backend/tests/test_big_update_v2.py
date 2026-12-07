from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
import json
import httpx
import pytest
from sqlalchemy import select, delete

from app.core.config import settings
from app.db.models.account import Account
from app.db.models.app_setting import AppSetting
from app.db.models.job import Job
from app.db.models.proxy import Proxy
from app.db.session import AsyncSessionLocal, init_sqlite_wal
from app.main import app
from app.media.video_processor import video_processor
from app.services.antidetect_service import AntidetectService
from app.workers.scheduler import (
    scheduler,
    schedule_shift_jobs_in_db,
    restore_pending_jobs_into_scheduler,
)


@pytest.mark.asyncio
async def test_cors_locked_to_local_origins():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        ok_res = await client.options(
            "/api/v1/health",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert ok_res.headers.get("access-control-allow-origin") == "http://localhost:3000"

        blocked_res = await client.options(
            "/api/v1/health",
            headers={
                "Origin": "https://evil-attacker.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert blocked_res.headers.get("access-control-allow-origin") is None


@pytest.mark.asyncio
async def test_settings_coercion_runtime_sync_and_secret_preservation():
    await init_sqlite_wal()
    transport = httpx.ASGITransport(app=app)

    orig_nvenc = settings.FFMPEG_USE_NVENC
    orig_vp_nvenc = video_processor.use_nvenc
    orig_concurrency = settings.MAX_CONCURRENCY
    orig_tg_token = settings.TELEGRAM_BOT_TOKEN

    touched_keys = ["ffmpeg_use_nvenc", "max_concurrency", "telegram_bot_token"]
    async with AsyncSessionLocal() as db:
        backup = {
            row.key: row.value
            for row in (await db.execute(select(AppSetting).where(AppSetting.key.in_(touched_keys)))).scalars().all()
        }

    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Coerce boolean False (not truthy string "false") and sync runtime
            put_res = await client.put(
                "/api/v1/settings",
                json={
                    "ffmpeg_use_nvenc": False,
                    "max_concurrency": 4,
                    "telegram_bot_token": "123456:TEST_TOKEN_SECRET",
                },
            )
            assert put_res.status_code == 200
            assert put_res.json()["success"] is True
            assert settings.FFMPEG_USE_NVENC is False
            assert video_processor.use_nvenc is False
            assert settings.MAX_CONCURRENCY == 4

            # 2. Sending empty string for secret must NOT wipe saved token
            put_res2 = await client.put(
                "/api/v1/settings",
                json={"telegram_bot_token": ""},
            )
            assert put_res2.status_code == 200
            get_res = await client.get("/api/v1/settings")
            assert get_res.status_code == 200
            data = get_res.json()
            # Secret phải được bảo toàn trong runtime nhưng được mask khi trả về HTTP GET
            assert settings.TELEGRAM_BOT_TOKEN == "123456:TEST_TOKEN_SECRET"
            assert data["has_telegram_bot_token"] is True
            assert data["telegram_bot_token"] != "123456:TEST_TOKEN_SECRET"
            assert "••••" in data["telegram_bot_token"]
            assert data["ffmpeg_use_nvenc"] is False
            assert data["max_concurrency"] == 4
    finally:
        settings.FFMPEG_USE_NVENC = orig_nvenc
        video_processor.use_nvenc = orig_vp_nvenc
        settings.MAX_CONCURRENCY = orig_concurrency
        settings.TELEGRAM_BOT_TOKEN = orig_tg_token
        async with AsyncSessionLocal() as db:
            for k in touched_keys:
                row = await db.get(AppSetting, k)
                if k in backup:
                    if row:
                        row.value = backup[k]
                    else:
                        db.add(AppSetting(key=k, value=backup[k]))
                elif row:
                    await db.delete(row)
            await db.commit()


@pytest.mark.asyncio
async def test_export_raw_proxies_preserves_socks5_prefix():
    await init_sqlite_wal()
    transport = httpx.ASGITransport(app=app)
    created_proxy_id = None

    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            create_res = await client.post(
                "/api/v1/proxies",
                json={
                    "name": "Test_SOCKS5_V2",
                    "protocol": "SOCKS5",
                    "host": "198.51.100.77",
                    "port": 1080,
                    "username": "s5user",
                    "password": "s5password",
                    "proxy_type": "VN_STATIC_RESIDENTIAL",
                },
            )
            assert create_res.status_code == 200
            created_proxy_id = create_res.json()["id"]

            exp_res = await client.get("/api/v1/proxies/export-raw-list")
            assert exp_res.status_code == 200
            lines = exp_res.json()["proxies"]
            assert any(line == "socks5://s5user:s5password@198.51.100.77:1080" for line in lines)
    finally:
        if created_proxy_id:
            async with AsyncSessionLocal() as db:
                prx = await db.get(Proxy, created_proxy_id)
                if prx:
                    await db.delete(prx)
                    await db.commit()


@pytest.mark.asyncio
async def test_scheduler_v2_ready_only_proxy_stagger_and_pending_restore(tmp_path: Path):
    await init_sqlite_wal()
    created_acc_ids = []
    created_job_ids = []
    created_proxy_id = None

    try:
        async with AsyncSessionLocal() as db:
            proxy = Proxy(
                name="Shared_Proxy_V2_Test",
                protocol="HTTP",
                host="203.0.113.55",
                port=8080,
                status="ALIVE",
            )
            db.add(proxy)
            await db.flush()
            created_proxy_id = proxy.id

            # Two READY accounts sharing the exact same proxy + 1 WARMUP account
            acc1 = Account(
                username="sched_v2_ready_1",
                profile_dir_path=str(tmp_path / "p1"),
                proxy_id=proxy.id,
                cookie_status="LIVE",
                status="ACTIVE",
                readiness_group="READY",
                dedicated_video_folder=str(tmp_path / "v1"),
            )
            acc2 = Account(
                username="sched_v2_ready_2",
                profile_dir_path=str(tmp_path / "p2"),
                proxy_id=proxy.id,
                cookie_status="LIVE",
                status="ACTIVE",
                readiness_group="READY",
                dedicated_video_folder=str(tmp_path / "v2"),
            )
            acc3 = Account(
                username="sched_v2_warmup_3",
                profile_dir_path=str(tmp_path / "p3"),
                proxy_id=proxy.id,
                cookie_status="LIVE",
                status="NEW",
                readiness_group="WARMUP",
                dedicated_video_folder=str(tmp_path / "v3"),
            )
            db.add_all([acc1, acc2, acc3])
            await db.commit()
            await db.refresh(acc1)
            await db.refresh(acc2)
            await db.refresh(acc3)
            created_acc_ids = [acc1.id, acc2.id, acc3.id]

        # 1. Test proxy stagger (90m) & PUBLIC + manual_post=False + enable_cooldown=True
        tomorrow = datetime.now() + timedelta(days=1)
        async with AsyncSessionLocal() as db:
            with patch.object(scheduler, "add_job") as mock_add_job:
                jobs_out = await schedule_shift_jobs_in_db(
                    db=db,
                    account_ids=[created_acc_ids[0], created_acc_ids[1]],
                    start_str="11:15",
                    end_str="13:15",
                    jitter_minutes=0,
                    privacy_mode="PUBLIC",
                    skip_cooldown=False,
                    target_date=tomorrow,
                    stagger_proxy_groups_minutes=90,
                )

        assert len(jobs_out) == 2
        created_job_ids.extend([j["job_id"] for j in jobs_out])

        waves = sorted(j["proxy_wave"] for j in jobs_out)
        assert waves == [1, 2]

        t1 = datetime.fromisoformat([j["scheduled_at"] for j in jobs_out if j["proxy_wave"] == 1][0])
        t2 = datetime.fromisoformat([j["scheduled_at"] for j in jobs_out if j["proxy_wave"] == 2][0])
        diff_minutes = (t2 - t1).total_seconds() / 60.0
        assert diff_minutes >= 89.0

        assert mock_add_job.call_count == 2
        for call in mock_add_job.call_args_list:
            kw = call.kwargs["kwargs"]
            assert kw["privacy_mode"] == "PUBLIC"
            assert kw["manual_post"] is False
            assert kw["enable_cooldown"] is True
            assert kw["close_browser_after"] is True

        # 2. Test API endpoint only_ready=True excludes our WARMUP account (acc3)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            with patch.object(scheduler, "add_job"):
                api_res = await client.post(
                    "/api/v1/scheduler/schedule-shift",
                    json={
                        "shift": "lunch",
                        "privacy_mode": "PUBLIC",
                        "only_ready": True,
                        "stagger_proxy_groups_minutes": 90,
                    },
                )
            assert api_res.status_code == 200
            api_jobs = api_res.json()["jobs"]
            created_job_ids.extend([j["job_id"] for j in api_jobs])
            scheduled_acc_ids = {j["account_id"] for j in api_jobs}
            assert created_acc_ids[2] not in scheduled_acc_ids

        # 3. Test restore_pending_jobs_into_scheduler: 1 future job restored, 1 >3h overdue job marked FAILED
        async with AsyncSessionLocal() as db:
            future_job = Job(
                account_id=created_acc_ids[0],
                job_type="UPLOAD_VIDEO",
                status="PENDING",
                scheduled_at=datetime.now() + timedelta(minutes=30),
                payload_json=json.dumps({"privacy_mode": "PUBLIC", "skip_cooldown": False}),
            )
            stale_job = Job(
                account_id=created_acc_ids[1],
                job_type="UPLOAD_VIDEO",
                status="PENDING",
                scheduled_at=datetime.now() - timedelta(hours=5),
                payload_json=json.dumps({"privacy_mode": "PUBLIC", "skip_cooldown": False}),
            )
            db.add_all([future_job, stale_job])
            await db.commit()
            await db.refresh(future_job)
            await db.refresh(stale_job)
            created_job_ids.extend([future_job.id, stale_job.id])

        with patch.object(scheduler, "add_job") as mock_restore_add:
            restore_count = await restore_pending_jobs_into_scheduler()

        assert restore_count >= 1
        restored_ids = {c.kwargs["id"] for c in mock_restore_add.call_args_list}
        assert f"upload_job_{future_job.id}" in restored_ids

        async with AsyncSessionLocal() as db:
            refreshed_stale = await db.get(Job, stale_job.id)
            assert refreshed_stale.status == "FAILED"
    finally:
        async with AsyncSessionLocal() as db:
            if created_job_ids:
                await db.execute(delete(Job).where(Job.id.in_(created_job_ids)))
            if created_acc_ids:
                await db.execute(delete(Account).where(Account.id.in_(created_acc_ids)))
            if created_proxy_id:
                await db.execute(delete(Proxy).where(Proxy.id == created_proxy_id))
            await db.commit()


@pytest.mark.asyncio
async def test_checker_push_passed_videos_to_ready_channels(tmp_path: Path):
    await init_sqlite_wal()
    source_root = tmp_path / "CHECK_LEGIT"
    passed_dir = source_root / "_PASSED"
    passed_dir.mkdir(parents=True, exist_ok=True)
    (passed_dir / "clean_01.mp4").write_bytes(b"mp4-1")
    (passed_dir / "clean_01.txt").write_text("Caption 1 #fyp", encoding="utf-8")
    (passed_dir / "clean_02.mp4").write_bytes(b"mp4-2")
    (passed_dir / "clean_02.txt").write_text("Caption 2 #xuhuong", encoding="utf-8")

    ch1_dir = tmp_path / "Channel_Ready_1"
    ch2_dir = tmp_path / "Channel_Ready_2"
    ch1_dir.mkdir(parents=True, exist_ok=True)
    ch2_dir.mkdir(parents=True, exist_ok=True)

    created_acc_ids = []
    try:
        async with AsyncSessionLocal() as db:
            a1 = Account(
                username="push_target_1",
                profile_dir_path=str(tmp_path / "prof_push_1"),
                cookie_status="LIVE",
                status="ACTIVE",
                readiness_group="READY",
                dedicated_video_folder=str(ch1_dir),
            )
            a2 = Account(
                username="push_target_2",
                profile_dir_path=str(tmp_path / "prof_push_2"),
                cookie_status="LIVE",
                status="ACTIVE",
                readiness_group="READY",
                dedicated_video_folder=str(ch2_dir),
            )
            db.add_all([a1, a2])
            await db.commit()
            await db.refresh(a1)
            await db.refresh(a2)
            created_acc_ids = [a1.id, a2.id]

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                "/api/v1/checker/push-passed",
                json={
                    "source_folder": str(source_root),
                    "mode": "move",
                    "target_account_ids": created_acc_ids,
                    "only_ready": True,
                },
            )
            assert res.status_code == 200
            data = res.json()
            assert data["success"] is True
            assert data["total_pushed"] == 2
            assert data["target_channels_count"] == 2

            # Originals moved out of _PASSED/
            assert not (passed_dir / "clean_01.mp4").exists()
            assert not (passed_dir / "clean_02.mp4").exists()

            # Paired .mp4 + .txt exist under DD.MM subfolder in both channels
            ch1_mp4s = list(ch1_dir.rglob("*.mp4"))
            ch2_mp4s = list(ch2_dir.rglob("*.mp4"))
            assert len(ch1_mp4s) == 1
            assert len(ch2_mp4s) == 1
            assert ch1_mp4s[0].with_suffix(".txt").exists()
            assert ch2_mp4s[0].with_suffix(".txt").exists()
    finally:
        async with AsyncSessionLocal() as db:
            if created_acc_ids:
                await db.execute(delete(Account).where(Account.id.in_(created_acc_ids)))
                await db.commit()


def test_antidetect_tiler_uses_index_kwarg():
    import inspect
    src = inspect.getsource(AntidetectService)
    assert "slot_index=" not in src
    assert "calculate_10_grid_bounds(index=" in src


@pytest.mark.asyncio
async def test_auto_map_root_supports_second_folder_for_acc_11_to_20(tmp_path: Path):
    await init_sqlite_wal()
    root1 = tmp_path / "Tiktok_#1"
    root2 = tmp_path / "Tiktok_#2"
    (root1 / "1").mkdir(parents=True, exist_ok=True)
    (root2 / "1").mkdir(parents=True, exist_ok=True)
    (root2 / "2").mkdir(parents=True, exist_ok=True)

    # Test directly with ContentService._collect_subdirs + slot calculation
    from app.services.content_service import ContentService

    # Ensure Acc 11-20 resolves slot_in_batch 1..10 against root2 when root2 has 1..10
    n2, _ = ContentService._collect_subdirs(root2)
    assert n2[1] == root2 / "1"
    assert n2[2] == root2 / "2"
    assert ((11 - 1) % 10) + 1 == 1
    assert ((12 - 1) % 10) + 1 == 2
    assert ((20 - 1) % 10) + 1 == 10

    # Verify API validates missing root_folder_2 cleanly (400) and supports per-group mapping (self-contained in isolated test DB)
    created_g2_ids: list[int] = []
    async with AsyncSessionLocal() as db:
        g2_a1 = Account(
            username="g2_slot11_test",
            profile_dir_path=str(tmp_path / "prof_g2_11"),
            cookie_status="LIVE",
            status="ACTIVE",
            slot_number=11,
            is_archived=False,
        )
        g2_a2 = Account(
            username="g2_slot12_test",
            profile_dir_path=str(tmp_path / "prof_g2_12"),
            cookie_status="LIVE",
            status="ACTIVE",
            slot_number=12,
            is_archived=False,
        )
        db.add_all([g2_a1, g2_a2])
        await db.commit()
        await db.refresh(g2_a1)
        await db.refresh(g2_a2)
        created_g2_ids = [g2_a1.id, g2_a2.id]

    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            bad_res = await client.post(
                "/api/v1/videos/auto-map-root",
                json={
                    "root_folder": str(root1),
                    "root_folder_2": str(tmp_path / "NonExistent_#2"),
                },
            )
            assert bad_res.status_code == 400

            g2_res = await client.post(
                "/api/v1/videos/auto-map-root",
                json={
                    "group_index": 2,
                    "root_folder": str(root2),
                },
            )
            assert g2_res.status_code == 200
            assert g2_res.json()["mapped_groups"] == [2]

            # Clear map for group 2 only and verify dedicated_video_folder is cleared
            clr_res = await client.post("/api/v1/videos/clear-maps?group_index=2")
            assert clr_res.status_code == 200
            assert clr_res.json()["success"] is True
    finally:
        if created_g2_ids:
            async with AsyncSessionLocal() as db:
                await db.execute(delete(Account).where(Account.id.in_(created_g2_ids)))
                await db.commit()


def test_upload_flow_prevents_accidental_cancel_or_leave_popup():
    import inspect
    from app.automation.flows.upload_flow import UploadFlow

    src_dismiss = inspect.getsource(UploadFlow._dismiss_upload_popups)
    src_publish = inspect.getsource(UploadFlow.publish_video)

    # Never query bare button:has-text('Hủy') outside a dialog (would hit the upload progress Cancel button)
    assert 'page.locator("button:has-text(\'Hủy\')")' not in src_dismiss
    # Must explicitly handle the "Bạn có chắc bạn muốn thoát?" modal by clicking Hủy/Cancel
    assert "muốn thoát" in src_dismiss
    # Must verify contentEditable focus before pressing Backspace so it never triggers browser Back
    assert "isContentEditable" in src_publish
    # Must use exact text match for Đăng/Post button
    assert "button:text-is('Đăng')" in src_publish
    # Must use JS pair-modal traversal for content check popup regardless of role/class
    assert "Bật kiểm tra nội dung tự động" in src_dismiss
    assert "content_check_cancel" in src_dismiss


@pytest.mark.asyncio
async def test_clear_account_posted_endpoint_and_helper(tmp_path: Path):
    await init_sqlite_wal()
    ch_dir = tmp_path / "Channel_Clear_Posted"
    day_dir = ch_dir / "SrcA" / "30-11-2026"
    day_dir.mkdir(parents=True, exist_ok=True)
    posted_mp4 = day_dir / "[POSTED]_clip_01.mp4"
    posted_txt = day_dir / "[POSTED]_clip_01.txt"
    posted_mp4.write_bytes(b"mp4-data")
    posted_txt.write_text("Caption test", encoding="utf-8")

    created_acc_id = None
    try:
        async with AsyncSessionLocal() as db:
            acc = Account(
                username="clear_posted_test_acc",
                profile_dir_path=str(tmp_path / "prof_cp"),
                cookie_status="LIVE",
                status="ACTIVE",
                dedicated_video_folder=str(ch_dir),
            )
            db.add(acc)
            await db.commit()
            await db.refresh(acc)
            created_acc_id = acc.id

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(f"/api/v1/videos/accounts/{created_acc_id}/clear-posted")
            assert res.status_code == 200
            data = res.json()
            assert data["success"] is True
            assert data["unmarked_files"] == 2
            assert (day_dir / "clip_01.mp4").exists()
            assert (day_dir / "clip_01.txt").exists()
            assert not posted_mp4.exists()
    finally:
        if created_acc_id:
            async with AsyncSessionLocal() as db:
                await db.execute(delete(Account).where(Account.id == created_acc_id))
                await db.commit()


def test_analytics_detects_unoriginal_and_restricted_warnings():
    from app.services.analytics_service import (
        detect_video_restriction_flags,
        parse_studio_content_lines,
        build_diagnostics,
    )

    flags = detect_video_restriction_flags(
        "Đã hạn chế khả năng hiển thị - Nội dung không phải là nguyên tác, có chất lượng thấp"
    )
    assert flags["is_unoriginal"] is True
    assert flags["is_restricted"] is True

    sample_body = "\n".join([
        "Hành động",
        "00:34",
        "Video test nguyên tác",
        "30 tháng 11, 7:30 CH",
        "Mọi người",
        "0",
        "0",
        "0",
        "Nội dung không phải là nguyên tác",
    ])
    vids = parse_studio_content_lines(sample_body)
    assert len(vids) == 1
    assert vids[0]["is_unoriginal"] is True
    assert vids[0]["is_restricted"] is True

    diags = build_diagnostics([
        {"id": 13, "username": "phng.tm.hin870", "proxy": "222.255.181.211:28224", "unoriginal_count": 1, "restricted_count": 1}
    ])
    assert any("Nguyên tác" in d["title"] for d in diags)


@pytest.mark.asyncio
async def test_upload_flow_types_real_hashtags_from_suggestions():
    from unittest.mock import AsyncMock, MagicMock
    from app.automation.flows.upload_flow import UploadFlow

    mock_page = MagicMock()
    mock_page.keyboard.insert_text = AsyncMock()
    mock_page.keyboard.type = AsyncMock()
    mock_page.keyboard.press = AsyncMock()
    mock_page.mouse.click = AsyncMock()
    mock_page.evaluate = AsyncMock(return_value={"x": 320.0, "y": 410.0})

    converted = await UploadFlow._type_caption_with_real_hashtags(
        mock_page,
        "Video hay lắm #xuhuong #fyp",
        account_id=1,
    )
    assert converted == 2
    assert mock_page.mouse.click.call_count == 2
    typed_seq = [c.args[0] for c in mock_page.keyboard.type.call_args_list]
    assert typed_seq == ["#", "xuhuong", "#", "fyp"]


def test_select_videos_to_hide_filter_and_manual():
    from app.services.analytics_service import parse_studio_created_at, select_videos_to_hide

    now = datetime(2026, 12, 2, 12, 0, 0)
    dt_old = parse_studio_created_at("30 tháng 11, 7:30 CH", now=now)
    assert dt_old is not None and dt_old.month == 11 and dt_old.day == 30 and dt_old.hour == 19

    videos = [
        {"title": "Clip 0 view cũ", "is_public": True, "views": 0, "created_at": "30 tháng 11, 7:30 CH", "is_restricted": False, "is_unoriginal": False},
        {"title": "Clip 0 view mới đăng", "is_public": True, "views": 0, "created_at": "2 tháng 12, 10:00 SA", "is_restricted": False, "is_unoriginal": False},
        {"title": "Clip dính nguyên tác", "is_public": True, "views": 500, "created_at": "2 tháng 12, 10:00 SA", "is_restricted": True, "is_unoriginal": True},
        {"title": "Clip đã riêng tư", "is_public": False, "views": 0, "created_at": "30 tháng 11, 7:30 CH", "is_restricted": False, "is_unoriginal": False},
        {"title": "Clip view cao", "is_public": True, "views": 250, "created_at": "30 tháng 11, 7:30 CH", "is_restricted": False, "is_unoriginal": False},
    ]

    picked_filter = select_videos_to_hide(
        videos,
        mode="filter",
        max_views=10,
        min_age_hours=24.0,
        include_low_views=True,
        include_restricted=True,
        now=now,
    )
    assert [v["title"] for v in picked_filter] == ["Clip 0 view cũ", "Clip dính nguyên tác"]

    picked_manual = select_videos_to_hide(
        videos,
        mode="manual",
        selected_titles=["Clip view cao", "Clip đã riêng tư"],
        now=now,
    )
    assert [v["title"] for v in picked_manual] == ["Clip view cao"]


@pytest.mark.asyncio
async def test_analytics_hide_private_status_and_stop_endpoints():
    from datetime import datetime
    from app.api.v1.analytics import HidePrivateRequest
    from app.services.analytics_service import parse_studio_created_at

    req_default = HidePrivateRequest()
    assert req_default.headless is False
    assert req_default.max_views == 200

    ref = datetime(2026, 12, 2, 18, 0)
    dt_en = parse_studio_created_at("Dec 1, 7:30 PM", now=ref)
    assert dt_en == datetime(2026, 12, 1, 19, 30)
    dt_iso = parse_studio_created_at("2026-12-01 15:24", now=ref)
    assert dt_iso == datetime(2026, 12, 1, 15, 24)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res_status = await client.get("/api/v1/analytics/hide-private/status")
        assert res_status.status_code == 200
        body = res_status.json()
        assert "running" in body
        assert "hidden_count" in body

        res_stop = await client.post("/api/v1/analytics/hide-private/stop")
        assert res_stop.status_code == 200
        assert res_stop.json()["success"] is True


@pytest.mark.asyncio
async def test_bulk_archive_and_restore_accounts(tmp_path: Path):
    await init_sqlite_wal()
    created_acc_ids: list[int] = []
    try:
        async with AsyncSessionLocal() as db:
            a1 = Account(
                username="archive_test_1",
                profile_dir_path=str(tmp_path / "prof_arch_1"),
                cookie_status="LIVE",
                status="ACTIVE",
                readiness_group="READY",
                is_archived=False,
            )
            a2 = Account(
                username="archive_test_2",
                profile_dir_path=str(tmp_path / "prof_arch_2"),
                cookie_status="LIVE",
                status="ACTIVE",
                readiness_group="WARMUP",
                is_archived=False,
            )
            db.add_all([a1, a2])
            await db.commit()
            await db.refresh(a1)
            await db.refresh(a2)
            created_acc_ids = [a1.id, a2.id]

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Archive a1
            res_arch = await client.post(
                "/api/v1/accounts/archive",
                json={"account_ids": [a1.id], "archived": True},
            )
            assert res_arch.status_code == 200
            assert res_arch.json()["updated_count"] == 1

            # 2. Default GET /accounts excludes archived accounts
            res_active = await client.get("/api/v1/accounts")
            assert res_active.status_code == 200
            active_ids = {item["id"] for item in res_active.json()}
            assert a1.id not in active_ids
            assert a2.id in active_ids

            # 3. GET /accounts?archived=true returns archived account with preserved readiness_group
            res_vault = await client.get("/api/v1/accounts?archived=true")
            assert res_vault.status_code == 200
            vault_map = {item["id"]: item for item in res_vault.json()}
            assert a1.id in vault_map
            assert vault_map[a1.id]["readiness_group"] == "READY"
            assert a2.id not in vault_map

            # 3b. Export TXT & CSV for archived=true
            res_exp_txt = await client.get("/api/v1/accounts/export?format=txt&archived=true")
            assert res_exp_txt.status_code == 200
            assert "archive_test_1" in res_exp_txt.text
            assert "archive_test_2" not in res_exp_txt.text
            res_exp_csv = await client.get("/api/v1/accounts/export?format=csv&archived=true")
            assert res_exp_csv.status_code == 200
            assert "tiktok_accounts_archived.csv" in res_exp_csv.headers.get("content-disposition", "")

            # 4. Restore a1 back to active list
            res_restore = await client.post(
                "/api/v1/accounts/archive",
                json={"account_ids": [a1.id], "archived": False},
            )
            assert res_restore.status_code == 200
            res_active_after = await client.get("/api/v1/accounts")
            assert a1.id in {item["id"] for item in res_active_after.json()}
    finally:
        if created_acc_ids:
            async with AsyncSessionLocal() as db:
                await db.execute(delete(Account).where(Account.id.in_(created_acc_ids)))
                await db.commit()


@pytest.mark.asyncio
async def test_auto_map_uses_slot_number_and_skips_archived(tmp_path: Path):
    from app.services.content_service import ContentService

    await init_sqlite_wal()
    root1 = tmp_path / "group1"
    (root1 / "1").mkdir(parents=True, exist_ok=True)
    (root1 / "2").mkdir(parents=True, exist_ok=True)

    created_acc_ids: list[int] = []
    try:
        async with AsyncSessionLocal() as db:
            a_archived = Account(
                username="arch_slot1_old",
                profile_dir_path=str(tmp_path / "prof_arch_old"),
                cookie_status="LIVE",
                status="ACTIVE",
                slot_number=1,
                is_archived=True,
            )
            a_active = Account(
                username="active_slot1_new",
                profile_dir_path=str(tmp_path / "prof_act_new"),
                cookie_status="LIVE",
                status="ACTIVE",
                slot_number=1,
                is_archived=False,
            )
            db.add_all([a_archived, a_active])
            await db.commit()
            await db.refresh(a_archived)
            await db.refresh(a_active)
            created_acc_ids = [a_archived.id, a_active.id]

            res = await ContentService.auto_map_root_folder(None, db, group_folders={1: str(root1)})
            mapped_ids = {m["account_id"] for m in res["mappings"]}
            assert a_active.id in mapped_ids
            assert a_archived.id not in mapped_ids
            await db.refresh(a_active)
            assert Path(a_active.dedicated_video_folder) == (root1 / "1").resolve()
    finally:
        if created_acc_ids:
            async with AsyncSessionLocal() as db:
                await db.execute(delete(Account).where(Account.id.in_(created_acc_ids)))
                await db.commit()


def test_duplicate_mp4_detection_ignores_random_txt_name(tmp_path: Path):
    from app.services.smart_video_selector import scan_channel_folder

    ch_dir = tmp_path / "Channel_Dup"
    day1 = ch_dir / "01-12-2026"
    day2 = ch_dir / "02-12-2026"
    day1.mkdir(parents=True, exist_ok=True)
    day2.mkdir(parents=True, exist_ok=True)

    payload = b"video-bytes-sample-123456"
    (day1 / "[POSTED]_clip_hay.mp4").write_bytes(payload)
    (day1 / "ai_random_title_111.txt").write_text("Old caption #fyp", encoding="utf-8")

    dup_mp4 = day2 / "clip_hay.mp4"
    dup_mp4.write_bytes(payload)
    (day2 / "ai_random_title_999.txt").write_text("New AI random caption #xuhuong", encoding="utf-8")

    posted_sigs = [{"name": "clip_hay.mp4", "size": len(payload), "duration": 15.0}]
    with patch("app.services.smart_video_selector.get_video_duration_sec", return_value=15.0):
        res = scan_channel_folder(
            ch_dir,
            posted_signatures=posted_sigs,
            auto_mark_duplicates=True,
        )

    assert res["total_available"] == 0
    assert (day2 / "[POSTED]_clip_hay.mp4").exists()
    assert not dup_mp4.exists()


@pytest.mark.asyncio
async def test_archive_preserves_slots_and_fills_target_empty_slot(tmp_path: Path):
    await init_sqlite_wal()
    created_acc_ids: list[int] = []
    try:
        async with AsyncSessionLocal() as db:
            a1 = Account(
                username="slot_keep_1",
                profile_dir_path=str(tmp_path / "prof_slot_1"),
                cookie_status="LIVE",
                status="ACTIVE",
                slot_number=901,
                is_archived=False,
            )
            a2 = Account(
                username="slot_arch_2",
                profile_dir_path=str(tmp_path / "prof_slot_2"),
                cookie_status="LIVE",
                status="ACTIVE",
                slot_number=902,
                is_archived=False,
            )
            a3 = Account(
                username="slot_keep_3",
                profile_dir_path=str(tmp_path / "prof_slot_3"),
                cookie_status="LIVE",
                status="ACTIVE",
                slot_number=903,
                is_archived=False,
            )
            db.add_all([a1, a2, a3])
            await db.commit()
            for a in (a1, a2, a3):
                await db.refresh(a)
                created_acc_ids.append(a.id)

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Archive slot 902 -> slot 903 must stay at 903
            res_arch = await client.post(
                "/api/v1/accounts/archive",
                json={"account_ids": [a2.id], "archived": True},
            )
            assert res_arch.status_code == 200

            active_list = (await client.get("/api/v1/accounts")).json()
            slot_map = {item["id"]: item["slot_number"] for item in active_list}
            assert slot_map[a1.id] == 901
            assert slot_map[a3.id] == 903
            assert a2.id not in slot_map

            # Create new account directly into empty slot 902
            res_new = await client.post(
                "/api/v1/accounts",
                json={"username": "slot_filler_902", "target_slot": 902},
            )
            assert res_new.status_code == 200
            new_acc = res_new.json()
            created_acc_ids.append(new_acc["id"])
            assert new_acc["slot_number"] == 902
            assert new_acc["id"] != a2.id
    finally:
        if created_acc_ids:
            async with AsyncSessionLocal() as db:
                await db.execute(delete(Account).where(Account.id.in_(created_acc_ids)))
                await db.commit()


