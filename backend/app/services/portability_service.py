from __future__ import annotations

import json
import os
import shutil
import stat
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

from app.core.config import PROFILES_DIR
from app.core.security import decrypt_data, sanitize_filename_component

_SKIP_CACHE_DIRS = {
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
}

MAX_IMPORT_ZIP_BYTES = 200 * 1024 * 1024   # 200 MB compressed upload cap
MAX_ZIP_ENTRIES = 5000
MAX_ZIP_FILE_BYTES = 50 * 1024 * 1024      # 50 MB per extracted file
MAX_ZIP_TOTAL_BYTES = 500 * 1024 * 1024    # 500 MB total extracted size
_STREAM_CHUNK_SIZE = 1024 * 1024           # 1 MB


def export_account_profile_zip(account: Any, output_dir: Path) -> Path:
    """Package account metadata, fingerprint, cookies, and browser profile dir (stripping caches) into a portable .zip."""
    output_dir.mkdir(parents=True, exist_ok=True)
    safe_user = sanitize_filename_component(getattr(account, "username", None), fallback=f"acc_{account.id}")
    out_zip = (output_dir / f"profile_acc_{account.id}_{safe_user}.zip").resolve()
    if not out_zip.is_relative_to(output_dir.resolve()):
        raise ValueError("Invalid export target path")

    profiles_root = PROFILES_DIR.resolve()
    profile_dir = Path(account.profile_dir_path).resolve()
    if not profile_dir.is_relative_to(profiles_root):
        raise ValueError("Profile directory nằm ngoài PROFILES_DIR, từ chối đóng gói ZIP.")

    fp = {}
    if getattr(account, "fingerprint_config_json", None):
        try:
            fp = json.loads(account.fingerprint_config_json)
        except Exception:
            fp = {}

    creds = {}
    if getattr(account, "credentials_encrypted", None):
        try:
            creds = decrypt_data(account.credentials_encrypted, as_json=True) or {}
        except Exception:
            creds = {}

    meta = {
        "username": account.username,
        "display_name": account.display_name,
        "batch_name": account.batch_name,
        "browser_engine": account.browser_engine or "PATCHRIGHT",
        "fingerprint": fp,
        "cookies": creds.get("cookie", []),
    }

    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("account_profile.json", json.dumps(meta, ensure_ascii=False, indent=2))
        if profile_dir.exists() and profile_dir.is_dir():
            for root_str, dirs, files in os.walk(profile_dir, followlinks=False):
                dirs[:] = [
                    d for d in dirs
                    if d not in _SKIP_CACHE_DIRS and not (Path(root_str) / d).is_symlink()
                ]
                root = Path(root_str)
                for fname in files:
                    fpath = root / fname
                    if fpath.is_symlink():
                        continue
                    try:
                        fpath_res = fpath.resolve()
                        if not fpath_res.is_relative_to(profile_dir):
                            continue
                        rel = fpath_res.relative_to(profile_dir)
                        zf.write(fpath_res, arcname=str(Path("user_data") / rel))
                    except (PermissionError, OSError):
                        pass
    return out_zip


def import_account_profile_zip(zip_path: Path, target_profile_dir: Path) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Safely extract a portable account .zip into target_profile_dir (Zip Slip, symlink & Zip Bomb protected)."""
    root_resolved = PROFILES_DIR.resolve()
    target_resolved = target_profile_dir.resolve()
    if not target_resolved.is_relative_to(root_resolved) or target_resolved == root_resolved:
        raise ValueError("Target profile directory must stay inside PROFILES_DIR")

    if target_resolved.exists():
        shutil.rmtree(target_resolved, ignore_errors=True)
    target_resolved.mkdir(parents=True, exist_ok=True)

    meta: Dict[str, Any] = {}
    total_extracted = 0

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise ValueError(f"Archive chứa quá nhiều tệp ({len(infos)} > {MAX_ZIP_ENTRIES}).")

            for member in infos:
                # Chặn symlink trong ZIP archive
                unix_mode = member.external_attr >> 16
                if stat.S_ISLNK(unix_mode):
                    raise ValueError(f"Archive chứa symlink bị chặn: {member.filename}")

                norm_name = member.filename.replace("\\", "/")
                m_path = Path(norm_name)
                if m_path.is_absolute() or ".." in m_path.parts or norm_name.startswith("/"):
                    raise ValueError(f"Unsafe archive entry blocked: {member.filename}")

                if member.file_size > MAX_ZIP_FILE_BYTES:
                    raise ValueError(f"Tệp trong ZIP vượt giới hạn dung lượng: {member.filename}")

                if norm_name == "account_profile.json":
                    if member.file_size > 10 * 1024 * 1024:
                        raise ValueError("account_profile.json quá lớn.")
                    raw_meta = zf.read(member)
                    total_extracted += len(raw_meta)
                    if total_extracted > MAX_ZIP_TOTAL_BYTES:
                        raise ValueError("Tổng dung lượng giải nén vượt quá giới hạn an toàn (Zip Bomb guard).")
                    meta = json.loads(raw_meta.decode("utf-8"))
                elif norm_name.startswith("user_data/") and not member.is_dir():
                    rel_parts = m_path.parts[1:]
                    if not rel_parts:
                        continue
                    rel_inside = Path(*rel_parts)
                    dest = (target_resolved / rel_inside).resolve()
                    if not dest.is_relative_to(target_resolved) or dest == target_resolved:
                        raise ValueError(f"Zip slip blocked: {member.filename}")
                    dest.parent.mkdir(parents=True, exist_ok=True)

                    file_written = 0
                    with zf.open(member, "r") as src_f, open(dest, "wb") as dst_f:
                        while True:
                            chunk = src_f.read(_STREAM_CHUNK_SIZE)
                            if not chunk:
                                break
                            file_written += len(chunk)
                            total_extracted += len(chunk)
                            if file_written > MAX_ZIP_FILE_BYTES or total_extracted > MAX_ZIP_TOTAL_BYTES:
                                raise ValueError("Dung lượng giải nén vượt giới hạn an toàn (Zip Bomb guard).")
                            dst_f.write(chunk)
    except Exception:
        shutil.rmtree(target_resolved, ignore_errors=True)
        raise

    cookies = meta.get("cookies") if isinstance(meta.get("cookies"), list) else []
    return meta, cookies
