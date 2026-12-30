"""Решает, подходит ли объявление под отслеживание и выгодна ли цена."""
import re
from dataclasses import dataclass

from . import catalog, tech
from .kufar import Ad
from .pricing import Comp, Haggle, Market, Resale, estimate_haggle, estimate_resale, find_market

TECH_TOO_CHEAP = 0.4  # у железа цены ровнее, такой провал подозрителен
TECH_DISCOUNT = 25    # железо редко отдают на 40% дешевле
TOO_CHEAP = 0.25      # ниже четверти рынка: предупреждаем о подделке или разводе
DEFAULT_DISCOUNT = 40


@dataclass(frozen=True)
class Watch:
    id: int
    chat_id: int
    query: str
    max_price: int | None  # копейки
    discount: int | None   # проценты ниже рынка
    min_price: int | None = None

    @property
    def search(self) -> str:
        return Query.parse(self.query).text


@dataclass
class Deal:
    ad: Ad
    brand: str
    kind: str
    market: Market | None  # цены похожих вещей
    percent: int | None    # на сколько дешевле похожих
    too_cheap: bool
    haggle: Haggle
    resale: Resale | None


_SIZE_LAT = str.maketrans("мслх", "mslx")
_SIZE = r"\d{2}(?:[.,]\d)?|\d?[xх]{0,4}[smlсмл]"


def _size_tokens(text: str) -> set[str]:
    """«50 (L)» -> {50, l}, «46-48» -> {46, 48}, «2XL» -> {xxl}"""
    out = set()
    for t in re.findall(rf"(?<![\w.,])(?:{_SIZE})(?!\w)", text.lower()):
        t = t.replace(",", ".").translate(_SIZE_LAT)
        if m := re.fullmatch(r"(\d)x([sl])", t):
            t = "x" * int(m.group(1)) + m.group(2)
        out.add(t)
    return out


@dataclass(frozen=True)
class Query:
    """Запрос по частям. В базе хранится одной строкой: nike "air max 90" -красные размер:42"""
    text: str                  # что уходит в поиск Куфара
    phrases: tuple[str, ...]   # обязаны быть в заголовке слово в слово
    minus: tuple[str, ...]     # таких слов быть не должно
    sizes: frozenset[str]

    @classmethod
    def parse(cls, raw: str) -> "Query":
        q = catalog.norm(re.sub(r"[«»“”„]", '"', raw))
        sizes: set[str] = set()
        for m in re.finditer(r"(?<!\w)размер:(\S+)", q):
            sizes |= _size_tokens(m.group(1))
        q = re.sub(r"(?<!\w)размер:\S+", " ", q)
        phrases = tuple(p for x in re.findall(r'"([^"]*)"', q) if (p := " ".join(x.split())))
        rest = re.sub(r'"[^"]*"', " ", q)
        minus = tuple(re.findall(r"(?<!\S)[-–—]([^\W\d]\w*)", rest))
        q = re.sub(r"(?<!\S)[-–—][^\W\d]\w*", " ", q)
        return cls(" ".join(q.replace('"', " ").split()), phrases, minus, frozenset(sizes))


def parse_watch(text: str) -> tuple[str, int | None, int | None, int | None]:
    """«stone island худи от 50 до 200 -40%» -> (запрос, максимум, скидка, минимум), цены в копейках"""
    discount = None
    if m := re.search(r"(?:^|\s)[-–—]?\s*(\d{1,2})\s*%", text):
        discount = int(m.group(1))
        text = text[:m.start()] + " " + text[m.end():]
    price: dict[str, int | None] = {}
    for word in ("от", "до"):
        m = re.search(rf"(?:^|\s){word}\s*(\d+)(?:[.,]\d+)?\s*(?:byn|руб\w*|р)?\.?(?=\s|$)", text, re.I)
        price[word] = int(m.group(1)) * 100 if m else None
        if m:
            text = text[:m.start()] + " " + text[m.end():]
    min_price, max_price = price["от"], price["до"]
    if m := re.search(r"(?:^|\s)(?:размер|р-р)\s*:?\s*(\S+)", text, re.I):
        if not _size_tokens(m.group(1)):
            raise ValueError("Не понял размер. Примеры: размер L, размер 48, размер 42.5")
        text = f"{text[:m.start()]} {text[m.end():]} размер:{m.group(1)}"
    query = " ".join(text.split()).lower()
    if not Query.parse(query).text:
        raise ValueError("Напиши, что искать: /add stone island худи до 200")
    if discount is not None and not 5 <= discount <= 95:
        raise ValueError("Скидка должна быть от 5 до 95%")
    if max_price == 0:
        raise ValueError("Цена должна быть больше нуля")
    if min_price and max_price and min_price > max_price:
        raise ValueError("Цена «от» больше, чем «до»")
    if discount is None and max_price is None:
        discount = TECH_DISCOUNT if tech.target(Query.parse(query).text) else DEFAULT_DISCOUNT
    return query, max_price, discount, min_price


