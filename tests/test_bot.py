import asyncio
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from aiohttp import web, ClientSession

from bot import catalog, kufar, luck, views
from bot.config import Config
from bot.db import DB
from bot.deals import Query, Watch, classify, evaluate, parse_watch
from bot.kufar import Ad, Kufar, parse_ad, parse_item_page
from bot.legit import LegitChecker, LegitError, Verdict
from bot.main import App
from bot.pricing import Comp, estimate_haggle, estimate_resale, find_market, model_words

JPG = b"\xff\xd8\xff" + b"0" * 50


FLOORS = dict(catalog.FAKE_BELOW)


@pytest.fixture(autouse=True)
def no_floors(monkeypatch):
    """Пороги пали проверяем отдельно, в остальных тестах цены условные."""
    monkeypatch.setattr(catalog, "FAKE_BELOW", {})


def comps(*prices, subject="Худи Stone Island", condition=""):
    return [Comp(1000 + i, subject, condition, p) for i, p in enumerate(prices)]


def ago(hours):
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def ad(id=1, subject="Худи Stone Island", price=10000, body="", **k):
    return Ad(id=id, subject=subject, body=body, price=price, url=f"https://www.kufar.by/item/{id}", **k)


@pytest.mark.parametrize("text,want", [
    ("stone island худи до 200 -40%", ("stone island худи", 20000, 40)),
    ("nike до 150р", ("nike", 15000, None)),
    ("nike 30%", ("nike", None, 30)),
    ("carhartt", ("carhartt", None, 40)),
    ("nike air max 90 до 100 byn", ("nike air max 90", 10000, None)),
])
def test_parse_watch(text, want):
    assert parse_watch(text) == (*want, None)


def test_parse_watch_empty():
    with pytest.raises(ValueError):
        parse_watch("до 100")


@pytest.mark.parametrize("subject,body,want", [
    ("Худи Stone Island", "", ("Stone Island", "худи")),
    ("Кроссовки найк", "", ("Nike", "кроссовки")),
    ("Nike Air Jordan 1 кроссовки", "", ("Jordan", "кроссовки")),
    ("Джинсовая куртка Levi's", "", ("Levi's", "куртка")),
    ("Футболка Polo Ralph Lauren", "", ("Ralph Lauren", "футболка")),
    ("Худи Nike", "оригинал, не паль", ("Nike", "худи")),
    ("Худи Nike", "не реплика, есть чек", ("Nike", "худи")),
    ("Худи Nike", "качественная реплика", None),
    ("Худи Nike", "Люкс копия 1:1", None),
    ("Худи Nike", "не оригинал", None),
    ("Чехол Nike для iphone", "", None),
    ("Детская куртка Nike", "", None),
    ("Худи черное", "nike adidas puma", None),
    ("Худи черное", "фирма Nike", ("Nike", "худи")),
    ("Обогреватель дизельный", "", None),
])
def test_classify(subject, body, want):
    assert classify(ad(subject=subject, body=body)) == want


def test_evaluate():
    market = comps(*[20000] * 10)
    w = Watch(1, 1, "stone island худи", None, 40)
    d = evaluate(w, ad(price=10000), market)
    assert d.percent == 50 and not d.too_cheap
    assert evaluate(w, ad(price=4000), market).too_cheap
    assert evaluate(w, ad(price=15000), market) is None
    assert evaluate(w, ad(price=0), market) is None
    assert evaluate(w, ad(price=10000), market[:3]) is None          # мало данных
    assert evaluate(w, ad(subject="Кепка Stone Island"), market) is None
    assert evaluate(w, ad(subject="Худи Nike"), market) is None
    cap = Watch(1, 1, "stone island", 12000, None)
    assert evaluate(cap, ad(price=10000), []) and evaluate(cap, ad(price=13000), []) is None
    model = Watch(1, 1, "nike air max", 20000, None)
    assert evaluate(model, ad(subject="Кроссовки Nike Air Max 90"), [])
    assert evaluate(model, ad(subject="Кроссовки Nike Dunk"), []) is None


RAW = {"ad_id": 1102362104, "subject": "Худи Nike", "body_short": "ок", "price_byn": "25000",
       "ad_link": "https://www.kufar.by/item/1102362104", "category": "8000",
       "ad_parameters": [{"p": "region", "vl": "Минск"}, {"p": "condition", "vl": "Б/у"}, {"p": "x", "vl": ["a", 1]}],
       "images": [{"media_storage": "rms", "path": "adim1/a.jpg"}, {"id": "1234", "yams_storage": True}]}


def test_parse_ad():
    a = parse_ad(RAW)
    assert (a.price, a.place, a.condition, a.body) == (25000, "Минск", "Б/у", "ок")
    assert a.images == ["https://rms.kufar.by/v1/gallery/adim1/a.jpg",
                        "https://yams.kufar.by/api/v1/kufar-ads/images/12/1234.jpg?rule=gallery"]


