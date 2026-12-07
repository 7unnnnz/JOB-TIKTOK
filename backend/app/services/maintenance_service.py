from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Set

from app.core.config import DATA_DIR, LOGS_DIR, PROFILES_DIR, SCREENSHOTS_DIR
from app.core.logging import logger

# Chỉ dọn các thư mục cache vô hại của Chromium — TUYỆT ĐỐI giữ nguyên Cookies, Network, Local Storage, IndexedDB, Preferences, Login Data
SAFE_BROWSER_CACHE_DIRS: Set[str] = {
    "Cache",
    "Code Cache",
    "GPUCache",
    "DawnGraphiteCache",
    "DawnWebGPUCache",
    "GrShaderCache",
    "ShaderCache",
    "Crashpad",
    "BrowserMetrics",
    "component_crx_cache",
    "extensions_crx_cache",
    "Service Worker",
}

_MAX_BACKUP_RESTORE_BYTES = 100 * 1024 * 1024  # 100 MB


def _dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def _reclaimable_profile_cache_bytes(root_dir: Path) -> int:
    if not root_dir.exists():
        return 0
    total = 0
    for root_str, dirs, _ in os.walk(root_dir):
        matched = [d for d in dirs if d in SAFE_BROWSER_CACHE_DIRS]
        for d in matched:
            total += _dir_size_bytes(Path(root_str) / d)
        dirs[:] = [d for d in dirs if d not in SAFE_BROWSER_CACHE_DIRS]
    return total


def _get_open_profile_dirs() -> Set[Path]:
    """Return resolved profile roots currently open in active manual/checker browsers so cleanup never touches them."""
    opened: Set[Path] = set()
    try:
        from app.services.session_service import ACTIVE_MANUAL_SESSIONS
        for sess in ACTIVE_MANUAL_SESSIONS.values():
            p = sess.get("profile_dir")
            if p:
                opened.add(Path(p).resolve())
    except Exception:
        pass
    try:
        from app.services.antidetect_service import ACTIVE_ANTIDETECT_SESSIONS
        for sess in ACTIVE_ANTIDETECT_SESSIONS.values():
            p = sess.get("profile_dir")
            if p:
                opened.add(Path(p).resolve())
    except Exception:
        pass
    return opened


def get_storage_report() -> Dict[str, Any]:
    """Return breakdown of disk usage in `data/` and estimated safe-reclaimable space (MB)."""
    data_dir = DATA_DIR.resolve()
    app_db = data_dir / "app.db"
    wal_db = data_dir / "app.db-wal"
    shm_db = data_dir / "app.db-shm"
    temp_render = data_dir / "temp_render"
    shell_prof = data_dir / "app_shell_profile"
    exports_dir = data_dir / "exports"
    backups_dir = data_dir / "backups"
    legacy_db = data_dir / "tiktok_local.db"

    profiles_bytes = _dir_size_bytes(PROFILES_DIR)
    profiles_cache_bytes = _reclaimable_profile_cache_bytes(PROFILES_DIR)
    shell_bytes = _dir_size_bytes(shell_prof)
    shell_cache_bytes = _reclaimable_profile_cache_bytes(shell_prof)
    temp_render_bytes = _dir_size_bytes(temp_render)
    logs_bytes = _dir_size_bytes(LOGS_DIR)
    exports_bytes = _dir_size_bytes(exports_dir)
    backups_bytes = _dir_size_bytes(backups_dir)
    shots_bytes = _dir_size_bytes(SCREENSHOTS_DIR)
    db_bytes = _dir_size_bytes(app_db)
    wal_bytes = _dir_size_bytes(wal_db) + _dir_size_bytes(shm_db)

    to_mb = lambda b: round(b / (1024 * 1024), 2)
    total_bytes = profiles_bytes + shell_bytes + temp_render_bytes + logs_bytes + exports_bytes + backups_bytes + shots_bytes + db_bytes + wal_bytes
    reclaimable = profiles_cache_bytes + shell_cache_bytes + temp_render_bytes + exports_bytes

    return {
        "data_dir": str(data_dir),
        "total_mb": to_mb(total_bytes),
        "reclaimable_mb": to_mb(reclaimable),
        "breakdown": {
            "app_db_mb": to_mb(db_bytes),
            "app_db_wal_mb": to_mb(wal_bytes),
            "profiles_mb": to_mb(profiles_bytes),
            "profiles_cache_mb": to_mb(profiles_cache_bytes),
            "app_shell_profile_mb": to_mb(shell_bytes),
            "app_shell_cache_mb": to_mb(shell_cache_bytes),
            "temp_render_mb": to_mb(temp_render_bytes),
            "logs_mb": to_mb(logs_bytes),
            "exports_mb": to_mb(exports_bytes),
            "backups_mb": to_mb(backups_bytes),
            "screenshots_mb": to_mb(shots_bytes),
            "legacy_empty_db_exists": legacy_db.exists() and legacy_db.stat().st_size == 0,
        },
    }


