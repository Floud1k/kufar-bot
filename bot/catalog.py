"""Бренды, типы вещей и отсев мусора. Правь списки под себя."""
import re

# Название -> варианты написания в объявлениях. Первое имя идёт в поиск Куфара.
BRANDS: dict[str, list[str]] = {
    "Stone Island": ["стон айленд", "стоун айленд", "стоник"],
    "C.P. Company": ["cp company", "c.p company", "сп компани", "си пи компани"],
    "Nike": ["найк"],
    "Jordan": ["air jordan", "джордан", "джорданы"],
    "Adidas": ["адидас"],
    "New Balance": ["нью баланс", "нью бэланс"],
    "The North Face": ["north face", "tnf", "норт фейс", "зе норт фейс"],
    "Arc'teryx": ["arcteryx", "arc teryx", "арктерикс"],
    "Carhartt": ["carhartt wip", "кархарт", "кархартт"],
    "Stussy": ["stüssy", "стусси"],
    "Supreme": ["суприм"],
    "Ralph Lauren": ["polo ralph lauren", "ральф лорен", "ральф лоран"],
    "Lacoste": ["лакост"],
    "Tommy Hilfiger": ["томми хилфигер", "tommy jeans"],
    "Calvin Klein": ["кельвин кляйн", "кельвин клейн"],
    "Levi's": ["levis", "левис", "левайс"],
    "Diesel": ["дизель"],
    "Burberry": ["барбери", "бербери"],
    "Moncler": ["монклер"],
    "Napapijri": ["напапири"],
    "Patagonia": ["патагония"],
    "Salomon": ["саломон"],
    "Asics": ["асикс"],
    "Balenciaga": ["баленсиага"],
    "Gucci": ["гуччи"],
    "Prada": ["прада"],
    "Off-White": ["off white", "офф вайт"],
    "Palm Angels": ["палм энджелс"],
    "Fred Perry": ["фред перри"],
    "Hugo Boss": ["хуго босс", "хьюго босс"],
    "Dickies": ["дикис"],
    "Rick Owens": ["рик овенс"],
    "Maison Margiela": ["margiela", "маржела"],
    "Acne Studios": ["acne studio", "акне студиос"],
    "Ami Paris": ["ami de coeur"],
    "Columbia": ["коламбия"],
    "Puma": ["пума"],
    "Reebok": ["рибок"],
    "Vans": ["ванс", "вансы"],
    "Converse": ["конверс", "конверсы"],
    "Bape": ["a bathing ape", "bathing ape", "бейп"],
    "Raf Simons": ["раф симонс"],
    "Y-3": ["y3", "y 3"],
    "Yohji Yamamoto": ["yohji", "yamamoto", "ямамото", "йоджи ямамото"],
    "Amiri": ["амири"],
    "Dior": ["christian dior", "диор"],
    "Vetements": ["ветементс", "ветмо"],
    "Missoni": ["миссони"],
    "Louis Vuitton": ["луи виттон", "луи витон", "louis vuiton", "lv"],
    "Versace": ["версаче", "versus versace"],
    "Dolce & Gabbana": ["dolce gabbana", "dolce&gabbana", "dolce and gabbana", "d&g", "дольче габбана",
                        "дольче габана"],
    "Dsquared2": ["dsquared", "дискваред"],
    "Armani": ["emporio armani", "giorgio armani", "armani exchange", "ea7", "армани"],
    "Kenzo": ["кензо"],
    "Lyle & Scott": ["lyle scott", "lyle&scott", "lyle and scott", "лайл скотт"],
    "Barbour": ["барбур"],
    "Under Armour": ["under armor", "андер армор", "андер армур"],
    "Timberland": ["тимберленд", "тимберленды"],
    "Dr. Martens": ["dr martens", "dr.martens", "doc martens", "доктор мартинс", "доктор мартенс", "мартинсы"],
    "UGG": ["ugg australia", "uggs"],  # «угги» не берём: так зовут любые валенки
    "Ed Hardy": ["эд харди"],
    "True Religion": ["тру религион"],
    "Evisu": ["эвису"],
    "Corteiz": ["crtz", "кортеиз"],
    "Trapstar": ["трапстар"],
    "Lanvin": ["ланвин"],
    "Cavempt": ["cav empt"],
}

