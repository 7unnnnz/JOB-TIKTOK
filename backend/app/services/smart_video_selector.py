import difflib
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from app.core.logging import logger
from app.media.video_processor import compute_file_md5

POSTED_PREFIX = "[POSTED]_"
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm"}
GENERIC_HASHTAGS = {
    "shorts", "short", "youtubeshorts", "xuhuong", "fyp", "trending",
    "viral", "tiktok", "reels", "video", "giaitrikythu", "thuvienvideo",
}


@dataclass
class VideoCandidate:
    mp4_path: Path
    txt_path: Optional[Path]
    caption_text: str
    source_channel: str
    source_index: int
    clip_date: date
    day_folder_name: str
    match_score: float = 0.0

    @property
    def clip_date_str(self) -> str:
        return self.clip_date.strftime("%Y-%m-%d")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mp4_path": str(self.mp4_path),
            "mp4_name": self.mp4_path.name,
            "txt_path": str(self.txt_path) if self.txt_path else None,
            "txt_name": self.txt_path.name if self.txt_path else None,
            "caption_text": self.caption_text,
            "source_channel": self.source_channel,
            "source_index": self.source_index,
            "clip_date": self.clip_date_str,
            "day_folder": self.day_folder_name,
            "match_score": round(self.match_score, 3),
        }


def parse_day_folder_name(name: str) -> Optional[date]:
    """
    Parse ngày từ tên thư mục dạng:
    - '18-11-2026'
    - 'finish(+)06-11-2026'
    - '2026-11-18'
    """
    if not name:
        return None
    m_dmy = re.search(r"(\d{1,2})[-_.](\d{1,2})[-_.](\d{4})", name)
    if m_dmy:
        d, m, y = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
        try:
            return date(y, m, d)
        except ValueError:
            pass
    m_ymd = re.search(r"(\d{4})[-_.](\d{1,2})[-_.](\d{1,2})", name)
    if m_ymd:
        y, m, d = int(m_ymd.group(1)), int(m_ymd.group(2)), int(m_ymd.group(3))
        try:
            return date(y, m, d)
        except ValueError:
            pass
    return None


def normalize_mp4_name(file_path: Path | str) -> str:
    """Lấy tên file .mp4 gốc (chữ thường, đã bỏ tiền tố [POSTED]_)."""
    name = Path(file_path).name
    if name.lower().startswith(POSTED_PREFIX.lower()):
        name = name[len(POSTED_PREFIX):]
    return name.strip().lower()


def get_video_duration_sec(mp4_path: Path) -> Optional[float]:
    """Đọc thời lượng video (giây, làm tròn 1 chữ số thập phân) bằng singleton video_processor."""
    try:
        from app.media.video_processor import video_processor
        dur = float(video_processor._probe_media_info(mp4_path)[0] or 0.0)
        return round(dur, 1) if dur > 0 else None
    except Exception:
        return None


def is_mp4_signature_match(
    mp4_path: Path,
    posted_signatures: List[Dict[str, Any]],
) -> bool:
    """
    So khớp chống trùng clip trong cùng kênh theo bộ 3 của file .mp4:
    (tên file .mp4 gốc + dung lượng byte + thời lượng giây).
    Không dựa vào tên file .txt.
    """
    if not posted_signatures or not mp4_path.exists():
        return False

    try:
        file_size = mp4_path.stat().st_size
    except Exception:
        return False

    norm_name = normalize_mp4_name(mp4_path)
    # Ưu tiên lọc các bản ghi khớp dung lượng byte (nhanh); fallback theo tên + thời lượng cho bản ghi cũ thiếu size
    size_candidates = [s for s in posted_signatures if s.get("size") == file_size]
    legacy_name_candidates = [
        s for s in posted_signatures
        if s.get("size") is None and (s.get("name") or "").lower() == norm_name and s.get("duration") is not None
    ]
    candidates_to_check = size_candidates + legacy_name_candidates
    if not candidates_to_check:
        return False

    cand_duration: Optional[float] = None
    probed = False
    for sig in candidates_to_check:
        sig_name = (sig.get("name") or "").lower()
        sig_dur = sig.get("duration")

        if sig_name and sig_name == norm_name:
            if sig_dur is None:
                return True
            if not probed:
                cand_duration = get_video_duration_sec(mp4_path)
                probed = True
            if cand_duration is None or abs(float(cand_duration) - float(sig_dur)) <= 1.0:
                return True

        if sig.get("size") == file_size and sig_dur is not None and file_size > 0:
            if not probed:
                cand_duration = get_video_duration_sec(mp4_path)
                probed = True
            if cand_duration is not None and abs(float(cand_duration) - float(sig_dur)) <= 0.5:
                return True

    return False