def _clean_cache_dirs_under(root_dir: Path, skip_roots: Set[Path]) -> tuple[int, int]:
    """Delete ONLY SAFE_BROWSER_CACHE_DIRS under root_dir (preserving cookies/sessions). Returns (freed_bytes, removed_dirs)."""
    if not root_dir.exists():
        return 0, 0
    freed = 0
    removed = 0
    for root_str, dirs, _ in os.walk(root_dir):
        cur_path = Path(root_str).resolve()
        if any(cur_path == sr or cur_path.is_relative_to(sr) for sr in skip_roots):
            dirs[:] = []
            continue
        matched = [d for d in dirs if d in SAFE_BROWSER_CACHE_DIRS]
        for d in matched:
            target = (cur_path / d).resolve()
            if not target.is_relative_to(root_dir.resolve()):
                continue
            sz = _dir_size_bytes(target)
            try:
                shutil.rmtree(target, ignore_errors=False)
                freed += sz
                removed += 1
            except Exception:
                # Bỏ qua file đang bị browser khóa an toàn
                pass
        dirs[:] = [d for d in dirs if d not in SAFE_BROWSER_CACHE_DIRS]
    return freed, removed


def cleanup_storage_sync(
    *,
    clean_profiles_cache: bool = True,
    clean_shell_cache: bool = True,
    clean_temp_render: bool = True,
    clean_exports: bool = True,
    checkpoint_wal: bool = True,
) -> Dict[str, Any]:
    """
    Safely reclaim gigabytes of Chromium caches, orphaned renders, exports, and WAL bloat
    without touching Cookies, Login Data, Local Storage, IndexedDB, or Preferences.
    """
    data_dir = DATA_DIR.resolve()
    open_roots = _get_open_profile_dirs()
    freed_bytes = 0
    removed_dirs = 0
    removed_files = 0
    wal_checkpointed = False

    if clean_profiles_cache:
        f1, r1 = _clean_cache_dirs_under(PROFILES_DIR.resolve(), open_roots)
        freed_bytes += f1
        removed_dirs += r1

    if clean_shell_cache:
        shell_dir = (data_dir / "app_shell_profile").resolve()
        f2, r2 = _clean_cache_dirs_under(shell_dir, set())
        freed_bytes += f2
        removed_dirs += r2

    if clean_temp_render:
        temp_dir = (data_dir / "temp_render").resolve()
        if temp_dir.exists():
            # Giữ file tạo dưới 10 phút phòng đang upload thật
            cutoff = time.time() - 600
            for p in temp_dir.iterdir():
                try:
                    if p.is_file() and p.stat().st_mtime < cutoff:
                        sz = p.stat().st_size
                        p.unlink(missing_ok=True)
                        freed_bytes += sz
                        removed_files += 1
                except Exception:
                    pass

    if clean_exports:
        exp_dir = (data_dir / "exports").resolve()
        if exp_dir.exists():
            cutoff = time.time() - 300
            for p in exp_dir.iterdir():
                try:
                    if p.is_file() and p.stat().st_mtime < cutoff:
                        sz = p.stat().st_size
                        p.unlink(missing_ok=True)
                        freed_bytes += sz
                        removed_files += 1
                except Exception:
                    pass

    legacy_db = data_dir / "tiktok_local.db"
    if legacy_db.exists():
        try:
            if legacy_db.stat().st_size == 0:
                legacy_db.unlink(missing_ok=True)
                removed_files += 1
        except Exception:
            pass

    if checkpoint_wal:
        app_db = data_dir / "app.db"
        if app_db.exists():
            try:
                wal_before = _dir_size_bytes(data_dir / "app.db-wal")
                con = sqlite3.connect(str(app_db), timeout=10.0)
                try:
                    con.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                finally:
                    con.close()
                wal_after = _dir_size_bytes(data_dir / "app.db-wal")
                freed_bytes += max(0, wal_before - wal_after)
                wal_checkpointed = True
            except Exception as e:
                logger.warning(f"WAL checkpoint bị trì hoãn (DB đang bận): {e}")

    freed_mb = round(freed_bytes / (1024 * 1024), 2)
    return {
        "success": True,
        "freed_mb": freed_mb,
        "removed_cache_dirs": removed_dirs,
        "removed_files": removed_files,
        "skipped_open_profiles": len(open_roots),
        "wal_checkpointed": wal_checkpointed,
        "storage": get_storage_report(),
    }