# Как бренд пишут с ошибками. Такие объявления мало кто находит, по ним ищет режим «удача».
TYPOS: dict[str, list[str]] = {
    "Stone Island": ["stone iland", "ston island", "stoun island", "stone ireland", "стон исланд", "стоун исланд",
                     "стоне исланд"],
    "C.P. Company": ["cp compani", "c p company"],
    "Moncler": ["monkler", "манклер", "монклэр"],
    "Burberry": ["burbery", "burberi", "бурберри", "барберри"],
    "Ralph Lauren": ["ralf lauren", "ralph loren", "ralf loren", "ральф лаурен"],
    "Carhartt": ["carhart", "carhard", "кархард"],
    "The North Face": ["nort face", "north fase", "north fece", "нортфейс", "норд фейс"],
    "Arc'teryx": ["arcterix", "arkterix", "арктерекс"],
    "Balenciaga": ["balensiaga", "balenciga", "баленсьяга"],
    "Lacoste": ["lakoste", "lacosta", "лакоста"],
    "Levi's": ["livis", "ливайс", "levi strauss"],
    "Tommy Hilfiger": ["tomy hilfiger", "tommy hilfinger", "томи хилфигер", "томми хилфингер"],
    "Napapijri": ["napapiri", "napapijiri"],
    "Stussy": ["stusy", "стасси"],
    "Salomon": ["solomon", "соломон"],
    "Gucci": ["guchi", "gucchi", "гучи"],
    "Versace": ["versache", "версачи"],
    "Louis Vuitton": ["luis vuitton", "louis viton", "луи вутон"],
    "Dr. Martens": ["dr martins", "dr. martins", "мартенсы"],
    "Fred Perry": ["fred pery", "фред пери"],
    "Hugo Boss": ["hugo bos", "хуго бос"],
}

# Тип вещи -> начала слов, со знаком $ слово целиком. Порядок важен: «джинсовая куртка» это куртка.
TYPES: dict[str, list[str]] = {
    "кроссовки": ["кроссов", "кросовк", "кеды", "sneaker", "найки", "джорданы",
                  "air max", "air force", "dunk", "yeezy", "samba", "gazelle", "campus", "air jordan", "аир макс",
                  "эир макс", "аир форс", "форсы", "данк", "самба",
                  "superstar", "суперстар", "stan smith", "стен смит"],
    "ботинки": ["ботин", "сапог", "лофер", "туфл", "boots", "угги", "мартинсы", "тимберленды"],
    "шорты": ["шорт", "shorts"],
    "худи": ["худи", "толстов", "свитшот", "зип", "кофт", "олимпийк", "hoodie", "sweatshirt", "zip"],
    "свитер": ["свитер", "джемпер", "кардиган", "пуловер", "лонгслив", "sweater", "longsleeve", "водолазк"],
    "куртка": ["куртк", "ветровк", "пухови", "бомбер", "парка", "парку", "анорак", "пальто", "жилет",
               "жилетк", "джинсовк", "jacket", "parka", "vest", "windbreaker", "coat", "микропухови", "безрукавк",
               "дубленк", "плащ", "тренч", "софтшел", "softshell", "gilet", "puffer"],
    "джинсы": ["джинс", "jeans"],
    "штаны": ["штан", "брюк", "джоггер", "карго", "pants", "joggers", "cargo", "треник", "спортивки", "sweatpants"],
    "поло": ["поло"],
    "футболка": ["футбол", "майк", "тишк", "t-shirt", "tshirt", "t shirt", "tee$"],
    "рубашка": ["рубаш", "shirt", "овершот", "оверширт", "overshirt"],
    "костюм": ["костюм", "tracksuit"],
    "платье": ["плать", "юбк", "dress"],
    "шапка": ["шапк", "кепк", "бейсбол", "панам", "beanie", "snapback", "cap$", "hat$"],
    "сумка": ["сумк", "рюкзак", "мессенджер", "барсетк", "bag", "backpack"],
}

