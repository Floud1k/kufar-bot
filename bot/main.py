import asyncio
import logging
import time
from collections import Counter, defaultdict
from contextlib import suppress
from io import BytesIO

import aiohttp
from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandObject
from aiogram.types import BotCommand, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from . import catalog, config, luck, tech, views
from .db import DB, NEW_AGE
from .deals import (DEFAULT_DISCOUNT, TECH_DISCOUNT, Deal, Query, Watch, classify, evaluate, explain, is_shop,
                    parse_watch)
from .kufar import ITEM_RE, Ad, Kufar, KufarError
from .pricing import find_market, listed_time
from .feed import BTN_LIST, MENU, Feed
from .legit import MAX_PHOTOS, LegitChecker, LegitError

log = logging.getLogger("bot")
FIRST_BATCH = 5  # сколько лучших находок прислать сразу после /add
AUTO_BATCH = 5   # сколько находок вне запросов слать за один круг, остальные уйдут в следующий


class Access(BaseMiddleware):
    def __init__(self, allowed: frozenset[int]):
        self.allowed = allowed

    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        if user and user.id in self.allowed:
            return await handler(event, data)
        text = f"Нет доступа. Твой ID: {user.id if user else '?'}\nВпиши его в ALLOWED_USERS в .env и перезапусти бота."
        await event.answer(text)


