import sys
from pathlib import Path
import httpx
import pytest

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))

from app.main import app
from app.db.session import init_sqlite_wal
from app.services.video_checker_service import (
    _parse_view_number,
    _move_video_and_txt,
    parse_custom_proxy_string,
)


def test_parse_view_number_and_proxy():
    assert _parse_view_number("1.2K") == 1200
    assert _parse_view_number("45") == 45
    assert _parse_view_number("3,5M") == 3_500_000
    assert _parse_view_number("abc") == 0

    disp, pdict = parse_custom_proxy_string("1.2.3.4:8080:myuser:supersecret")
    assert disp == "http://1.2.3.4:8080 (auth)"
    assert "supersecret" not in disp
    assert pdict["host"] == "1.2.3.4"
    assert pdict["port"] == 8080
    assert pdict["username"] == "myuser"

    with pytest.raises(ValueError):
        parse_custom_proxy_string("invalid_proxy_no_port")


def test_move_video_and_txt_classification(tmp_path: Path):
    vid = tmp_path / "clip_01.mp4"
    txt = tmp_path / "clip_01.txt"
    vid.write_bytes(b"fake_mp4")
    txt.write_text("caption #test", encoding="utf-8")

    moved_pass = Path(_move_video_and_txt(vid, tmp_path, passed=True))
    assert moved_pass.exists()
    assert moved_pass.parent.name == "_PASSED"
    assert (tmp_path / "_PASSED" / "clip_01.txt").exists()
    assert not vid.exists()

    vid2 = tmp_path / "clip_02.mp4"
    vid2.write_bytes(b"fake_mp4_2")
    moved_fail = Path(_move_video_and_txt(vid2, tmp_path, passed=False))
    assert moved_fail.exists()
    assert moved_fail.parent.name == "_FAILED"


@pytest.mark.asyncio
async def test_checker_accounts_crud_and_folder_scan(tmp_path: Path):
    await init_sqlite_wal()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Negative case: custom proxy missing
        bad_res = await client.post(
            "/api/v1/checker/accounts",
            json={"label": "Bad Proxy Clone", "proxy_mode": "CUSTOM", "custom_proxy_raw": ""},
        )
        assert bad_res.status_code == 400

        # 2. Create with DIRECT + credentials (verify secret NOT leaked in response)
        create_res = await client.post(
            "/api/v1/checker/accounts",
            json={
                "label": "Test Clone 7Y",
                "raw_account_line": "clone_tester_7y|MySecretPass123!|JBSWY3DPEHPK3PXP",
                "proxy_mode": "DIRECT",
            },
        )
        assert create_res.status_code == 200
        created = create_res.json()
        cid = created["id"]
        assert created["username"] == "clone_tester_7y"
        assert created["proxy_mode"] == "DIRECT"
        assert "MySecretPass123!" not in create_res.text
        assert "JBSWY3DPEHPK3PXP" not in create_res.text
        assert "credentials_encrypted" not in created

        # 3. List & Live Status
        list_res = await client.get("/api/v1/checker/accounts")
        assert list_res.status_code == 200
        assert any(a["id"] == cid for a in list_res.json())

        live_res = await client.get("/api/v1/checker/live-status")
        assert live_res.status_code == 200
        assert "live_states" in live_res.json()

        # 4. Scan valid folder & non-existent folder
        (tmp_path / "sample_1.mp4").write_bytes(b"0" * 1024)
        (tmp_path / "sample_1.txt").write_text("hello", encoding="utf-8")
        scan_ok = await client.post("/api/v1/checker/scan-folder", json={"folder_path": str(tmp_path)})
        assert scan_ok.status_code == 200
        scan_data = scan_ok.json()
        assert scan_data["pending_count"] == 1
        assert scan_data["files"][0]["has_txt"] is True

        scan_404 = await client.post("/api/v1/checker/scan-folder", json={"folder_path": str(tmp_path / "missing_dir")})
        assert scan_404.status_code == 404

        # 5. Cleanup created test checker account
        del_res = await client.delete(f"/api/v1/checker/accounts/{cid}")
        assert del_res.status_code == 200


def test_checker_minimal_publish_only_defaults_and_posted_prefix(tmp_path: Path):
    from app.schemas.checker import StartVideoCheckRequest
    from app.services.video_checker_service import VideoCheckerService, _mark_checker_file_posted

    req = StartVideoCheckRequest(checker_account_id=1, source_folder=str(tmp_path))
    assert req.publish_only is True
    assert req.interval_min_seconds == 60
    assert req.interval_max_seconds == 120

    vid = tmp_path / "clip_a.mp4"
    txt = tmp_path / "clip_a.txt"
    vid.write_bytes(b"video_bytes")
    txt.write_text("caption text", encoding="utf-8")

    nested_dir = tmp_path / "Nhom_Con_01"
    nested_dir.mkdir()
    nested_vid = nested_dir / "nested_clip.mp4"
    nested_vid.write_bytes(b"nested_bytes")

    scan_before = VideoCheckerService.scan_source_folder(str(tmp_path))
    assert scan_before["pending_count"] == 2
    assert scan_before["posted_count"] == 0
    assert any(f.get("subfolder") == "Nhom_Con_01" for f in scan_before["files"])

    marked = Path(_mark_checker_file_posted(vid))
    assert marked.name == "[POSTED]_clip_a.mp4"
    assert marked.exists()
    assert (tmp_path / "[POSTED]_clip_a.txt").exists()

    scan_after = VideoCheckerService.scan_source_folder(str(tmp_path))
    assert scan_after["pending_count"] == 1
    assert scan_after["posted_count"] == 1


@pytest.mark.asyncio
async def test_checker_hide_all_private_nonexistent_returns_400():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post("/api/v1/checker/accounts/999999/hide-all-private", json={"headless": False, "monitor": "secondary"})
        assert res.status_code == 400
