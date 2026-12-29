import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    bot_token: str
    allowed_users: frozenset[int]
    legit_enabled: bool
    poll_interval: int
    legit_daily_limit: int
    db_path: str


def load() -> Config:
    load_dotenv()
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("Не задан BOT_TOKEN: скопируй .env.example в .env и впиши токен от @BotFather")
    users = os.getenv("ALLOWED_USERS", "").replace(" ", "").split(",")
    return Config(
        bot_token=token,
        allowed_users=frozenset(int(u) for u in users if u),
        legit_enabled=bool(os.getenv("ANTHROPIC_API_KEY", "").strip()),
        poll_interval=max(20, int(os.getenv("POLL_INTERVAL") or 60)),
        legit_daily_limit=int(os.getenv("LEGIT_DAILY_LIMIT") or 20),
        db_path=os.getenv("DB_PATH") or "kufar.db",
    )
