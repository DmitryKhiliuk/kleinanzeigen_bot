from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Sequence

import aiosqlite


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass(frozen=True)
class Search:
    id: int
    url: str
    enabled: bool
    baseline_done: bool
    last_checked_at: str | None
    last_error: str | None
    created_at: str


@dataclass(frozen=True)
class Ad:
    ad_id: str
    title: str
    price: str
    location: str
    url: str


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA foreign_keys = ON")
        await self._init_schema()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("База не подключена")
        return self._conn

    async def _init_schema(self) -> None:
        await self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS searches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT NOT NULL UNIQUE,
                enabled INTEGER NOT NULL DEFAULT 1,
                baseline_done INTEGER NOT NULL DEFAULT 0,
                last_checked_at TEXT,
                last_error TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS seen_ads (
                search_id INTEGER NOT NULL,
                ad_id TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                price TEXT NOT NULL DEFAULT '',
                location TEXT NOT NULL DEFAULT '',
                url TEXT NOT NULL DEFAULT '',
                first_seen_at TEXT NOT NULL,
                PRIMARY KEY (search_id, ad_id),
                FOREIGN KEY (search_id) REFERENCES searches(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_seen_ads_search
                ON seen_ads(search_id);
            """
        )
        await self.conn.commit()

    def _row_to_search(self, row: aiosqlite.Row) -> Search:
        return Search(
            id=row["id"],
            url=row["url"],
            enabled=bool(row["enabled"]),
            baseline_done=bool(row["baseline_done"]),
            last_checked_at=row["last_checked_at"],
            last_error=row["last_error"],
            created_at=row["created_at"],
        )

    async def wipe(self) -> None:
        await self.conn.execute("DELETE FROM seen_ads")
        await self.conn.execute("DELETE FROM searches")
        await self.conn.commit()

    async def replace_search(self, url: str) -> Search:
        """Одна ссылка: новая полностью заменяет предыдущую и её объявления."""
        await self.conn.execute("DELETE FROM searches")
        now = _utc_now()
        cursor = await self.conn.execute(
            """
            INSERT INTO searches (url, enabled, baseline_done, created_at)
            VALUES (?, 1, 0, ?)
            """,
            (url, now),
        )
        await self.conn.commit()
        search = await self.get_search(cursor.lastrowid)
        assert search is not None
        return search

    async def get_current_search(self) -> Search | None:
        searches = await self.list_searches()
        return searches[-1] if searches else None

    async def purge_old_ads(self, days: int = 3) -> int:
        """Удаляет объявления старше days суток. Самое свежее по поиску остаётся точкой отсчёта."""
        cutoff = (
            datetime.now(timezone.utc) - timedelta(days=days)
        ).replace(microsecond=0).isoformat()
        cursor = await self.conn.execute(
            """
            DELETE FROM seen_ads
            WHERE first_seen_at < ?
              AND (search_id, ad_id) NOT IN (
                  SELECT search_id, ad_id FROM (
                      SELECT search_id, ad_id,
                             ROW_NUMBER() OVER (
                                 PARTITION BY search_id
                                 ORDER BY first_seen_at DESC, ad_id DESC
                             ) AS rn
                      FROM seen_ads
                  )
                  WHERE rn = 1
              )
            """,
            (cutoff,),
        )
        await self.conn.commit()
        return cursor.rowcount

    async def add_search(self, url: str) -> tuple[Search, bool]:
        """Возвращает (search, created)."""
        existing = await self.get_search_by_url(url)
        if existing is not None:
            return existing, False

        now = _utc_now()
        cursor = await self.conn.execute(
            """
            INSERT INTO searches (url, enabled, baseline_done, created_at)
            VALUES (?, 1, 0, ?)
            """,
            (url, now),
        )
        await self.conn.commit()
        search = await self.get_search(cursor.lastrowid)
        assert search is not None
        return search, True

    async def get_search(self, search_id: int) -> Search | None:
        async with self.conn.execute(
            "SELECT * FROM searches WHERE id = ?",
            (search_id,),
        ) as cursor:
            row = await cursor.fetchone()
        return self._row_to_search(row) if row else None

    async def get_search_by_url(self, url: str) -> Search | None:
        async with self.conn.execute(
            "SELECT * FROM searches WHERE url = ?",
            (url,),
        ) as cursor:
            row = await cursor.fetchone()
        return self._row_to_search(row) if row else None

    async def list_searches(self) -> list[Search]:
        async with self.conn.execute(
            "SELECT * FROM searches ORDER BY id"
        ) as cursor:
            rows = await cursor.fetchall()
        return [self._row_to_search(row) for row in rows]

    async def list_active_searches(self) -> list[Search]:
        async with self.conn.execute(
            "SELECT * FROM searches WHERE enabled = 1 ORDER BY id"
        ) as cursor:
            rows = await cursor.fetchall()
        return [self._row_to_search(row) for row in rows]

    async def delete_search(self, search_id: int) -> bool:
        cursor = await self.conn.execute(
            "DELETE FROM searches WHERE id = ?",
            (search_id,),
        )
        await self.conn.commit()
        return cursor.rowcount > 0

    async def set_enabled(self, search_id: int, enabled: bool) -> Search | None:
        await self.conn.execute(
            "UPDATE searches SET enabled = ? WHERE id = ?",
            (1 if enabled else 0, search_id),
        )
        await self.conn.commit()
        return await self.get_search(search_id)

    async def mark_baseline_done(self, search_id: int) -> None:
        await self.conn.execute(
            "UPDATE searches SET baseline_done = 1 WHERE id = ?",
            (search_id,),
        )
        await self.conn.commit()

    async def mark_checked(
        self,
        search_id: int,
        *,
        error: str | None = None,
    ) -> None:
        await self.conn.execute(
            """
            UPDATE searches
            SET last_checked_at = ?, last_error = ?
            WHERE id = ?
            """,
            (_utc_now(), error, search_id),
        )
        await self.conn.commit()

    async def clear_error(self, search_id: int) -> None:
        await self.conn.execute(
            "UPDATE searches SET last_error = NULL WHERE id = ?",
            (search_id,),
        )
        await self.conn.commit()

    async def known_ad_ids(self, search_id: int) -> set[str]:
        async with self.conn.execute(
            "SELECT ad_id FROM seen_ads WHERE search_id = ?",
            (search_id,),
        ) as cursor:
            rows = await cursor.fetchall()
        return {row["ad_id"] for row in rows}

    async def count_seen(self, search_id: int) -> int:
        async with self.conn.execute(
            "SELECT COUNT(*) AS cnt FROM seen_ads WHERE search_id = ?",
            (search_id,),
        ) as cursor:
            row = await cursor.fetchone()
        return int(row["cnt"]) if row else 0

    async def add_seen_ads(self, search_id: int, ads: Sequence[Ad]) -> int:
        if not ads:
            return 0
        now = _utc_now()
        await self.conn.executemany(
            """
            INSERT OR IGNORE INTO seen_ads
                (search_id, ad_id, title, price, location, url, first_seen_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (search_id, ad.ad_id, ad.title, ad.price, ad.location, ad.url, now)
                for ad in ads
            ],
        )
        await self.conn.commit()
        # rowcount для executemany ненадёжен — пересчитываем через known check не нужен
        return len(ads)

    async def filter_new_ads(self, search_id: int, ads: Iterable[Ad]) -> list[Ad]:
        known = await self.known_ad_ids(search_id)
        return [ad for ad in ads if ad.ad_id not in known]
