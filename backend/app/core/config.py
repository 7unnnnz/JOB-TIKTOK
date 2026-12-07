import os
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent
_env_data_dir = os.environ.get("JOB_TIKTOK_DATA_DIR", "").strip()
DATA_DIR = Path(_env_data_dir).resolve() if _env_data_dir else (BASE_DIR / "data")
PROFILES_DIR = DATA_DIR / "profiles"
LOGS_DIR = DATA_DIR / "logs"
SCREENSHOTS_DIR = DATA_DIR / "screenshots"

for d in [DATA_DIR, PROFILES_DIR, LOGS_DIR, SCREENSHOTS_DIR]:
    d.mkdir(parents=True, exist_ok=True)

db_path = (DATA_DIR / "app.db").as_posix()

class Settings(BaseSettings):
    APP_NAME: str = "TikTok Local Automation"
    APP_ENV: str = "development"
    APP_SECRET_KEY: str = ""
    LEGACY_SECRET_KEY: str = ""
    LOCAL_API_TOKEN: str = ""
    ALLOW_LOCAL_PROXY: bool = False
    ALLOWED_ORIGINS: str = "http://localhost:3000,http://127.0.0.1:3000"
    ALLOWED_MEDIA_ROOTS: str = ""
    
    DATABASE_URL: str = f"sqlite+aiosqlite:///{db_path}"
    SYNC_DATABASE_URL: str = f"sqlite:///{db_path}"
    
    MAX_CONCURRENCY: int = 5
    RAM_LIMIT_PCT: float = 80.0
    CPU_LIMIT_PCT: float = 85.0
    FFMPEG_USE_NVENC: bool = True
    
    SCHEDULE_LUNCH_START: str = "11:15"
    SCHEDULE_LUNCH_END: str = "13:15"
    SCHEDULE_EVENING_START: str = "18:30"
    SCHEDULE_EVENING_END: str = "21:30"
    SCHEDULE_JITTER_MINUTES: int = 20
    
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_CHAT_ID: str = ""
    
    DEFAULT_BROWSER_ENGINE: str = "PATCHRIGHT"
    PROXY_BLOCK_DIRTY_IP: bool = True
    PROXY_BLOCK_DATACENTER: bool = True
    PROXY_MAX_FRAUD_SCORE: int = 75
    DRY_RUN: bool = False
    
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore"
    )

settings = Settings()
