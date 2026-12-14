from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from bot.config import Settings
from bot.db import Ad, Database, Search
from bot.fetcher import FetchError, Fetcher
from bot.parser import looks_like_blocked_page, parse_listings
from bot.urls import with_page

logger = logging.getLogger(__name__)

NotifyFn = Callable[[str], Awaitable[None]]


@dataclass
class PollOutcome:
    search_id: int
    new_ads: list[Ad]
    baseline: bool
    error: str | None = None
    recovered: bool = False


class Poller:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        notify: NotifyFn,
    ) -> None:
        self.db = db
        self.settings = settings
        self.notify = notify
        self.fetcher = Fetcher()
        self._stop = asyncio.Event()
        self._wake = asyncio.Event()
        self._backoff_until: float = 0.0
        self._had_block_error = False
        self._pending_baselines: asyncio.Queue[int] = asyncio.Queue()

    def request_stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    async def enqueue_baseline(self, search_id: int) -> None:
        await self._pending_baselines.put(search_id)
        self.wake()

    async def run(self) -> None:
        logger.info("Poller started")
        try:
            while not self._stop.is_set():
                await self._drain_baselines()
                await self._wait_for_next_tick()
                if self._stop.is_set():
                    break
                await self._drain_baselines()
                await self._poll_all()
        finally:
            self.fetcher.close()
            logger.info("Poller stopped")

    async def _drain_baselines(self) -> None:
        while not self._pending_baselines.empty():
            search_id = await self._pending_baselines.get()
            search = await self.db.get_search(search_id)
            if search is None or search.baseline_done:
                continue
            try:
                outcome = await self._check_search(search, baseline=True)
                if outcome.error:
                    await self.notify(
                        f"Не удалось сделать базовую загрузку для поиска #{search.id}:\n"
                        f"{outcome.error}\nПовторю позже."
                    )
                else:
                    count = await self.db.count_seen(search.id)
                    await self.notify(
                        f"Слежу за поиском #{search.id}.\n"
                        f"В базе {count} объявлений (без уведомлений)."
                    )
            except Exception:
                logger.exception("Baseline failed for search %s", search_id)
                await self.notify(
                    f"Ошибка базовой загрузки поиска #{search_id}. Повторю позже."
                )

    async def _wait_for_next_tick(self) -> None:
        # Backoff после блокировки
        loop = asyncio.get_running_loop()
        now = loop.time()
        if self._backoff_until > now:
            delay = self._backoff_until - now
        else:
            delay = self.settings.poll_interval_sec + random.uniform(
                self.settings.poll_jitter_min_sec,
                self.settings.poll_jitter_max_sec,
            )

        self._wake.clear()
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass

    async def _poll_all(self) -> None:
        searches = await self.db.list_active_searches()
        if not searches:
            return

        for index, search in enumerate(searches):
            if self._stop.is_set():
                return
            try:
                outcome = await self._check_search(
                    search,
                    baseline=not search.baseline_done,
                )
                await self._handle_outcome(outcome)
            except Exception:
                logger.exception("Poll failed for search %s", search.id)
                await self.notify(f"Внутренняя ошибка при проверке поиска #{search.id}.")

            if index < len(searches) - 1 and not self._stop.is_set():
                await asyncio.sleep(
                    random.uniform(
                        self.settings.search_pause_min_sec,
                        self.settings.search_pause_max_sec,
                    )
                )

    async def _handle_outcome(self, outcome: PollOutcome) -> None:
        if outcome.error:
            return

        if outcome.recovered:
            await self.notify("Проверка снова работает.")

        if outcome.baseline:
            count = await self.db.count_seen(outcome.search_id)
            await self.notify(
                f"Слежу за поиском #{outcome.search_id}.\n"
                f"В базе {count} объявлений (без уведомлений)."
            )
            return

        if not outcome.new_ads:
            return

        # От более старых к более новым: на странице сначала новые,
        # значит реверсируем накопленный список (он шёл от новых к старым).
        for ad in reversed(outcome.new_ads):
            lines = [ad.title]
            if ad.price:
                lines.append(ad.price)
            if ad.location:
                lines.append(ad.location)
            lines.append(ad.url)
            await self.notify("\n".join(lines))

    async def _check_search(
        self,
        search: Search,
        *,
        baseline: bool,
    ) -> PollOutcome:
        known = await self.db.known_ad_ids(search.id)
        collected: list[Ad] = []
        recovered = False
        # Базовая загрузка — только первая страница; дальше пагинация для новых.
        max_pages = 1 if baseline else self.settings.max_pages

        for page in range(1, max_pages + 1):
            url = with_page(search.url, page)
            try:
                result = await asyncio.to_thread(self.fetcher.fetch, url)
            except FetchError as exc:
                await self._on_block(search, str(exc))
                return PollOutcome(
                    search_id=search.id,
                    new_ads=[],
                    baseline=baseline,
                    error=str(exc),
                )

            ads = parse_listings(result.text)
            if looks_like_blocked_page(result.text, len(ads)):
                msg = "Пустая или заблокированная страница поиска"
                await self._on_block(search, msg)
                return PollOutcome(
                    search_id=search.id,
                    new_ads=[],
                    baseline=baseline,
                    error=msg,
                )

            if self._had_block_error:
                recovered = True
                self._had_block_error = False
                self._backoff_until = 0.0

            if not ads:
                break

            page_all_new = True
            for ad in ads:
                if ad.ad_id in known:
                    page_all_new = False
                    break
                if ad.ad_id not in {a.ad_id for a in collected}:
                    collected.append(ad)

            if not page_all_new or page >= max_pages:
                break

            await asyncio.sleep(
                random.uniform(
                    self.settings.page_pause_min_sec,
                    self.settings.page_pause_max_sec,
                )
            )

        if collected:
            await self.db.add_seen_ads(search.id, collected)
            known.update(ad.ad_id for ad in collected)

        await self.db.mark_checked(search.id, error=None)
        if search.last_error:
            await self.db.clear_error(search.id)

        if baseline:
            await self.db.mark_baseline_done(search.id)
            return PollOutcome(
                search_id=search.id,
                new_ads=[],
                baseline=True,
                recovered=recovered,
            )

        return PollOutcome(
            search_id=search.id,
            new_ads=collected,
            baseline=False,
            recovered=recovered,
        )

    async def _on_block(self, search: Search, message: str) -> None:
        logger.warning("Block/error for search %s: %s", search.id, message)
        await self.db.mark_checked(search.id, error=message)
        self._had_block_error = True
        delay = random.uniform(
            self.settings.backoff_min_sec,
            self.settings.backoff_max_sec,
        )
        loop = asyncio.get_running_loop()
        self._backoff_until = max(self._backoff_until, loop.time() + delay)
        await self.notify(
            f"Проверка поиска #{search.id} не удалась:\n{message}\n"
            f"Пауза примерно {int(delay // 60)} мин."
        )
