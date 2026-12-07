from contextlib import contextmanager
from typing import AsyncGenerator, Generator
from sqlalchemy import create_engine, event
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import sessionmaker, Session
from app.core.config import settings

# Async Engine (aiosqlite)
async_engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    connect_args={"timeout": 30.0},
)

AsyncSessionLocal = async_sessionmaker(
    bind=async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

# Sync Engine (sqlite3)
sync_engine = create_engine(
    settings.SYNC_DATABASE_URL,
    echo=False,
    connect_args={"timeout": 30.0},
)


@event.listens_for(sync_engine, "connect")
@event.listens_for(async_engine.sync_engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA synchronous=NORMAL;")
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.execute("PRAGMA busy_timeout=30000;")
    cursor.close()


def not_archived_clause():
    """Điều kiện SQLAlchemy dùng chung để loại trừ tài khoản đang nằm trong Kho lưu trữ."""
    from sqlalchemy import or_
    from app.db.models.account import Account
    return or_(Account.is_archived == False, Account.is_archived.is_(None))


SyncSessionLocal = sessionmaker(
    bind=sync_engine,
    autocommit=False,
    autoflush=False,
)


async def init_sqlite_wal():
    """Execute WAL mode pragma, create additive tables, and ensure additive schema columns exist on SQLite."""
    from app.db.models.checker import CheckerAccount, VideoCheckRecord
    async with async_engine.begin() as conn:
        await conn.exec_driver_sql("PRAGMA journal_mode=WAL;")
        await conn.exec_driver_sql("PRAGMA synchronous=NORMAL;")
        await conn.exec_driver_sql("PRAGMA foreign_keys=ON;")
        await conn.exec_driver_sql("PRAGMA busy_timeout=30000;")

        # Ensure new tables for Video Checker exist automatically
        await conn.run_sync(
            lambda sync_conn: CheckerAccount.__table__.create(sync_conn, checkfirst=True)
        )
        await conn.run_sync(
            lambda sync_conn: VideoCheckRecord.__table__.create(sync_conn, checkfirst=True)
        )

        # Persistent proxy cooldown leases (survives backend restart)
        await conn.exec_driver_sql(
            """
            CREATE TABLE IF NOT EXISTS proxy_leases (
                proxy_id INTEGER PRIMARY KEY,
                exit_ip VARCHAR(64),
                owner_account_id INTEGER NOT NULL,
                task_type VARCHAR(32) NOT NULL DEFAULT 'PUBLISH',
                last_finished_epoch REAL NOT NULL,
                jitter_sec REAL NOT NULL DEFAULT 0.0,
                cooldown_until_epoch REAL NOT NULL DEFAULT 0.0,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            """
        )

        # Safe additive schema migration for existing SQLite databases
        additive_columns = {
            "videos": [
                ("caption_text", "TEXT"),
                ("paired_txt_path", "VARCHAR(500)"),
                ("source_channel", "VARCHAR(150)"),
                ("clip_date", "VARCHAR(20)"),
                ("file_size_bytes", "INTEGER"),
            ],
            "published_posts": [
                ("visibility", "VARCHAR(20) DEFAULT 'PRIVATE'"),
                ("mp4_name", "VARCHAR(255)"),
                ("original_path", "VARCHAR(500)"),
                ("original_md5", "VARCHAR(64)"),
                ("file_size_bytes", "INTEGER"),
                ("duration_sec", "REAL"),
                ("source_channel", "VARCHAR(150)"),
                ("clip_date", "VARCHAR(32)"),
            ],
            "accounts": [
                ("readiness_group", "VARCHAR(20) DEFAULT 'WARMUP'"),
                ("readiness_reason", "TEXT"),
                ("is_archived", "BOOLEAN DEFAULT 0"),
                ("slot_number", "INTEGER"),
                ("has_avatar", "BOOLEAN"),
                ("has_bio", "BOOLEAN"),
                ("profile_checked_at", "DATETIME"),
            ],
            "proxies": [
                ("last_fraud_score", "INTEGER"),
                ("last_trust_grade", "VARCHAR(20)"),
                ("last_ip_type", "VARCHAR(60)"),
                ("last_isp", "VARCHAR(150)"),
                ("trust_checked_at", "DATETIME"),
            ],
        }
        for table_name, cols in additive_columns.items():
            res = await conn.exec_driver_sql(f"PRAGMA table_info({table_name});")
            existing_cols = {row[1] for row in res.fetchall()}
            if not existing_cols:
                continue
            for col_name, col_def in cols:
                if col_name not in existing_cols:
                    await conn.exec_driver_sql(
                        f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def};"
                    )
        await conn.exec_driver_sql(
            "UPDATE accounts SET slot_number = id WHERE slot_number IS NULL;"
        )
        # Backfill chữ ký clip vào published_posts từ bảng videos cho dữ liệu cũ
        await conn.exec_driver_sql(
            """
            UPDATE published_posts
            SET
                original_path = COALESCE(original_path, (SELECT v.original_path FROM videos v WHERE v.id = published_posts.video_id)),
                original_md5 = COALESCE(original_md5, (SELECT v.original_md5 FROM videos v WHERE v.id = published_posts.video_id)),
                file_size_bytes = COALESCE(file_size_bytes, (SELECT v.file_size_bytes FROM videos v WHERE v.id = published_posts.video_id)),
                duration_sec = COALESCE(duration_sec, (SELECT v.duration_sec FROM videos v WHERE v.id = published_posts.video_id)),
                source_channel = COALESCE(source_channel, (SELECT v.source_channel FROM videos v WHERE v.id = published_posts.video_id)),
                clip_date = COALESCE(clip_date, (SELECT v.clip_date FROM videos v WHERE v.id = published_posts.video_id))
            WHERE video_id IS NOT NULL
              AND (original_md5 IS NULL OR original_path IS NULL OR file_size_bytes IS NULL);
            """
        )


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


@contextmanager
def get_sync_db() -> Generator[Session, None, None]:
    db = SyncSessionLocal()
    try:
        yield db
    finally:
        db.close()
