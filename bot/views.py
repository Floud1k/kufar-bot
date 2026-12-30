from html import escape
from urllib.parse import urlencode

from . import tech
from .catalog import VAGUE, drop_tags, is_tag_spam
from .deals import Deal, Watch
from .legit import Verdict
from .pricing import model_words

HELP = """<b>Ищу брендовую одежду на Куфаре дешевле рынка и проверяю на оригинал</b>

<b>Лента: кнопки 👕 Шмотки и 💻 Комп внизу</b>
Листай ◀️ ▶️, ставь фильтры по цене, выгоде, навару, городу, бренду и вещи. Все находки складываются туда.
🔄 Обновить: проверить Куфар прямо сейчас и узнать, что отсеялось и почему.
🔔 О каждой новой вещи, выложенной за последние сутки, пришлю уведомление.
/push on: слать каждую отдельным сообщением, как раньше

<b>Поиск</b>
/add stone island худи до 200: всё дешевле 200 BYN
/add nike кроссовки -40%: на 40% дешевле обычной цены
/add carhartt: любые вещи бренда, на 40% ниже рынка

<b>💻 Комплектующие и ноутбуки</b>
/pc: следить за всем железом, скидка от 25%. Другая: /pc 35. Выключить: /pc off
/add rtx 3060 до 500 или /add ноутбук rtx 3050 -20%: что-то одно

<b>Чтобы приходила точно та вещь</b>
"ghost piece" в кавычках: эти слова подряд должны быть в названии
-детская -красный: без этих слов
размер L или размер 42.5: только этот размер
от 80 до 250: цена в этих пределах
Всё вместе: /add nike "air max 90" -красные размер 42 от 50 до 200

/auto 40: сам кидаю всё, что увижу на 40% дешевле похожих, даже вне запросов
/auto off: не кидать лишнего
/new: слать только то, что выложат с этой минуты. Выключить: /new off
/pal on: показывать и то, что слишком дёшево для оригинала (обычно скрываю)

/luck off: не искать 🍀 продавцов, которые не знают, что продают (обычно ищу сам)

/all 50: следить сразу за всеми брендами, скидка от 50%
/list: что отслеживаю, там же удаление
/clear: удалить всё
/brands: какие бренды знаю

<b>Легит-чек</b>
Нажми кнопку под находкой, пришли ссылку на объявление или фото вещи. Лучше всего: бирка на вороте, бирка состава, логотип крупно, молния, швы."""

_EN = {"кроссовки": "sneakers", "обувь": "shoes", "ботинки": "boots", "шорты": "shorts", "худи": "hoodie",
       "свитер": "sweater", "куртка": "jacket", "джинсы": "jeans", "штаны": "pants", "поло": "polo",
       "футболка": "t-shirt", "рубашка": "shirt", "костюм": "tracksuit", "платье": "dress", "шапка": "hat",
       "сумка": "bag"}


def ebay_url(d: Deal) -> str:
    """Поиск по проданным вещам: там видны цены реальных сделок."""
    if d.kind in tech.KINDS:
        model = "" if d.brand == tech.NO_SPEC else d.brand.replace(" пок.", "th gen")
        words = " ".join(w for w in f"{model} {tech.EN[d.kind]}".split() if w.isascii()) or "laptop"
        return "https://www.ebay.com/sch/i.html?" + urlencode({"_nkw": words, "LH_Sold": 1, "LH_Complete": 1})
    model = sorted(w for w in model_words(drop_tags(d.ad.subject), d.brand) if w.isascii())[:3]
    words = " ".join([d.brand, *model, _EN.get(d.kind, "")]).strip()
    return "https://www.ebay.com/sch/i.html?" + urlencode({"_nkw": words, "LH_Sold": 1, "LH_Complete": 1})


COMMANDS = [
    ("feed", "🛍 Лента находок"), ("refresh", "🔄 Проверить Куфар сейчас"), ("list", "📋 Мои запросы"), ("add", "Добавить запрос"),
    ("pc", "💻 Комплектующие и ноутбуки"), ("all", "Все бренды сразу, например /all 40"), ("new", "Только новые объявления"),
    ("luck", "🍀 Продавцы не в теме: on или off"), ("auto", "🔥 Выгодное вне запросов"),
    ("pal", "Показывать слишком дешёвое: on или off"), ("push", "Отдельные сообщения: on или off"),
    ("brands", "Какие бренды знаю"), ("clear", "Удалить все запросы"), ("help", "Помощь"),
]

VERDICTS = {
    "likely_authentic": "✅ Похоже на оригинал",
    "suspicious": "⚠️ Есть сомнения",
    "likely_fake": "❌ Похоже на подделку",
    "not_enough_photos": "📷 По этим фото не понять",
}
CONFIDENCE = {"low": "низкая", "medium": "средняя", "high": "высокая"}


