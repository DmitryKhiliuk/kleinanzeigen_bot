from __future__ import annotations

import re

from aiogram import Dispatcher, F
from aiogram.filters import BaseFilter, Command, CommandObject
from aiogram.types import Message

from bot.config import Settings
from bot.db import Database
from bot.poller import Poller
from bot.urls import UrlError, normalize_search_url

URL_RE = re.compile(r"https?://\S+|www\.kleinanzeigen\.de/\S+|kleinanzeigen\.de/\S+", re.I)


class AllowedUserFilter(BaseFilter):
    def __init__(self, user_id: int) -> None:
        self.user_id = user_id

    async def __call__(self, message: Message) -> bool:
        return message.from_user is not None and message.from_user.id == self.user_id


def format_search_line(search, *, count: int | None = None) -> str:
    status = "вкл" if search.enabled else "пауза"
    base = f"#{search.id} [{status}] {search.url}"
    if count is not None:
        return f"{base}\n  в базе: {count}"
    return base


def build_dispatcher(settings: Settings, db: Database, poller: Poller) -> Dispatcher:
    dp = Dispatcher()
    allowed = AllowedUserFilter(settings.allowed_user_id)

    @dp.message(allowed, Command("start"))
    async def cmd_start(message: Message) -> None:
        await message.answer(
            "Мониторинг Kleinanzeigen.\n\n"
            "Пришлите ссылку поиска (сортировка «сначала новые»).\n"
            "Команды:\n"
            "/list — список поисков\n"
            "/del <id> — удалить\n"
            "/pause <id> — поставить на паузу\n"
            "/resume <id> — возобновить"
        )

    @dp.message(allowed, Command("list"))
    async def cmd_list(message: Message) -> None:
        searches = await db.list_searches()
        if not searches:
            await message.answer("Поисков пока нет. Пришлите ссылку.")
            return
        lines: list[str] = []
        for search in searches:
            count = await db.count_seen(search.id)
            err = f"\n  ошибка: {search.last_error}" if search.last_error else ""
            lines.append(format_search_line(search, count=count) + err)
        await message.answer("\n\n".join(lines))

    @dp.message(allowed, Command("del"))
    async def cmd_del(message: Message, command: CommandObject) -> None:
        search_id = _parse_id(command)
        if search_id is None:
            await message.answer("Использование: /del <id>")
            return
        ok = await db.delete_search(search_id)
        if ok:
            await message.answer(f"Поиск #{search_id} удалён.")
        else:
            await message.answer(f"Поиск #{search_id} не найден.")

    @dp.message(allowed, Command("pause"))
    async def cmd_pause(message: Message, command: CommandObject) -> None:
        search_id = _parse_id(command)
        if search_id is None:
            await message.answer("Использование: /pause <id>")
            return
        search = await db.set_enabled(search_id, False)
        if search is None:
            await message.answer(f"Поиск #{search_id} не найден.")
        else:
            await message.answer(f"Поиск #{search_id} на паузе.")

    @dp.message(allowed, Command("resume"))
    async def cmd_resume(message: Message, command: CommandObject) -> None:
        search_id = _parse_id(command)
        if search_id is None:
            await message.answer("Использование: /resume <id>")
            return
        search = await db.set_enabled(search_id, True)
        if search is None:
            await message.answer(f"Поиск #{search_id} не найден.")
        else:
            await message.answer(f"Поиск #{search_id} снова активен.")
            poller.wake()

    @dp.message(allowed, F.text)
    async def on_text(message: Message) -> None:
        text = (message.text or "").strip()
        if text.startswith("/"):
            await message.answer("Неизвестная команда. /start — справка.")
            return

        match = URL_RE.search(text)
        if not match:
            await message.answer(
                "Пришлите ссылку на поиск Kleinanzeigen или команду из /start."
            )
            return

        try:
            url = normalize_search_url(match.group(0).rstrip(").,]>\""))
        except UrlError as exc:
            await message.answer(str(exc))
            return

        search, created = await db.add_search(url)
        if not created:
            status = "активен" if search.enabled else "на паузе"
            count = await db.count_seen(search.id)
            await message.answer(
                f"Этот поиск уже сохранён как #{search.id} ({status}), в базе {count}."
            )
            return

        await message.answer(
            f"Добавил поиск #{search.id}.\n"
            f"{search.url}\n"
            "Делаю базовую загрузку…"
        )
        await poller.enqueue_baseline(search.id)

    @dp.message(allowed)
    async def on_other(message: Message) -> None:
        await message.answer("Пришлите текстовую ссылку или команду.")

    return dp


def _parse_id(command: CommandObject) -> int | None:
    if not command.args:
        return None
    try:
        return int(command.args.strip().split()[0])
    except (ValueError, IndexError):
        return None
