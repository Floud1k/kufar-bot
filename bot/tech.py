"""Комплектующие и ноутбуки: узнаёт точную модель, чтобы сравнивать цены с такими же.

Результат тот же, что у одежды: (что сравниваем, тип). Вместо бренда стоит модель: «RTX 3060 12GB»."""
import re

from .catalog import brand_of, norm, type_of

GPU, CPU, RAM, SSD, HDD, BOARD, PSU, LAPTOP = (
    "видеокарта", "процессор", "память", "SSD", "жёсткий диск", "материнка", "блок питания", "ноутбук")
KINDS = [GPU, CPU, RAM, SSD, HDD, BOARD, PSU, LAPTOP]
NO_SPEC = "без характеристик"  # ноутбук, где не указано железо: сравнивать не с чем
EN = {GPU: "", CPU: "cpu", RAM: "ram", SSD: "", HDD: "", BOARD: "motherboard", PSU: "power supply", LAPTOP: "laptop"}

QUERIES = ["видеокарта", "видеокарта rtx", "видеокарта gtx", "видеокарта rx", "процессор", "процессор ryzen",
           "процессор intel", "оперативная память", "ssd", "жесткий диск", "материнская плата", "блок питания",
           "ноутбук", "ноутбук rtx", "macbook"]

_RU = [(r"\b[рr][тt][хx](?=\s*-?\d)", "rtx"), (r"\bгтх(?=\s*-?\d)", "gtx"), (r"\bрх(?=\s*-?\d)", "rx"),
       (r"\b(?:райзен|рязань|ризен)\b", "ryzen"), (r"\bссд\b", "ssd"), (r"\bддр(?=\s*\d)", "ddr"),
       (r"(?<=\d)\s*(?:гб|gb|гигов|гига|гиг)\b", "gb"), (r"(?<=\d)\s*(?:тб|tb|терабайт\w*)\b", "tb"),
       (r"\bмакбук\b", "macbook"), (r"\bинтел\b", "intel")]

_KIND_WORD = {
    GPU: r"\bвидео\s?карт\w*|\bвидюх\w*|\bgeforce\b|\bradeon\b",
    BOARD: r"\bматеринск\w*(?:\s+плат\w*)?|\bматеринк\w*|\bмат\.?\s*плат\w*|\bmotherboard\b",
    CPU: r"\bпроцессор\w*|\bпроц\b|\bcpu\b",
    RAM: r"\bоператив\w*(?:\s+памят\w*)?|\bозу\b|\b(?:so-?)?dimm\b|\bпамять ddr",
    SSD: r"\bssd\b|\bnvme\b|\bтвердотельн\w*",
    HDD: r"\bhdd\b|\bж[её]стк\w* диск\w*|\bвинчестер\w*",
    PSU: r"\bблок\w* питания\b|\bбп\b|\bpsu\b",
}
_LAPTOP = re.compile(
    r"\bноутбук\w*|\bноут\b|\blaptop\b|\bmacbook\b|\bнетбук\w*|\bультрабук\w*|\bthinkpad\b|\bideapad\b|\bvivobook\b"
    r"|\bzenbook\b|\bmatebook\b|\bmagicbook\b|\belitebook\b|\bprobook\b|\bchromebook\b|\blenovo legion\b|\bacer nitro\b"
    r"|\bacer (?:aspire|swift)\b|\bhp (?:omen|pavilion)\b|\bdell (?:latitude|inspiron|xps|vostro)\b")
_FOR_LAPTOP = re.compile(r"\b(?:для|от|под|к|на)\s+(?:\w+\s+)?(?:ноут\w*|laptop|macbook)")
_LAPTOP_PART = re.compile(r"\bматриц|\bклавиатур|\bпетл|\bаккумулятор|\bбатаре|\bзаряд|\bадаптер|\bсумк|\bрюкзак|\bчехол"
                          r"|\bподставк|\bкорпус|\bшлейф|\bкулер|\bвентилятор|\bкрышк|\bразъем|\bдок-?станц|\bэкран (?:для|от)")
_PC = re.compile(r"\bсистемн\w+ блок|\bсистемник|\bкомпьютер\w*|\bпк\b|\bигров\w+ (?:пк|комп)|\bсборка\b|\bмоноблок"
                 r"|\bnettop|\bнеттоп")
