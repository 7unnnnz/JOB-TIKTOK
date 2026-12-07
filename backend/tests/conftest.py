"""
Pytest session isolation for JOB-TIKTOK backend tests.
Redirects SQLite DB, profiles, logs, screenshots, and encryption key into a temporary directory
so running `pytest` NEVER mutates live `data/app.db` or `data/profiles/`.
"""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

_TEST_DATA_DIR = Path(tempfile.mkdtemp(prefix="job_tiktok_pytest_")).resolve()
_TEST_DB_PATH = (_TEST_DATA_DIR / "test_app.db").as_posix()

os.environ["JOB_TIKTOK_DATA_DIR"] = str(_TEST_DATA_DIR)
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TEST_DB_PATH}"
os.environ["SYNC_DATABASE_URL"] = f"sqlite:///{_TEST_DB_PATH}"
os.environ["APP_SECRET_KEY"] = Fernet.generate_key().decode("utf-8")
os.environ["LEGACY_SECRET_KEY"] = ""
os.environ["LOCAL_API_TOKEN"] = ""
os.environ["ALLOW_LOCAL_PROXY"] = "false"
os.environ["DRY_RUN"] = "false"

# Import all ORM models so Base.metadata registers every table before create_all
from app.db.base import Base  # noqa: E402
from app.db.models import (  # noqa: E402, F401
    account,
    activity_log,
    app_setting,
    checker,
    job,
    niche,
    proxy,
    published_post,
    video,
)
from app.db.session import sync_engine  # noqa: E402

Base.metadata.create_all(bind=sync_engine)


def _cleanup_test_dir() -> None:
    try:
        sync_engine.dispose()
    except Exception:
        pass
    shutil.rmtree(_TEST_DATA_DIR, ignore_errors=True)


atexit.register(_cleanup_test_dir)