def test_parse_item_page():
    data = {"props": {"initialState": {"adView": {"data": {
        "subject": "Худи", "description": "текст", "price_byn": "5000",
        "images": {"gallery": ["https://rms.kufar.by/v1/gallery/a.jpg"]}}}}}}
    a = parse_item_page(7, f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>')
    assert (a.body, a.price, len(a.images)) == ("текст", 5000, 1)
    assert parse_item_page(7, "<html>") is None


@pytest.mark.parametrize("url,want", [
    ("https://www.kufar.by/item/1102362104", "1102362104"),
    ("глянь https://www.kufar.by/item/1102362104?rank=1", "1102362104"),
    ("https://www.kufar.by/vi/minsk/hudi/1102362104", "1102362104"),
])
def test_item_link(url, want):
    assert kufar.ITEM_RE.search(url).group(1) == want


async def test_search_paging_and_retry(monkeypatch):
    calls = []

    async def handler(req):
        calls.append(dict(req.query))
        if len(calls) == 1:
            return web.Response(status=429, headers={"Retry-After": "1"})
        pages = [] if "cursor" in req.query else [{"label": "next", "token": "T"}]
        return web.json_response({"ads": [RAW], "pagination": {"pages": pages}})

    app = web.Application()
    app.router.add_get("/s", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    monkeypatch.setattr(kufar, "SEARCH_URL", f"http://127.0.0.1:{port}/s")
    async with ClientSession() as s:
        ads = await Kufar(s, min_gap=0).search("nike", pages=3, max_price=10000)
    await runner.cleanup()
    assert len(ads) == 2 and len(calls) == 3
    assert calls[1]["prc"] == "r:0,10000" and calls[2]["cursor"] == "T"


VERDICT = Verdict(verdict="suspicious", confidence="low", item="Худи <b>", good_signs=["швы"],
                  bad_signs=["шрифт"], photos_to_request=["бирка"], summary="так себе")


def fake_claude(**k):
    r = NS(**{"stop_reason": "end_turn", "parsed_output": VERDICT, **k})
    return NS(beta=NS(messages=NS(parse=AsyncMock(return_value=r))))


async def test_legit():
    c = fake_claude()
    assert await LegitChecker(c).check([JPG, b"junk"], "x") is VERDICT
    content = c.beta.messages.parse.call_args.kwargs["messages"][0]["content"]
    assert [b["type"] for b in content] == ["image", "text"]
    with pytest.raises(LegitError):
        await LegitChecker(c).check([b"junk"], "x")
    with pytest.raises(LegitError):
        await LegitChecker(fake_claude(stop_reason="refusal", parsed_output=None)).check([JPG], "x")
    assert "&lt;b&gt;" in views.verdict_text(VERDICT)


async def test_request_shape_real_sdk():
    """Настоящий SDK собирает запрос: ловим ошибки в именах параметров и схеме."""
    import anthropic
    import httpx2
    seen = {}

    def reply(req):
        seen["body"], seen["beta"] = json.loads(req.content), req.headers.get("anthropic-beta")
        return httpx2.Response(200, json={
            "id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "stop_reason": "end_turn",
            "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1},
            "content": [{"type": "text", "text": VERDICT.model_dump_json()}]})

    client = anthropic.AsyncAnthropic(
        api_key="x", http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(reply)))
    assert await LegitChecker(client).check([JPG], "x") == VERDICT
    b = seen["body"]
    assert b["fallbacks"] == "default" and "server-side-fallback" in seen["beta"]
    assert b["output_config"]["effort"] == "medium" and b["output_config"]["format"]["type"] == "json_schema"


def make_app(tmp_path, ads, push=True):
    bot = AsyncMock()
    client = NS(search=AsyncMock(return_value=ads), item=AsyncMock(return_value=None), image=AsyncMock(return_value=JPG))
    cfg = Config("t", frozenset({5}), True, 60, 1, "")
    app = App(cfg, bot, DB(str(tmp_path / "t.db")), client, LegitChecker(fake_claude()))
    if push:
        app.db.set_pref(5, "push", "on")
    return app, bot, client


async def test_poll_sends_once_then_on_price_drop(tmp_path):
    ads = [ad(id=i, price=20000) for i in range(1, 12)] + [ad(id=99, price=9000)]
    app, bot, client = make_app(tmp_path, ads)
    app.db.add_watch(5, "stone island", None, 40)
    app.db.add_watch(6, "stone island", None, 40)  # нет доступа
    await app.poll_once()
    await app.poll_once()
    assert bot.send_message.await_count == 1 and bot.send_message.call_args.args[0] == 5
    client.search.return_value = [ad(id=99, price=7000)]
    await app.poll_once()
    assert bot.send_message.await_count == 2


async def test_check_limit(tmp_path):
    app, _, _ = make_app(tmp_path, [])
    app.db.save_ad(ad(id=9, images=["https://x/1.jpg"]))
    status = NS(edit_text=AsyncMock())
    m = NS(answer=AsyncMock(return_value=status))
    await app.run_check(m, 5, lambda: app.load_ad(9))
    assert "Есть сомнения" in status.edit_text.call_args.args[0]
    await app.run_check(m, 5, lambda: app.load_ad(9))
    assert "Лимит" in m.answer.call_args.args[0]


def test_every_brand_finds_itself():
    for b in catalog.BRANDS:
        assert catalog.brand_of(b.lower()) == b, b


@pytest.mark.parametrize("subject,want", [
    ("Nike Air Max 90", ("Nike", "кроссовки")),
    ("Генератор Diesel 5 кВт", None),
    ("Stone Island компас", None),
])
def test_only_clothes(subject, want):
    assert classify(ad(subject=subject)) == want


async def test_commands_through_dispatcher(tmp_path):
    """Прогоняем команды через настоящий диспетчер aiogram, Telegram подменён."""
    from datetime import datetime

    from aiogram import Bot, Dispatcher
    from aiogram.client.default import DefaultBotProperties
    from aiogram.types import CallbackQuery, Chat, Message, PhotoSize, Update, User
    from bot.main import Access

    sent = []
    bot = Bot("1:a", default=DefaultBotProperties(parse_mode="HTML"))

    def msg(text=None, **k):
        return Message(message_id=1, date=datetime.now(), chat=Chat(id=5, type="private"),
                       from_user=k.pop("user", User(id=5, is_bot=False, first_name="x")), text=text, **k)

    async def call(bot_, method, timeout=None):
        sent.append(method)
        return True if "Answer" in type(method).__name__ else msg("ok").as_(bot)

    bot.session = AsyncMock(side_effect=call)
    ads = [ad(id=i, price=20000) for i in range(1, 12)] + [ad(id=1102362104, price=9000, images=["https://x/1.jpg"])]
    app, _, _ = make_app(tmp_path, ads)
    app.bot = bot
    app.load_uploaded = AsyncMock(return_value=([JPG], ""))
    app.cfg = Config("t", frozenset({5}), True, 60, 99, "")
    dp = Dispatcher()
    dp.message.outer_middleware(Access(app.cfg.allowed_users))
    dp.callback_query.outer_middleware(Access(app.cfg.allowed_users))
    dp.include_router(app.router)

    async def feed(**k):
        sent.clear()
        await dp.feed_update(bot, Update(update_id=1, **k))
        return " | ".join(str(getattr(m, "text", None) or getattr(m, "caption", None) or "") for m in sent)

    assert "/add" in await feed(message=msg("/start"))
    assert "Нет доступа. Твой ID: 7" in await feed(message=msg("/start", user=User(id=7, is_bot=False, first_name="y")))
    assert "55% дешевле" in await feed(message=msg("/add stone island -40%"))
    assert "бренда" in await feed(message=msg("/add штаны до 10"))
    assert "Есть сомнения" in await feed(message=msg("глянь https://www.kufar.by/item/1102362104"))
    assert "Не понял" in await feed(message=msg("привет"))

    def press(data):
        return CallbackQuery(id="1", from_user=User(id=5, is_bot=False, first_name="x"), chat_instance="1",
                             data=data, message=msg("x"))

    assert "Есть сомнения" in await feed(callback_query=press("legit:1102362104"))
    for i in range(3):
        await feed(message=msg(photo=[PhotoSize(file_id=str(i), file_unique_id=str(i), width=1, height=1)]))
    await asyncio.sleep(1.7)
    assert [m.text for m in sent] == ["Фото: 3 из 10. Можешь докинуть ещё или проверяй."]
    assert "Есть сомнения" in await feed(callback_query=press("photos:go"))
    assert "Готово" in await feed(message=msg("/all 50"))
    assert "от 40%" in await feed(message=msg("/auto"))
    assert "30%" in await feed(message=msg("/auto 30"))
    assert "отдельно" in await feed(message=msg("/push on"))
    assert "с этой минуты" in await feed(message=msg("/new"))
    assert "Выключил" in await feed(message=msg("/new off"))
    assert "Выключено" in await feed(message=msg("/luck off"))
    assert "Ищу" in await feed(message=msg("/luck on"))
    assert "Показываю" in await feed(message=msg("/pal on"))
    assert "Скрываю" in await feed(message=msg("/pal off"))
    assert "Выключил" in await feed(message=msg("/auto off"))
    assert "Отслеживаю" in await feed(message=msg("/list"))
    assert "Отслеживаю" in await feed(message=msg("📋 Мои запросы"))
    assert "Проверил запросов" in await feed(message=msg("🔄 Обновить"))
    assert "Лента пока пустая" in await feed(message=msg("🛍 Лента"))
    assert "Удалено" in await feed(message=msg("/clear"))


async def test_setup_wizard(tmp_path, monkeypatch):
    from pathlib import Path

    from bot import setup
    example = Path(".env.example").read_text(encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    Path(".env.example").write_text(example, encoding="utf-8")

    async def tg(http, token, method, **p):
        if method == "getMe":
            return {"ok": token == "1:good", "result": {"username": "b"}}
        return {"ok": True, "result": [
            {"update_id": 1, "message": {"from": {"id": 7, "first_name": "Чужой"}}},
            {"update_id": 2, "message": {"from": {"id": 5, "first_name": "Я"}}}]}

    monkeypatch.setattr(setup, "tg", tg)
    answers = iter(["мусор", "1:bad", "1:good", "н", "д", "sk-x"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    await setup.main()
    env = setup.read_env(Path(".env").read_text(encoding="utf-8"))
    assert (env["BOT_TOKEN"], env["ALLOWED_USERS"], env["ANTHROPIC_API_KEY"]) == ("1:good", "5", "sk-x")
    assert env["POLL_INTERVAL"] == "60"
    await setup.main()  # второй запуск ничего не спрашивает


def test_parse_exact_args():
    q, hi, disc, lo = parse_watch("Nike «Air Max 90» -красные размер 42,5 от 50 до 200 -30%")
    assert (hi, disc, lo) == (20000, 30, 5000)
    p = Query.parse(q)
    assert (p.text, p.phrases, p.minus, p.sizes) == ("nike air max 90", ("air max 90",), ("красные",), {"42.5"})
    for bad in ("nike размер бла", "nike от 300 до 200", "-красный"):
        with pytest.raises(ValueError):
            parse_watch(bad)


@pytest.mark.parametrize("query,subject,body,size,ok", [
    ("nike dunk", "Кроссовки Nike Dunk Low", "", "", True),
    ("nike dunk", "Кроссовки Nike Air Max", "", "", False),
    ("nike air max 90", "Кроссовки найк аир макс 90", "", "", True),
    ("nike air max 90", "Кроссовки Nike Air Max 95", "винтаж 1990", "", False),
    ("nike ветровка", "Пуховик Nike", "", "", False),
    ("nike ветровка", "Ветровка Nike", "", "", True),
    ("nike куртка", "Ветровка Nike", "", "", True),
    ("nike худи", "Толстовка Nike", "", "", True),
    ("nike кепка", "Шапка Nike", "", "", False),
    ('nike "tech fleece"', "Худи Nike Tech-Fleece", "", "", True),
    ('nike "tech fleece"', "Худи Nike", "похоже на tech fleece", "", False),
    ("nike худи -красный", "Худи Nike", "цвет красное", "", False),
    ("nike худи -красный", "Худи Nike", "черное", "", True),
    ("nike худи -jordan", "Худи Nike", "", "", True),
    ("nike худи размер:l", "Худи Nike", "", "50 (L)", True),
    ("nike худи размер:л", "Худи Nike", "", "50 (L)", True),
    ("nike худи размер:l", "Худи Nike", "", "52 (XL)", False),
    ("nike худи размер:xxl", "Худи Nike 2XL", "", "", True),
    ("nike худи размер:s", "Худи Nike с капюшоном", "", "", False),
    ("nike худи размер:m", "Худи Nike", "Размер: М, оригинал", "", True),
    ("nike худи размер:48", "Худи Nike", "", "46-48", True),
])
def test_exact_match(query, subject, body, size, ok):
    w = Watch(1, 1, query, 99900, None)
    assert bool(evaluate(w, ad(subject=subject, body=body, size=size), [])) is ok


def test_min_price_and_old_db(tmp_path):
    import sqlite3
    p = str(tmp_path / "old.db")
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE watches(id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL, query TEXT NOT NULL,"
              " max_price INTEGER, discount INTEGER, UNIQUE(chat_id, query))")
    c.execute("INSERT INTO watches VALUES(1,5,'nike',10000,NULL)")
    c.commit(); c.close()
    db = DB(p)
    assert db.watches(5) == [Watch(1, 5, "nike", 10000, None, None)]
    w = db.add_watch(5, "nike", 10000, None, 5000)
    assert db.watches(5) == [w]
    assert evaluate(w, ad(subject="Худи Nike", price=4000), []) is None
    assert evaluate(w, ad(subject="Худи Nike", price=6000), [])


@pytest.mark.parametrize("subject,brand,want", [
    ("Кроссовки Nike Air Max 90 размер 42", "Nike", {"air max", "90"}),
    ("Кроссовки найк аир макс 90", "Nike", {"air max", "90"}),
    ("Jordan 4 retro", "Jordan", {"4", "retro"}),
    ("Худи Nike black XL original", "Nike", set()),
    ("Ветровка Nike", "Nike", {"ветровк"}),
])
def test_model_words(subject, brand, want):
    assert model_words(subject, brand) == want


def test_market_prefers_same_model_and_condition():
    am = "Кроссовки Nike Air Max 90"
    pool = (comps(*[10000] * 6, subject=am, condition="Б/у") + comps(*[30000] * 6, subject=am, condition="Новое")
            + comps(*[5000] * 40, subject="Кроссовки Nike"))
    a = ad(subject="Nike Air Max 90 кроссовки", condition="Б/у")
    m = find_market(a, "Nike", "кроссовки", pool)
    assert (m.price, m.count) == (10000, 6) and "air max" in m.label and "б/у" in m.label
    # модели мало: берём весь тип
    m = find_market(ad(subject="Кроссовки Nike Vomero"), "Nike", "кроссовки", pool)
    assert m.label == "Nike, кроссовки"
    # явная паль по 10 BYN не тянет цену вниз
    m = find_market(ad(), "Stone Island", "худи", comps(*[1000] * 4, *[20000] * 10))
    assert (m.price, m.count) == (20000, 10)
    assert find_market(ad(), "Stone Island", "худи", comps(20000, 20000)) is None


def test_haggle_and_resale():
    m = find_market(ad(), "Stone Island", "худи", comps(*[15000] * 5, *[20000] * 10))
    r = estimate_resale(m)
    assert (r.quick, r.normal) == (13500, 18000)
    assert estimate_haggle(ad(price=15000), m).expected == 13500
    assert estimate_haggle(ad(price=15000, body="Без торга"), m).percent == 0
    assert estimate_haggle(ad(price=15000, body="торг неуместен"), m).percent == 0
    assert estimate_haggle(ad(price=15000, body="Срочно, торг"), m).percent == 20
    assert estimate_haggle(ad(price=8000), m).percent == 5
    assert estimate_haggle(ad(price=15000, listed_at="2020-01-01T10:00:00Z"), m).percent == 20
    h = estimate_haggle(ad(price=30000, body="торг, срочно", listed_at="2020-01-01T10:00:00Z"), m)
    assert h.percent == 25 and h.offer < h.expected < 30000


def test_deal_card():
    w = Watch(1, 1, "stone island", 99900, None)
    pool = comps(*[15000] * 5, *[20000] * 10)
    t = views.deal_text(evaluate(w, ad(price=10000), pool))
    print(t)
    assert "50% дешевле" in t and "Предложи" in t and "Навар 40–85 BYN" in t
    assert "не заработать" in views.deal_text(evaluate(w, ad(price=30000), pool))
    assert "мало" in views.deal_text(evaluate(w, ad(price=30000), []))


@pytest.mark.parametrize("body,shop", [
    ("Все размеры в наличии", True), ("Размеры 36-45, пишите", True), ("Привезём под заказ", True),
    ("Наш магазин находится в центре", True), ("Шоурум на Немиге", True),
    ("Купил в магазине Nike, есть чек", False), ("размер 46-48", False), ("Заказывал в интернет-магазине", False),
    ("Не подошёл размер, продаю", False), ("В наличии", False),
])
def test_shop_text(body, shop):
    w = Watch(1, 1, "stone island", 99900, None)
    assert (evaluate(w, ad(body=body), []) is None) is shop


def test_shops_skipped_and_not_in_prices(tmp_path):
    assert evaluate(Watch(1, 1, "stone island", 99900, None), ad(company=True), []) is None
    db = DB(str(tmp_path / "s.db"))
    db.save_ad(ad(id=1)); db.save_ad(ad(id=2, company=True)); db.save_ad(ad(id=3, body="под заказ"))
    assert [c.id for c in db.comps("Stone Island", "худи")] == [1]
    assert classify(ad(subject="Форсы Nike")) == ("Nike", "кроссовки")


def test_update_from_downloads(tmp_path):
    import zipfile

    from bot import update
    root, dl = tmp_path / "app", tmp_path / "dl"
    (root / ".venv").mkdir(parents=True); dl.mkdir()
    for name, text in {".env": "TOKEN", "kufar.db": "DB", "VERSION": "7", "requirements.txt": "a", ".venv/ok": "ok"}.items():
        (root / name).write_text(text)

    def pack(name, version, **extra):
        with zipfile.ZipFile(dl / name, "w") as z:
            files = {"bot/main.py": f"v{version}", "VERSION": str(version), "requirements.txt": "a", **extra}
            for n, t in files.items():
                z.writestr("kufar-bot/" + n, t)

    pack("kufar-bot.zip", 7)
    (dl / "kufar-bot (9).zip").write_text("недокачан")
    assert update.run(root, [dl, tmp_path / "нет"]) == 0
    pack("kufar-bot (1).zip", 8)
    pack("kufar-bot (2).zip", 10, **{".env": "X", "kufar.db": "X", "../evil.txt": "X"})
    assert update.run(root, [dl]) == update.UPDATED
    assert (root / "bot/main.py").read_text() == "v10" and (root / "VERSION").read_text() == "10"
    assert (root / ".env").read_text() == "TOKEN" and (root / "kufar.db").read_text() == "DB"
    assert not (tmp_path / "evil.txt").exists() and (root / ".venv/ok").exists()
    assert update.run(root, [dl]) == 0  # второй раз не ставит, вечного перезапуска нет
    pack("kufar-bot (3).zip", 11, **{"requirements.txt": "b"})
    assert update.run(root, [dl]) == update.UPDATED and not (root / ".venv/ok").exists()


def test_update_from_github(tmp_path, monkeypatch):
    import io
    import urllib.error
    import zipfile

    from bot import update
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, t in {"bot/main.py": "new", "VERSION": "9\n", "requirements.txt": "a"}.items():
            z.writestr("kufar-bot-main/" + n, t)
    root, tmp = tmp_path / "app", tmp_path / "tmp"
    root.mkdir(); tmp.mkdir()
    (root / "VERSION").write_text("8")
    monkeypatch.setattr(update.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(buf.getvalue()))
    assert update.from_github(tmp)
    assert update.run(root, [tmp]) == update.UPDATED and (root / "bot/main.py").read_text() == "new"

    def fail(error):
        def f(*a, **k):
            raise error
        return f

    for e in (urllib.error.HTTPError("u", 404, "x", {}, None), urllib.error.URLError("нет сети"), TimeoutError()):
        monkeypatch.setattr(update.urllib.request, "urlopen", fail(e))
        assert update.from_github(tmp) is None


@pytest.mark.parametrize("subject,want", [  # живые заголовки с Куфара
    ("Овершот stone island оригинал", ("Stone Island", "рубашка")),
    ("Stone island микропуховик", ("Stone Island", "куртка")),
    ("худи stone island off dye", ("Stone Island", "худи")),
    ("adidas superstar (raf simons,stone island,bape,)", ("Adidas", "кроссовки")),
    ("Nike Air force 1 experimental (dunk Stone island )", ("Nike", "кроссовки")),
    ("Кепка (Stone Island)", ("Stone Island", "шапка")),
    ("Stone Island cap", ("Stone Island", "шапка")),
    ("Патчи Stone Island Junior", None),
    ("Stone island junior ( c.p company, bape, gucci)", None),
    ("stone island", None),
])
def test_real_titles(subject, want):
    assert classify(ad(subject=subject)) == want


async def test_selftest_output(monkeypatch, capsys):
    from bot import selftest
    fake = NS(search=AsyncMock(return_value=[ad(), ad(subject="stone island", category="8110"), ad(price=0)]),
              item=AsyncMock(return_value=None))
    monkeypatch.setattr(selftest, "Kufar", lambda http: fake)
    await selftest.main("stone island")
    out = capsys.readouterr().out
    assert "подходит 1" in out and "не написано, что за вещь: 1" in out and "нет цены: 1" in out and "[8110]" in out


async def test_auto_deals_outside_watch(tmp_path):
    pool = [ad(id=i, price=20000) for i in range(1, 12)]
    ads = pool + [ad(id=50, price=11000), ad(id=51, price=13000), ad(id=52, price=10000, body="цвет красный"),
                  ad(id=53, price=10000, company=True)]
    app, bot, _ = make_app(tmp_path, ads)
    app.db.add_watch(5, "stone island -красный", 5000, None)  # до 50 BYN, ничего не подходит
    await app.poll_once()
    await app.poll_once()
    assert bot.send_message.await_count == 1  # 45% выгоды; 35%, минус-слово и магазин не шлём
    assert "Сам нашёл" in bot.send_message.call_args.args[1] and "45% дешевле" in bot.send_message.call_args.args[1]
    app.db.set_auto(5, 30)
    await app.poll_once()
    assert bot.send_message.await_count == 2
    app, bot, _ = make_app(tmp_path / "..", ads)
    app.db.add_watch(5, "stone island", 5000, None)
    app.db.set_auto(5, 0)
    await app.poll_once()
    assert bot.send_message.await_count == 0


async def test_auto_batch_limit(tmp_path):
    ads = [ad(id=i, price=20000) for i in range(1, 30)] + [ad(id=i, price=10000) for i in range(50, 58)]
    app, bot, _ = make_app(tmp_path, ads)
    app.db.add_watch(5, "stone island", 5000, None)
    await app.poll_once()
    assert bot.send_message.await_count == 5
    await app.poll_once()
    await app.poll_once()
    assert bot.send_message.await_count == 8


@pytest.mark.parametrize("subject,want", [
    ("Кроссовки Adidas Y-3", ("Y-3", "кроссовки")),
    ("yohji yamamoto y-3 футболка", ("Y-3", "футболка")),
    ("Ремень кожаный D&G", None),
    ("Рубашка D&G", ("Dolce & Gabbana", "рубашка")),
    ("Футболка Dolce&Gabbana", ("Dolce & Gabbana", "футболка")),
    ("Поло Lyle & Scott", ("Lyle & Scott", "поло")),
    ("Ботинки Dr. Martens 1460", ("Dr. Martens", "ботинки")),
    ("Мартинсы черные", ("Dr. Martens", "ботинки")),
    ("Угги UGG", ("UGG", "ботинки")),
    ("Угги женские новые", None),
    ("Духи Dior", None),
    ("MISSONI Cap (stone island, c.p. Company, MA.strum)", ("Missoni", "шапка")),
    ("Худи Bape shark", ("Bape", "худи")),
    ("Куртка EA7 Emporio Armani", ("Armani", "куртка")),
])
def test_new_brands(subject, want):
    assert classify(ad(subject=subject)) == want


@pytest.mark.parametrize("subject,category,hint,want", [  # с живого скрина
    ("stone island", "19010", "", ("Stone Island", "одежда")),
    ("Stone island(не с.p company)", "19010", "", ("Stone Island", "одежда")),
    ("Palm angels Tie-dye(track,stone island,balenci)", "19010", "", ("Palm Angels", "одежда")),
    ("yohji yamamoto y-3 ggl archive stone island bape", "19010", "", ("Y-3", "одежда")),
    ("Lanvin curb (c.p,stone island,amiri,bape,Nike,ami)", "19020", "", ("Lanvin", "обувь")),
    ("Свитшот Cavempt(track,stone island,amiri,drip)", "19010", "", ("Cavempt", "худи")),
    ("stone island", "19010", "Толстовки, футболки", ("Stone Island", "худи")),
    ("stone island", "19030", "", None),
    ("stone island", "", "", None),
    ("Патчи Stone Island Junior", "19030", "", None),
    ("кепка Gutta Hawk ( raf simons, stone island )", "19030", "", None),
    ("джинсы dripary(не raf simons,gucci,stone island)", "19010", "", None),
])
def test_kind_from_category(subject, category, hint, want):
    assert classify(ad(subject=subject, category=category, hint=hint)) == want


def test_vague_kind_has_no_market():
    pool = comps(*[20000] * 20, subject="stone island")
    a = ad(subject="stone island", category="19010", price=5000)
    d = evaluate(Watch(1, 1, "stone island", 10000, None), a, pool)
    assert d.market is None and "не написал" in views.deal_text(d)
    assert evaluate(Watch(1, 1, "stone island", None, 40), a, pool) is None
    assert evaluate(Watch(1, 1, "stone island худи", 10000, None), a, pool) is None
    shoe = ad(subject="Nike Pegasus", category="19020", price=5000)
    assert evaluate(Watch(1, 1, "nike кроссовки", 10000, None), shoe, [])
    assert evaluate(Watch(1, 1, "nike dunk", 10000, None), shoe, []) is None


def test_hint_from_params():
    raw = {**RAW, "ad_parameters": RAW["ad_parameters"] + [{"p": "clothes_type", "vl": "Толстовки"},
                                                           {"p": "clothes_size", "vl": "50 (L)"}]}
    a = parse_ad(raw)
    assert "Толстовки" in a.hint and "50" not in a.hint and "Минск" not in a.hint and a.size == "50 (L)"


def test_fakes_hidden_and_not_in_prices(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog, "FAKE_BELOW", FLOORS)
    db = DB(str(tmp_path / "f.db"))
    title = "Худи Vetements"
    for i in range(30):
        db.save_ad(ad(id=i + 1, subject=title, price=12000))      # паль
    for i in range(10):
        db.save_ad(ad(id=i + 100, subject=title, price=60000))    # похоже на оригинал
    db.save_ad(ad(id=200, subject="Зип-худи Vetements Rick Owens Balenciaga", price=30000))
    db.save_ad(ad(id=201, subject=title, price=30000, size="48 (M), 50 (L), 52 (XL), 52-54 (XXL)"))
    pool = db.comps("Vetements", "худи")
    assert len(pool) == 10
    w = Watch(1, 1, "vetements", 99900, None)
    d = evaluate(w, ad(id=999, subject=title, price=30000), pool)
    assert d.market.price == 60000 and d.percent == 50
    assert evaluate(w, ad(subject=title, price=12000), pool) is None
    assert evaluate(w, ad(subject=title, price=12000), pool, hide_fakes=False)
    # объявление со скрина: четыре размера сразу
    assert evaluate(w, ad(subject=title, price=30000, size="48 (M), 50 (L), 52 (XL), 52-54 (XXL)"), pool) is None
    assert evaluate(w, ad(subject=title, price=30000, size="50 (L), 52 (XL)"), pool)
    spam = evaluate(w, ad(subject="Зип-худи Vetements Champion Rick Owens Balenciaga", price=30000), pool)
    assert "куча брендов" in views.deal_text(spam)
    assert catalog.fake_below("Nike", "худи") == 0 and catalog.fake_below("Vetements", "футболка") == 10000


def test_ebay_link():
    d = evaluate(Watch(1, 1, "nike", 99900, None), ad(subject="Кроссовки Nike Air Max 90"), [])
    assert "_nkw=Nike+90+air+max+sneakers" in views.ebay_url(d) and "LH_Sold=1" in views.ebay_url(d)


def test_floor_table_names_exist():
    assert set(FLOORS) <= set(catalog.BRANDS)


@pytest.mark.parametrize("subject,body,sellers,lucky", [
    ("Кофта Stone Island", "Сын вырос, не носит", 1, True),
    ("Куртка мужская", "Фирма ralf lauren, привезли из Германии", 1, True),
    ("Свитер burbery", "муж не носит", 0, True),
    ("Кофта Stone Island", "Сын вырос, не носит", 9, False),            # у продавца куча брендовых
    ("Кофта Stone Island", "архив, opium, сын вырос", 1, False),
    ("Кофта Stone Island", "сын вырос. nike gucci prada", 1, False),
    ("Худи Stone Island", "состояние 9/10, не подошел", 1, False),
    ("Худи Stone Island", "Продам, оригинал", 1, False),
])
def test_luck_reasons(subject, body, sellers, lucky):
    a = ad(subject=subject, body=body)
    assert (luck.reasons(a, classify(a)[0], sellers)[0] >= luck.NEED) is lucky


async def test_luck_beats_fake_floor_but_reads_full_text(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog, "FAKE_BELOW", FLOORS)
    naive = dict(subject="Кофта Stone Island", price=4000, body="Сын вырос, не носит")
    ads = [ad(id=1, seller="a", **naive), ad(id=2, seller="b", **naive)]
    app, bot, client = make_app(tmp_path, ads)
    client.item.side_effect = lambda i: ad(id=i, body="Сын вырос, не носит." + (" Это реплика" if i == 2 else ""))
    app.db.add_watch(5, "nike dunk", 5000, None)
    await app.hunt()
    await app.hunt()
    assert bot.send_message.await_count == 1 and client.item.await_count == 2
    text = bot.send_message.call_args.args[1]
    assert "не в теме" in text and "родных" in text
    assert client.search.await_count == 2 * luck.PER_ROUND
    app.db.set_luck(5, False)
    await app.hunt()
    assert client.search.await_count == 2 * luck.PER_ROUND


def test_typos_recognised_and_old_ads_table(tmp_path):
    import sqlite3
    for brand, names in catalog.TYPOS.items():
        for n in names:
            assert catalog.brand_of("Куртка " + n) == brand, n
    p = str(tmp_path / "o.db")
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE ads(id INTEGER PRIMARY KEY, brand TEXT, kind TEXT, price INTEGER NOT NULL,"
              " data TEXT NOT NULL, seen_at INTEGER NOT NULL)")
    c.commit(); c.close()
    db = DB(p)
    db.save_ad(ad(id=1, seller="z")); db.save_ad(ad(id=2, seller="z"))
    assert db.seller_ads("z") == 2 and db.seller_ads("") == 0


async def test_only_new(tmp_path):
    from datetime import datetime, timedelta, timezone

    def at(minutes):
        return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")

    old = ad(id=1, price=4000, listed_at=at(-60))
    app, bot, client = make_app(tmp_path, [old])
    app.db.add_watch(5, "stone island", 5000, None)
    app.db.save_ad(ad(id=2, price=4000, listed_at=at(-90)))             # бот видел раньше
    app.db.c.execute("UPDATE ads SET first_seen=first_seen-600")
    app.db.set_only_new(5, True)
    bumped = ad(id=2, price=4000, listed_at=at(1))                       # старое, но подняли
    lucky_old = ad(id=4, price=4000, listed_at=at(-60), body="Сын вырос, не носит")
    client.search.return_value = [old, bumped, lucky_old, ad(id=5, price=4000)]
    await app.poll_once()
    await app.hunt()
    assert bot.send_message.await_count == 0
    client.search.return_value = [old, ad(id=3, price=4000, listed_at=at(1))]
    await app.poll_once()
    assert bot.send_message.await_count == 1
    app.db.set_only_new(5, False)
    await app.poll_once()
    assert bot.send_message.await_count == 2                             # старое снова приходит


async def test_feed(tmp_path):
    from datetime import datetime

    from aiogram import Dispatcher
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.types import CallbackQuery, Chat, Message, Update, User

    pics = ["https://x/1.jpg", "https://x/2.jpg"]
    ads = [ad(id=i, price=20000) for i in range(1, 12)] + [
        ad(id=50, price=4000, images=pics, listed_at=ago(1)), ad(id=51, price=9000, images=pics, listed_at=ago(2)),
        ad(id=52, price=6000, listed_at=ago(3))]
    app, bot, _ = make_app(tmp_path, ads, push=False)
    app.db.add_watch(5, "stone island", 10000, None)
    await app.poll_once()
    await app.poll_once()
    assert bot.send_message.await_count == 1 and bot.send_photo.await_count == 0  # одно уведомление вместо трёх карточек
    assert "Новых шмоток: 3" in bot.send_message.call_args.args[1]
    dp = Dispatcher()
    dp.include_router(app.router)
    user = User(id=5, is_bot=False, first_name="x")

    def msg(text=None):
        return Message(message_id=7, date=datetime.now(), chat=Chat(id=5, type="private"), from_user=user, text=text)

    async def press(data):
        await dp.feed_update(bot, Update(update_id=1, callback_query=CallbackQuery(
            id="1", from_user=user, chat_instance="1", data=data, message=msg("x"))))

    def kb(call):
        return [b for row in call.kwargs["reply_markup"].inline_keyboard for b in row]

    def edited():
        return bot.edit_message_media.call_args

    await press("f:open")
    card = bot.send_photo.call_args
    assert "🆕" in card.kwargs["caption"] and "1 из 3" in [b.text for b in kb(card)]
    assert any(b.url and "kufar" in b.url for b in kb(card)) and any(b.url and "ebay" in b.url for b in kb(card))
    assert app.db.unseen(5) == 2
    # обновить прямо под карточкой: подсказка и один отчёт, без лишнего сообщения о начале
    assert "🔄 Обновить" in [b.text for b in kb(card)]
    before = bot.send_message.await_count
    await press("f:refresh")
    assert bot.send_message.await_count == before + 1
    assert "Проверил запросов: 1" in bot.send_message.call_args.args[1]
    # листаем вправо по кругу
    seen = set()
    data = next(b.callback_data for b in kb(card) if b.text == "▶️")
    for _ in range(3):
        await press(data)
        seen.add(next(b.text for b in kb(edited()) if " из " in b.text))
        data = next(b.callback_data for b in kb(edited()) if b.text == "▶️")
    assert seen == {"1 из 3", "2 из 3", "3 из 3"} and app.db.unseen(5) == 0
    # фильтр по цене и сортировка
    await press("f:set:price:5000")
    assert "подходит: 1" in bot.edit_message_caption.call_args.kwargs["caption"]
    await press("f:done")
    assert "40 BYN" in edited().args[0].caption
    await press("f:reset")
    await press("f:set:sort:price")
    assert app.db.find_ids(5, app.db.filters(5)) == [50, 52, 51]
    await press("f:set:percent:70")
    assert app.db.find_ids(5, app.db.filters(5)) == [50, 52]
    await press("f:reset")
    await press("f:brands")
    assert "Stone Island (3)" in [b.text for b in kb(bot.edit_message_caption.call_args)]
    await press("f:set:price:1")
    await press("f:done")
    assert "ничего не выложили" in edited().args[0].caption
    await press("f:reset")
    # второе фото, избранное, скрыть
    await press("f:img:50:1")
    assert edited().args[0].media == pics[1]
    await press("f:like:50")
    await press("f:set:liked:1")
    assert app.db.find_ids(5, app.db.filters(5)) == [50]
    await press("f:reset")
    await press("f:hide:51")
    assert len(app.db.find_ids(5, app.db.filters(5))) == 2
    # Telegram не смог скачать фото: загружаем сами
    bot.edit_message_media.side_effect = [TelegramBadRequest(None, "wrong file"), None]
    await press("f:go:50")
    assert type(edited().args[0].media).__name__ == "BufferedInputFile"
    # все callback_data влезают в лимит Telegram
    for c in bot.edit_message_caption.call_args_list + bot.edit_message_media.call_args_list:
        assert all(len((b.callback_data or "").encode()) <= 64 for b in kb(c))


def test_feed_backfill_and_blank(tmp_path):
    from bot.feed import BLANK
    app, _, _ = make_app(tmp_path, [], push=False)
    a = ad(id=1, price=5000, listed_at=ago(1))
    app.db.save_ad(a); app.db.mark_sent(5, a)
    app.backfill(); app.backfill()
    assert app.db.find_ids(5, app.db.filters(5)) == [1] and not app.feed.pending
    assert BLANK.startswith(b"\x89PNG")


def test_longest_card_fits_caption():
    import re
    a = ad(subject="Худи Stone Island " + "ж" * 200, body="ы" * 900 + " срочно торг", price=99900, size="50 (L), 52 (XL)",
           condition="Б/у", place="Минская область, Марьина Горка", listed_at="2020-01-01T00:00:00Z")
    d = evaluate(Watch(1, 1, "stone island", 999900, None), a, comps(*[20000] * 20, condition="Б/у"))
    text = views.deal_text(d, views.luck_header(["продаёт вещь родных", "пишет как обычный человек, а не перекуп",
                                                 "бренд с ошибкой", "бренд только в описании", "модель не указана"]))
    visible = len(re.sub(r"<[^>]+>", "", text))
    assert visible < 1000, visible


async def test_new_means_posted_within_a_day(tmp_path):
    from bot.feed import age_text
    ads = [ad(id=1, price=4000, listed_at=ago(2)), ad(id=2, price=3000, listed_at=ago(30)),
           ad(id=3, price=4500, listed_at=ago(20)), ad(id=4, price=4000), ad(id=5, price=4000, listed_at=ago(0))]
    app, bot, _ = make_app(tmp_path, ads, push=False)
    app.db.save_ad(ads[4])
    app.db.c.execute("UPDATE ads SET first_seen=first_seen-3*86400")  # пятое старое, но его подняли
    app.db.add_watch(5, "stone island", 5000, None)
    await app.poll_once()
    f = app.db.filters(5)
    assert app.db.find_ids(5, f) == [1, 3]              # свежие, сначала самое новое
    assert "Новых шмоток: 2" in bot.send_message.call_args.args[1]
    assert len(app.db.find_ids(5, {**f, "sort": "price"})) == 5
    app.db.toggle_like(5, 2)
    assert app.db.find_ids(5, {**f, "liked": 1}) == [2]  # избранное видно любое
    import time
    assert "2 ч." in age_text(int(time.time()) - 7300) and "3 дн." in age_text(int(time.time()) - 3 * 86400 - 60)


def test_v16_finds_table_gets_dates(tmp_path):
    import sqlite3
    p = str(tmp_path / "v16.db")
    db = DB(p)
    a = ad(id=1, listed_at=ago(5), place="Минская обл., Борисов")
    db.save_ad(a)
    db.c.execute("UPDATE ads SET first_seen=NULL")
    db.c.execute("ALTER TABLE finds DROP COLUMN listed")
    db.c.execute("ALTER TABLE finds DROP COLUMN city")
    db.c.execute("INSERT INTO finds(chat_id,ad_id,kind,price,text,url,ebay,images,added) VALUES(5,1,'худи',1,'','','','[]',1)")
    db.c.close()
    db = DB(p)
    assert db.find_ids(5, db.filters(5)) == [1]
    assert db.find_counts(5, "city") == {"Борисов": 1}


async def test_notify_each_new_item(tmp_path):
    from aiogram.exceptions import TelegramRetryAfter

    first = ad(id=1, subject="Худи Stone Island <b>", price=4000, listed_at=ago(1))
    app, bot, client = make_app(tmp_path, [first], push=False)
    app.db.add_watch(5, "stone island", 5000, None)
    await app.poll_once()
    text = bot.send_message.call_args.args[1]
    assert "Новая шмотка" in text and "40 BYN" in text and "/item/1\"" in text and "&lt;b&gt;" in text
    button = bot.send_message.call_args.kwargs["reply_markup"].inline_keyboard[0][0]
    assert button.callback_data == "f:item:1"
    await app.poll_once()
    assert bot.send_message.await_count == 1                      # второй раз о той же не пишем
    client.search.return_value = [ad(id=2, price=3000, listed_at=ago(50))]
    await app.poll_once()
    assert bot.send_message.await_count == 1                      # старше суток: в ленту без уведомления
    assert app.db.has_find(5, 2)
    client.search.return_value = [ad(id=i, price=4000, listed_at=ago(1)) for i in range(10, 25)]
    bot.send_message.side_effect = [TelegramRetryAfter(None, "x", 0), None]
    await app.poll_once()
    text = bot.send_message.call_args.args[1]
    assert "Новых шмоток: 15" in text and "И ещё 5" in text and len(text) < 4096
    # из уведомления открывается именно эта вещь, даже если фильтр её прячет
    app.db.set_filters(5, {"price": 100})
    await app.feed.open(5, 1)
    assert "Stone Island &lt;b&gt;" in bot.send_photo.call_args.kwargs["caption"]


async def test_refresh_explains(tmp_path):
    ads = [ad(id=1, price=4000, listed_at=ago(1)), ad(id=2, price=90000, listed_at=ago(1)),
           ad(id=3, price=4000, listed_at=ago(1), company=True), ad(id=4, price=0, listed_at=ago(1)),
           ad(id=5, price=4000, listed_at=ago(40)), ad(id=6, price=90000),
           ad(id=7, subject="Чехол Stone Island", listed_at=ago(1)), ad(id=8, price=4500, listed_at=ago(2))]
    app, bot, client = make_app(tmp_path, ads, push=False)
    assert "нет запросов" in await app.refresh(5)
    app.db.add_watch(5, "stone island", 5000, None)
    app.db.mark_sent(5, ads[7])
    text = await app.refresh(5)
    for part in ("запросов: 1", "за сутки: 6", "Добавил сейчас: 1", "раньше: 1", "Не подошло: 4", "магазин: 1",
                 "нет цены: 1", "не одежда или детское: 1", "дорого", "Без даты от Куфара: 1"):
        assert part in text, (part, text)
    assert client.search.call_args.kwargs["pages"] == 3
    assert "Добавил сейчас: 0" in await app.refresh(5)
    app.db.set_only_new(5, True)
    app.db.c.execute("DELETE FROM sent")
    assert "выложено до команды /new" in await app.refresh(5)
    from bot.kufar import KufarError
    client.search.side_effect = KufarError("нет связи")
    assert "не ответил по запросам: 1" in await app.refresh(5)
    await app.feed.refresh(5)
    assert "🔄" in bot.send_message.call_args.args[1] and not app.refreshing


def tad(subject, body="", price=50000, id=1, **k):
    return Ad(id, subject, body, price, f"https://www.kufar.by/item/{id}", **k)


@pytest.mark.parametrize("subject,body,want", [
    ("Видеокарта RTX 3060 12GB Palit", "", ("RTX 3060 12GB", "видеокарта")),
    ("Видеокарта ртх 3060ti", "", ("RTX 3060 TI", "видеокарта")),
    ("RX 580 8гб Sapphire", "", ("RX 580 8GB", "видеокарта")),
    ("Видеокарта", "GeForce GTX 1060 6gb, без артефактов", ("GTX 1060 6GB", "видеокарта")),
    ("RTX 3080", "Артефактов нет, не ремонтировалась", ("RTX 3080", "видеокарта")),
    ("Видеокарта RTX 3070", "не работает, на запчасти", "сломано или на запчасти"),
    ("Райзен 5 3600", "", ("Ryzen 5 3600", "процессор")),
    ("Процессор i5-12400F", "", ("i5-12400F", "процессор")),
    ("Оперативная память DDR4 2x8GB", "", ("DDR4 16GB", "память")),
    ("Оперативная память для ноутбука DDR4 8GB", "", ("DDR4 8GB SO-DIMM", "память")),
    ("SSD M.2 1тб", "", ("SSD NVMe 1TB", "SSD")),
    ("Жёсткий диск 1TB WD", "", ("HDD 1TB", "жёсткий диск")),
    ("Материнская плата B450M DS3H", "", ("B450", "материнка")),
    ("Блок питания 650W", "", ("650W", "блок питания")),
    ("Ноутбук Lenovo Legion 5 RTX 3060 Ryzen 7", "", ("с RTX 3060", "ноутбук")),
    ("Ноутбук HP", "i5-1135G7, 8gb", ("i5 11 пок.", "ноутбук")),
    ("Ноутбук Asus", "", ("без характеристик", "ноутбук")),
    ("MacBook Air M1 256gb", "", ("MacBook Air M1", "ноутбук")),
    ("Аккумулятор ноутбук Asus", "", "не то: запчасть, услуга или скупка"),
    ("Материнская плата B450 + Ryzen 5 3600", "", "комплект из нескольких деталей"),
    ("Игровой компьютер RTX 3060", "", "готовый компьютер"),
    ("Видеокарта RX 6600 XT для ПК", "", ("RX 6600 XT", "видеокарта")),
    ("Кроссовки Salomon XT-6 GTX 440", "", None),
    ("Рюкзак Nike для ноутбука", "", None),
    ("Худи Stone Island", "", None),
])
def test_tech_explain(subject, body, want):
    from bot import tech
    assert tech.explain(tad(subject, body)) == want


def test_tech_matching_and_price():
    from bot import tech
    from bot.db import city_of
    from bot.deals import classify, matches
    def ok(query, subject):
        a = tad(subject)
        return matches(Watch(1, 1, query, None, None), a, *classify(a))
    assert ok("rtx 3060", "Видеокарта RTX 3060 12GB") and not ok("rtx 3060", "Видеокарта RTX 3060 Ti")
    assert ok("rtx 3060 asus", "Asus RTX 3060 12GB") and not ok("rtx 3060 asus", "MSI RTX 3060 12GB")
    assert ok("процессор intel", "Процессор i5-12400F") and not ok("процессор intel", "Процессор Ryzen 5 5600")
    assert ok("видеокарта", "RX 580 8GB") and not ok("видеокарта", "Ноутбук Acer RTX 3050")
    assert ok("ssd 1тб", "SSD nvme 1TB Samsung") and not ok("ноутбук rtx 3050", "Видеокарта RTX 3050")
    assert not ok("nike худи", "Видеокарта RTX 3060") and not ok("видеокарта -майнинг", "RTX 3060 майнинг")
    assert parse_watch("видеокарта")[2] == 25 and parse_watch("nike")[2] == 40
    assert all(tech.target(q) for q in tech.QUERIES)
    comps_ = [Comp(100 + i, "RTX 3060 12GB", "Б/у", 60000) for i in range(6)]
    a = tad("Видеокарта RTX 3060 12GB", "ы" * 900, 40000, place="Минск, Московский", condition="Б/у")
    d = evaluate(Watch(1, 1, "видеокарта", None, 25), a, comps_)
    text = views.deal_text(d)
    assert d.percent == 33 and "видеокарта RTX 3060 12GB" in text and "FurMark" in text and "оригинал" not in text
    assert len(text) < 1000 and "RTX+3060" in views.ebay_url(d)
    assert evaluate(Watch(1, 1, "видеокарта", None, 25), tad("Видеокарта RTX 3060 12GB", "безнал, рассрочка", 40000), comps_) is None
    bare = evaluate(Watch(1, 1, "ноутбук", 90000, None), tad("Ноутбук Asus"), comps_)
    assert bare.market is None and "какое внутри железо" in views.deal_text(bare)
    assert [city_of(p) for p in ("Минск, Московский", "Минская обл., Борисов", "Минск", "Гомельская", "")] == \
        ["Минск", "Борисов", "Минск", "Гомельская", ""]


async def test_tech_section_and_city(tmp_path):
    from datetime import datetime

    from aiogram import Dispatcher
    from aiogram.types import CallbackQuery, Chat, Message, Update, User

    from bot import tech
    from bot.feed import code
    gpus = [tad("Видеокарта RTX 3060 12GB", id=i, price=60000) for i in range(100, 110)] + [
        tad("Видеокарта RTX 3060 12GB", id=1, price=40000, listed_at=ago(1), place="Минск, Московский"),
        tad("RTX 3060 12GB MSI", id=2, price=41000, listed_at=ago(2), place="Брестская обл., Брест")]
    app, bot, client = make_app(tmp_path, gpus, push=False)
    dp = Dispatcher()
    dp.include_router(app.router)
    user = User(id=5, is_bot=False, first_name="x")

    def msg(text):
        return Message(message_id=7, date=datetime.now(), chat=Chat(id=5, type="private"), from_user=user,
                       text=text).as_(bot)

    async def say(text):
        await dp.feed_update(bot, Update(update_id=1, message=msg(text)))

    async def press(data):
        await dp.feed_update(bot, Update(update_id=1, callback_query=CallbackQuery(
            id="1", from_user=user, chat_instance="1", data=data, message=msg("x"))))

    def ids():
        return app.db.find_ids(5, app.db.filters(5))

    await say("💻 Комп")
    assert "/pc" in bot.send_message.call_args.args[1]
    app.db.add_watch(5, "stone island", 5000, None)
    await say("/pc")
    assert len(app.db.watches(5)) == 1 + len(tech.QUERIES) and ids() == [1, 2]
    note = next(c.args[1] for c in bot.send_message.call_args_list if "🔔" in c.args[1])
    assert "Нового железа: 2" in note
    await say("💻 Комп")
    card = bot.send_photo.call_args.kwargs
    assert "RTX 3060" in card["caption"]
    assert not any((b.callback_data or "").startswith("legit") for r in card["reply_markup"].inline_keyboard for b in r)
    # город: общий фильтр, действует и на уведомления
    await press("f:cities")
    names = [b.text for r in bot.edit_message_caption.call_args.kwargs["reply_markup"].inline_keyboard for b in r]
    assert "Минск (1)" in names and "Брест (1)" in names
    await press(f"f:set:city:{code('Минск')}")
    assert ids() == [1] and "Город: Минск" in bot.edit_message_caption.call_args.kwargs["caption"]
    bot.send_message.reset_mock()
    client.search.return_value = [tad("RTX 3060 12GB", id=3, price=40000, listed_at=ago(1), place="Брестская обл., Брест")]
    await app.poll_once()
    assert bot.send_message.await_count == 0 and app.db.has_find(5, 3)
    # в одежде железа нет, а город тот же
    await say("👕 Шмотки")
    assert ids() == [] and app.db.filters(5)["city"] == "Минск"
    await press("f:go:1")                       # старая карточка железа возвращает свой раздел
    assert app.db.section(5) == "tech"
    await press("f:reset")
    assert len(ids()) == 3
    text = await app.refresh(5)
    assert "💻 Проверил запросов: 15" in text
    await say("/pc off")
    assert len(app.db.watches(5)) == 1
