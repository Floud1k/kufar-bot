"""Клиент публичного (неофициального) API поиска Куфара."""
import asyncio
import json
import re
import time
from dataclasses import dataclass, field

import aiohttp

SEARCH_URL = "https://api.kufar.by/search-api/v2/search/rendered-paginated"
ITEM_RE = re.compile(r"kufar\.by/(?:item|vi)/(?:[\w-]+/)*(\d{6,})")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
    "Accept-Language": "ru-RU,ru;q=0.9",
    "Referer": "https://www.kufar.by/",
}


class KufarError(Exception):
    pass


@dataclass
class Ad:
    id: int
    subject: str
    body: str
    price: int  # копейки, 0 = договорная или даром
    url: str
    category: str = ""
    place: str = ""
    condition: str = ""
    size: str = ""
    company: bool = False
    images: list[str] = field(default_factory=list)
    listed_at: str = ""
    seller: str = ""
    hint: str = ""  # остальные поля объявления: вид одежды и подобное


def _to_int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _image_url(img) -> str | None:
    if isinstance(img, str):
        return img if img.startswith("https://") else None
    if not isinstance(img, dict):
        return None
    if img.get("url"):
        return img["url"]
    if img.get("media_storage") == "yams" or (not img.get("media_storage") and img.get("yams_storage")):
        i = str(img.get("id") or "")
        return f"https://yams.kufar.by/api/v1/kufar-ads/images/{i[:2]}/{i}.jpg?rule=gallery" if i else None
    path = (img.get("path") or "").lstrip("/")
    return f"https://rms.kufar.by/v1/gallery/{path}" if path else None


_NOT_HINT = {"region", "area", "condition", "category"}


def parse_ad(raw: dict) -> Ad:
    params = {}
    for p in raw.get("ad_parameters") or []:
        v = p.get("vl") or p.get("v") or ""
        params[p.get("p")] = ", ".join(map(str, v)) if isinstance(v, list) else str(v)
    size = next((v for k, v in params.items() if k and "size" in k and v), "")
    return Ad(
        id=int(raw["ad_id"]),
        subject=raw.get("subject") or "",
        body=raw.get("body") or raw.get("body_short") or "",
        price=_to_int(raw.get("price_byn")),
        url=raw.get("ad_link") or f"https://www.kufar.by/item/{raw['ad_id']}",
        category=str(raw.get("category") or ""),
        place=", ".join(x for x in (params.get("region"), params.get("area")) if x),
        condition=params.get("condition", ""),
        size=size,
        company=bool(raw.get("company_ad")),
        images=[u for u in map(_image_url, raw.get("images") or []) if u],
        listed_at=raw.get("list_time") or "",
        seller=str(raw.get("account_id") or ""),
        hint="; ".join(v for k, v in params.items() if v and k and k not in _NOT_HINT and "size" not in k),
    )


def parse_item_page(ad_id: int, html: str) -> Ad | None:
    """Страница объявления: данные лежат в JSON внутри __NEXT_DATA__."""
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(1))["props"]["initialState"]["adView"]["data"]
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(data, dict) or not data:
        return None
    imgs = data.get("images") or []
    if isinstance(imgs, dict):
        imgs = imgs.get("gallery") or []
    return Ad(
        id=ad_id,
        subject=data.get("subject") or data.get("title") or "",
        body=data.get("description") or data.get("body") or "",
        price=_to_int(data.get("price_byn")),
        url=f"https://www.kufar.by/item/{ad_id}",
        images=[u for u in map(_image_url, imgs) if u],
    )


class Kufar:
    def __init__(self, session: aiohttp.ClientSession, min_gap: float = 1.5):
        self._http = session
        self._gap = min_gap
        self._lock = asyncio.Lock()
        self._next_at = 0.0

    async def _get(self, url: str, params: dict | None = None) -> bytes:
        """Запросы строго по одному, с паузой, чтобы не нагружать сайт и не ловить бан."""
        async with self._lock:
            for attempt in range(3):
                await asyncio.sleep(max(0.0, self._next_at - time.monotonic()))
                try:
                    async with self._http.get(
                        url, params=params, headers=HEADERS, timeout=aiohttp.ClientTimeout(total=20)
                    ) as r:
                        self._next_at = time.monotonic() + self._gap
                        if r.status == 200:
                            return await r.read()
                        if r.status == 403:
                            raise KufarError("Куфар закрыл доступ (403). Он не пускает из-за границы: "
                                             "запускай бота с белорусского интернета, без VPN")
                        if r.status not in (429, 500, 502, 503, 504):
                            raise KufarError(f"Куфар ответил HTTP {r.status}")
                        wait = min(120, _to_int(r.headers.get("Retry-After")) or 5 * 2**attempt)
                except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                    wait = 5 * 2**attempt
                    if attempt == 2:
                        raise KufarError(f"Нет связи с Куфаром: {type(e).__name__}") from e
                self._next_at = time.monotonic() + wait
            raise KufarError("Куфар ограничивает запросы, попробую позже")

    async def search(self, query: str, pages: int = 1, max_price: int | None = None) -> list[Ad]:
        params = {"query": query, "sort": "lst.d", "size": "50", "lang": "ru"}
        if max_price:
            params["prc"] = f"r:0,{max_price}"
        ads: list[Ad] = []
        for _ in range(pages):
            try:
                data = json.loads(await self._get(SEARCH_URL, params))
            except ValueError as e:
                raise KufarError("Куфар вернул не JSON") from e
            ads += [parse_ad(a) for a in data.get("ads") or [] if a.get("ad_id")]
            token = next((p.get("token") for p in (data.get("pagination") or {}).get("pages") or []
                          if p.get("label") == "next"), None)
            if not token:
                break
            params["cursor"] = token
        return ads

    async def item(self, ad_id: int) -> Ad | None:
        html = await self._get(f"https://www.kufar.by/item/{ad_id}")
        return parse_item_page(ad_id, html.decode("utf-8", "ignore"))

    async def image(self, url: str) -> bytes:
        async with self._http.get(url, headers=HEADERS, timeout=aiohttp.ClientTimeout(total=20)) as r:
            r.raise_for_status()
            return await r.read()