_PC_PART_OF = re.compile(r"\b(?:для|в|под|на)\s+(?:\w+\s+)?(?:компьютер\w*|пк|системн\w+ блок\w*)")
_NOT_IT = re.compile(r"\bкуплю\b|\bищу\b|\bремонт\b|\bвыкуп|\bскупка|\bтолько коробк|\bкоробка от|\bводоблок|\bбэкплейт"
                     r"|\bbackplate|\bрайзер|\bпереходник|\bкабел|\bрадиатор|\b(?:кулер|охлаждение|вентилятор\w*) (?:для|от|на)"
                     r"|\bкронштейн|\bдержател|\bкорпус для|\bкарман\b|\bбокс для|\bаренд")
_OK_WORDS = re.compile(r"\b(?:без|нет|никаких|не было)\s+(?:\w+\s+)?(?:артефакт|неисправн|дефект|ремонт|проблем)\w*"
                       r"|\b(?:артефактов|неисправностей|дефектов)\s+(?:нет|не)\b|\bне ремонт\w*|\bне вскрыв\w*|\bне (?:был\w* )?(?:залит|разбит|треснут)\w*")
_BROKEN = re.compile(r"\bне\s?рабоч|\bне работает\b|\bне включается|\bна запчаст|\bпод восстановлен|\bпод ремонт|\bнеисправн"
                     r"|\bартефач|\bартефакт|\bне стартует|\bнет изображения|\bбит(?:ый|ая|ые) (?:сектор|пиксел|экран)"
                     r"|\bразбит|\bна детали|\bтреснут|\bзалит\w*\b")

_GPU = re.compile(r"\b(rtx|gtx|gts|rx|arc)\s*-?\s*([ab]?\d{3,4})\s*-?\s*(ti\s*super|ti|super|xtx|xt|gre)?(?![a-z0-9])"
                  r"|\b(gt)\s*-?\s*(210|220|240|430|440|520|530|610|630|640|705|710|720|730|740|1010|1030)(?!\d)")
# У этих карт версии с разной памятью сильно отличаются в цене
_MEM_MATTERS = {"GTX 1060", "RTX 3050", "RTX 3060", "RTX 4060 TI", "RTX 5060 TI", "RX 470", "RX 480", "RX 570",
                "RX 580", "RX 5500 XT", "RX 9060 XT", "RTX 2060", "RTX 3080"}
_INTEL = re.compile(r"\b(?:core\s*)?i([3579])\s*-?\s*(\d{4,5})\s?(ks|kf|k|f|t|s|hx|hk|hq|h|u|p|g\d)?(?![a-z0-9])")
_ULTRA = re.compile(r"\bultra\s*([579])\s*-?\s*(\d{3})\s?(kf|k|f|h|u|v|hx)?(?![a-z0-9])")
_RYZEN = re.compile(r"\b(?:ryzen|r)\s*([3579])\s*-?\s*(?:pro\s*)?(\d{4})\s?(x3d|xt|x|ge|gt|g|f|hx|hs|h|u)?(?![a-z0-9])")
_XEON = re.compile(r"\b(?:xeon\s*)?(e[357])\s*-?\s*(\d{4})\s*(v\d)?(?![a-z0-9])")
_CHIPSET = re.compile(r"\b([abhqxz]\d{2,3})(?:m|e|i|d)?(?![0-9])")
_WATT = re.compile(r"\b(\d{3,4})\s*(?:w|вт|ватт)\b")
_GB = re.compile(r"\b(\d{1,4})gb\b")
_TB = re.compile(r"\b(\d{1,2}(?:[.,]\d)?)tb\b")
_KIT = re.compile(r"\b([2-4])\s*[xх*]\s*(\d{1,2})(?:gb)?\b|\b(\d{1,2})gb\s*[xх*]\s*([2-4])\b")


def _fix(text: str) -> str:
    t = norm(text)
    for pattern, to in _RU:
        t = re.sub(pattern, to, t)
    return t


def _gpu(t: str) -> str | None:
    m = _GPU.search(t)
    if not m:
        return None
    if m.group(4):
        return f"GT {m.group(5)}"
    name = f"{m.group(1)} {m.group(2)}".upper()
    if m.group(3):
        name += " " + " ".join(re.findall(r"ti|super|xtx|xt|gre", m.group(3))).upper()
    if name in _MEM_MATTERS:
        mem = [int(g) for g in _GB.findall(t) if 2 <= int(g) <= 24]
        if mem:
            name += f" {mem[0]}GB"
    return name


def _cpu(t: str) -> str | None:
    if m := _RYZEN.search(t):
        return f"Ryzen {m.group(1)} {m.group(2)}{(m.group(3) or '').upper()}"
    if m := _INTEL.search(t):
        return f"i{m.group(1)}-{m.group(2)}{(m.group(3) or '').upper()}"
    if m := _ULTRA.search(t):
        return f"Ultra {m.group(1)} {m.group(2)}{(m.group(3) or '').upper()}"
    if m := _XEON.search(t):
        return f"Xeon {m.group(1).upper()}-{m.group(2)}" + (f" {m.group(3)}" if m.group(3) else "")
    return None


