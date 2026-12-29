import json
import sqlite3
import time
from dataclasses import asdict

from . import catalog
from .deals import Watch, classify, is_shop
from .kufar import Ad
from .pricing import Comp, listed_time

SCHEMA = """
CREATE TABLE IF NOT EXISTS watches(
  id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL, query TEXT NOT NULL,
  max_price INTEGER, discount INTEGER, min_price INTEGER, UNIQUE(chat_id, query));
CREATE TABLE IF NOT EXISTS ads(
  id INTEGER PRIMARY KEY, brand TEXT, kind TEXT, price INTEGER NOT NULL,
  data TEXT NOT NULL, seen_at INTEGER NOT NULL, seller TEXT,
  first_seen INTEGER);
CREATE INDEX IF NOT EXISTS ads_market ON ads(brand, kind);
CREATE TABLE IF NOT EXISTS sent(
  chat_id INTEGER, ad_id INTEGER, price INTEGER, PRIMARY KEY(chat_id, ad_id));
CREATE TABLE IF NOT EXISTS auto(chat_id INTEGER PRIMARY KEY, percent INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS show_fakes(chat_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS no_luck(chat_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS only_new(chat_id INTEGER PRIMARY KEY, since INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS prefs(chat_id INTEGER, key TEXT, value TEXT, PRIMARY KEY(chat_id, key));
CREATE TABLE IF NOT EXISTS finds(
  chat_id INTEGER, ad_id INTEGER, brand TEXT, kind TEXT, price INTEGER, percent INTEGER, profit INTEGER,
  text TEXT, url TEXT, ebay TEXT, images TEXT, added INTEGER, listed INTEGER DEFAULT 0,
  seen INTEGER DEFAULT 0, liked INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0, PRIMARY KEY(chat_id, ad_id));
CREATE TABLE IF NOT EXISTS checks(user_id INTEGER, at INTEGER);
"""
MARKET_DAYS = 60
NEW_AGE = 86400  # «новое»: выложено на Куфар не больше суток назад
FIND_DAYS = 14  # сколько находка живёт в ленте, избранное не удаляется
FILTERS = {"price": 0, "percent": 0, "profit": 0, "sort": "new", "brand": "", "kind": "", "liked": 0}
_ORDER = {"new": "listed DESC", "percent": "percent DESC", "profit": "profit DESC", "price": "price"}
AUTO_DEFAULT = 40  # с какой выгоды присылать находки вне запросов