def is_shop(ad: Ad) -> bool:
    if isinstance(tech.explain(ad), tuple):
        text = f"{ad.subject} {ad.body}"
        return ad.company or tech.is_shop(text) or catalog.is_shop_text(text)
    # Три и больше размеров в одном объявлении: это не личная вещь, а торговля
    many_sizes = len([s for s in ad.size.split(", ") if s.strip()]) >= 3
    return ad.company or many_sizes or catalog.is_shop_text(f"{ad.subject} {ad.body}")


def explain(ad: Ad) -> tuple[str, str] | str:
    """(бренд, тип) для брендовой одежды, (модель, тип) для техники, иначе причина отказа."""
    if found := tech.explain(ad):
        return found
    if catalog.is_junk(ad.subject):
        return "не одежда или детское"
    if catalog.admits_fake(f"{ad.subject} {ad.body}"):
        return "продавец пишет, что не оригинал"
    brand = catalog.brand_of(ad.subject, ad.body)
    if not brand:
        return "непонятно, какой бренд"
    kind = catalog.type_of(catalog.drop_tags(ad.subject)) or catalog.first_type(ad.hint) \
        or catalog.type_of(ad.body) or catalog.CATEGORY_KIND.get(ad.category)
    return (brand, kind) if kind else "не написано, что за вещь"


def classify(ad: Ad) -> tuple[str, str] | None:
    found = explain(ad)
    return None if isinstance(found, str) else found


def _stem(word: str) -> str:
    return word if word.isdigit() else word[: max(4, len(word) - 2)]


def _has(text: str, start: str) -> bool:
    """Есть ли слово с таким началом. Числа только целиком: 90 не найдётся в 1990."""
    end = r"(?!\w)" if start[-1].isdigit() else ""
    return bool(re.search(rf"(?<!\w){re.escape(start)}{end}", text))


def _has_phrase(text: str, phrase: str) -> bool:
    words = r"[\s-]+".join(map(re.escape, re.split(r"[\s-]+", phrase)))
    return bool(re.search(rf"(?<!\w){words}(?!\w)", text))


def _size_ok(want: frozenset[str], ad: Ad) -> bool:
    if ad.size:
        return bool(want & _size_tokens(ad.size))
    # Поля размера нет: ищем в заголовке и после слова «размер» в описании.
    # Русская «с» в заголовке почти всегда предлог, а не S.
    title = re.sub(r"(?<!\w)с(?!\w)", " ", ad.subject.lower())
    after = " ".join(re.findall(r"(?:размер\w*|р-р)\W{0,3}(.{1,12})", ad.body.lower()))
    return bool(want & (_size_tokens(title) | _size_tokens(after)))


def matches(watch: Watch, ad: Ad, brand: str, kind: str) -> bool:
    """Все слова запроса должны быть в объявлении; бренд и общий тип сверяем по смыслу."""
    query = Query.parse(watch.query)
    q = query.text
    if q and (want := tech.target(q)):
        title, text = catalog.norm(ad.subject), catalog.norm(f"{ad.subject} {ad.body}")
        return (tech.fits(want, brand, kind, f"{ad.subject} {ad.body}")
                and all(_has_phrase(title, p) for p in query.phrases)
                and not any(_has(text, _stem(w)) for w in query.minus))
    if q and kind in tech.KINDS:
        return False
    want_brand = catalog.brand_of(q)
    if want_brand and want_brand != brand:
        return False
    want_kind = catalog.type_of(q)
    if want_kind and want_kind != kind and (want_kind, kind) != ("кроссовки", "обувь"):
        return False
    title = catalog.norm(ad.subject)
    text = catalog.norm(f"{ad.subject} {ad.body}")
    if not all(_has_phrase(title, p) for p in query.phrases):
        return False
    if any(_has(text, _stem(w)) for w in query.minus):
        return False
    if query.sizes and not _size_ok(query.sizes, ad):
        return False
    if want_brand:
        q = catalog._BRAND_RE[want_brand].sub(" ", q)
    for same in catalog.SAME:
        if any(_has(q, s) for s in same):
            if not any(_has(text, s) for s in same):
                return False
            for s in same:
                q = re.sub(rf"(?<!\w){re.escape(s)}\w*", " ", q)
    rest = [w for w in re.findall(r"\w[\w'.-]*", q) if catalog.type_of(w) is None]
    return all(_has(text, _stem(w)) for w in rest)


def evaluate(watch: Watch, ad: Ad, comps: list[Comp], hide_fakes: bool = True) -> Deal | None:
    """comps: вещи того же бренда и типа, из них выберутся самые похожие."""
    if ad.price <= 0 or is_shop(ad):
        return None
    found = classify(ad)
    if not found or not matches(watch, ad, *found):
        return None
    brand, kind = found
    if hide_fakes and ad.price < catalog.fake_below(brand, kind):
        return None
    market = find_market(ad, brand, kind, comps)
    percent = round(100 * (1 - ad.price / market.price)) if market else None
    if watch.max_price is not None and ad.price > watch.max_price:
        return None
    if watch.min_price is not None and ad.price < watch.min_price:
        return None
    if watch.discount is not None and (percent is None or percent < watch.discount):
        return None
    low = TECH_TOO_CHEAP if kind in tech.KINDS else TOO_CHEAP
    return Deal(ad, brand, kind, market, percent, bool(market and ad.price < market.price * low),
                estimate_haggle(ad, market), estimate_resale(market) if market else None)