def _ram(t: str) -> str | None:
    ddr = re.search(r"\bddr\s*-?([2-5])", t)
    if not ddr:
        return None
    if m := _KIT.search(t):
        size = int(m.group(1) or m.group(4)) * int(m.group(2) or m.group(3))
    elif m := _GB.search(t):
        size = int(m.group(1))
    else:
        return None
    laptop = bool(re.search(r"\bso-?\s?dimm|\bsodimm", t) or _FOR_LAPTOP.search(t))
    return f"DDR{ddr.group(1)} {size}GB" + (" SO-DIMM" if laptop else "") if 1 <= size <= 256 else None


def _disk(t: str, kind: str) -> str | None:
    if m := _TB.search(t):
        size = f"{m.group(1).replace(',', '.')}TB"
    elif m := next((x for x in _GB.finditer(t) if int(x.group(1)) >= 60), None):
        gb = int(m.group(1))
        size = next((s for lo, hi, s in ((110, 130, "120GB"), (230, 260, "250GB"), (470, 520, "500GB"),
                                         (900, 1030, "1TB"), (1900, 2050, "2TB")) if lo <= gb <= hi), f"{gb}GB")
    else:
        return None
    name = "HDD" if kind == HDD else "SSD NVMe" if re.search(r"\bnvme\b|\bm\.?2\b", t) else "SSD"
    return f"{'Внешний ' if re.search(r'внешн', t) else ''}{name} {size}"


def _board(t: str) -> str | None:
    m = _CHIPSET.search(t)
    return m.group(1).upper() if m else None


def _psu(t: str) -> str | None:
    m = _WATT.search(t)
    return f"{m.group(1)}W" if m and 200 <= int(m.group(1)) <= 2000 else None


def _laptop(t: str) -> str:
    if "macbook" in t:
        line = "Air" if "air" in t else "Pro" if "pro" in t else ""
        chip = re.search(r"\bm([1-5])\s*(pro|max)?\b", t)
        year = re.search(r"\b(20[012]\d)\b", t)
        tail = f"M{chip.group(1)}{' ' + chip.group(2).title() if chip.group(2) and line != 'Air' else ''}" if chip else (
            year.group(1) if year else "")
        return " ".join(filter(None, ("MacBook", line, tail))) if tail else NO_SPEC
    if (gpu := _GPU.search(t)) and not gpu.group(4):
        return "с " + re.sub(r" \d+GB$", "", _gpu(t))
    if m := _RYZEN.search(t):
        return f"Ryzen {m.group(1)} {m.group(2)[0]}000"
    if m := _INTEL.search(t):
        n = m.group(2)
        gen = n[:2] if len(n) == 5 or n[:2] in ("10", "11", "12", "13", "14") else n[0]
        return f"i{m.group(1)} {gen} пок."
    if m := _ULTRA.search(t):
        return f"Ultra {m.group(1)}"
    return NO_SPEC


def _kinds(t: str) -> list[str]:
    return [k for k, rx in _KIND_WORD.items() if re.search(rx, t)]


def _single(title: str) -> tuple[str | None, str] | None:
    """(модель, тип) комплектующей по заголовку."""
    kinds = _kinds(title)
    gpu, cpu = _gpu(title), _cpu(title)
    if BOARD in kinds:
        return ("комплект", BOARD) if cpu or CPU in kinds or gpu else (_board(title), BOARD)
    if PSU in kinds:
        return _psu(title), PSU
    if gpu or GPU in kinds:
        return ("комплект", GPU) if cpu else (gpu, GPU)
    if cpu or CPU in kinds:
        return ("комплект", CPU) if RAM in kinds else (cpu, CPU)
    if SSD in kinds or HDD in kinds:
        kind = SSD if SSD in kinds else HDD
        return _disk(title, kind), kind
    if RAM in kinds or re.search(r"\bddr\s*-?[2-5]", title):
        return _ram(title), RAM
    return None