def _backups_dir() -> Path:
    d = (DATA_DIR / "backups").resolve()
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_backups_sync() -> List[Dict[str, Any]]:
    bdir = _backups_dir()
    items: List[Dict[str, Any]] = []
    for p in sorted(bdir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.is_file() and p.suffix.lower() in (".zip", ".db"):
            st = p.stat()
            items.append({
                "filename": p.name,
                "size_mb": round(st.st_size / (1024 * 1024), 2),
                "created_at": datetime.fromtimestamp(st.st_mtime).isoformat(),
                "type": "zip" if p.suffix.lower() == ".zip" else "sqlite",
            })
    return items[:30]


def create_hot_backup_sync(include_secret_key: bool = False) -> Dict[str, Any]:
    """
    Create a hot consistent SQLite snapshot via `sqlite3.backup()` + `PRAGMA integrity_check`,
    optionally bundling `data/.secret_key` inside a portable `.zip` in `data/backups/`.
    """
    data_dir = DATA_DIR.resolve()
    src_db = data_dir / "app.db"
    if not src_db.exists():
        raise FileNotFoundError("Không tìm thấy tệp cơ sở dữ liệu data/app.db.")

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    bdir = _backups_dir()
    out_zip = (bdir / f"job_tiktok_backup_{ts}.zip").resolve()

    with tempfile.TemporaryDirectory(prefix="jt_hot_bkp_") as td:
        snap_db = Path(td) / "app.db"
        src_con = sqlite3.connect(str(src_db), timeout=15.0)
        dst_con = sqlite3.connect(str(snap_db))
        try:
            with dst_con:
                src_con.backup(dst_con)
            chk = dst_con.execute("PRAGMA integrity_check;").fetchall()
            if chk != [("ok",)]:
                raise RuntimeError(f"Kiểm tra toàn vẹn backup thất bại: {chk}")
        finally:
            dst_con.close()
            src_con.close()

        secret_included = False
        secret_file = data_dir / ".secret_key"
        with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(snap_db, arcname="app.db")
            if include_secret_key and secret_file.exists():
                zf.write(secret_file, arcname=".secret_key")
                secret_included = True

    return {
        "success": True,
        "filename": out_zip.name,
        "size_mb": round(out_zip.stat().st_size / (1024 * 1024), 2),
        "include_secret_key": secret_included,
        "integrity": "ok",
    }


def resolve_backup_file(filename: str) -> Path:
    bdir = _backups_dir()
    clean = Path(filename).name
    if clean != filename or not clean or clean.startswith("."):
        raise ValueError("Tên tệp backup không hợp lệ.")
    target = (bdir / clean).resolve()
    if not target.is_relative_to(bdir) or not target.exists() or not target.is_file():
        raise FileNotFoundError("Không tìm thấy tệp backup.")
    return target


def validate_and_restore_backup_sync(raw_bytes: bytes, filename: str = "restore.zip") -> Dict[str, Any]:
    """
    Validate an uploaded `.zip` or `.db` backup (integrity_check == ok & `accounts` table present),
    auto-create a pre-restore safety snapshot, and atomically replace `data/app.db` (plus `.secret_key` if present).
    """
    if not raw_bytes:
        raise ValueError("Tệp backup rỗng.")
    if len(raw_bytes) > _MAX_BACKUP_RESTORE_BYTES:
        raise ValueError("Tệp backup vượt giới hạn 100 MB.")

    data_dir = DATA_DIR.resolve()
    app_db = data_dir / "app.db"

    with tempfile.TemporaryDirectory(prefix="jt_restore_") as td:
        td_path = Path(td)
        cand_db = td_path / "candidate.db"
        cand_secret: bytes | None = None

        if filename.lower().endswith(".zip") or raw_bytes[:2] == b"PK":
            zpath = td_path / "upload.zip"
            zpath.write_bytes(raw_bytes)
            try:
                with zipfile.ZipFile(zpath, "r") as zf:
                    names = zf.namelist()
                    if "app.db" not in names:
                        raise ValueError("Gói ZIP backup không chứa tệp 'app.db'.")
                    info_db = zf.getinfo("app.db")
                    if info_db.file_size > _MAX_BACKUP_RESTORE_BYTES:
                        raise ValueError("app.db trong gói ZIP vượt giới hạn 100 MB.")
                    cand_db.write_bytes(zf.read("app.db"))
                    if ".secret_key" in names:
                        info_sk = zf.getinfo(".secret_key")
                        if info_sk.file_size <= 1024:
                            cand_secret = zf.read(".secret_key")
            except zipfile.BadZipFile:
                raise ValueError("Gói ZIP backup không hợp lệ hoặc bị hỏng.")
        else:
            cand_db.write_bytes(raw_bytes)

        # Kiểm tra toàn vẹn SQLite trước khi chạm vào live DB
        con = sqlite3.connect(str(cand_db))
        try:
            chk = con.execute("PRAGMA integrity_check;").fetchall()
            if chk != [("ok",)]:
                raise ValueError(f"Tệp SQLite bị hỏng (integrity_check={chk}).")
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "accounts" not in tables:
                raise ValueError("Tệp SQLite không hợp lệ (thiếu bảng 'accounts').")
        except sqlite3.DatabaseError:
            raise ValueError("Tệp tải lên không phải là cơ sở dữ liệu SQLite hợp lệ.")
        finally:
            con.close()

        # Tự động tạo bản backup an toàn trước khi ghi đè
        pre_bkp = None
        if app_db.exists():
            pre_bkp = create_hot_backup_sync(include_secret_key=True)["filename"]

        # Ghi thay thế thông qua sqlite3.backup vào app.db đang chạy để an toàn với WAL mode
        src_con = sqlite3.connect(str(cand_db))
        dst_con = sqlite3.connect(str(app_db), timeout=15.0)
        try:
            with dst_con:
                src_con.backup(dst_con)
            dst_con.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        finally:
            dst_con.close()
            src_con.close()

        secret_restored = False
        if cand_secret:
            sk_text = cand_secret.decode("utf-8", errors="ignore").strip()
            if len(sk_text) >= 32:
                (data_dir / ".secret_key").write_text(sk_text, encoding="utf-8")
                secret_restored = True

    return {
        "success": True,
        "pre_restore_backup": pre_bkp,
        "secret_key_restored": secret_restored,
        "message": "Đã khôi phục cơ sở dữ liệu thành công (đã tự tạo bản dự phòng trước khi khôi phục).",
    }