# Ниже этой цены (BYN, б/у худи) оригинал почти не встречается: считаем палью.
# Это прикидка на глаз, а не справочник. Знаешь рынок лучше, поправь.
FAKE_BELOW: dict[str, int] = {
    "Louis Vuitton": 300, "Dior": 300, "Vetements": 250, "Balenciaga": 250, "Moncler": 250, "Amiri": 250,
    "Gucci": 200, "Prada": 200, "Rick Owens": 200, "Raf Simons": 200, "Maison Margiela": 200, "Lanvin": 200,
    "Off-White": 150, "Palm Angels": 150, "Arc'teryx": 120, "Stone Island": 100, "Bape": 100, "C.P. Company": 90,
    "Burberry": 80, "Dsquared2": 80, "Supreme": 70, "Corteiz": 60, "Trapstar": 60,
}
# Во сколько раз порог для других вещей отличается от худи
_KIND_FACTOR = {"куртка": 1.5, "костюм": 1.5, "свитер": 1, "худи": 1, "кроссовки": 1, "ботинки": 1,
                "джинсы": 0.7, "штаны": 0.7, "сумка": 0.6, "платье": 0.6}


def fake_below(brand: str, kind: str) -> int:
    """Порог в копейках, 0 = для бренда порога нет."""
    return int(FAKE_BELOW.get(brand, 0) * _KIND_FACTOR.get(kind, 0.4) * 100)


# Категория Куфара -> тип, если продавец не написал, что за вещь. Коды с живой выдачи.
CATEGORY_KIND = {"19010": "одежда", "19020": "обувь"}
VAGUE = frozenset(CATEGORY_KIND.values())  # внутри них цены сравнивать нельзя: футболка и пуховик

# Уточняющие слова. Если такое есть в запросе, одного типа мало: в объявлении должно быть
# это слово или его вариант. «nike dunk» не найдёт Air Max, «ветровка» не найдёт пуховик.
SAME: list[list[str]] = [
    ["air max", "airmax", "аир макс", "эир макс", "аирмакс"],
    ["air force", "аир форс", "эир форс", "форсы"],
    ["dunk", "данк"],
    ["yeezy", "изи буст"],
    ["samba", "самба"],
    ["gazelle", "газели"],
    ["campus", "кампус"],
    ["кеды", "кед"],
    ["свитшот", "sweatshirt"],
    ["зип", "zip", "на молнии"],
    ["олимпийк"],
    ["лонгслив", "longsleeve", "long sleeve"],
    ["кардиган", "cardigan"],
    ["ветровк", "windbreaker"],
    ["анорак", "anorak"],
    ["пухови", "микропухови", "puffer", "down jacket"],
    ["бомбер", "bomber"],
    ["парка", "парку", "parka"],
    ["пальто", "coat"],
    ["жилет", "vest"],
    ["джинсовк", "джинсовая куртк"],
    ["джоггер", "joggers"],
    ["карго", "cargo"],
    ["кепк", "бейсбол", "snapback"],
    ["панам"],
    ["рюкзак", "backpack"],
    ["мессенджер", "messenger"],
    ["барсетк"],
    ["ботин", "boots"],
    ["сапог"],
    ["лофер", "loafer"],
    ["туфл"],
    ["юбк", "skirt"],
    ["овершот", "оверширт", "overshirt"],
    ["superstar", "суперстар"],
    ["stan smith", "стен смит"],
]

# Продавец сам признаёт, что это не оригинал.
_FAKE = re.compile(
    r"реплик|\bкопи[яиюй]\b|\bпал[ьи]\b|\bпаленк|\bпалён|люкс[\s-]*(?:коп|качеств)|\b1\s*[:к]\s*1\b"
    r"|\b[аa]{3,}\b|в стиле|аналог|не\s*оригинал|\breplica\b|\bfake\b|\bфейк",
    re.I,
)
# «не паль», «это не реплика» значит обратное, такие куски убираем до проверки.
_NOT_FAKE = re.compile(r"\b(?:не|ни|без)\s+(?:реплик\w*|копи\w*|пал[ьи]\w*|фейк\w*|fake|replica|аналог\w*)", re.I)
# Не одежда или не взрослая одежда.
_JUNK = re.compile(
    r"\bчех[оле]|\bкейс\b|айфон|iphone|телефон|\bчасы\b|парфюм|духи|туалетн\w* вод|\bочки\b|игрушк|"
    r"наклейк|постер|\bавто|дизельн|двигател|\bшин[ыа]\b|ноутбук|велосипед|\bмяч|\bкоробк|шнурк|стельк|"
    r"^(?:патч|нашивк)|\bjunior\b|\bkids\b|\bдетск|для мальчик|для девоч|подростк|малыш|\bна рост\b|"
    r"\b(?:куплю|ищу|ремонт|пошив|реставрац|оптом)",
    re.I,
)