def money(kopecks: int) -> str:
    return f"{kopecks / 100:.2f}".removesuffix(".00") + " BYN"


def watch_text(w: Watch) -> str:
    parts = [w.query]
    if w.min_price:
        parts.append(f"от {money(w.min_price)}")
    if w.max_price:
        parts.append(f"до {money(w.max_price)}")
    if w.discount:
        parts.append(f"от -{w.discount}%")
    return ", ".join(parts)


AUTO_HEADER = "🔥 <b>Сам нашёл, хотя в запросы не входит</b>"


def luck_header(why: list[str]) -> str:
    return f"🍀 <b>Похоже, продавец не в теме</b>\n<i>{escape(', '.join(why))}</i>"


def deal_text(d: Deal, header: str = "") -> str:
    ad = d.ad
    is_tech = d.kind in tech.KINDS
    if_ok = "если всё исправно" if is_tech else "если вещь оригинал"
    if_slow = "если не спешить и всё исправно" if is_tech else "если не спешить и вещь оригинал"
    lines = [header] if header else []
    lines += [f"<b>{escape(ad.subject[:150])}</b>", f"💰 <b>{money(ad.price)}</b>"]
    if d.market:
        diff = (f"эта на {d.percent}% дешевле" if d.percent > 0 else
                f"эта на {-d.percent}% дороже" if d.percent < 0 else "эта столько же")
        lines.append(f"📊 За похожие просят {money(d.market.price)}, {diff}\n"
                     f"      <i>сравнил с {d.market.count} шт.: {escape(d.market.label)}</i>")
    h = d.haggle
    if h.percent:
        lines.append(f"🤝 Предложи {money(h.offer)}, сойдётесь около {money(h.expected)}\n      <i>{escape(h.reason)}</i>")
    else:
        lines.append(f"🤝 Скинуть вряд ли: {h.reason}")
    if d.resale:
        r = d.resale
        lines.append(f"💵 Продать: быстро ~{money(r.quick)}, не спеша ~{money(r.normal)}")
        low, high = r.quick - h.expected, r.normal - h.expected
        if high <= 0:
            lines.append("📉 На перепродаже не заработать")
        elif low <= 0:
            lines.append(f"📈 Навар до {money(high)}, {if_slow}")
        else:
            lines.append(f"📈 Навар {money(low)[:-4]}–{money(high)}, {if_ok}" if low != high
                         else f"📈 Навар ~{money(high)}, {if_ok}")
    elif d.brand == tech.NO_SPEC:
        lines.append("❔ Продавец не написал, какое внутри железо. Цену сравнить не с чем, спроси")
    elif d.kind in VAGUE:
        lines.append("❔ Продавец не написал, что это за вещь. Смотри фото, цену сравнить не с чем")
    else:
        lines.append("📊 Похожих вещей мало, цену продажи пока не посчитать")
    info = [escape(x) for x in (ad.size and not is_tech and f"размер {ad.size}", ad.condition, ad.place) if x]
    if info:
        lines.append("📍 " + " · ".join(info))
    if d.too_cheap:
        lines.append("⚠️ Подозрительно дёшево: часто сломано или развод. Смотри вживую и не плати вперёд" if is_tech else
                     "⚠️ Слишком дёшево для бренда. Проверь на подделку и не плати вперёд")
    if is_tech:
        lines.append(f"🔧 {tech.CHECK[d.kind][0].upper()}{tech.CHECK[d.kind][1:]}")
    elif is_tag_spam(ad.subject):
        lines.append("⚠️ В названии куча брендов. Какой на самом деле, смотри по фото и бирке")
    if ad.body:
        body = " ".join(ad.body.split())
        lines.append(f"\n<i>{escape(body[:180])}{'…' if len(body) > 180 else ''}</i>")
    return "\n".join(lines)


def verdict_text(v: Verdict) -> str:
    out = [f"<b>{VERDICTS[v.verdict]}</b>", f"{escape(v.item[:200])}"]
    if v.verdict != "not_enough_photos":
        out.append(f"Уверенность: {CONFIDENCE[v.confidence]}")
    out.append("\n" + escape(v.summary[:700]))
    for title, items in (("👍 За оригинал", v.good_signs), ("👎 Настораживает", v.bad_signs),
                         ("📷 Попроси у продавца фото", v.photos_to_request)):
        if items:
            out.append(f"\n<b>{title}</b>\n" + "\n".join(f"• {escape(i[:200])}" for i in items[:5]))
    out.append("\n<i>Это оценка ИИ по фото, а не гарантия. Дорогую вещь проверь у живого легит-чекера.</i>")
    return "\n".join(out)
