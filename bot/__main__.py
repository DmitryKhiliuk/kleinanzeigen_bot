from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot

from bot.config import load_settings
from bot.db import Database
from bot.poller import Poller
from bot.telegram_app import build_dispatcher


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
        try:
            await bot.send_message(
                settings.allowed_user_id,
                text,
                disable_web_page_preview=False,
            )
        except Exception:
            log.exception("Failed to send Telegram message")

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