def explain(ad) -> tuple[str, str] | str | None:
    """(модель, тип), причина отказа или None, если это вообще не техника."""
    # Одежда и обувь: Salomon GTX 440 не видеокарта
    if ad.category.startswith("19") or (brand_of(ad.subject) and type_of(ad.subject)):
        return None
    title = _fix(ad.subject)
    text = _fix(f"{ad.subject}. {ad.hint}. {ad.body}")
    laptop = bool(_LAPTOP.search(title)) and not _FOR_LAPTOP.search(title)
    part = _single(title)
    if not laptop and not part:
        return None
    if _NOT_IT.search(title) or (_LAPTOP.search(title) and _LAPTOP_PART.search(title)):
        return "не то: запчасть, услуга или скупка"
    if _BROKEN.search(_OK_WORDS.sub(" ", text)):
        return "сломано или на запчасти"
    if laptop:
        spec = _laptop(title)
        return (spec if spec != NO_SPEC else _laptop(text)), LAPTOP
    if _PC.search(_PC_PART_OF.sub(" ", title)):
        return "готовый компьютер"
    model, kind = part
    if model == "комплект":
        return "комплект из нескольких деталей"
    if not model:  # в заголовке просто «Видеокарта»: читаем описание
        full = _single(f"{title} {text}")
        model = full[0] if full and full[1] == kind and full[0] != "комплект" else None
    return (model, kind) if model else "не указана модель или объём"


def target(query: str) -> tuple[str | None, str, list[str]] | None:
    """Что ищут: «видеокарта rtx 3060 asus» -> (RTX 3060, видеокарта, [asus]). None, если запрос не про технику."""
    if brand_of(query):
        return None
    t = _fix(query)
    laptop = bool(_LAPTOP.search(t)) and not _FOR_LAPTOP.search(t)
    if laptop:
        model, kind = _laptop(t), LAPTOP
        model = None if model == NO_SPEC else model
    elif found := _single(t):
        model, kind = found
        if model == "комплект":
            return None
    else:
        return None
    rest = t
    if laptop:
        rest = re.sub(r"\bноутбук\w*|\bноут\b|\blaptop\b", " ", rest)
    for rx in _KIND_WORD.values():
        rest = re.sub(rx, " ", rest)
    if model:
        for rx in (_GPU, _RYZEN, _INTEL, _ULTRA, _XEON):
            rest = rx.sub(" ", rest)
        if kind == BOARD:
            rest = _CHIPSET.sub(" ", rest)
        if model.startswith("MacBook"):
            rest = re.sub(r"\bmacbook\b|\bair\b|\bpro\b|\bmax\b|\bm[1-5]\b|\b20\d\d\b", " ", rest)
        for rx in (_KIT, _GB, _TB, _WATT, re.compile(r"\bddr\s*-?\d|\bm\.?2\b")):
            rest = rx.sub(" ", rest)
    return model, kind, re.findall(r"\w[\w'.-]*", rest)


_SAME = {r"i\d|Ultra|Xeon": "intel core", "Ryzen": "amd ryzen", r"RTX|GTX|GT ": "nvidia geforce rtx gtx",
         r"RX ": "amd radeon rx", "MacBook": "apple macbook"}
_SHOP = re.compile(r"\bбезнал|\bюр\.?\s?лиц|\bрассрочк|\btrade-?\s?in\b|\bтрейд-?\s?ин\b|\bнаш\w* сервис"
                   r"|\bбольшой выбор|\bвсегда в наличии|\bгарантия от магазина")
CHECK = {
    GPU: "попроси видео теста FurMark минут на 10: без полос, артефактов и вылетов. Спроси про майнинг",
    CPU: "посмотри ножки или площадки, попроси скрин CPU-Z",
    RAM: "попроси скрин CPU-Z, вкладки Memory и SPD",
    SSD: "попроси скрин CrystalDiskInfo: здоровье диска и сколько записано",
    HDD: "попроси скрин CrystalDiskInfo: состояние и часы работы",
    BOARD: "посмотри ножки сокета и все порты, попроси показать, что запускается",
    PSU: "спроси возраст и точную модель, безымянные не бери",
    LAPTOP: "проверь батарею, экран, клавиатуру, петли. На MacBook должен быть выход из iCloud",
}


def is_shop(text: str) -> bool:
    return bool(_SHOP.search(norm(text)))


def watch_section(query: str) -> str:
    return "tech" if target(query) else "wear"


def section(kind: str) -> str:
    return "tech" if kind in KINDS else "wear"


def fits(want: tuple, model: str, kind: str, text: str) -> bool:
    want_model, want_kind, rest = want
    if kind != want_kind:
        return False
    if want_model and want_model != model:
        plain = model.replace("NVMe ", "")
        if plain != want_model and not re.fullmatch(re.escape(want_model) + r" \d+GB", model):
            return False
    t = _fix(text)
    for start, words in _SAME.items():  # «i5-12400F» подходит под «процессор intel», даже если слова intel нет
        if re.match(start, model.removeprefix("с ")):
            t += " " + words
    return all(re.search(rf"(?<!\w){re.escape(w)}", t) for w in rest)
