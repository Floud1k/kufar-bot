"""Проверка на живом Куфаре без Telegram: python -m bot.selftest "stone island" """
import asyncio
import sys
from collections import Counter, defaultdict
from statistics import median

import aiohttp

from .catalog import fake_below
from .deals import explain, is_shop
from .kufar import Kufar, KufarError


async def main(query: str) -> None:
    async with aiohttp.ClientSession(trust_env=True) as http:
        k = Kufar(http)
        try:
            ads = await k.search(query, pages=3)
        except KufarError as e:
            raise SystemExit(f"Ошибка: {e}")
        groups, skipped, categories = defaultdict(list), defaultdict(list), defaultdict(Counter)
        for ad in ads:
            found = explain(ad)
            if not isinstance(found, str) and not ad.price:
                found = "нет цены"
            elif not isinstance(found, str) and is_shop(ad):
                found = "магазин"
            elif not isinstance(found, str) and ad.price < fake_below(*found):
                found = "слишком дёшево для оригинала"
            if isinstance(found, str):
                skipped[found].append(ad)
            else:
                groups[found].append(ad.price / 100)
            categories[ad.category]["подходит" if not isinstance(found, str) else found] += 1
        n = sum(map(len, skipped.values()))
        print(f"«{query}»: объявлений {len(ads)}, подходит {len(ads) - n}")
        for (brand, kind), prices in sorted(groups.items(), key=lambda g: -len(g[1])):
            print(f"  {brand}, {kind}: {len(prices)} шт., обычная цена {median(prices):.0f} BYN")
        print(f"\nНе буду присылать: {n}")
        for reason, items in sorted(skipped.items(), key=lambda g: -len(g[1])):
            print(f"  {reason}: {len(items)}")
            for ad in items[:6]:
                print(f"    - {ad.subject[:60]} [{ad.category}]")
        print("\nКатегории Куфара:")
        for cat, c in sorted(categories.items(), key=lambda g: -sum(g[1].values())):
            print(f"  {cat}: подходит {c['подходит']} из {sum(c.values())}")
        print("\nПоля объявлений:")
        for ad in [a for a in ads if a.hint][:4]:
            print(f"  [{ad.category}] {ad.subject[:30]}: {ad.hint[:150]}")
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
