"""Мастер первой настройки: спрашивает токен, сам узнаёт Telegram ID и пишет .env."""
import asyncio
import re
from pathlib import Path

import aiohttp

ENV = Path(".env")


def read_env(text: str) -> dict[str, str]:
    return dict(re.findall(r"^([A-Z_]+)=(.*)$", text, re.M))


def set_env(text: str, key: str, value: str) -> str:
    line = f"{key}={value}"
    if re.search(rf"^{key}=.*$", text, re.M):
        return re.sub(rf"^{key}=.*$", lambda _: line, text, flags=re.M)
    return text.rstrip("\n") + f"\n{line}\n"


async def tg(http, token: str, method: str, **params) -> dict:
    async with http.get(f"https://api.telegram.org/bot{token}/{method}", params=params,
                        timeout=aiohttp.ClientTimeout(total=40)) as r:
        return await r.json(content_type=None)


async def ask_token(http) -> tuple[str, str]:
    print("\n1. Открой в Telegram @BotFather, отправь /newbot, придумай имя.\n   Он пришлёт токен вида 123456:ABC...")
    while True:
        token = input("   Вставь токен сюда и нажми Enter: ").strip()
        if not re.fullmatch(r"\d+:[\w-]+", token):
            print("   Это не похоже на токен, попробуй ещё раз.")
            continue
        try:
            r = await tg(http, token, "getMe")
        except (aiohttp.ClientError, asyncio.TimeoutError):
            print("   Нет связи с Telegram, проверь интернет.")
            continue
        if r.get("ok"):
            return token, r["result"]["username"]
        print("   Telegram не принял токен, скопируй его целиком.")


async def find_user(http, token: str, username: str) -> int:
    print(f"\n2. Открой https://t.me/{username} и нажми Start (или напиши что угодно). Жду…")
    offset = 0
    while True:
        try:
            r = await tg(http, token, "getUpdates", timeout=25, offset=offset)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            await asyncio.sleep(3)
            continue
        if not r.get("ok"):
            await asyncio.sleep(3)
        for u in r.get("result") or []:
            offset = u["update_id"] + 1
            user = (u.get("message") or {}).get("from")
            if not user:
                continue
            name = " ".join(filter(None, (user.get("first_name"), user.get("last_name"))))
            if input(f"   Написал(а): {name}. Это ты? (д/н): ").strip().lower() in ("", "д", "да", "y", "yes", "l"):
                await tg(http, token, "getUpdates", offset=offset, timeout=0)
                return user["id"]


async def main() -> None:
    text = (ENV if ENV.exists() else Path(".env.example")).read_text(encoding="utf-8")
    env = read_env(text)
    if env.get("BOT_TOKEN") and env.get("ALLOWED_USERS"):
        return
    print("=== Настройка бота, один раз ===")
    async with aiohttp.ClientSession(trust_env=True) as http:
        token, username = await ask_token(http)
        user_id = await find_user(http, token, username)
    print("\n3. Ключ Claude API для легит-чека (платный, берётся на https://platform.claude.com).")
    key = input("   Вставь ключ или просто нажми Enter, чтобы пропустить: ").strip()
    for k, v in (("BOT_TOKEN", token), ("ALLOWED_USERS", str(user_id)), ("ANTHROPIC_API_KEY", key)):
        text = set_env(text, k, v)
    ENV.write_text(text, encoding="utf-8")
    print("\nГотово, настройки сохранены в .env")


if __name__ == "__main__":
    asyncio.run(main())