class App:
    def __init__(self, cfg: config.Config, bot: Bot, db: DB, kufar: Kufar, legit: LegitChecker | None):
        self.cfg, self.bot, self.db, self.kufar, self.legit = cfg, bot, db, kufar, legit
        self.photos: dict[int, list[str]] = defaultdict(list)
        self.captions: dict[int, str] = {}
        self.prompts: dict[int, asyncio.Task] = {}
        self.busy: set[int] = set()
        self.refreshing: set[int] = set()
        self.luck_at = 0                       # какой особый запрос следующий
        self.luck_seen: set[tuple] = set()     # что уже проверяли на «удачу»
        self.feed = Feed(self)
        self.commands = Router()
        self.router = Router()
        # Лента первой: в commands последним стоит обработчик «Не понял», он ловит любой текст
        self.router.include_routers(self.feed.router, self.commands)
        self._routes()

    # --- поиск ---

    def deals_for(self, watch: Watch, ads: list[Ad]) -> list[Deal]:
        deals, comps = [], {}
        hide_fakes = not self.db.shows_fakes(watch.chat_id)
        since = self.db.only_new(watch.chat_id)
        for ad in {a.id: a for a in ads}.values():
            if self.db.was_sent(watch.chat_id, ad) or not self.db.is_fresh(ad, since) \
                    or not (found := classify(ad)):
                continue
            if found not in comps:
                comps[found] = self.db.comps(*found)
            if deal := evaluate(watch, ad, comps[found], hide_fakes):
                deals.append(deal)
        return deals

    def auto_deals(self, chat_id: int, watches: list[Watch], ads: list[Ad]) -> list[Deal]:
        """Выгодное из всего, что попалось в поиске, даже мимо запроса. Слова с минусом уважаем."""
        percent = self.db.auto(chat_id)
        if not percent:
            return []
        minus = sorted({w for x in watches for w in Query.parse(x.query).minus})
        any_item = Watch(0, chat_id, " ".join(f"-{w}" for w in minus), None, percent)
        return sorted(self.deals_for(any_item, ads), key=lambda d: (d.too_cheap, -(d.percent or 0)))

    async def send_lucky(self, chat_id: int, ads: list[Ad]) -> None:
        """Продавец не в теме и цена низкая. Порог пали здесь не действует: ради таких вещей и ищем."""
        if not self.db.luck(chat_id):
            return
        any_item = Watch(0, chat_id, "", None, None)
        since = self.db.only_new(chat_id)
        sent = 0
        for ad in {a.id: a for a in ads}.values():
            key = (chat_id, ad.id, ad.price)
            found = classify(ad)
            if sent >= AUTO_BATCH or key in self.luck_seen or not found or found[1] in tech.KINDS \
                    or self.db.was_sent(chat_id, ad) \
                    or not self.db.is_fresh(ad, since):
                continue
            sellers = self.db.seller_ads(ad.seller)
            if luck.reasons(ad, found[0], sellers)[0] < luck.NEED - 1:
                continue
            deal = evaluate(any_item, ad, self.db.comps(*found), hide_fakes=False)
            cheap = deal and (ad.price < catalog.fake_below(*found) or (deal.percent or 0) >= DEFAULT_DISCOUNT)
            if not cheap:
                continue
            self.luck_seen.add(key)
            # В поиске описание бывает обрезано, а «реплика» часто в конце: читаем целиком
            try:
                page = await self.kufar.item(ad.id)
            except KufarError:
                page = None
            if page and page.body:
                ad.body = page.body
            score, why = luck.reasons(ad, found[0], sellers)
            if score < luck.NEED or classify(ad) != found or is_shop(ad):
                continue
            await self.send_deal(chat_id, deal, views.luck_header(why))
            sent += 1

    async def hunt(self) -> None:
        """Каждый круг несколько запросов из списка «удачи», по очереди."""
        chats = {w.chat_id for w in self.db.watches()} & self.cfg.allowed_users
        chats = [c for c in chats if self.db.luck(c)]
        if not chats:
            return
        for _ in range(luck.PER_ROUND):
            query = luck.QUERIES[self.luck_at % len(luck.QUERIES)]
            self.luck_at += 1
            try:
                ads = await self.fetch(query)
            except KufarError as e:
                log.warning("%s: %s", query, e)
                continue
            for chat_id in chats:
                try:
                    await self.send_lucky(chat_id, ads)
                    await self.feed.notify(chat_id)
                except TelegramForbiddenError:
                    log.warning("чат %s заблокировал бота", chat_id)

    async def fetch(self, query: str, pages: int = 1) -> list[Ad]:
        ads = await self.kufar.search(query, pages=pages)
        for ad in ads:
            self.db.save_ad(ad)
        return ads

    def in_feed(self, chat_id: int) -> bool:
        return self.db.pref(chat_id, "push", "off") != "on"

    async def deliver(self, chat_id: int, deals: list[Deal], cap: int, header: str = "") -> None:
        """В ленту кладём всё, отдельными сообщениями шлём только cap лучших."""
        if self.in_feed(chat_id):
            cap = len(deals)
        for deal in deals[:cap]:
            await self.send_deal(chat_id, deal, header)
        for deal in deals[cap:]:
            self.db.mark_sent(chat_id, deal.ad)

    def backfill(self) -> None:
        """После обновления со старой версии кладём в ленту то, что уже присылали сообщениями."""
        for chat_id in self.cfg.allowed_users:
            if self.db.pref(chat_id, "backfilled"):
                continue
            self.db.set_pref(chat_id, "backfilled", "1")
            for ad in self.db.sent_ads(chat_id):
                found = classify(ad)
                if found and (deal := evaluate(Watch(0, chat_id, "", None, None), ad, self.db.comps(*found))):
                    self.feed.add(chat_id, deal, "")
            self.feed.pending.pop(chat_id, None)

    async def send_deal(self, chat_id: int, deal: Deal, header: str = "") -> None:
        buttons = [InlineKeyboardButton(text="Открыть", url=deal.ad.url)]
        if self.legit and deal.kind not in tech.KINDS:
            buttons.append(InlineKeyboardButton(text="🔍 Легит-чек", callback_data=f"legit:{deal.ad.id}"))
        kb = InlineKeyboardMarkup(inline_keyboard=[
            buttons, [InlineKeyboardButton(text="💲 За сколько продали на eBay", url=views.ebay_url(deal))]])
        text = views.deal_text(deal, header)
        if self.db.was_sent(chat_id, deal.ad):  # успел отправить параллельный поиск
            return
        self.db.mark_sent(chat_id, deal.ad)
        if self.in_feed(chat_id):
            self.feed.add(chat_id, deal, header)
            return
        for _ in range(3):
            try:
                if deal.ad.images:
                    try:
                        await self.bot.send_photo(chat_id, deal.ad.images[0], caption=text[:1024], reply_markup=kb)
                    except TelegramBadRequest:  # Telegram не смог скачать фото
                        await self.bot.send_message(chat_id, text, reply_markup=kb)
                else:
                    await self.bot.send_message(chat_id, text, reply_markup=kb)
                return
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)

    async def start_watch(self, watch: Watch) -> int:
        """Собирает рыночные цены и шлёт лучшее из того, что уже висит."""
        brand = catalog.brand_of(watch.search)
        ads = await self.fetch(watch.search, pages=3)
        everything = list(ads)
        kind = catalog.type_of(watch.search)
        # Для точного сравнения нужны ещё вещи того же бренда и типа
        for extra in (f"{brand} {kind}" if kind else None, brand):
            if brand and extra and catalog.norm(extra) != watch.search:
                everything += await self.fetch(extra, pages=3)
        deals = self.deals_for(watch, ads)
        deals.sort(key=lambda d: (d.too_cheap, -(d.percent or 0), d.ad.price))
        await self.deliver(watch.chat_id, deals, FIRST_BATCH)
        autos = self.auto_deals(watch.chat_id, [watch], everything)
        await self.deliver(watch.chat_id, autos, AUTO_BATCH, views.AUTO_HEADER)
        await self.feed.notify(watch.chat_id)
        return len(deals)

    async def poll_once(self) -> None:
        groups: dict[str, list[Watch]] = defaultdict(list)
        for w in self.db.watches():
            if w.chat_id in self.cfg.allowed_users:
                groups[w.search].append(w)
        for query, watches in groups.items():
            try:
                ads = await self.fetch(query)
            except KufarError as e:
                log.warning("%s: %s", query, e)
                continue
            chats: dict[int, list[Watch]] = defaultdict(list)
            for w in watches:
                chats[w.chat_id].append(w)
            for chat_id, own in chats.items():
                try:
                    await self.process(chat_id, own, ads)
                except TelegramForbiddenError:
                    log.warning("чат %s заблокировал бота", chat_id)

    async def process(self, chat_id: int, watches: list[Watch], ads: list[Ad]) -> None:
        await self.send_lucky(chat_id, ads)
        for w in watches:
            for deal in self.deals_for(w, ads):
                await self.send_deal(chat_id, deal)
        for deal in self.auto_deals(chat_id, watches, ads)[:AUTO_BATCH]:
            await self.send_deal(chat_id, deal, views.AUTO_HEADER)
        await self.feed.notify(chat_id)

    def why_skipped(self, chat_id: int, ad: Ad) -> str:
        found = explain(ad)
        if isinstance(found, str):
            return found
        if not ad.price:
            return "нет цены"
        if is_shop(ad):
            return "магазин"
        if not self.db.shows_fakes(chat_id) and ad.price < catalog.fake_below(*found):
            return "слишком дёшево для оригинала"
        if not self.db.is_fresh(ad, self.db.only_new(chat_id)):
            return "выложено до команды /new"
        return "дорого, маленькая скидка или другая вещь"

    async def refresh(self, chat_id: int) -> str:
        """Проверить всё прямо сейчас и объяснить, что нашлось и что отсеялось."""
        section = self.db.section(chat_id)
        groups: dict[str, list[Watch]] = defaultdict(list)
        for w in self.db.watches(chat_id):
            if tech.watch_section(w.search) == section:  # второй раздел не ждём, он обновится по кругу сам
                groups[w.search].append(w)
        if not groups and section == "tech":
            return "По железу у тебя нет запросов. Включи всё сразу: /pc, или что-то одно: /add rtx 3060 до 500"
        if not groups:
            return "У тебя нет запросов, поэтому искать нечего. Добавь, например: /add nike до 50, или все бренды: /all 40"
        pages = 3 if len(groups) <= 10 else 1  # мало запросов: смотрим глубже, чтобы захватить все сутки
        day_ago, failed = time.time() - NEW_AGE, 0
        new, old, undated = {}, set(), set()
        reasons: Counter = Counter()
        for query, watches in groups.items():
            try:
                ads = await self.fetch(query, pages)
            except KufarError as e:
                log.warning("%s: %s", query, e)
                failed += 1
                continue
            before = {ad.id for ad in ads if self.db.was_sent(chat_id, ad)}
            await self.process(chat_id, watches, ads)
            for ad in ads:
                if not listed_time(ad):
                    undated.add(ad.id)
                elif self.db.listed_at(ad) >= day_ago and ad.id not in new:
                    new[ad.id] = ad
                    if ad.id in before:
                        old.add(ad.id)
        added = 0
        for ad in new.values():
            if ad.id in old:
                continue
            if self.db.was_sent(chat_id, ad):
                added += 1
            else:
                reasons[self.why_skipped(chat_id, ad)] += 1
        lines = [f"🔄 <b>{'💻' if section == 'tech' else '👕'} Проверил запросов: {len(groups) - failed}</b>", f"Выложено за сутки: {len(new)}",
                 f"✅ Добавил сейчас: {added}", f"👀 Находил раньше: {len(old)}"]
        if reasons:
            lines.append(f"🚫 Не подошло: {sum(reasons.values())}")
            lines += [f"   • {views.escape(r)}: {n}" for r, n in reasons.most_common()]
        if undated:
            lines.append(f"❔ Без даты от Куфара: {len(undated)}")
        if failed:
            lines.append(f"⚠️ Куфар не ответил по запросам: {failed}")
        return "\n".join(lines)

    async def poll_forever(self) -> None:
        while True:
            try:
                await self.poll_once()
                await self.hunt()
                self.db.cleanup()
            except Exception:
                log.exception("ошибка в цикле поиска")
            await asyncio.sleep(self.cfg.poll_interval)

    # --- легит-чек ---

    async def run_check(self, m: Message, user_id: int, load) -> None:
        """load() возвращает (фото, описание)."""
        if not self.legit:
            await m.answer("Легит-чек выключен: в .env нет ANTHROPIC_API_KEY")
            return
        if user_id in self.busy:
            await m.answer("Предыдущая проверка ещё идёт")
            return
        if self.db.checks_today(user_id) >= self.cfg.legit_daily_limit:
            await m.answer(f"Лимит {self.cfg.legit_daily_limit} проверок в сутки исчерпан")
            return
        self.busy.add(user_id)
        status = await m.answer("Смотрю фото, это займёт до пары минут…")
        try:
            photos, details = await load()
            if not photos:
                raise LegitError("Фото не загрузились. Пришли их мне сюда картинками")
            self.db.add_check(user_id)
            text = views.verdict_text(await self.legit.check(photos, details))
        except (LegitError, KufarError) as e:
            text = f"Не получилось: {e}"
        except Exception:
            log.exception("ошибка легит-чека")
            text = "Не получилось проверить, подробности в логе бота"
        finally:
            self.busy.discard(user_id)
        await status.edit_text(text)

    async def load_ad(self, ad_id: int) -> tuple[list[bytes], str]:
        ad = self.db.ad(ad_id)
        try:
            page = await self.kufar.item(ad_id)  # там полное описание и все фото
        except KufarError:
            page = None
        if page and page.images:
            if ad:
                page.subject, page.price = page.subject or ad.subject, page.price or ad.price
                page.category, page.hint = ad.category, ad.hint
                page.condition, page.body = ad.condition, page.body or ad.body
            ad = page
        if not ad:
            raise LegitError("Не смог открыть объявление. Пришли фото вещи картинками")
        results = await asyncio.gather(*(self.kufar.image(u) for u in ad.images[:MAX_PHOTOS]), return_exceptions=True)
        details = f"Название: {ad.subject}\nЦена: {views.money(ad.price) if ad.price else 'не указана'}\n"
        if ad.condition:
            details += f"Состояние: {ad.condition}\n"
        found = classify(ad)
        market = find_market(ad, *found, self.db.comps(*found)) if found else None
        if market:
            details += f"Обычно за похожие ({market.label}) просят: {views.money(market.price)}\n"
        return [r for r in results if isinstance(r, bytes)], details + f"Описание: {ad.body[:3000]}"

    async def load_uploaded(self, file_ids: list[str], caption: str) -> tuple[list[bytes], str]:
        photos = []
        for fid in file_ids:
            buf = BytesIO()
            await self.bot.download(fid, destination=buf)
            photos.append(buf.getvalue())
        return photos, caption

    async def prompt_photos(self, m: Message) -> None:
        await asyncio.sleep(1.5)  # ждём, пока придёт весь альбом
        n = len(self.photos[m.chat.id])
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=f"🔍 Проверить ({n})", callback_data="photos:go"),
            InlineKeyboardButton(text="Сбросить", callback_data="photos:reset")]])
        await m.answer(f"Фото: {n} из {MAX_PHOTOS}. Можешь докинуть ещё или проверяй.", reply_markup=kb)

    # --- команды ---

    def _routes(self) -> None:
        r = self.commands

        @r.message(Command("start", "help"))
        async def help_(m: Message):
            await m.answer(views.HELP, reply_markup=MENU)

        @r.message(Command("brands"))
        async def brands(m: Message):
            await m.answer("Знаю бренды:\n" + ", ".join(catalog.BRANDS) + "\n\nДобавить свой: файл bot/catalog.py")

        @r.message(Command("add"))
        async def add(m: Message, command: CommandObject):
            try:
                query, max_price, discount, min_price = parse_watch(command.args or "")
            except ValueError as e:
                await m.answer(str(e))
                return
            if not catalog.brand_of(Query.parse(query).text) and not tech.target(Query.parse(query).text):
                await m.answer("Не вижу в запросе знакомого бренда или железа. Список брендов: /brands\n"
                               "Для железа: /add rtx 3060 до 500, /add ноутбук -25%")
                return
            watch = self.db.add_watch(m.chat.id, query, max_price, discount, min_price)
            self.db.set_section(m.chat.id, tech.watch_section(watch.search))
            await m.answer(f"Слежу: {views.escape(views.watch_text(watch))}\nСобираю цены и смотрю, что уже висит…")
            try:
                n = await self.start_watch(watch)
            except KufarError as e:
                await m.answer(f"{e}. Отслеживание сохранено, продолжу сам.")
                return
            if n and self.in_feed(m.chat.id):
                await m.answer(f"Подходит {n}, всё в ленте. Выложено за сутки, не смотрел: {self.db.unseen(m.chat.id)}.")
            elif n > FIRST_BATCH:
                await m.answer(f"Подходит {n}, прислал {FIRST_BATCH} лучших. Дальше буду слать только новые.")
            elif n == 0:
                await m.answer("Сейчас ничего подходящего. Напишу, как только появится.")

        @r.message(Command("all"))
        async def add_all(m: Message, command: CommandObject):
            digits = (command.args or "50").strip(" -%")
            if not digits.isdigit() or not 5 <= int(digits) <= 95:
                await m.answer("Напиши скидку от 5 до 95, например /all 50")
                return
            self.db.set_section(m.chat.id, "wear")
            watches = [self.db.add_watch(m.chat.id, b, None, int(digits)) for b in catalog.BRANDS]
            await m.answer(f"Слежу за {len(watches)} брендами, скидка от {digits}%. "
                           "Несколько минут собираю цены, потом пришлю самое выгодное.")
            await self.start_all(m, watches)

        @r.message(Command("pc"))
        async def pc(m: Message, command: CommandObject):
            arg = (command.args or str(TECH_DISCOUNT)).strip(" -%").lower()
            if arg in ("off", "выкл"):
                n = sum(self.db.del_watch(m.chat.id, w.id) for w in self.db.watches(m.chat.id)
                        if w.query in tech.QUERIES)
                await m.answer(f"Выключил поиск железа, убрал запросов: {n}. Включить: /pc")
                return
            if not arg.isdigit() or not 5 <= int(arg) <= 95:
                await m.answer("Напиши скидку от 5 до 95, например /pc 25. Выключить: /pc off")
                return
            self.db.set_section(m.chat.id, "tech")
            watches = [self.db.add_watch(m.chat.id, q, None, int(arg)) for q in tech.QUERIES]
            await m.answer(f"💻 Слежу за железом и ноутбуками, скидка от {arg}%: {', '.join(tech.KINDS)}.\n"
                           "Пару минут собираю цены, потом покажу самое выгодное.")
            await self.start_all(m, watches)

        @r.message(Command("auto"))
        async def auto(m: Message, command: CommandObject):
            arg = (command.args or "").strip(" -%").lower()
            if arg in ("off", "выкл", "0"):
                self.db.set_auto(m.chat.id, 0)
                await m.answer("Выключил. Присылаю только то, что подходит под запросы.")
            elif arg.isdigit() and 5 <= int(arg) <= 95:
                self.db.set_auto(m.chat.id, int(arg))
                await m.answer(f"Буду сам кидать всё, что на {int(arg)}% и больше дешевле похожих.")
            else:
                now = self.db.auto(m.chat.id)
                await m.answer(f"Сейчас: {f'от {now}%' if now else 'выключено'}. Поменять: /auto 40 или /auto off")

        @r.message(Command("new"))
        async def new(m: Message, command: CommandObject):
            on = (command.args or "").strip().lower() != "off"
            self.db.set_only_new(m.chat.id, on)
            await m.answer("Включил. Шлю только то, что выложат с этой минуты, старое не трогаю.\n"
                           "Начать отсчёт заново: /new\nВыключить: /new off" if on else
                           "Выключил. Снова шлю и то, что уже висит.")

        @r.message(Command("push"))
        async def push(m: Message, command: CommandObject):
            arg = (command.args or "").strip().lower()
            if arg in ("on", "off"):
                self.db.set_pref(m.chat.id, "push", arg)
            await m.answer("Собираю находки в ленту: /feed\nСлать каждую отдельным сообщением: /push on"
                           if self.in_feed(m.chat.id) else "Шлю каждую находку отдельно. Вернуть ленту: /push off")

        @r.message(Command("luck"))
        async def luck_(m: Message, command: CommandObject):
            arg = (command.args or "").strip().lower()
            if arg in ("on", "off"):
                self.db.set_luck(m.chat.id, arg == "on")
            await m.answer("🍀 Ищу продавцов, которые не знают, что продают. Выключить: /luck off"
                           if self.db.luck(m.chat.id) else "🍀 Выключено. Включить: /luck on")

        @r.message(Command("pal"))
        async def pal(m: Message, command: CommandObject):
            arg = (command.args or "").strip().lower()
            if arg in ("on", "off"):
                self.db.set_show_fakes(m.chat.id, arg == "on")
            on = self.db.shows_fakes(m.chat.id)
            await m.answer("Показываю и то, что слишком дёшево для оригинала. Скрыть: /pal off" if on else
                           "Скрываю то, что слишком дёшево для оригинала. Показывать: /pal on")

        @r.message(Command("list"))
        @r.message(F.text == BTN_LIST)
        async def list_(m: Message):
            ws = self.db.watches(m.chat.id)
            if not ws:
                await m.answer("Пока ничего не отслеживаю. Пример: /add nike кроссовки до 150")
                return
            rows = [[InlineKeyboardButton(text="❌ " + views.watch_text(w)[:55], callback_data=f"del:{w.id}")]
                    for w in ws[:90]]
            await m.answer("Отслеживаю. Нажми, чтобы удалить:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))

        @r.message(Command("clear"))
        async def clear(m: Message):
            await m.answer(f"Удалено: {self.db.clear(m.chat.id)}")

        @r.callback_query(F.data.startswith("del:"))
        async def delete(c: CallbackQuery):
            ok = self.db.del_watch(c.message.chat.id, int(c.data.split(":")[1]))
            await c.answer("Удалено" if ok else "Уже удалено")
            rows = [row for row in c.message.reply_markup.inline_keyboard if row[0].callback_data != c.data]
            with suppress(TelegramBadRequest):
                await c.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))

        @r.callback_query(F.data.startswith("legit:"))
        async def legit(c: CallbackQuery):
            await c.answer()
            ad_id = int(c.data.split(":")[1])
            await self.run_check(c.message, c.from_user.id, lambda: self.load_ad(ad_id))

        @r.message(F.photo)
        async def photo(m: Message):
            chat = m.chat.id
            if len(self.photos[chat]) < MAX_PHOTOS:
                self.photos[chat].append(m.photo[-1].file_id)
            if m.caption:
                self.captions[chat] = m.caption
            if old := self.prompts.get(chat):
                old.cancel()
            self.prompts[chat] = asyncio.create_task(self.prompt_photos(m))

        @r.callback_query(F.data.startswith("photos:"))
        async def photos(c: CallbackQuery):
            chat = c.message.chat.id
            if c.data == "photos:go" and c.from_user.id in self.busy:
                await c.answer("Предыдущая проверка ещё идёт")
                return
            ids, caption = self.photos.pop(chat, []), self.captions.pop(chat, "")
            await c.answer()
            if c.data == "photos:reset" or not ids:
                await c.message.answer("Пусто. Пришли фото вещи.")
                return
            await self.run_check(c.message, c.from_user.id, lambda: self.load_uploaded(ids, caption))

        @r.message(F.text.regexp(ITEM_RE, mode="search").as_("match"))
        async def link(m: Message, match):
            ad_id = int(match.group(1))
            await self.run_check(m, m.from_user.id, lambda: self.load_ad(ad_id))

        @r.message()
        async def other(m: Message):
            await m.answer("Не понял. Список команд: /help")

    async def start_all(self, m: Message, watches: list[Watch]) -> None:
        best: list[Deal] = []
        later: list[tuple[Watch, list[Ad]]] = []
        failed = 0
        for w in watches:
            try:
                found = await self.fetch(w.query, pages=3)
            except KufarError:
                failed += 1
                continue
            if w.query in tech.QUERIES:  # одна модель попадается в разных запросах: сначала соберём все цены
                later.append((w, found))
            else:
                best += self.deals_for(w, found)
        ready = {d.ad.id: d for w, found in later for d in self.deals_for(w, found)}
        best += ready.values()
        best.sort(key=lambda d: (d.too_cheap, -(d.percent or 0)))
        await self.deliver(m.chat.id, best, 10)
        text = (f"Готово. Нашёл {len(best)}, всё в ленте." if self.in_feed(m.chat.id) else
                f"Готово. Нашёл {len(best)}, прислал лучшие {min(10, len(best))}. Дальше только новые.")
        await self.feed.notify(m.chat.id)
        await m.answer(text + (f"\nКуфар не ответил по запросам: {failed}, доберу позже." if failed else ""))


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = config.load()
    bot = Bot(cfg.bot_token, default=DefaultBotProperties(parse_mode="HTML"))
    async with aiohttp.ClientSession(trust_env=True) as http:
        app = App(cfg, bot, DB(cfg.db_path), Kufar(http), LegitChecker() if cfg.legit_enabled else None)
        dp = Dispatcher()
        dp.message.outer_middleware(Access(cfg.allowed_users))
        dp.callback_query.outer_middleware(Access(cfg.allowed_users))
        dp.include_router(app.router)
        app.backfill()
        with suppress(Exception):  # меню команд рядом с полем ввода, без него тоже работает
            await bot.set_my_commands([BotCommand(command=c, description=d) for c, d in views.COMMANDS])
        poller = asyncio.create_task(app.poll_forever())
        try:
            await dp.start_polling(bot)
        finally:
            poller.cancel()


if __name__ == "__main__":
    asyncio.run(main())
