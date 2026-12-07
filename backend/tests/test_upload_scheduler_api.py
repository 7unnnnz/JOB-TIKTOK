from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from app.automation.flows.upload_flow import UploadFlow
from app.core.config import settings
from app.db.models.account import Account
from app.db.models.published_post import PublishedPost
from app.db.models.video import Video
from app.db.session import AsyncSessionLocal, init_sqlite_wal
from app.main import app


@pytest.mark.asyncio
async def test_upload_flow_dry_run_enforces_private_and_marks_posted(tmp_path, monkeypatch):
    await init_sqlite_wal()
    monkeypatch.setattr(settings, "DRY_RUN", True)

    day_dir = tmp_path / "1" / "SourceA" / "18-11-2026"
    day_dir.mkdir(parents=True, exist_ok=True)
    mp4_file = day_dir / "test_clip.mp4"
    txt_file = day_dir / "test_clip.txt"
    mp4_file.write_bytes(b"fake-video-content")
    txt_file.write_text("Tiêu đề clip test #xuhuong", encoding="utf-8")

    fake_proc = {"success": True, "encoder": "mock_nvenc", "original_md5": "abc", "processed_md5": "def"}

    acc = Account(
        id=9901,
        profile_dir_path=str(tmp_path / "prof"),
        cookie_status="LIVE",
        status="SETUP_DONE",
        dedicated_video_folder=str(tmp_path / "1"),
    )
    vid = Video(
        id=9901,
        account_id=9901,
        original_path=str(mp4_file),
        original_md5="abc",
        title_hint="Tiêu đề clip test",
        caption_text="Tiêu đề clip test #xuhuong",
        paired_txt_path=str(txt_file),
        source_channel="SourceA",
        clip_date="2026-11-18",
        status="RESERVED",
    )

    with patch("app.automation.flows.upload_flow.video_processor.process_video_for_upload", return_value=fake_proc):
        res = await UploadFlow.publish_video(
            account=acc,
            video=vid,
            privacy_mode="PRIVATE",
            skip_cooldown=True,
            headless=True,
        )

    assert res["success"] is True
    assert res["dry_run"] is True
    assert res["visibility"] == "PRIVATE"
    assert res["caption_used"] == "Tiêu đề clip test #xuhuong"
    # DRY_RUN=True must NOT destructively rename real files or mark video USED
    assert vid.status == "RESERVED"
    assert mp4_file.exists()
    assert txt_file.exists()
    assert not Path(res["marked_files"]["mp4_path"]).name.startswith("[POSTED]_")
    assert not Path(res["marked_files"]["txt_path"]).name.startswith("[POSTED]_")


@pytest.mark.asyncio
async def test_videos_and_scheduler_api_endpoints(tmp_path):
    await init_sqlite_wal()
    root_dir = tmp_path / "RootClips"
    d1 = root_dir / "1" / "Src1" / "18-11-2026"
    d1.mkdir(parents=True, exist_ok=True)
    (d1 / "clip_alpha.mp4").write_bytes(b"video-bytes")
    (d1 / "clip_alpha.txt").write_text("Caption Alpha #fyp", encoding="utf-8")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Tạo 1 account tạm phục vụ test API
        create_res = await client.post(
            "/api/v1/accounts",
            json={
                "batch_name": "TEST_UPLOAD_SCHED",
                "username": "test_sched_user",
                "cookie_raw": '[{"name":"sessionid","value":"abcdefghijklmnopqrstuvwxyz12345"}]',
            },
        )
        assert create_res.status_code == 200
        acc_id = create_res.json()["id"]

        try:
            # Gán thư mục cho account này
            upd = await client.put(
                f"/api/v1/videos/accounts/{acc_id}/folder",
                json={"folder_path": str(root_dir / "1")},
            )
            assert upd.status_code == 200
            qdata = upd.json()
            assert qdata["total_available"] == 1
            assert qdata["queue"][0]["caption_text"] == "Caption Alpha #fyp"

            # Lên lịch đăng thử Private
            sched_res = await client.post(
                "/api/v1/scheduler/schedule-shift",
                json={
                    "shift": "custom",
                    "start_time": "23:45",
                    "end_time": "23:55",
                    "jitter_minutes": 0,
                    "account_ids": [acc_id],
                    "privacy_mode": "PRIVATE",
                    "skip_cooldown": True,
                },
            )
            assert sched_res.status_code == 200
            sdata = sched_res.json()
            assert sdata["scheduled_count"] == 1
            assert sdata["privacy_mode"] == "PRIVATE"
            job_id = sdata["jobs"][0]["job_id"]

            # Kiểm tra status endpoint
            st_res = await client.get("/api/v1/scheduler/status")
            assert st_res.status_code == 200
            assert any(j["id"] == job_id for j in st_res.json()["jobs"])

            # Hủy job test để không chạy sót về sau
            del_res = await client.delete(f"/api/v1/scheduler/jobs/{job_id}")
            assert del_res.status_code == 200
            assert del_res.json()["status"] == "CANCELLED"
        finally:
            await client.delete(f"/api/v1/accounts/{acc_id}")
