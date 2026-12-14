from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT_DIR = Path(__file__).resolve().parent.parent


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


@dataclass(frozen=True)
class Settings:
    bot_token: str
    allowed_user_id: int
    database_path: Path
    poll_interval_sec: int = 300
    poll_jitter_min_sec: int = 30
    poll_jitter_max_sec: int = 90
    page_pause_min_sec: float = 2.0
    page_pause_max_sec: float = 4.0
    search_pause_min_sec: float = 3.0
    search_pause_max_sec: float = 5.0
    backoff_min_sec: int = 900
    backoff_max_sec: int = 1800
    max_pages: int = 8


def load_settings() -> Settings:
    token = os.getenv("BOT_TOKEN", "").strip()
    user_raw = os.getenv("ALLOWED_USER_ID", "").strip()
    if not token:
        raise RuntimeError("Не задан BOT_TOKEN в .env")
    if not user_raw:
        raise RuntimeError("Не задан ALLOWED_USER_ID в .env")

    db_raw = os.getenv("DATABASE_PATH", "data/bot.db").strip()
    db_path = Path(db_raw)
    if not db_path.is_absolute():
        db_path = ROOT_DIR / db_path

    return Settings(
        bot_token=token,
        allowed_user_id=int(user_raw),
        database_path=db_path,
        poll_interval_sec=_int("POLL_INTERVAL_SEC", 300),
        poll_jitter_min_sec=_int("POLL_JITTER_MIN_SEC", 30),
        poll_jitter_max_sec=_int("POLL_JITTER_MAX_SEC", 90),
        page_pause_min_sec=float(os.getenv("PAGE_PAUSE_MIN_SEC", "2")),
        page_pause_max_sec=float(os.getenv("PAGE_PAUSE_MAX_SEC", "4")),
        search_pause_min_sec=float(os.getenv("SEARCH_PAUSE_MIN_SEC", "3")),
        search_pause_max_sec=float(os.getenv("SEARCH_PAUSE_MAX_SEC", "5")),
        backoff_min_sec=_int("BACKOFF_MIN_SEC", 900),
        backoff_max_sec=_int("BACKOFF_MAX_SEC", 1800),
        max_pages=_int("MAX_PAGES", 8),
    )
