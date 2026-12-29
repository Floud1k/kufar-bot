"""Лента: одна карточка, которую листаешь кнопками, с фильтрами по цене, выгоде, навару, бренду и типу."""
import asyncio
import logging
import struct
import time
import zlib
from contextlib import suppress
from html import escape

import aiohttp
from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import (BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
                           InputMediaPhoto, KeyboardButton, Message, ReplyKeyboardMarkup)

from . import catalog, views
from .deals import Deal

log = logging.getLogger("feed")
NOTICE_GAP = 120  # не чаще одного уведомления в две минуты
BTN_FEED, BTN_LIST = "🛍 Лента", "📋 Мои запросы"
MENU = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=BTN_FEED), KeyboardButton(text=BTN_LIST)]],
                           resize_keyboard=True, is_persistent=True)

PRICES = [3000, 5000, 10000, 20000, 50000, 0]
PERCENTS = [0, 30, 40, 50, 70]
PROFITS = [0, 2000, 5000, 10000, 20000]
SORTS = {"new": "🕒 Новые", "percent": "🔥 Выгода", "profit": "📈 Навар", "price": "💰 Дешёвые"}
BRANDS = list(catalog.BRANDS)
KINDS = [*catalog.TYPES, *sorted(catalog.VAGUE)]


def _blank_png(w: int = 640, h: int = 480) -> bytes:
    """Серая картинка для вещей без фото: иначе карточку нельзя перелистнуть."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = (b"\0" + b"\x3a" * w) * h
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


BLANK = _blank_png()


def btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=f"f:{data}")


class Feed:
    def __init__(self, app):
        self.app, self.db = app, app.db
        self.notices: dict[int, tuple[float, int]] = {}  # чат -> (когда, id сообщения)
        self.pending: set[int] = set()
        self.router = Router()
        self._routes()

    # --- пополнение ---

    def add(self, chat_id: int, deal: Deal, header: str) -> None:
        profit = deal.resale.normal - deal.haggle.expected if deal.resale else None
        self.db.add_find(chat_id, deal.ad.id, brand=deal.brand, kind=deal.kind, price=deal.ad.price,
                         percent=deal.percent, profit=profit, text=views.deal_text(deal, header),
                         url=deal.ad.url, ebay=views.ebay_url(deal), images=deal.ad.images)
        self.pending.add(chat_id)

    async def notify(self, chat_id: int, force: bool = False) -> None:
        """Одно сообщение «новых находок: N»: прошлое удаляем, чтобы чат не засорялся."""
        at, old = self.notices.get(chat_id, (0.0, 0))
        if chat_id not in self.pending or (not force and time.time() - at < NOTICE_GAP):
            return
        self.pending.discard(chat_id)
        n = self.db.unseen(chat_id)
        if not n:
            return
        if old:
            with suppress(TelegramBadRequest):
                await self.app.bot.delete_message(chat_id, old)
        kb = InlineKeyboardMarkup(inline_keyboard=[[btn("🛍 Смотреть", "open")]])
        m = await self.app.bot.send_message(chat_id, f"🆕 Новых находок: {n}", reply_markup=kb)
        self.notices[chat_id] = (time.time(), m.message_id)

    # --- карточка ---

    def _card(self, chat_id: int, ad_id: int | None, image: int = 0):
        """(картинка, подпись, кнопки) для вещи ad_id или первой подходящей."""
        ids = self.db.find_ids(chat_id, self.db.filters(chat_id))
        if not ids:
            return None, "Под эти фильтры ничего нет.\nОслабь их или подожди новых находок.", InlineKeyboardMarkup(
                inline_keyboard=[[btn("⚙️ Фильтры", "menu"), btn("♻️ Сбросить", "reset")]])
        pos = ids.index(ad_id) if ad_id in ids else 0
        ad_id = ids[pos]
        f = self.db.find(chat_id, ad_id)
        images = f["images"]
        image = image % len(images) if images else 0
        caption = ("🆕 " if not f["seen"] else "") + f["text"]
        self.db.mark_seen(chat_id, ad_id)
        actions = [btn("💔 Убрать" if f["liked"] else "❤️ В избранное", f"like:{ad_id}"), btn("🗑 Скрыть", f"hide:{ad_id}")]
        extra = [btn("⚙️ Фильтры", "menu")]
        if len(images) > 1:
            extra.insert(0, btn(f"🖼 Фото {image + 1}/{len(images)}", f"img:{ad_id}:{image + 1}"))
        if self.app.legit:
            extra.append(InlineKeyboardButton(text="🔍 Легит", callback_data=f"legit:{ad_id}"))
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [btn("◀️", f"go:{ids[pos - 1]}"), btn(f"{pos + 1} из {len(ids)}", "nop"),
             btn("▶️", f"go:{ids[(pos + 1) % len(ids)]}")],
            [InlineKeyboardButton(text="🔗 На Куфар", url=f["url"]),
             InlineKeyboardButton(text="💲 Продажи eBay", url=f["ebay"])],
            actions, extra])
        return (images[image] if images else None), caption, kb

    async def _photo(self, url: str) -> BufferedInputFile:
        try:
            return BufferedInputFile(await self.app.kufar.image(url), "photo.jpg")
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
            return BufferedInputFile(BLANK, "blank.png")

    async def open(self, chat_id: int) -> None:
        if not self.db.has_finds(chat_id):
            await self.app.bot.send_message(
                chat_id, "Лента пока пустая. Добавь запрос, например /add nike до 50, или все бренды: /all 40",
                reply_markup=MENU)
            return
        url, caption, kb = self._card(chat_id, None)
        try:
            await self.app.bot.send_photo(chat_id, url or BufferedInputFile(BLANK, "blank.png"), caption=caption,
                                          reply_markup=kb)
        except TelegramBadRequest:  # Telegram сам не скачал фото: качаем и отдаём файлом
            photo = await self._photo(url) if url else BufferedInputFile(BLANK, "blank.png")
            await self.app.bot.send_photo(chat_id, photo, caption=caption, reply_markup=kb)

    async def show(self, m: Message, ad_id: int | None, image: int = 0) -> None:
        url, caption, kb = self._card(m.chat.id, ad_id, image)

        async def edit(photo):
            await self.app.bot.edit_message_media(
                InputMediaPhoto(media=photo, caption=caption, parse_mode="HTML"),
                chat_id=m.chat.id, message_id=m.message_id, reply_markup=kb)
        try:
            await edit(url or BufferedInputFile(BLANK, "blank.png"))
        except TelegramBadRequest as e:
            if "not modified" in str(e):
                return
            await edit(await self._photo(url) if url else BufferedInputFile(BLANK, "blank.png"))

    # --- фильтры ---

    async def _edit_menu(self, m: Message, text: str, rows: list) -> None:
        with suppress(TelegramBadRequest):  # нажали то, что уже выбрано
            await self.app.bot.edit_message_caption(chat_id=m.chat.id, message_id=m.message_id, caption=text,
                                                    reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))

    async def menu(self, m: Message) -> None:
        f = self.db.filters(m.chat.id)
        n = len(self.db.find_ids(m.chat.id, f))

        def row(key, options, label):
            return [btn(("✅" if f[key] == o else "") + label(o), f"set:{key}:{o}") for o in options]

        rub = lambda k: str(k // 100)  # noqa: E731
        text = (f"⚙️ <b>Фильтры</b>, подходит: {n}\n\n"
                "1 ряд: цена до, BYN\n2 ряд: выгода от, %\n3 ряд: навар от, BYN\n\n"
                f"Бренд: {escape(f['brand'] or 'все')}\nВещь: {f['kind'] or 'все'}")
        await self._edit_menu(m, text, [
            row("price", PRICES, lambda o: rub(o) if o else "любая"),
            row("percent", PERCENTS, lambda o: f"{o}%" if o else "любая"),
            row("profit", PROFITS, lambda o: "+" + rub(o) if o else "любой"),
            row("sort", list(SORTS)[:2], SORTS.get), row("sort", list(SORTS)[2:], SORTS.get),
            [btn("👕 Бренд", "brands"), btn("🧥 Вещь", "kinds"),
             btn(("✅" if f["liked"] else "") + "❤️ Избранное", f"set:liked:{0 if f['liked'] else 1}")],
            [btn("♻️ Сбросить", "reset"), btn(f"👀 Показать ({n})", "done")]])

    async def pick(self, m: Message, key: str, names: list[str], title: str) -> None:
        counts = self.db.find_counts(m.chat.id, key)
        items = [btn(f"{name} ({counts[name]})", f"set:{key}:{i}") for i, name in enumerate(names) if name in counts]
        rows = [[btn("Все", f"set:{key}:-1"), btn("↩️ Назад", "menu")]]
        rows += [items[i:i + 3] for i in range(0, len(items), 3)]
        await self._edit_menu(m, title, rows)

    def _set(self, chat_id: int, key: str, raw: str) -> None:
        f = self.db.filters(chat_id)
        if key == "sort":
            f[key] = raw if raw in SORTS else "new"
        elif key in ("brand", "kind"):
            names = BRANDS if key == "brand" else KINDS
            f[key] = names[int(raw)] if 0 <= int(raw) < len(names) else ""
        elif key in f:
            f[key] = int(raw)
        self.db.set_filters(chat_id, f)

    # --- кнопки ---

    def _routes(self) -> None:
        r = self.router

        @r.message(Command("feed"))
        @r.message(F.text == BTN_FEED)
        async def feed(m: Message):
            await self.open(m.chat.id)

        @r.callback_query(F.data.startswith("f:"))
        async def press(c: CallbackQuery):
            m, chat = c.message, c.message.chat.id
            action, *args = c.data.split(":")[1:]
            note = None
            if action == "open":
                self.notices.pop(chat, None)
                await c.answer()
                await self.open(chat)
                with suppress(TelegramBadRequest):
                    await self.app.bot.delete_message(chat, m.message_id)
                return
            if action == "go":
                await self.show(m, int(args[0]))
            elif action == "img":
                await self.show(m, int(args[0]), int(args[1]))
            elif action == "like":
                note = "В избранном ❤️" if self.db.toggle_like(chat, int(args[0])) else "Убрал из избранного"
                await self.show(m, int(args[0]))
            elif action == "hide":
                ids = self.db.find_ids(chat, self.db.filters(chat))
                i = ids.index(int(args[0])) if int(args[0]) in ids else -1
                self.db.hide_find(chat, int(args[0]))
                note = "Скрыл"
                await self.show(m, ids[(i + 1) % len(ids)] if ids else None)
            elif action == "menu":
                await self.menu(m)
            elif action == "brands":
                await self.pick(m, "brand", BRANDS, "👕 Выбери бренд")
            elif action == "kinds":
                await self.pick(m, "kind", KINDS, "🧥 Выбери вещь")
            elif action == "set":
                self._set(chat, args[0], args[1])
                await self.menu(m)
            elif action == "reset":
                self.db.set_filters(chat, {})
                await self.menu(m)
            elif action == "done":
                await self.show(m, None)
            with suppress(TelegramBadRequest):
                await c.answer(note)
