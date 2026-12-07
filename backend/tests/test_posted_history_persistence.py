import httpx
import pytest
from pathlib import Path
from datetime import datetime

from app.main import app
from app.db.models.account import Account
from app.db.models.published_post import PublishedPost
from app.db.models.video import Video
from app.db.session import AsyncSessionLocal, init_sqlite_wal
from app.media.video_processor import compute_file_md5
from app.services.content_service import ContentService
from app.services.smart_video_selector import scan_channel_folder


@pytest.mark.asyncio
async def test_published_post_persists_after_clear_map_and_syncs_posted_markers(tmp_path: Path):
    await init_sqlite_wal()
    acc_a_id = None
    acc_b_id = None
    try:
        folder_a = tmp_path / "chan_a" / "04-12-2026"
        folder_a.mkdir(parents=True)
        clip_bytes = b"unique_video_payload_1234567890"
        mp4_a = folder_a / "funny_cat.mp4"
        txt_a = folder_a / "funny_cat.txt"
        mp4_a.write_bytes(clip_bytes)
        txt_a.write_text("Mèo hài #shorts", encoding="utf-8")
        clip_md5 = compute_file_md5(mp4_a)
        clip_size = mp4_a.stat().st_size

        # Thư mục mới sau khi Xóa Map & Map lại (file chưa có [POSTED]_)
        folder_new = tmp_path / "chan_a_remapped" / "04-12-2026"
        folder_new.mkdir(parents=True)
        mp4_new = folder_new / "funny_cat.mp4"
        txt_new = folder_new / "funny_cat.txt"
        mp4_new.write_bytes(clip_bytes)
        txt_new.write_text("Title random AI moi #fyp", encoding="utf-8")

        async with AsyncSessionLocal() as db:
            acc_a = Account(
                username="posted_persist_a",
                profile_dir_path=str(tmp_path / "prof_a"),
                dedicated_video_folder=str((tmp_path / "chan_a").resolve()),
                cookie_status="LIVE",
                status="ACTIVE",
            )
            acc_b = Account(
                username="posted_persist_b",
                profile_dir_path=str(tmp_path / "prof_b"),
                dedicated_video_folder=str((tmp_path / "chan_a_remapped").resolve()),
                cookie_status="LIVE",
                status="ACTIVE",
            )
            db.add_all([acc_a, acc_b])
            await db.commit()
            await db.refresh(acc_a)
            await db.refresh(acc_b)
            acc_a_id, acc_b_id = acc_a.id, acc_b.id

            vid = Video(
                account_id=acc_a_id,
                original_path=str(mp4_a.resolve()),
                original_md5=clip_md5,
                file_size_bytes=clip_size,
                duration_sec=10.0,
                source_channel="chan_a",
                clip_date="2026-12-04",
                status="USED",
            )
            db.add(vid)
            await db.commit()
            await db.refresh(vid)

            post = PublishedPost(
                account_id=acc_a_id,
                video_id=vid.id,
                caption_used="Mèo hài #shorts",
                visibility="PUBLIC",
                published_at=datetime.utcnow(),
                mp4_name="funny_cat.mp4",
                original_path=str(mp4_a.resolve()),
                original_md5=clip_md5,
                file_size_bytes=clip_size,
                duration_sec=10.0,
                source_channel="chan_a",
                clip_date="2026-12-04",
            )
            db.add(post)
            await db.commit()

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Kiểm tra endpoint clear-maps?group_index=99 (không đụng map thật) & giả lập xóa map của acc_a rồi map sang thư mục mới không có [POSTED]_
            res_unmap = await client.post("/api/v1/videos/clear-maps?group_index=99")
            assert res_unmap.status_code == 200
            async with AsyncSessionLocal() as db:
                obj_a = await db.get(Account, acc_a_id)
                obj_a.dedicated_video_folder = None
                await db.commit()

            res_map = await client.put(
                f"/api/v1/videos/accounts/{acc_a_id}/folder",
                json={"folder_path": str((tmp_path / "chan_a_remapped").resolve())},
            )
            assert res_map.status_code == 200
            # Chống trùng theo PublishedPost phải tự nhận diện và bỏ qua clip trùng dù mất [POSTED]_
            assert res_map.json()["total_available"] == 0

            # 2. Đồng bộ lại [POSTED]_ từ Lịch sử lên ổ đĩa
            res_sync = await client.post(f"/api/v1/videos/sync-posted?account_id={acc_a_id}")
            assert res_sync.status_code == 200
            assert res_sync.json()["total_marked"] == 1
            assert (folder_new / "[POSTED]_funny_cat.mp4").exists()
            assert (folder_new / "[POSTED]_funny_cat.txt").exists()

            # 3. Kiểm tra Lịch sử đăng bài trả về đầy đủ chữ ký & bộ lọc
            res_hist = await client.get(f"/api/v1/publish/history?account_id={acc_a_id}&search=funny_cat")
            assert res_hist.status_code == 200
            hist_items = res_hist.json()["history"]
            assert len(hist_items) == 1
            assert hist_items[0]["mp4_name"] == "funny_cat.mp4"
            assert hist_items[0]["file_size_bytes"] == clip_size
            assert hist_items[0]["original_md5"] == clip_md5

            # 4. Kiểm tra chế độ Chống trùng chéo toàn hệ thống (global_dedupe)
            res_mode_on = await client.post("/api/v1/publish/dedupe-mode", json={"global_dedupe": True})
            assert res_mode_on.status_code == 200
            assert res_mode_on.json()["global_dedupe"] is True

            async with AsyncSessionLocal() as db:
                md5s_b, paths_b, sigs_b = await ContentService._get_account_posted_context(acc_b_id, db)
                assert clip_md5 in md5s_b
                assert any(s["name"] == "funny_cat.mp4" for s in sigs_b)

            await client.post("/api/v1/publish/dedupe-mode", json={"global_dedupe": False})

            # 5. Xóa Posted cho acc_a không bị lỗi FK constraint dù có PublishedPost
            res_clear = await client.post(f"/api/v1/videos/accounts/{acc_a_id}/clear-posted")
            assert res_clear.status_code == 200
            assert res_clear.json()["success"] is True
    finally:
        async with AsyncSessionLocal() as db:
            for aid in [acc_a_id, acc_b_id]:
                if aid is not None:
                    obj = await db.get(Account, aid)
                    if obj:
                        await db.delete(obj)
            await db.commit()
