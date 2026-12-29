"""Проверка на живом Куфаре без Telegram: python -m bot.selftest "stone island" """
import asyncio
import sys
from collections import defaultdict
from statistics import median

import aiohttp

from .deals import classify
from .kufar import Kufar, KufarError


async def main(query: str) -> None:
    async with aiohttp.ClientSession(trust_env=True) as http:
        k = Kufar(http)
        try:
            ads = await k.search(query, pages=3)
        except KufarError as e:
            raise SystemExit(f"Ошибка: {e}")
        groups, skipped = defaultdict(list), []
        for ad in ads:
            found = classify(ad)
            groups[found].append(ad.price / 100) if found and ad.price else skipped.append(ad.subject)
        print(f"«{query}»: объявлений {len(ads)}, брендовая одежда {len(ads) - len(skipped)}")
        for (brand, kind), prices in sorted(groups.items(), key=lambda g: -len(g[1])):
            print(f"  {brand}, {kind}: {len(prices)} шт., обычная цена {median(prices):.0f} BYN")
        print("Отсеяно, например:", *skipped[:15], sep="\n  - ")
        if ads:
            try:
                page = await k.item(ads[0].id)
                print("Страница объявления:", f"открылась, фото {len(page.images)}" if page else "НЕ разобралась")
                if ads[0].images:
                    print("Фото:", f"скачалось, {len(await k.image(ads[0].images[0])) // 1024} КБ")
            except (KufarError, aiohttp.ClientError, asyncio.TimeoutError) as e:
                print("НЕ открылось:", e)


if __name__ == "__main__":
    asyncio.run(main(" ".join(sys.argv[1:]) or "stone island"))