class DB:
    def __init__(self, path: str):
        self.c = sqlite3.connect(path, isolation_level=None)
        self.c.execute("PRAGMA journal_mode=WAL")
        self.c.executescript(SCHEMA)
        if "min_price" not in [r[1] for r in self.c.execute("PRAGMA table_info(watches)")]:
            self.c.execute("ALTER TABLE watches ADD COLUMN min_price INTEGER")  # база от старой версии
        if "seller" not in [r[1] for r in self.c.execute("PRAGMA table_info(ads)")]:
            self.c.execute("ALTER TABLE ads ADD COLUMN seller TEXT")
        if "first_seen" not in [r[1] for r in self.c.execute("PRAGMA table_info(ads)")]:
            self.c.execute("ALTER TABLE ads ADD COLUMN first_seen INTEGER")
            self.c.execute("UPDATE ads SET first_seen=seen_at")
        if "listed" not in [r[1] for r in self.c.execute("PRAGMA table_info(finds)")]:
            self.c.execute("ALTER TABLE finds ADD COLUMN listed INTEGER DEFAULT 0")
            for (ad_id,) in self.c.execute("SELECT DISTINCT ad_id FROM finds").fetchall():
                if ad := self.ad(ad_id):
                    self.c.execute("UPDATE finds SET listed=? WHERE ad_id=?", (self.listed_at(ad), ad_id))
        self.c.execute("CREATE INDEX IF NOT EXISTS ads_seller ON ads(seller)")

    def add_watch(self, chat_id: int, query: str, max_price: int | None, discount: int | None,
                  min_price: int | None = None) -> Watch:
        row = self.c.execute(
            "INSERT INTO watches(chat_id,query,max_price,discount,min_price) VALUES(?,?,?,?,?) "
            "ON CONFLICT(chat_id,query) DO UPDATE SET max_price=excluded.max_price, discount=excluded.discount, "
            "min_price=excluded.min_price "
            "RETURNING id", (chat_id, query.lower(), max_price, discount, min_price)).fetchall()[0]
        return Watch(row[0], chat_id, query.lower(), max_price, discount, min_price)

    def watches(self, chat_id: int | None = None) -> list[Watch]:
        sql = "SELECT id,chat_id,query,max_price,discount,min_price FROM watches"
        args = ()
        if chat_id is not None:
            sql, args = sql + " WHERE chat_id=?", (chat_id,)
        return [Watch(*r) for r in self.c.execute(sql + " ORDER BY id", args)]

    def del_watch(self, chat_id: int, watch_id: int) -> bool:
        return self.c.execute("DELETE FROM watches WHERE id=? AND chat_id=?", (watch_id, chat_id)).rowcount > 0

    def clear(self, chat_id: int) -> int:
        return self.c.execute("DELETE FROM watches WHERE chat_id=?", (chat_id,)).rowcount

    def auto(self, chat_id: int) -> int:
        """Процент для находок вне запросов, 0 = выключено."""
        row = self.c.execute("SELECT percent FROM auto WHERE chat_id=?", (chat_id,)).fetchone()
        return row[0] if row else AUTO_DEFAULT

    def set_auto(self, chat_id: int, percent: int) -> None:
        self.c.execute("INSERT OR REPLACE INTO auto VALUES(?,?)", (chat_id, percent))

    def shows_fakes(self, chat_id: int) -> bool:
        return self.c.execute("SELECT 1 FROM show_fakes WHERE chat_id=?", (chat_id,)).fetchone() is not None

    def set_show_fakes(self, chat_id: int, on: bool) -> None:
        self.c.execute("INSERT OR IGNORE INTO show_fakes VALUES(?)" if on else
                       "DELETE FROM show_fakes WHERE chat_id=?", (chat_id,))

    def seller_ads(self, seller: str) -> int:
        """Сколько брендовых объявлений этого продавца мы видели."""
        return self.c.execute("SELECT COUNT(*) FROM ads WHERE seller=? AND brand IS NOT NULL",
                              (seller,)).fetchone()[0] if seller else 0

    def luck(self, chat_id: int) -> bool:
        return self.c.execute("SELECT 1 FROM no_luck WHERE chat_id=?", (chat_id,)).fetchone() is None

    def set_luck(self, chat_id: int, on: bool) -> None:
        self.c.execute("DELETE FROM no_luck WHERE chat_id=?" if on else
                       "INSERT OR IGNORE INTO no_luck VALUES(?)", (chat_id,))

    def only_new(self, chat_id: int) -> int:
        """С какого времени слать объявления, 0 = слать все."""
        row = self.c.execute("SELECT since FROM only_new WHERE chat_id=?", (chat_id,)).fetchone()
        return row[0] if row else 0

    def set_only_new(self, chat_id: int, on: bool) -> None:
        if on:
            self.c.execute("INSERT OR REPLACE INTO only_new VALUES(?,?)", (chat_id, int(time.time())))
        else:
            self.c.execute("DELETE FROM only_new WHERE chat_id=?", (chat_id,))

    def is_fresh(self, ad: Ad, since: int) -> bool:
        """Выложено после since. Поднятое старое тоже получает новую дату, поэтому
        отдельно проверяем, что бот не видел это объявление раньше."""
        if not since:
            return True
        listed = listed_time(ad)
        row = self.c.execute("SELECT first_seen FROM ads WHERE id=?", (ad.id,)).fetchone()
        return bool(listed and listed.timestamp() >= since and (not row or (row[0] or 0) >= since))

    # --- лента ---

    def pref(self, chat_id: int, key: str, default: str = "") -> str:
        row = self.c.execute("SELECT value FROM prefs WHERE chat_id=? AND key=?", (chat_id, key)).fetchone()
        return row[0] if row else default

    def set_pref(self, chat_id: int, key: str, value: str) -> None:
        self.c.execute("INSERT OR REPLACE INTO prefs VALUES(?,?,?)", (chat_id, key, value))

    def filters(self, chat_id: int) -> dict:
        return {**FILTERS, **json.loads(self.pref(chat_id, "filters", "{}"))}

    def set_filters(self, chat_id: int, f: dict) -> None:
        self.set_pref(chat_id, "filters", json.dumps(f, ensure_ascii=False))

    def add_find(self, chat_id: int, ad_id: int, *, brand, kind, price, percent, profit, text, url, ebay, images,
                 listed=0) -> None:
        self.c.execute(
            "INSERT INTO finds(chat_id,ad_id,brand,kind,price,percent,profit,text,url,ebay,images,added,listed) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(chat_id,ad_id) DO UPDATE SET price=excluded.price,"
            "percent=excluded.percent,profit=excluded.profit,text=excluded.text,images=excluded.images,"
            "added=excluded.added,seen=0",
            (chat_id, ad_id, brand, kind, price, percent, profit, text, url, ebay, json.dumps(images),
             int(time.time()), listed))

    def find_ids(self, chat_id: int, f: dict) -> list[int]:
        sql, args = "SELECT ad_id FROM finds WHERE chat_id=? AND hidden=0", [chat_id]
        for key, cond in (("price", "price<=?"), ("percent", "percent>=?"), ("profit", "profit>=?"),
                          ("brand", "brand=?"), ("kind", "kind=?"), ("liked", "liked=?")):
            if f[key]:
                sql += f" AND {cond}"
                args.append(f[key])
        if f["sort"] == "new" and not f["liked"]:
            sql += " AND listed>=?"
            args.append(int(time.time()) - NEW_AGE)
        return [r[0] for r in self.c.execute(f"{sql} ORDER BY {_ORDER[f['sort']]}, ad_id DESC", args)]

    def find(self, chat_id: int, ad_id: int) -> dict:
        row = self.c.execute("SELECT text,url,ebay,images,seen,liked,listed FROM finds WHERE chat_id=? AND ad_id=?",
                             (chat_id, ad_id)).fetchone()
        return dict(zip(("text", "url", "ebay", "images", "seen", "liked", "listed"), (*row[:3], json.loads(row[3]), *row[4:])))

    def find_counts(self, chat_id: int, key: str) -> dict[str, int]:
        assert key in ("brand", "kind")
        return dict(self.c.execute(f"SELECT {key}, COUNT(*) FROM finds WHERE chat_id=? AND hidden=0 GROUP BY {key}",
                                   (chat_id,)))

    def has_find(self, chat_id: int, ad_id: int) -> bool:
        return self.c.execute("SELECT 1 FROM finds WHERE chat_id=? AND ad_id=?", (chat_id, ad_id)).fetchone() is not None

    def has_finds(self, chat_id: int) -> bool:
        return self.c.execute("SELECT 1 FROM finds WHERE chat_id=? AND hidden=0 LIMIT 1", (chat_id,)).fetchone() is not None

    def unseen(self, chat_id: int) -> int:
        """Сколько непросмотренных, выложенных за последние сутки."""
        return self.c.execute("SELECT COUNT(*) FROM finds WHERE chat_id=? AND hidden=0 AND seen=0 AND listed>=?",
                              (chat_id, int(time.time()) - NEW_AGE)).fetchone()[0]

    def mark_seen(self, chat_id: int, ad_id: int) -> None:
        self.c.execute("UPDATE finds SET seen=1 WHERE chat_id=? AND ad_id=?", (chat_id, ad_id))

    def toggle_like(self, chat_id: int, ad_id: int) -> bool:
        self.c.execute("UPDATE finds SET liked=1-liked WHERE chat_id=? AND ad_id=?", (chat_id, ad_id))
        row = self.c.execute("SELECT liked FROM finds WHERE chat_id=? AND ad_id=?", (chat_id, ad_id)).fetchone()
        return bool(row and row[0])

    def hide_find(self, chat_id: int, ad_id: int) -> None:
        self.c.execute("UPDATE finds SET hidden=1 WHERE chat_id=? AND ad_id=?", (chat_id, ad_id))

    def sent_ads(self, chat_id: int) -> list[Ad]:
        return [Ad(**json.loads(r[0])) for r in self.c.execute(
            "SELECT a.data FROM sent s JOIN ads a ON a.id=s.ad_id WHERE s.chat_id=?", (chat_id,)).fetchall()]

    def listed_at(self, ad: Ad) -> int:
        """Когда выложено. Поднятое старое получает новую дату, поэтому берём и то, когда бот увидел его впервые."""
        t = listed_time(ad)
        if not t:
            return 0
        row = self.c.execute("SELECT first_seen FROM ads WHERE id=?", (ad.id,)).fetchone()
        return min(int(t.timestamp()), row[0]) if row and row[0] else int(t.timestamp())

    def save_ad(self, ad: Ad) -> None:
        brand, kind = classify(ad) or (None, None)
        self.c.execute(
            "INSERT INTO ads(id,brand,kind,price,data,seen_at,seller,first_seen) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
            "brand=excluded.brand,kind=excluded.kind,price=excluded.price,data=excluded.data,seen_at=excluded.seen_at,"
            "seller=excluded.seller",
            (ad.id, brand, kind, ad.price, json.dumps(asdict(ad), ensure_ascii=False), int(time.time()),
             ad.seller, int(time.time())))

    def ad(self, ad_id: int) -> Ad | None:
        row = self.c.execute("SELECT data FROM ads WHERE id=?", (ad_id,)).fetchone()
        return Ad(**json.loads(row[0])) if row else None

    def comps(self, brand: str, kind: str) -> list[Comp]:
        since = int(time.time()) - MARKET_DAYS * 86400
        rows = self.c.execute("SELECT id, data FROM ads WHERE brand=? AND kind=? AND price>0 AND price>=? AND seen_at>?",
                              (brand, kind, catalog.fake_below(brand, kind), since)).fetchall()
        return [Comp(i, d["subject"], d["condition"], d["price"]) for i, d in ((i, json.loads(x)) for i, x in rows)
                if not is_shop(Ad(**d)) and not catalog.is_tag_spam(d["subject"])]  # магазины и паль портят сравнение

    def was_sent(self, chat_id: int, ad: Ad) -> bool:
        """Повторно шлём, только если цена упала ещё хотя бы на 10%."""
        row = self.c.execute("SELECT price FROM sent WHERE chat_id=? AND ad_id=?", (chat_id, ad.id)).fetchone()
        return bool(row) and ad.price > row[0] * 0.9

    def mark_sent(self, chat_id: int, ad: Ad) -> None:
        self.c.execute("INSERT OR REPLACE INTO sent VALUES(?,?,?)", (chat_id, ad.id, ad.price))

    def checks_today(self, user_id: int) -> int:
        return self.c.execute("SELECT COUNT(*) FROM checks WHERE user_id=? AND at>?",
                              (user_id, int(time.time()) - 86400)).fetchone()[0]

    def add_check(self, user_id: int) -> None:
        self.c.execute("INSERT INTO checks VALUES(?,?)", (user_id, int(time.time())))

    def cleanup(self) -> None:
        self.c.execute("DELETE FROM finds WHERE liked=0 AND added<?", (int(time.time()) - FIND_DAYS * 86400,))
        self.c.execute("DELETE FROM ads WHERE seen_at<?", (int(time.time()) - MARKET_DAYS * 86400,))
