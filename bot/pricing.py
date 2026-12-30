"""Оценка цены: с чем сравнить, сколько выторговать, за сколько продать.

Куфар не показывает, за сколько вещи продались, поэтому это расчёт по ценам в объявлениях.
Все допущения собраны в константах ниже, их можно менять."""
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from statistics import median

from . import catalog, tech
from .kufar import Ad

MIN_SAMPLE = 8          # меньше похожих вещей: цене не верим
MIN_MODEL_SAMPLE = 5    # для той же модели хватит и пяти
LOW, HIGH = 0.35, 3.0   # что дешевле 35% медианы (вероятно, паль) или дороже трёх медиан, не считаем
BUYER_HAGGLE = 0.10     # твой покупатель тоже попросит скинуть
QUICK = 0.30            # быстро продать: цена на уровне самых дешёвых 30% объявлений

# Слова в названии, которые не говорят о модели
_NOISE = set("""original originals new size sizes vintage archive y2k opium made in the and of for with by men man
mens women woman unisex sport style logo italy usa uk eu us cm black white grey gray red blue green brown beige pink
navy xs xl xxl xxxl polo hoodie sweatshirt zip jacket pants jeans shorts shirt tshirt tee sneakers sneaker cap bag
sweater boots""".split())


@dataclass(frozen=True)
class Comp:
    id: int
    subject: str
    condition: str
    price: int


@dataclass(frozen=True)
class Market:
    price: int   # медиана похожих
    quick: int   # граница дешёвых объявлений
    count: int
    label: str   # с чем сравнивали


@dataclass(frozen=True)
class Haggle:
    percent: int
    offer: int     # с чего начать торг
    expected: int  # на чём, скорее всего, сойдётесь
    reason: str


@dataclass(frozen=True)
class Resale:
    quick: int
    normal: int


def model_words(subject: str, brand: str) -> frozenset[str]:
    """Что отличает модель: «Кроссовки Nike Air Max 90 р.42» -> {air max, 90}"""
    t = catalog._BRAND_RE[brand].sub(" ", catalog.norm(subject))
    found = set()
    for same in catalog.SAME:
        for s in same:
            t, n = re.subn(rf"(?<!\w){re.escape(s)}\w*", " ", t)
            if n:
                found.add(same[0])
    for w in re.findall(r"[a-z0-9][a-z0-9'-]*", t):
        if w in _NOISE:
            continue
        if w.isdigit():
            # 34-64 это почти всегда размер; одна цифра важна только у Jordan 1, 4 и т.д.
            if len(w) > 4 or 34 <= int(w) <= 64 or (len(w) == 1 and brand != "Jordan"):
                continue
        elif len(w) < 3:
            continue
        found.add(w)
    return frozenset(found)


def _similar(a: frozenset[str], b: frozenset[str]) -> bool:
    return bool(a and b) and len(a & b) / len(a | b) >= 0.5


def _market(comps: list[Comp], need: int, label: str) -> Market | None:
    if len(comps) < need:
        return None
    mid = median(c.price for c in comps)
    prices = sorted(c.price for c in comps if mid * LOW <= c.price <= mid * HIGH)
    if len(prices) < need:
        return None
    return Market(int(median(prices)), prices[int(len(prices) * QUICK)], len(prices), label)


def find_market(ad: Ad, brand: str, kind: str, comps: list[Comp]) -> Market | None:
    """От самого похожего к общему: модель и состояние, модель, тип и состояние, тип."""
    comps = [c for c in comps if c.id != ad.id and c.price > 0]
    if kind in tech.KINDS:  # brand здесь уже точная модель
        if brand == tech.NO_SPEC:
            return None
        need = MIN_SAMPLE if kind == tech.LAPTOP else MIN_MODEL_SAMPLE  # ноутбуки между собой различаются сильнее
        same = [c for c in comps if c.condition == ad.condition] if ad.condition else []
        name = f"{kind} {brand}"
        return _market(same, need, f"{name}, {ad.condition.lower()}") or _market(comps, need, name)
    words = model_words(ad.subject, brand)
    model = [c for c in comps if _similar(words, model_words(c.subject, brand))]
    cond = ad.condition.lower()
    name = f"{brand} {' '.join(sorted(words))}"
    steps = []
    if cond:
        steps.append(([c for c in model if c.condition == ad.condition], MIN_MODEL_SAMPLE, f"{name}, {cond}"))
    steps.append((model, MIN_MODEL_SAMPLE, name))
    if kind in catalog.VAGUE:  # тип неизвестен: сравниваем только с той же моделью
        return next((m for args in steps if (m := _market(*args))), None)
    if cond:
        steps.append(([c for c in comps if c.condition == ad.condition], MIN_SAMPLE, f"{brand}, {kind}, {cond}"))
    steps.append((comps, MIN_SAMPLE, f"{brand}, {kind}"))
    return next((m for args in steps if (m := _market(*args))), None)


def round_price(kopecks: float) -> int:
    step = 500 if kopecks >= 5000 else 100
    return int(round(kopecks / step) * step)


_NO_HAGGLE = re.compile(r"без торга|торга нет|торг\w*\s+(?:не\s?уместен|неуместен|не предлагать)|не торгуюсь"
                        r"|цена (?:окончательная|фикс\w*)|окончательная цена")
_HAGGLE = re.compile(r"(?<!\w)торг(?!\w)|(?<!\w)торгуюсь|уступлю|скину|предлагайте цену")
_URGENT = re.compile(r"(?<!\w)срочно|нужны деньги|переезд|(?<!не )(?<!\w)подошел размер|не подош")


def listed_time(ad: Ad) -> datetime | None:
    try:
        t = datetime.fromisoformat(ad.listed_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t


def days_listed(ad: Ad) -> int | None:
    t = listed_time(ad)
    return max(0, (datetime.now(timezone.utc) - t).days) if t else None


def estimate_haggle(ad: Ad, market: Market | None) -> Haggle:
    text = catalog.norm(f"{ad.subject} {ad.body}")
    if _NO_HAGGLE.search(text):
        return Haggle(0, ad.price, ad.price, "продавец пишет, что торга нет")
    percent, reasons = 10, []
    if _HAGGLE.search(text):
        percent += 5
        reasons.append("в тексте есть торг")
    if _URGENT.search(text):
        percent += 5
        reasons.append("продавцу надо избавиться от вещи")
    days = days_listed(ad)
    if days is not None and days >= 14:
        percent += 10 if days >= 30 else 5
        reasons.append(f"висит {days} дн.")
    if market and ad.price > market.price:
        percent += 5
        reasons.append("дороже похожих")
    if market and ad.price < market.price * 0.55:
        percent -= 5
        reasons.append("и так дёшево, могут перехватить")
    percent = min(percent, 25)
    return Haggle(percent, round_price(ad.price * (1 - percent * 1.5 / 100)),
                  round_price(ad.price * (1 - percent / 100)), ", ".join(reasons) or "обычный торг")


def estimate_resale(market: Market) -> Resale:
    k = 1 - BUYER_HAGGLE
    return Resale(round_price(market.quick * k), round_price(market.price * k))
