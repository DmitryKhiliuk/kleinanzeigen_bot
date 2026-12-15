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
    def __init__(self, user_ids: tuple[int, ...]) -> None:
        self.user_ids = set(user_ids)

    async def __call__(self, message: Message) -> bool:
        return message.from_user is not None and message.from_user.id in self.user_ids


def build_dispatcher(settings: Settings, db: Database, poller: Poller) -> Dispatcher:
    dp = Dispatcher()
    allowed = AllowedUserFilter(settings.allowed_user_ids)

    @dp.message(allowed, Command("start"))
    async def cmd_start(message: Message) -> None:
        await message.answer(
            "Мониторинг Kleinanzeigen. Ссылка одна на всех, сообщения получают все.\n\n"
            "/set <ссылка> — поставить поиск (новая ссылка заменяет старую)\n"
            "/status — текущая ссылка\n"
            "/del — удалить ссылку\n"
            "/clear — очистить базу (ссылка и объявления)\n"
            "/pause — пауза\n"
            "/resume — снова следить"
        )

    @dp.message(allowed, Command("set"))
    async def cmd_set(message: Message, command: CommandObject) -> None:
        raw = (command.args or "").strip()
        match = URL_RE.search(raw)
        if not match:
            await message.answer("Использование: /set <ссылка на поиск Kleinanzeigen>")
            return
        try:
            url = normalize_search_url(match.group(0).rstrip(").,]>\""))
        except UrlError as exc:
            await message.answer(str(exc))
            return

        search = await db.replace_search(url)
        await message.answer(
            "Ссылка сохранена. Предыдущая, если была, удалена.\n"
            f"{search.url}\n"
            "Беру самое новое объявление как точку отсчёта…"
        )
        await poller.enqueue_baseline(search.id)

    @dp.message(allowed, Command("status", "list"))
    async def cmd_status(message: Message) -> None:
        search = await db.get_current_search()
        if search is None:
            await message.answer("Ссылки нет. Поставь её командой /set <ссылка>.")
            return
        count = await db.count_seen(search.id)
        status = "слежу" if search.enabled else "пауза"
        err = f"\nОшибка: {search.last_error}" if search.last_error else ""
        await message.answer(
            f"{status}\n{search.url}\nВ базе объявлений: {count}{err}"
        )

    @dp.message(allowed, Command("del"))
    async def cmd_del(message: Message) -> None:
        search = await db.get_current_search()
        if search is None:
            await message.answer("Удалять нечего.")
            return
        await db.delete_search(search.id)
        await message.answer("Ссылка и сохранённые объявления удалены.")

    @dp.message(allowed, Command("clear"))
    async def cmd_clear(message: Message) -> None:
        search = await db.get_current_search()
        ads = await db.count_seen(search.id) if search else 0
        await db.wipe()
        if search is None and ads == 0:
            await message.answer("База уже пустая.")
            return
        await message.answer(f"База очищена. Удалено объявлений: {ads}.")

    @dp.message(allowed, Command("pause"))
    async def cmd_pause(message: Message) -> None:
        search = await db.get_current_search()
        if search is None:
            await message.answer("Ссылки нет. Сначала /set <ссылка>.")
            return
        await db.set_enabled(search.id, False)
        await message.answer("Пауза. Новые объявления не проверяю.")

    @dp.message(allowed, Command("resume"))
    async def cmd_resume(message: Message) -> None:
        search = await db.get_current_search()
        if search is None:
            await message.answer("Ссылки нет. Сначала /set <ссылка>.")
            return
        await db.set_enabled(search.id, True)
        await message.answer("Снова слежу.")
        poller.wake()

    @dp.message(allowed, F.text)
    async def on_text(message: Message) -> None:
        text = (message.text or "").strip()
        if text.startswith("/"):
            await message.answer("Неизвестная команда. /start — справка.")
            return
        await message.answer("Чтобы поставить ссылку: /set <ссылка>")

    @dp.message(allowed)
    async def on_other(message: Message) -> None:
        await message.answer("Чтобы поставить ссылку: /set <ссылка>")

    return dp
