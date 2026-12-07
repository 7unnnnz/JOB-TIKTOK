from datetime import date
from pathlib import Path

from app.services.smart_video_selector import (
    POSTED_PREFIX,
    is_file_posted,
    mark_files_as_posted,
    parse_day_folder_name,
    scan_channel_folder,
)


def _create_day_pair(day_dir: Path, mp4_name: str, txt_name: str, txt_body: str):
    day_dir.mkdir(parents=True, exist_ok=True)
    mp4 = day_dir / mp4_name
    txt = day_dir / txt_name
    mp4.write_bytes(b"fake-mp4-data-" + mp4_name.encode("utf-8"))
    txt.write_text(txt_body, encoding="utf-8")
    return mp4, txt


def test_parse_day_folder_name_supports_standard_and_finish_prefix():
    assert parse_day_folder_name("18-11-2026") == date(2026, 11, 18)
    assert parse_day_folder_name("finish(+)06-11-2026") == date(2026, 11, 6)
    assert parse_day_folder_name("2026-11-17") == date(2026, 11, 17)
    assert parse_day_folder_name("NQT Mới Mẻ") is None


def test_scan_channel_prioritizes_latest_day_across_all_sources_before_stepping_back(tmp_path):
    channel = tmp_path / "2"
    # Nguồn 1: NQT Mới Mẻ (có ngày 18-11 và 17-11)
    _create_day_pair(
        channel / "NQT Mới Mẻ" / "18-11-2026",
        "Anh dám lườm tôi ư #shorts.mp4",
        "Cái kết bất ngờ khi dám thách thức ánh nhìn #xuhuong.txt",
        "Cái kết bất ngờ khi dám thách thức ánh nhìn #xuhuong",
    )
    _create_day_pair(
        channel / "NQT Mới Mẻ" / "17-11-2026",
        "Clip cũ ngày 17 nguon 1.mp4",
        "Tiêu đề ngày 17 nguồn 1 #fyp.txt",
        "Tiêu đề ngày 17 nguồn 1 #fyp",
    )
    # Nguồn 2: shorts (có ngày 18-11 và finish(+)16-11-2026)
    _create_day_pair(
        channel / "shorts" / "18-11-2026",
        "Công nghệ xe lai hybrid #shorts.mp4",
        "Công nghệ xe lai hybrid #shorts #xuhuong.txt",
        "Công nghệ xe lai hybrid #shorts #xuhuong",
    )
    _create_day_pair(
        channel / "shorts" / "finish(+)16-11-2026",
        "Đường ống nhiệt.mp4",
        "Bí mật đường ống nhiệt #khampha.txt",
        "Bí mật đường ống nhiệt #khampha",
    )

    info = scan_channel_folder(channel)
    cands = info["candidates"]
    assert info["total_available"] == 4
    assert info["latest_date"] == "2026-11-18"
    assert info["sources"] == ["NQT Mới Mẻ", "shorts"]

    # Thứ tự bắt buộc:
    # 1. Ngày 18-11 Nguồn 1
    # 2. Ngày 18-11 Nguồn 2
    # 3. Hết ngày 18 ở tất cả nguồn -> mới lùi sang 17-11 (Nguồn 1)
    # 4. Cuối cùng mới tới 16-11 (có finish(+))
    assert [(c.clip_date_str, c.source_channel) for c in cands] == [
        ("2026-11-18", "NQT Mới Mẻ"),
        ("2026-11-18", "shorts"),
        ("2026-11-17", "NQT Mới Mẻ"),
        ("2026-11-16", "shorts"),
    ]


def test_smart_txt_matching_pairs_similar_titles_without_cross_contamination(tmp_path):
    day_dir = tmp_path / "ch" / "src" / "18-11-2026"
    _create_day_pair(
        day_dir,
        "Màn lội ngược dòng bóng đá.mp4",
        "Màn lội ngược dòng không tưởng trong trận bóng đá #fyp.txt",
        "Caption bóng đá",
    )
    _create_day_pair(
        day_dir,
        "Kỷ lục thế giới mới.mp4",
        "Kỷ lục thế giới vừa bị phá vỡ quá bá khí #shorts.txt",
        "Caption kỷ lục",
    )

    info = scan_channel_folder(tmp_path / "ch")
    by_mp4 = {c.mp4_path.name: c.caption_text for c in info["candidates"]}
    assert by_mp4["Màn lội ngược dòng bóng đá.mp4"] == "Caption bóng đá"
    assert by_mp4["Kỷ lục thế giới mới.mp4"] == "Caption kỷ lục"


def test_mark_files_as_posted_renames_pair_and_skips_in_future_scans(tmp_path):
    day_dir = tmp_path / "ch" / "src" / "18-11-2026"
    mp4, txt = _create_day_pair(day_dir, "clip_1.mp4", "clip_1_caption.txt", "Nội dung test #fyp")

    res = mark_files_as_posted(mp4, txt)
    new_mp4 = Path(res["mp4_path"])
    new_txt = Path(res["txt_path"])

    assert new_mp4.exists() and new_mp4.name.startswith(POSTED_PREFIX)
    assert new_txt.exists() and new_txt.name.startswith(POSTED_PREFIX)
    assert is_file_posted(new_mp4)

    info_after = scan_channel_folder(tmp_path / "ch")
    assert info_after["total_available"] == 0
    assert info_after["total_posted"] == 1