# Магазин под видом частника. «Купил в магазине» сюда не попадает.
_SHOP = re.compile(
    r"\b(?:наш|нашем|нашего)\s+(?:интернет[\s-]*)?(?:магазин|шоурум|бутик|ассортимент|сайт|канал)"
    r"|\bинтернет-магазин\b|\bмагазин\s+(?:одежды|обуви|брендов|кроссовок)|\bшоурум\b|\bshowroom\b"
    r"|\b(?:под|на)\s+заказ\b|\bпредзаказ|\bв ассортименте\b|\bбольшой (?:выбор|ассортимент)"
    r"|\b(?:все|разные|любые) размеры\b|\bразмеры в наличии\b|\bв наличии (?:все )?размеры\b"
    r"|\bразмерн\w+ (?:сетка|ряд)\s*:?\s*\d|\bоптом\b|\bопт и розниц|\bдоставка из китая\b",
    re.I,
)
_SIZE_RANGE = re.compile(r"\bразмеры?\W{0,3}(?:от\s*)?(\d{2})\s*(?:-|–|—|до)\s*(\d{2})\b", re.I)


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().replace("ё", "е").replace("’", "'").replace("`", "'")).strip()


def _brand_re(names: list[str]) -> re.Pattern:
    alts = "|".join(re.escape(norm(n)) for n in sorted(names, key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{alts})(?!\w)")


_BRAND_RE = {b: _brand_re([b, *aliases, *TYPOS.get(b, [])]) for b, aliases in BRANDS.items()}
_TYPE_RE = {t: re.compile(r"(?<!\w)(?:" + "|".join(
    re.escape(x[:-1]) + r"(?!\w)" if x.endswith("$") else re.escape(x) for x in s) + ")") for t, s in TYPES.items()}


def find_brands(text: str) -> list[str]:
    """Бренды в порядке появления в тексте."""
    t = norm(text)
    found = [(m.start(), b) for b, rx in _BRAND_RE.items() if (m := rx.search(t))]
    return [b for _, b in sorted(found)]


def drop_tags(subject: str) -> str:
    """«adidas superstar (raf simons, stone island)» -> «adidas superstar».
    Скобки с брендами это приманка для поиска, если бренд уже назван или их там несколько."""
    outside = re.sub(r"\([^)]*\)?", " ", subject)
    for part in re.findall(r"\([^)]*\)?", subject):
        n = len(find_brands(part))
        if n and (n > 1 or "," in part or find_brands(outside)):
            subject = subject.replace(part, " ")
    return subject


def is_tag_spam(subject: str) -> bool:
    """«Зип-худи Vetements Champion Rick Owens Balenciaga»: какой это бренд на самом деле, неизвестно."""
    return len(find_brands(drop_tags(subject))) >= 3


def brand_of(subject: str, body: str = "") -> str | None:
    """Бренд берём из заголовка. Из описания только если он там один:
    иначе это обычно спам тегами «nike adidas puma»."""
    found = find_brands(drop_tags(subject))
    if found:
        # Линии внутри бренда важнее самого бренда: «Nike Air Jordan», «Adidas Y-3»
        return next((b for b in ("Jordan", "Y-3") if b in found), found[0])
    found = find_brands(body)
    return found[0] if len(found) == 1 else None


def type_of(text: str) -> str | None:
    t = norm(text)
    # «Поло» в названии бренда это не тип вещи.
    t = t.replace("polo ralph lauren", "ralph lauren")
    return next((name for name, rx in _TYPE_RE.items() if rx.search(t)), None)


def first_type(text: str) -> str | None:
    """Тип, названный раньше всех: «Толстовки, футболки» -> худи."""
    t = norm(text)
    found = [(m.start(), name) for name, rx in _TYPE_RE.items() if (m := rx.search(t))]
    return min(found)[1] if found else None


def admits_fake(text: str) -> bool:
    return bool(_FAKE.search(_NOT_FAKE.sub(" ", norm(text))))


def is_junk(subject: str) -> bool:
    return bool(_JUNK.search(norm(subject)))


def is_shop_text(text: str) -> bool:
    t = norm(text)
    if _SHOP.search(t):
        return True
    # «размеры 36-45» это магазин, а «размер 46-48» одна вещь
    return any(int(b) - int(a) >= 4 for a, b in _SIZE_RANGE.findall(t))
