import asyncio
from pathlib import Path
from typing import Any, Dict, List, Optional, Set
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import logger
from app.db.models.account import Account
from app.db.models.app_setting import AppSetting
from app.db.models.published_post import PublishedPost
from app.db.models.video import Video
from app.media.video_processor import compute_file_md5
from app.services.smart_video_selector import (
    VideoCandidate,
    get_video_duration_sec,
    normalize_mp4_name,
    scan_channel_folder,
)


class ContentService:

    @staticmethod
    async def _get_account_posted_sets(
        account_id: int, db: AsyncSession
    ) -> tuple[Set[str], Set[str]]:
        """Lấy tập MD5 và original_path các video đã USED hoặc RESERVED của tài khoản."""
        md5s, paths, _ = await ContentService._get_account_posted_context(account_id, db)
        return md5s, paths

    @staticmethod
    async def is_global_dedupe_enabled(db: AsyncSession) -> bool:
        setting = await db.get(AppSetting, "global_clip_dedupe")
        if not setting or not setting.value:
            return False
        return str(setting.value).strip().lower() in ("1", "true", "yes", "on")

    @staticmethod
    async def _get_account_posted_context(
        account_id: int,
        db: AsyncSession,
        global_dedupe: Optional[bool] = None,
    ) -> tuple[Set[str], Set[str], List[Dict[str, Any]]]:
        """
        Lấy tập MD5, original_path và bộ chữ ký .mp4 (tên gốc + dung lượng + thời lượng)
        từ CẢ bảng Video (USED/RESERVED) lẫn PublishedPost (lịch sử vĩnh viễn).
        """
        use_global = await ContentService.is_global_dedupe_enabled(db) if global_dedupe is None else global_dedupe

        v_stmt = select(
            Video.original_md5,
            Video.original_path,
            Video.file_size_bytes,
            Video.duration_sec,
        ).where(Video.status.in_(["USED", "RESERVED"]))
        if not use_global:
            v_stmt = v_stmt.where(Video.account_id == account_id)

        p_stmt = select(
            PublishedPost.original_md5,
            PublishedPost.original_path,
            PublishedPost.file_size_bytes,
            PublishedPost.duration_sec,
            PublishedPost.mp4_name,
        )
        if not use_global:
            p_stmt = p_stmt.where(PublishedPost.account_id == account_id)

        v_res = await db.execute(v_stmt)
        p_res = await db.execute(p_stmt)

        md5s: Set[str] = set()
        paths: Set[str] = set()
        signatures: List[Dict[str, Any]] = []
        seen_sigs: Set[tuple] = set()

        def _add_sig(md5_val, path_val, size_val, dur_val, explicit_name=None):
            if md5_val:
                md5s.add(md5_val)
            norm_name = (explicit_name or "").strip().lower()
            if path_val:
                p_obj = Path(path_val)
                paths.add(str(p_obj.resolve()).lower())
                if not norm_name:
                    norm_name = normalize_mp4_name(p_obj)
                if size_val is None and p_obj.exists():
                    try:
                        size_val = p_obj.stat().st_size
                    except Exception:
                        size_val = None
            if norm_name or size_val is not None or dur_val is not None:
                sig_key = (norm_name, size_val, dur_val)
                if sig_key not in seen_sigs:
                    seen_sigs.add(sig_key)
                    signatures.append({
                        "name": norm_name,
                        "size": size_val,
                        "duration": dur_val,
                    })

        for md5_val, path_val, size_val, dur_val in v_res.all():
            _add_sig(md5_val, path_val, size_val, dur_val)
        for md5_val, path_val, size_val, dur_val, mp4_name in p_res.all():
            _add_sig(md5_val, path_val, size_val, dur_val, explicit_name=mp4_name)

        return md5s, paths, signatures

    @staticmethod
    async def sync_posted_markers_for_account(account: Account, db: AsyncSession) -> Dict[str, Any]:
        """Quét thư mục hiện tại của kênh và tự động đổi tên [POSTED]_ cho các clip trùng với Lịch sử đã đăng."""
        if not account.dedicated_video_folder:
            return {"account_id": account.id, "marked_count": 0, "total_posted": 0}
        folder = Path(account.dedicated_video_folder)
        if not folder.exists() or not folder.is_dir():
            return {"account_id": account.id, "marked_count": 0, "total_posted": 0}

        posted_md5s, posted_paths, posted_sigs = await ContentService._get_account_posted_context(account.id, db)
        before_info = await asyncio.to_thread(
            scan_channel_folder,
            folder,
            posted_md5s=set(),
            posted_paths=set(),
            verify_md5=False,
            posted_signatures=[],
            auto_mark_duplicates=False,
        )
        after_info = await asyncio.to_thread(
            scan_channel_folder,
            folder,
            posted_md5s=posted_md5s,
            posted_paths=posted_paths,
            verify_md5=True,
            posted_signatures=posted_sigs,
            auto_mark_duplicates=True,
        )
        marked_count = max(0, before_info["total_available"] - after_info["total_available"])
        return {
            "account_id": account.id,
            "marked_count": marked_count,
            "total_available": after_info["total_available"],
            "total_posted": after_info["total_posted"],
        }

    @staticmethod
    def _collect_subdirs(root_path: Path) -> tuple[Dict[int, Path], List[Path]]:
        numbered_dirs: Dict[int, Path] = {}
        other_dirs: List[Path] = []
        for d in sorted(root_path.iterdir(), key=lambda x: x.name.lower()):
            if not d.is_dir():
                continue
            if d.name.isdigit():
                numbered_dirs[int(d.name)] = d
            else:
                other_dirs.append(d)
        return numbered_dirs, other_dirs

    @staticmethod
    async def auto_map_root_folder(
        root_folder: Optional[str],
        db: AsyncSession,
        root_folder_2: Optional[str] = None,
        group_index: Optional[int] = None,
        group_folders: Optional[Dict[int, str]] = None,
    ) -> Dict[str, Any]:
        """
        Tự động ánh xạ các thư mục con trong thư mục gốc vào danh sách tài khoản theo từng nhóm 10 acc:
        - Hỗ trợ map riêng 1 nhóm (`group_index` + `root_folder`),
        - Hoặc map nhiều nhóm tùy chọn (`group_folders={1: path1, 2: path2, ...}`),
        - Hoặc tương thích ngược `root_folder` (+ `root_folder_2`).
        """
        resolved_group_paths: Dict[int, Path] = {}
        if group_folders:
            for g_idx, g_path_str in group_folders.items():
                if g_path_str and g_path_str.strip():
                    gp = Path(g_path_str.strip())
                    if not gp.exists() or not gp.is_dir():
                        raise ValueError(f"Thư mục gốc Nhóm {g_idx} không tồn tại hoặc không hợp lệ: {g_path_str}")
                    resolved_group_paths[int(g_idx)] = gp
        elif group_index is not None:
            if not root_folder or not root_folder.strip():
                raise ValueError(f"Vui lòng nhập đường dẫn thư mục gốc cho Nhóm {group_index}!")
            gp = Path(root_folder.strip())
            if not gp.exists() or not gp.is_dir():
                raise ValueError(f"Thư mục gốc Nhóm {group_index} không tồn tại hoặc không hợp lệ: {root_folder}")
            resolved_group_paths[int(group_index)] = gp
        else:
            if not root_folder or not root_folder.strip():
                raise ValueError("Vui lòng nhập đường dẫn thư mục gốc!")
            gp1 = Path(root_folder.strip())
            if not gp1.exists() or not gp1.is_dir():
                raise ValueError(f"Thư mục gốc #1 không tồn tại hoặc không hợp lệ: {root_folder}")
            resolved_group_paths[1] = gp1
            if root_folder_2 and root_folder_2.strip():
                gp2 = Path(root_folder_2.strip())
                if not gp2.exists() or not gp2.is_dir():
                    raise ValueError(f"Thư mục gốc #2 (Acc 11-20) không tồn tại hoặc không hợp lệ: {root_folder_2}")
                resolved_group_paths[2] = gp2

        if not resolved_group_paths:
            raise ValueError("Chưa có thư mục gốc nào được chọn để map!")

        accs_res = await db.execute(select(Account).order_by(Account.id.asc()))
        accounts = [a for a in accs_res.scalars().all() if not getattr(a, "is_archived", False)]
        if not accounts:
            raise ValueError("Hệ thống chưa có tài khoản nào để gán thư mục!")

        group_subdirs = {
            g_idx: ContentService._collect_subdirs(g_path)
            for g_idx, g_path in resolved_group_paths.items()
        }

        mappings = []
        for acc in accounts:
            slot = int(acc.slot_number or acc.id)
            acc_group = ((slot - 1) // 10) + 1
            if acc_group not in group_subdirs:
                continue

            slot_in_batch = ((slot - 1) % 10) + 1
            numbered_dirs, other_dirs = group_subdirs[acc_group]
            target_dir = (
                numbered_dirs.get(slot)
                or numbered_dirs.get(slot_in_batch)
                or (other_dirs[slot_in_batch - 1] if (slot_in_batch - 1) < len(other_dirs) else None)
            )

            if target_dir:
                acc.dedicated_video_folder = str(target_dir.resolve())
                posted_md5s, posted_paths, posted_sigs = await ContentService._get_account_posted_context(acc.id, db)
                scan_info = await asyncio.to_thread(
                    scan_channel_folder,
                    target_dir,
                    posted_md5s=posted_md5s,
                    posted_paths=posted_paths,
                    verify_md5=True,
                    posted_signatures=posted_sigs,
                    auto_mark_duplicates=True,
                )
                mappings.append({
                    "account_id": acc.id,
                    "group_index": acc_group,
                    "username": acc.username,
                    "folder": str(target_dir.resolve()),
                    "sources": scan_info["sources"],
                    "latest_date": scan_info["latest_date"],
                    "available_count": scan_info["total_available"],
                    "posted_count": scan_info["total_posted"],
                })

        await db.commit()
        logger.info(f"Auto-map thành công {len(mappings)} kênh cho các nhóm {sorted(resolved_group_paths.keys())}.")
        return {
            "success": True,
            "root_folder": str(resolved_group_paths[1].resolve()) if 1 in resolved_group_paths else (str(next(iter(resolved_group_paths.values())).resolve())),
            "root_folder_2": str(resolved_group_paths[2].resolve()) if 2 in resolved_group_paths else None,
            "mapped_groups": sorted(resolved_group_paths.keys()),
            "mapped_count": len(mappings),
            "mappings": mappings,
        }

    @staticmethod
    async def get_channel_queue_preview(account: Account, db: AsyncSession, limit: int = 25) -> Dict[str, Any]:
        """Trả về hàng đợi clip sắp đăng theo đúng thứ tự Ngày mới nhất -> Nguồn 1, 2..."""
        if not account.dedicated_video_folder:
            return {
                "account_id": account.id,
                "folder": None,
                "exists": False,
                "sources": [],
                "latest_date": None,
                "total_available": 0,
                "total_posted": 0,
                "queue": [],
            }

        folder = Path(account.dedicated_video_folder)
        posted_md5s, posted_paths, posted_sigs = await ContentService._get_account_posted_context(account.id, db)
        info = scan_channel_folder(
            folder,
            posted_md5s=posted_md5s,
            posted_paths=posted_paths,
            posted_signatures=posted_sigs,
        )

        queue_items = [c.to_dict() for c in info["candidates"][:limit]]
        return {
            "account_id": account.id,
            "username": account.username,
            "folder": str(folder),
            "exists": info["exists"],
            "sources": info["sources"],
            "latest_date": info["latest_date"],
            "total_available": info["total_available"],
            "total_posted": info["total_posted"],
            "queue": queue_items,
        }

    @staticmethod
    async def scan_account_video_folder(account: Account, db: AsyncSession) -> Dict[str, Any]:
        """
        Quét thư mục kênh (hỗ trợ cả cây 4 tầng nhiều nguồn/nhiều ngày và phẳng),
        đồng bộ vào bảng videos theo thứ tự ưu tiên Ngày mới nhất -> Nguồn.
        """
        if not account.dedicated_video_folder:
            return {"scanned": 0, "added": 0, "message": "Chưa gán thư mục video riêng cho tài khoản"}

        folder = Path(account.dedicated_video_folder)
        if not folder.exists() or not folder.is_dir():
            return {"scanned": 0, "added": 0, "message": f"Thư mục không tồn tại: {folder}"}

        posted_md5s, posted_paths, posted_sigs = await ContentService._get_account_posted_context(account.id, db)
        scan_info = scan_channel_folder(
            folder,
            posted_md5s=posted_md5s,
            posted_paths=posted_paths,
            verify_md5=True,
            posted_signatures=posted_sigs,
        )
        candidates: List[VideoCandidate] = scan_info["candidates"]
        added_count = 0

        existing_paths_res = await db.execute(
            select(Video.original_path).where(Video.account_id == account.id)
        )
        existing_paths = {str(Path(r[0]).resolve()).lower() for r in existing_paths_res.all() if r[0]}

        for cand in candidates:
            resolved_mp4 = str(cand.mp4_path.resolve())
            if resolved_mp4.lower() in existing_paths:
                continue

            file_md5 = compute_file_md5(cand.mp4_path)
            existing_md5 = await db.execute(
                select(Video).where(
                    and_(Video.account_id == account.id, Video.original_md5 == file_md5)
                )
            )
            if existing_md5.scalar_one_or_none():
                continue

            video = Video(
                account_id=account.id,
                niche_id=account.niche_id,
                original_path=resolved_mp4,
                original_md5=file_md5,
                title_hint=cand.caption_text[:250],
                caption_text=cand.caption_text,
                paired_txt_path=str(cand.txt_path.resolve()) if cand.txt_path else None,
                source_channel=cand.source_channel,
                clip_date=cand.clip_date_str,
                status="AVAILABLE",
            )
            db.add(video)
            added_count += 1

        await db.commit()
        logger.info(
            f"Đã quét thư mục acc #{account.id}: còn {len(candidates)} clip khả dụng "
            f"(đã đăng {scan_info['total_posted']}), thêm mới {added_count} record DB."
        )
        return {
            "scanned": len(candidates),
            "added": added_count,
            "sources": scan_info["sources"],
            "latest_date": scan_info["latest_date"],
            "total_posted": scan_info["total_posted"],
        }

    @staticmethod
    async def get_next_available_video(account: Account, db: AsyncSession) -> Optional[Video]:
        """
        Chọn clip tiếp theo cho tài khoản theo thứ tự:
        1. Quét trực tiếp dedicated_video_folder bằng SmartVideoSelector
           (ưu tiên Ngày mới nhất giảm dần -> Nguồn 1 -> Nguồn 2...),
           bỏ qua clip đã [POSTED]_ hoặc đã USED/RESERVED trong DB.
        2. Fallback về các video AVAILABLE trong DB nếu không có folder.
        Đánh dấu status = RESERVED ngay trước khi upload.
        """
        video: Optional[Video] = None

        if account.dedicated_video_folder:
            folder = Path(account.dedicated_video_folder)
            if folder.exists() and folder.is_dir():
                posted_md5s, posted_paths, posted_sigs = await ContentService._get_account_posted_context(account.id, db)
                scan_info = await asyncio.to_thread(
                    scan_channel_folder,
                    folder,
                    posted_md5s=posted_md5s,
                    posted_paths=posted_paths,
                    verify_md5=True,
                    posted_signatures=posted_sigs,
                    auto_mark_duplicates=True,
                )
                candidates: List[VideoCandidate] = scan_info["candidates"]
                if candidates:
                    top = candidates[0]
                    resolved_mp4 = str(top.mp4_path.resolve())
                    try:
                        mp4_size = top.mp4_path.stat().st_size
                    except Exception:
                        mp4_size = None
                    mp4_dur = await asyncio.to_thread(get_video_duration_sec, top.mp4_path)
                    # Kiểm tra xem record đã tồn tại ở trạng thái AVAILABLE chưa
                    exist_res = await db.execute(
                        select(Video).where(
                            and_(Video.account_id == account.id, Video.original_path == resolved_mp4)
                        ).limit(1)
                    )
                    video = exist_res.scalar_one_or_none()
                    if not video:
                        file_md5 = await asyncio.to_thread(compute_file_md5, top.mp4_path)
                        video = Video(
                            account_id=account.id,
                            niche_id=account.niche_id,
                            original_path=resolved_mp4,
                            original_md5=file_md5,
                            file_size_bytes=mp4_size,
                            duration_sec=mp4_dur,
                            title_hint=top.caption_text[:250],
                            caption_text=top.caption_text,
                            paired_txt_path=str(top.txt_path.resolve()) if top.txt_path else None,
                            source_channel=top.source_channel,
                            clip_date=top.clip_date_str,
                            status="AVAILABLE",
                        )
                        db.add(video)
                        await db.flush()
                    else:
                        # Luôn làm mới caption từ file .txt hiện tại & cập nhật size/duration
                        video.file_size_bytes = mp4_size or video.file_size_bytes
                        video.duration_sec = mp4_dur or video.duration_sec
                        video.caption_text = top.caption_text
                        video.title_hint = top.caption_text[:250]
                        video.paired_txt_path = str(top.txt_path.resolve()) if top.txt_path else None
                        video.source_channel = top.source_channel
                        video.clip_date = top.clip_date_str

        # Fallback: lấy AVAILABLE trong DB nếu chưa tìm thấy từ folder
        if not video:
            stmt = select(Video).where(
                and_(Video.account_id == account.id, Video.status == "AVAILABLE")
            ).order_by(Video.clip_date.desc(), Video.id.asc()).limit(1)
            res = await db.execute(stmt)
            video = res.scalar_one_or_none()

        if not video and account.niche_id:
            niche_stmt = select(Video).where(
                and_(Video.niche_id == account.niche_id, Video.account_id.is_(None), Video.status == "AVAILABLE")
            ).order_by(Video.id.asc()).limit(1)
            res = await db.execute(niche_stmt)
            video = res.scalar_one_or_none()

        if video:
            video.status = "RESERVED"
            video.used_by_account_id = account.id
            await db.commit()
            await db.refresh(video)

        return video

    @staticmethod
    async def check_inventory_levels(account: Account, db: AsyncSession) -> Dict[str, Any]:
        """Kiểm tra tồn kho clip khả dụng trên đĩa + DB của kênh."""
        if account.dedicated_video_folder and Path(account.dedicated_video_folder).exists():
            posted_md5s, posted_paths = await ContentService._get_account_posted_sets(account.id, db)
            info = scan_channel_folder(Path(account.dedicated_video_folder), posted_md5s=posted_md5s, posted_paths=posted_paths)
            available = info["total_available"]
        else:
            stmt = select(Video).where(
                and_(Video.account_id == account.id, Video.status == "AVAILABLE")
            )
            res = await db.execute(stmt)
            available = len(res.scalars().all())

        is_low = available < 6
        return {
            "account_id": account.id,
            "available_videos": available,
            "is_low_inventory": is_low,
            "message": f"Cảnh báo: Kho video của acc #{account.id} chỉ còn {available} clip (< 6 clip)!" if is_low else f"Kho video sẵn sàng ({available} clip).",
        }
