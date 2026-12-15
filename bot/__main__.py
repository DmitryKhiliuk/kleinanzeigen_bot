from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot
from aiogram.exceptions import TelegramRetryAfter

from bot.config import load_settings
from bot.db import Database
from bot.poller import Poller
from bot.telegram_app import build_dispatcher


async def _send(bot: Bot, user_id: int, text: str, log: logging.Logger) -> None:
    for attempt in range(4):
        try:
            await bot.send_message(
                user_id,
                text,
                disable_web_page_preview=False,
            )
            return
        except TelegramRetryAfter as exc:
            wait = float(exc.retry_after) + 1.0
            log.warning(
                "Flood control for %s, sleep %.0fs (attempt %s)",
                user_id,
                wait,
                attempt + 1,
            )
            await asyncio.sleep(wait)
        except Exception:
            log.exception("Failed to send Telegram message to %s", user_id)
            return
    log.error("Gave up sending Telegram message to %s", user_id)


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )


async def main() -> None:
    setup_logging()
    log = logging.getLogger(__name__)
    settings = load_settings()
    db = Database(settings.database_path)
    await db.connect()

    bot = Bot(token=settings.bot_token)

    async def notify(text: str) -> None:
        for index, user_id in enumerate(settings.allowed_user_ids):
            await _send(bot, user_id, text, log)
            if index < len(settings.allowed_user_ids) - 1:
                await asyncio.sleep(settings.message_pause_sec)

    poller = Poller(db, settings, notify)
    dp = build_dispatcher(settings, db, poller)

    poller_task = asyncio.create_task(poller.run(), name="poller")
    try:
        log.info("Bot starting")
        await dp.start_polling(bot)
    finally:
        poller.request_stop()
        try:
            await asyncio.wait_for(poller_task, timeout=30)
        except asyncio.TimeoutError:
            poller_task.cancel()
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