def is_file_posted(file_path: Path) -> bool:
    name_lower = file_path.name.lower()
    if name_lower.startswith(POSTED_PREFIX.lower()):
        return True
    marker1 = file_path.with_name(file_path.name + ".posted")
    marker2 = file_path.with_suffix(".posted")
    return marker1.exists() or marker2.exists()


def strip_accents(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def normalize_for_matching(raw: str) -> Tuple[str, Set[str]]:
    """Chuẩn hóa tên file / caption tiếng Việt để so khớp tương đồng."""
    no_ext = re.sub(r"\.(mp4|mov|txt|mkv|webm)$", "", raw, flags=re.IGNORECASE)
    # Tách hashtags
    hashtags = re.findall(r"#([^\s#]+)", no_ext.lower())
    clean_text = re.sub(r"#[^\s#]+", " ", no_ext)
    clean_ascii = strip_accents(clean_text).lower()
    clean_ascii = re.sub(r"[^a-z0-9\s]", " ", clean_ascii)
    tokens = {t for t in clean_ascii.split() if len(t) >= 2}
    # Giữ hashtag đặc thù (không phải hashtag chung chung) làm tín hiệu bổ sung
    for h in hashtags:
        h_norm = strip_accents(h).lower()
        if h_norm not in GENERIC_HASHTAGS and len(h_norm) >= 3:
            tokens.add(h_norm)
    norm_str = " ".join(clean_ascii.split())
    return norm_str, tokens


def read_txt_caption(txt_path: Path) -> str:
    try:
        content = txt_path.read_text(encoding="utf-8", errors="replace").strip()
        if content:
            return content[:2000]
    except Exception as e:
        logger.warning(f"Không thể đọc file txt {txt_path}: {e}")
    return txt_path.stem[:2000]


def score_mp4_txt_pair(mp4_path: Path, txt_path: Path) -> float:
    mp4_prefix = mp4_path.stem.split("#")[0].strip().lower()
    txt_prefix = txt_path.stem.split("#")[0].strip().lower()

    mp4_str, mp4_tokens = normalize_for_matching(mp4_path.stem)
    txt_str, txt_tokens = normalize_for_matching(txt_path.stem)

    score = 0.0
    if mp4_prefix and txt_prefix:
        if mp4_prefix == txt_prefix:
            score += 2.0
        elif len(mp4_prefix) >= 8 and (mp4_prefix in txt_prefix or txt_prefix in mp4_prefix):
            score += 1.4

    if mp4_str and txt_str:
        seq_ratio = difflib.SequenceMatcher(None, mp4_str, txt_str).ratio()
        score += seq_ratio * 0.9

    if mp4_tokens and txt_tokens:
        overlap = mp4_tokens & txt_tokens
        union = mp4_tokens | txt_tokens
        jaccard = len(overlap) / len(union) if union else 0.0
        recall = len(overlap) / len(mp4_tokens)
        score += jaccard * 0.8 + recall * 0.6

    return score


def pair_mp4_and_txt_in_folder(
    day_folder: Path,
    source_channel: str,
    source_index: int,
    clip_date: date,
    posted_paths: Set[str],
) -> List[VideoCandidate]:
    """
    Ghép cặp tối ưu 1-1 giữa danh sách .mp4 chưa đăng và danh sách .txt chưa đánh dấu trong cùng thư mục ngày.
    """
    entries = sorted(day_folder.iterdir(), key=lambda p: p.name.lower())
    mp4_files = [
        f for f in entries
        if f.is_file()
        and f.suffix.lower() in VIDEO_EXTENSIONS
        and not is_file_posted(f)
        and str(f.resolve()).lower() not in posted_paths
    ]
    txt_files = [
        f for f in entries
        if f.is_file()
        and f.suffix.lower() == ".txt"
        and not is_file_posted(f)
    ]

    if not mp4_files:
        return []

    # Tính ma trận điểm và thực hiện ghép tham lam toàn cục theo điểm cao nhất
    scored_pairs: List[Tuple[float, int, int]] = []
    for mi, mp4_f in enumerate(mp4_files):
        for ti, txt_f in enumerate(txt_files):
            sc = score_mp4_txt_pair(mp4_f, txt_f)
            scored_pairs.append((sc, mi, ti))

    scored_pairs.sort(key=lambda x: (-x[0], x[1], x[2]))

    matched_mp4: Dict[int, Tuple[Path, float]] = {}
    used_txt_indices: Set[int] = set()
    for sc, mi, ti in scored_pairs:
        if mi in matched_mp4 or ti in used_txt_indices:
            continue
        matched_mp4[mi] = (txt_files[ti], sc)
        used_txt_indices.add(ti)

    candidates: List[VideoCandidate] = []
    for mi, mp4_f in enumerate(mp4_files):
        txt_f, sc = matched_mp4.get(mi, (None, 0.0))
        caption = read_txt_caption(txt_f) if txt_f else mp4_f.stem
        candidates.append(
            VideoCandidate(
                mp4_path=mp4_f,
                txt_path=txt_f,
                caption_text=caption,
                source_channel=source_channel,
                source_index=source_index,
                clip_date=clip_date,
                day_folder_name=day_folder.name,
                match_score=sc,
            )
        )
    return candidates


def scan_channel_folder(
    channel_folder: Path,
    posted_md5s: Optional[Set[str]] = None,
    posted_paths: Optional[Set[str]] = None,
    verify_md5: bool = False,
    posted_signatures: Optional[List[Dict[str, Any]]] = None,
    auto_mark_duplicates: bool = False,
) -> Dict[str, Any]:
    """
    Quét toàn bộ thư mục của 1 kênh theo thứ tự ưu tiên:
    Ngày mới nhất (giảm dần) -> Nguồn 1 -> Nguồn 2 -> ... -> Hết tất cả nguồn của ngày mới nhất mới lùi về ngày trước.
    Hỗ trợ các thư mục ngày dạng DD-MM-YYYY và finish(+)DD-MM-YYYY.
    """
    if not channel_folder.exists() or not channel_folder.is_dir():
        return {
            "exists": False,
            "sources": [],
            "total_available": 0,
            "total_posted": 0,
            "latest_date": None,
            "candidates": [],
        }

    posted_md5s = posted_md5s or set()
    posted_paths_norm = {p.lower() for p in (posted_paths or set())}

    sub_dirs = sorted([d for d in channel_folder.iterdir() if d.is_dir()], key=lambda d: d.name.lower())
    sources_found: List[str] = []
    all_candidates: List[VideoCandidate] = []
    total_posted = 0

    def _count_posted_in_dir(d: Path) -> int:
        cnt = 0
        for f in d.iterdir():
            if f.is_file() and f.suffix.lower() in VIDEO_EXTENSIONS:
                if is_file_posted(f) or str(f.resolve()).lower() in posted_paths_norm:
                    cnt += 1
        return cnt

    # Phân biệt cấu trúc:
    # A. Trong channel_folder có trực tiếp thư mục nguồn -> bên trong là thư mục ngày
    # B. Trong channel_folder là thư mục ngày luôn
    # C. Trong channel_folder có file video phẳng
    direct_day_dirs = [d for d in sub_dirs if parse_day_folder_name(d.name) is not None]
    non_day_dirs = [d for d in sub_dirs if parse_day_folder_name(d.name) is None]

    # Case A: Các thư mục nguồn (vd: ['NQT Mới Mẻ', 'shorts'])
    for s_idx, src_dir in enumerate(non_day_dirs):
        src_day_dirs = [d for d in src_dir.iterdir() if d.is_dir()]
        parsed_days = [(parse_day_folder_name(d.name), d) for d in src_day_dirs]
        valid_days = [(dt, d) for dt, d in parsed_days if dt is not None]

        if valid_days:
            sources_found.append(src_dir.name)
            for dt, day_dir in valid_days:
                total_posted += _count_posted_in_dir(day_dir)
                all_candidates.extend(
                    pair_mp4_and_txt_in_folder(day_dir, src_dir.name, s_idx, dt, posted_paths_norm)
                )
        else:
            # Kiểm tra file trực tiếp trong src_dir nếu người dùng không chia theo ngày
            has_vid = any(f.is_file() and f.suffix.lower() in VIDEO_EXTENSIONS for f in src_dir.iterdir())
            if has_vid:
                sources_found.append(src_dir.name)
                total_posted += _count_posted_in_dir(src_dir)
                fallback_dt = datetime.fromtimestamp(src_dir.stat().st_mtime).date()
                all_candidates.extend(
                    pair_mp4_and_txt_in_folder(src_dir, src_dir.name, s_idx, fallback_dt, posted_paths_norm)
                )

    # Case B: Thư mục ngày nằm trực tiếp dưới channel_folder
    if direct_day_dirs:
        base_idx = len(sources_found)
        sources_found.append(channel_folder.name)
        for dt, day_dir in [(parse_day_folder_name(d.name), d) for d in direct_day_dirs]:
            if dt:
                total_posted += _count_posted_in_dir(day_dir)
                all_candidates.extend(
                    pair_mp4_and_txt_in_folder(day_dir, channel_folder.name, base_idx, dt, posted_paths_norm)
                )

    # Case C: Video nằm thẳng trong channel_folder
    flat_videos = [f for f in channel_folder.iterdir() if f.is_file() and f.suffix.lower() in VIDEO_EXTENSIONS]
    if flat_videos:
        base_idx = len(sources_found)
        if channel_folder.name not in sources_found:
            sources_found.append(channel_folder.name)
        total_posted += _count_posted_in_dir(channel_folder)
        fallback_dt = datetime.fromtimestamp(channel_folder.stat().st_mtime).date()
        all_candidates.extend(
            pair_mp4_and_txt_in_folder(channel_folder, channel_folder.name, base_idx, fallback_dt, posted_paths_norm)
        )

    # Sắp xếp chuẩn: Ngày giảm dần (-toordinal) -> Nguồn tăng dần (source_index) -> Tên file tăng dần
    all_candidates.sort(
        key=lambda c: (-c.clip_date.toordinal(), c.source_index, c.mp4_path.name.lower())
    )

    if (verify_md5 and posted_md5s) or posted_signatures:
        filtered: List[VideoCandidate] = []
        for cand in all_candidates:
            is_dup = False
            if posted_signatures and is_mp4_signature_match(cand.mp4_path, posted_signatures):
                is_dup = True
            if not is_dup and verify_md5 and posted_md5s:
                try:
                    md5 = compute_file_md5(cand.mp4_path)
                    if md5 in posted_md5s:
                        is_dup = True
                except Exception:
                    pass
            if is_dup:
                total_posted += 1
                if auto_mark_duplicates:
                    mark_files_as_posted(cand.mp4_path, cand.txt_path)
                continue
            filtered.append(cand)
        all_candidates = filtered

    latest_date = all_candidates[0].clip_date_str if all_candidates else None

    return {
        "exists": True,
        "sources": sources_found,
        "total_available": len(all_candidates),
        "total_posted": total_posted,
        "latest_date": latest_date,
        "candidates": all_candidates,
    }


def _safe_rename_with_prefix(file_path: Path, prefix: str = POSTED_PREFIX) -> Path:
    if not file_path.exists():
        return file_path
    if file_path.name.lower().startswith(prefix.lower()):
        return file_path

    target = file_path.with_name(f"{prefix}{file_path.name}")
    # Bảo vệ giới hạn MAX_PATH (~255 ký tự) trên Windows
    max_path_len = 248
    if len(str(target)) > max_path_len:
        overflow = len(str(target)) - max_path_len
        stem = file_path.stem
        keep_len = max(12, len(stem) - overflow - 3)
        target = file_path.with_name(f"{prefix}{stem[:keep_len]}{file_path.suffix}")

    try:
        file_path.rename(target)
        return target
    except Exception as e:
        logger.warning(f"Không thể đổi tên {file_path} -> {target} ({e}), tạo file marker .posted thay thế.")
        try:
            marker = file_path.with_name(file_path.name + ".posted")
            marker.write_text(f"posted_at={datetime.utcnow().isoformat()}\n", encoding="utf-8")
        except Exception:
            pass
        return file_path


def mark_files_as_posted(mp4_path: Path, txt_path: Optional[Path] = None) -> Dict[str, Optional[str]]:
    """Đánh dấu 2 file .mp4 và .txt trên ổ cứng bằng tiền tố [POSTED]_ sau khi đăng thành công."""
    new_mp4 = _safe_rename_with_prefix(mp4_path, POSTED_PREFIX)
    new_txt = _safe_rename_with_prefix(txt_path, POSTED_PREFIX) if txt_path else None
    return {
        "mp4_path": str(new_mp4),
        "txt_path": str(new_txt) if new_txt else None,
    }


def clear_posted_markers_in_folder(channel_folder: Path) -> Dict[str, int]:
    """
    Gỡ tiền tố [POSTED]_ trên toàn bộ file .mp4/.txt và xóa file .posted trong thư mục của 1 kênh
    để kênh có thể đăng lại từ đầu (không xóa file video gốc).
    """
    if not channel_folder.exists() or not channel_folder.is_dir():
        return {"unmarked_files": 0, "removed_markers": 0}

    unmarked = 0
    removed_markers = 0
    prefix_lower = POSTED_PREFIX.lower()

    for f in list(channel_folder.rglob("*")):
        if not f.is_file():
            continue
        if f.name.lower().endswith(".posted"):
            try:
                f.unlink()
                removed_markers += 1
            except Exception:
                pass
            continue
        if f.name.lower().startswith(prefix_lower):
            new_name = f.name[len(POSTED_PREFIX):]
            if not new_name:
                continue
            target = f.with_name(new_name)
            if not target.exists():
                try:
                    f.rename(target)
                    unmarked += 1
                except Exception as e:
                    logger.warning(f"Không thể gỡ [POSTED]_ cho {f}: {e}")

    return {"unmarked_files": unmarked, "removed_markers": removed_markers}
