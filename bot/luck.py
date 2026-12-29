"""Режим «удача»: ищет продавцов, которые не знают, что продают.

Мама продаёт вещи сына, бренд написан с ошибкой, про модель ни слова. Перекупы пишут иначе:
archive, opium, легит, теги с десятком брендов, много объявлений с одного аккаунта."""
import re

from . import catalog
from .kufar import Ad
from .pricing import model_words

NEED = 3            # сколько баллов нужно, чтобы считать продавца не в теме
MANY_ADS = 5        # столько брендовых объявлений у одного продавца: это перекуп
PER_ROUND = 4       # сколько особых запросов делать за круг, чтобы не нагружать Куфар

_FAMILY = re.compile(r"\b(?:сын|сына|сыну|сыном|дочь|дочери|дочка|дочке|внук|внука|внуку|муж|мужа|мужу|зять|зятя"
                     r"|дети|детей|детям|ребенок|ребенку)\b")
_LAZY = re.compile(r"\bвырос|\bне нос(?:ит|ил|им|ят)|\bлеж[аи]т|\bвисит в шкафу|\bразбира\w+ (?:шкаф|гардероб|вещи)"
                   r"|\bосвобожда|\bне подош|\bстал\w? мал|\bпривез\w+ из|\bиз (?:германии|польши|италии|америки|англии)"
                   r"|\bфирменн|\bфирма\b|\bне нужн|\bотдам|\bхорош\w+ вещь|\bподарили|\bпочти не нос|\bодевал")
_INSIDER = re.compile(r"\barchive|\bархив|\bopium|\bопиум|\bdrip|\bдрип|\by2k|\blegit|\bлегит|\bgrail|\bгрейл|\btrack\b"
                      r"|\baffliction|\bстритвир|\bstreetwear|\bтеги\b|\bресейл|\bresale|\btelegram|\bтелеграм|\bтг\b|\btg\b"
                      r"|\bvintage|\bвинтаж|\brare\b|\bрарн|\b\d+\s*/\s*10\b|\bтрейд|\btrade|\bдроп\b|\bналожк")
_TYPO = {b: catalog._brand_re(names) for b, names in catalog.TYPOS.items()}

QUERIES = [name for names in catalog.TYPOS.values() for name in names] + [
    "куртка сына", "кофта сына", "вещи сына", "вещи мужа", "сын вырос", "фирменная куртка", "фирменная кофта",
    "фирменные кроссовки", "куртка из германии", "кофта из германии",
]


def reasons(ad: Ad, brand: str, seller_ads: int) -> tuple[int, list[str]]:
    """(баллы, объяснение). 0, если похоже на перекупа."""
    title, text = catalog.norm(ad.subject), catalog.norm(f"{ad.subject} {ad.body}")
    if _INSIDER.search(text) or len(catalog.find_brands(text)) >= 3 or seller_ads >= MANY_ADS:
        return 0, []
    score, why = 0, []
    if _FAMILY.search(text):
        score += 2
        why.append("продаёт вещь родных")
    if lazy := len(set(_LAZY.findall(text))):
        score += min(lazy, 2)
        why.append("пишет как обычный человек, а не перекуп")
    if brand in _TYPO and _TYPO[brand].search(text):
        score += 1
        why.append("бренд с ошибкой")
    if brand not in catalog.find_brands(title):
        score += 1
        why.append("бренд только в описании")
    if not model_words(ad.subject, brand):
        score += 1
        why.append("модель не указана")
    return score, why
