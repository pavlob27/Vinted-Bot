import asyncio
import gzip
import os
import shutil
import sqlite3
import time
from datetime import datetime

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    user_id       INTEGER PRIMARY KEY,
    username      TEXT NOT NULL DEFAULT '',
    full_name     TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'pending',   -- pending | active | blocked
    tariff        TEXT NOT NULL DEFAULT 'free',
    tariff_until  INTEGER,                           -- unix time, NULL = no expiry
    reminded      INTEGER NOT NULL DEFAULT 0,
    quiet_from    INTEGER,                           -- hour 0-23, NULL = off
    quiet_to      INTEGER,
    created_at    INTEGER NOT NULL DEFAULT 0,
    lang          TEXT NOT NULL DEFAULT ''           -- interface language: en | uk ('' = not chosen yet)
);

CREATE TABLE IF NOT EXISTS tariffs (
    name          TEXT PRIMARY KEY,
    title         TEXT NOT NULL,
    max_searches  INTEGER NOT NULL,
    interval_sec  REAL NOT NULL,
    sort          INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS settings (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS searches (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL,
    url            TEXT NOT NULL,
    domain         TEXT NOT NULL,
    params         TEXT NOT NULL,
    active         INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    name           TEXT NOT NULL DEFAULT '',
    include_words  TEXT NOT NULL DEFAULT '',
    exclude_words  TEXT NOT NULL DEFAULT '',
    price_min      REAL,
    price_max      REAL,
    UNIQUE (user_id, domain, params)
);

CREATE TABLE IF NOT EXISTS seen_items (
    domain   TEXT NOT NULL,
    params   TEXT NOT NULL,
    item_id  INTEGER NOT NULL,
    seen_at  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (domain, params, item_id)
);

CREATE INDEX IF NOT EXISTS idx_searches_user ON searches (user_id);
"""

DEFAULT_TARIFFS = [
    # name, title, max_searches, interval_sec, sort
    ("free", "Free", 2, 30, 1),
    ("basic", "Basic", 5, 10, 2),
    ("pro", "Pro", 15, 2, 3),
    ("admin", "Admin", 100, 1, 99),
]

# effective plan: if the term has ended, the free plan applies (parameter: current time)
EFF = "CASE WHEN a.tariff_until IS NOT NULL AND a.tariff_until < ? THEN 'free' ELSE a.tariff END"

FILTER_COLUMNS = {"include_words", "exclude_words", "price_min", "price_max"}
TARIFF_COLUMNS = {"title", "max_searches", "interval_sec"}


class Database:
    def __init__(self, path: str):
        self.path = path
        self.conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self.conn = await aiosqlite.connect(self.path)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.executescript(SCHEMA)
        await self._migrate()
        await self.conn.commit()

    async def close(self) -> None:
        if self.conn:
            await self.conn.close()

    # ---------- migration ----------
    async def _add_column(self, table: str, column: str, ddl: str) -> None:
        cur = await self.conn.execute(f"PRAGMA table_info({table})")
        if column not in {r["name"] for r in await cur.fetchall()}:
            await self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

    async def _migrate(self) -> None:
        now = int(time.time())

        await self._add_column("seen_items", "seen_at", "INTEGER NOT NULL DEFAULT 0")
        for col, ddl in (
            ("name", "TEXT NOT NULL DEFAULT ''"),
            ("include_words", "TEXT NOT NULL DEFAULT ''"),
            ("exclude_words", "TEXT NOT NULL DEFAULT ''"),
            ("price_min", "REAL"),
            ("price_max", "REAL"),
        ):
            await self._add_column("searches", col, ddl)

        await self.conn.execute("UPDATE seen_items SET seen_at = ? WHERE seen_at = 0", (now,))
        await self.conn.execute("CREATE INDEX IF NOT EXISTS idx_seen_at ON seen_items (seen_at)")
        await self.conn.execute("UPDATE searches SET name = 'Search ' || id WHERE name = ''")

        # Accounts that existed before languages were introduced keep the old (Ukrainian) interface
        cur = await self.conn.execute("PRAGMA table_info(accounts)")
        if "lang" not in {r["name"] for r in await cur.fetchall()}:
            await self.conn.execute("ALTER TABLE accounts ADD COLUMN lang TEXT NOT NULL DEFAULT ''")
            await self.conn.execute("UPDATE accounts SET lang = 'uk'")

        # Old users (the `users` table of a previous version) get access
        cur = await self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'users'"
        )
        if await cur.fetchone():
            await self.conn.execute(
                "INSERT OR IGNORE INTO accounts (user_id, status, tariff, created_at) "
                "SELECT user_id, 'active', 'free', ? FROM users",
                (now,),
            )
        await self.conn.execute(
            "INSERT OR IGNORE INTO accounts (user_id, status, tariff, created_at) "
            "SELECT DISTINCT user_id, 'active', 'free', ? FROM searches",
            (now,),
        )

        await self.conn.executemany(
            "INSERT OR IGNORE INTO tariffs (name, title, max_searches, interval_sec, sort) "
            "VALUES (?, ?, ?, ?, ?)",
            DEFAULT_TARIFFS,
        )
        await self.conn.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES ('registration', 'approval')"
        )

    # ---------- settings ----------
    async def get_setting(self, key: str, default: str = "") -> str:
        cur = await self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = await cur.fetchone()
        return row["value"] if row else default

    async def set_setting(self, key: str, value: str) -> None:
        await self.conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        await self.conn.commit()

    # ---------- accounts ----------
    async def get_account(self, user_id: int):
        """Account with its effective plan: t_name, t_title, t_max, t_interval."""
        now = int(time.time())
        cur = await self.conn.execute(
            "SELECT a.*, t.name AS t_name, t.title AS t_title, "
            "t.max_searches AS t_max, t.interval_sec AS t_interval "
            f"FROM accounts a JOIN tariffs t ON t.name = {EFF} WHERE a.user_id = ?",
            (now, user_id),
        )
        return await cur.fetchone()

    async def create_account(self, user_id: int, username: str, full_name: str,
                             status: str, tariff: str = "free", lang: str = "") -> None:
        await self.conn.execute(
            "INSERT OR IGNORE INTO accounts (user_id, username, full_name, status, tariff, created_at, lang) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, username or "", full_name or "", status, tariff, int(time.time()), lang),
        )
        await self.conn.commit()

    async def set_lang(self, user_id: int, lang: str) -> None:
        await self.conn.execute("UPDATE accounts SET lang = ? WHERE user_id = ?", (lang, user_id))
        await self.conn.commit()

    async def load_langs(self) -> dict[int, str]:
        cur = await self.conn.execute("SELECT user_id, lang FROM accounts WHERE lang != ''")
        return {r["user_id"]: r["lang"] for r in await cur.fetchall()}

    async def ensure_admin(self, user_id: int) -> None:
        await self.conn.execute(
            "INSERT OR IGNORE INTO accounts (user_id, status, tariff, created_at) "
            "VALUES (?, 'active', 'admin', ?)",
            (user_id, int(time.time())),
        )
        await self.conn.execute(
            "UPDATE accounts SET status = 'active', tariff = 'admin', tariff_until = NULL "
            "WHERE user_id = ?",
            (user_id,),
        )
        await self.conn.commit()

    async def update_profile(self, user_id: int, username: str, full_name: str) -> None:
        await self.conn.execute(
            "UPDATE accounts SET username = ?, full_name = ? WHERE user_id = ?",
            (username or "", full_name or "", user_id),
        )
        await self.conn.commit()

    async def set_status(self, user_id: int, status: str) -> None:
        await self.conn.execute("UPDATE accounts SET status = ? WHERE user_id = ?", (status, user_id))
        await self.conn.commit()

    async def set_tariff(self, user_id: int, tariff: str, until: int | None) -> None:
        await self.conn.execute(
            "UPDATE accounts SET tariff = ?, tariff_until = ?, reminded = 0 WHERE user_id = ?",
            (tariff, until, user_id),
        )
        await self.conn.commit()

    async def set_quiet(self, user_id: int, start: int | None, end: int | None) -> None:
        await self.conn.execute(
            "UPDATE accounts SET quiet_from = ?, quiet_to = ? WHERE user_id = ?",
            (start, end, user_id),
        )
        await self.conn.commit()

    async def count_accounts(self, status: str | None = None) -> int:
        if status:
            cur = await self.conn.execute(
                "SELECT COUNT(*) AS c FROM accounts WHERE status = ?", (status,)
            )
        else:
            cur = await self.conn.execute("SELECT COUNT(*) AS c FROM accounts")
        return (await cur.fetchone())["c"]

    async def list_accounts(self, status: str | None, offset: int, limit: int):
        now = int(time.time())
        where = "WHERE a.status = ?" if status else ""
        params = [now] + ([status] if status else []) + [limit, offset]
        cur = await self.conn.execute(
            "SELECT a.*, t.title AS t_title FROM accounts a "
            f"JOIN tariffs t ON t.name = {EFF} {where} "
            "ORDER BY a.created_at DESC, a.user_id DESC LIMIT ? OFFSET ?",
            params,
        )
        return await cur.fetchall()

    async def account_ids(self, status: str) -> list[int]:
        cur = await self.conn.execute("SELECT user_id FROM accounts WHERE status = ?", (status,))
        return [r["user_id"] for r in await cur.fetchall()]

    async def expired_accounts(self, now: int):
        cur = await self.conn.execute(
            "SELECT user_id, tariff FROM accounts "
            "WHERE tariff != 'free' AND tariff != 'admin' "
            "AND tariff_until IS NOT NULL AND tariff_until < ?",
            (now,),
        )
        return await cur.fetchall()

    async def expiring_accounts(self, now: int, horizon: int):
        cur = await self.conn.execute(
            "SELECT user_id, tariff, tariff_until FROM accounts "
            "WHERE tariff != 'free' AND tariff != 'admin' AND reminded = 0 "
            "AND tariff_until IS NOT NULL AND tariff_until >= ? AND tariff_until < ?",
            (now, now + horizon),
        )
        return await cur.fetchall()

    async def mark_reminded(self, user_id: int) -> None:
        await self.conn.execute("UPDATE accounts SET reminded = 1 WHERE user_id = ?", (user_id,))
        await self.conn.commit()

    # ---------- plans ----------
    async def list_tariffs(self, include_admin: bool = False):
        sql = "SELECT * FROM tariffs"
        if not include_admin:
            sql += " WHERE name != 'admin'"
        cur = await self.conn.execute(sql + " ORDER BY sort")
        return await cur.fetchall()

    async def get_tariff(self, name: str):
        cur = await self.conn.execute("SELECT * FROM tariffs WHERE name = ?", (name,))
        return await cur.fetchone()

    async def update_tariff(self, name: str, column: str, value) -> None:
        if column not in TARIFF_COLUMNS:
            raise ValueError("Column not allowed for plans")
        await self.conn.execute(f"UPDATE tariffs SET {column} = ? WHERE name = ?", (value, name))
        await self.conn.commit()

    # ---------- searches ----------
    async def add_search(self, user_id: int, url: str, domain: str, params: str, name: str) -> int | None:
        cur = await self.conn.execute(
            "INSERT OR IGNORE INTO searches (user_id, url, domain, params, name) VALUES (?, ?, ?, ?, ?)",
            (user_id, url, domain, params, name),
        )
        await self.conn.commit()
        return cur.lastrowid if cur.rowcount else None

    async def find_search(self, user_id: int, domain: str, params: str):
        cur = await self.conn.execute(
            "SELECT * FROM searches WHERE user_id = ? AND domain = ? AND params = ?",
            (user_id, domain, params),
        )
        return await cur.fetchone()

    async def get_search(self, search_id: int, user_id: int):
        cur = await self.conn.execute(
            "SELECT * FROM searches WHERE id = ? AND user_id = ?", (search_id, user_id)
        )
        return await cur.fetchone()

    async def list_searches(self, user_id: int):
        cur = await self.conn.execute(
            "SELECT * FROM searches WHERE user_id = ? ORDER BY id", (user_id,)
        )
        return await cur.fetchall()

    async def search_names(self, user_id: int) -> list[str]:
        cur = await self.conn.execute("SELECT name FROM searches WHERE user_id = ?", (user_id,))
        return [r["name"] for r in await cur.fetchall()]

    async def count_active(self, user_id: int) -> int:
        cur = await self.conn.execute(
            "SELECT COUNT(*) AS c FROM searches WHERE user_id = ? AND active = 1", (user_id,)
        )
        return (await cur.fetchone())["c"]

    async def count_all(self, user_id: int) -> int:
        cur = await self.conn.execute(
            "SELECT COUNT(*) AS c FROM searches WHERE user_id = ?", (user_id,)
        )
        return (await cur.fetchone())["c"]

    async def set_active(self, search_id: int, user_id: int, active: bool) -> bool:
        cur = await self.conn.execute(
            "UPDATE searches SET active = ? WHERE id = ? AND user_id = ?",
            (1 if active else 0, search_id, user_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def rename_search(self, search_id: int, user_id: int, name: str) -> bool:
        cur = await self.conn.execute(
            "UPDATE searches SET name = ? WHERE id = ? AND user_id = ?", (name, search_id, user_id)
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def set_filter(self, search_id: int, user_id: int, column: str, value) -> bool:
        if column not in FILTER_COLUMNS:
            raise ValueError("Column not allowed for filters")
        cur = await self.conn.execute(
            f"UPDATE searches SET {column} = ? WHERE id = ? AND user_id = ?",
            (value, search_id, user_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def clear_filters(self, search_id: int, user_id: int) -> bool:
        cur = await self.conn.execute(
            "UPDATE searches SET include_words = '', exclude_words = '', "
            "price_min = NULL, price_max = NULL WHERE id = ? AND user_id = ?",
            (search_id, user_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def remove_search(self, search_id: int, user_id: int) -> bool:
        cur = await self.conn.execute(
            "DELETE FROM searches WHERE id = ? AND user_id = ?", (search_id, user_id)
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def pause_user_searches(self, user_id: int) -> None:
        """The user blocked the bot: pause their searches (they can be resumed later)."""
        await self.conn.execute("UPDATE searches SET active = 0 WHERE user_id = ?", (user_id,))
        await self.conn.commit()

    async def enforce_limit(self, user_id: int) -> int:
        """If there are more active searches than the plan allows, pause the extra (newer) ones."""
        acc = await self.get_account(user_id)
        if acc is None:
            return 0
        cur = await self.conn.execute(
            "SELECT id FROM searches WHERE user_id = ? AND active = 1 ORDER BY id", (user_id,)
        )
        ids = [r["id"] for r in await cur.fetchall()]
        extra = ids[acc["t_max"]:]
        if extra:
            marks = ",".join("?" * len(extra))
            await self.conn.execute(f"UPDATE searches SET active = 0 WHERE id IN ({marks})", extra)
            await self.conn.commit()
        return len(extra)

    async def enforce_limit_for_tariff(self, tariff: str) -> int:
        cur = await self.conn.execute("SELECT user_id FROM accounts WHERE tariff = ?", (tariff,))
        total = 0
        for r in await cur.fetchall():
            total += await self.enforce_limit(r["user_id"])
        return total

    # ---------- for the monitor ----------
    async def search_intervals(self):
        """Unique searches of active users + the fastest interval among their plans."""
        now = int(time.time())
        cur = await self.conn.execute(
            "SELECT s.domain AS domain, s.params AS params, MIN(t.interval_sec) AS interval "
            "FROM searches s "
            "JOIN accounts a ON a.user_id = s.user_id AND a.status = 'active' "
            f"JOIN tariffs t ON t.name = {EFF} "
            "WHERE s.active = 1 GROUP BY s.domain, s.params",
            (now,),
        )
        return await cur.fetchall()

    async def overview(self):
        """All active accounts with their searches (for the admin overview)."""
        now = int(time.time())
        cur = await self.conn.execute(
            "SELECT a.user_id, a.full_name, a.username, t.title AS t_title, t.interval_sec AS t_interval, "
            "s.name AS sname, s.domain, s.params, s.active "
            "FROM accounts a "
            f"JOIN tariffs t ON t.name = {EFF} "
            "LEFT JOIN searches s ON s.user_id = a.user_id "
            "WHERE a.status = 'active' ORDER BY a.user_id, s.id",
            (now,),
        )
        return await cur.fetchall()

    async def subscribers(self, domain: str, params: str):
        cur = await self.conn.execute(
            "SELECT s.id, s.user_id, s.name, s.include_words, s.exclude_words, "
            "s.price_min, s.price_max, a.quiet_from, a.quiet_to "
            "FROM searches s JOIN accounts a ON a.user_id = s.user_id AND a.status = 'active' "
            "WHERE s.domain = ? AND s.params = ? AND s.active = 1",
            (domain, params),
        )
        return await cur.fetchall()

    async def is_active_search(self, search_id: int, user_id: int) -> bool:
        cur = await self.conn.execute(
            "SELECT 1 FROM searches s JOIN accounts a ON a.user_id = s.user_id "
            "WHERE s.id = ? AND s.user_id = ? AND s.active = 1 AND a.status = 'active'",
            (search_id, user_id),
        )
        return await cur.fetchone() is not None

    # ---------- seen_items ----------
    async def has_seen(self, domain: str, params: str) -> bool:
        cur = await self.conn.execute(
            "SELECT 1 FROM seen_items WHERE domain = ? AND params = ? LIMIT 1", (domain, params)
        )
        return await cur.fetchone() is not None

    async def mark_seen(self, domain: str, params: str, ids: list[int]) -> None:
        """Marks items as seen; for known ones refreshes the time (so cleanup does not touch them)."""
        if not ids:
            return
        now = int(time.time())
        await self.conn.executemany(
            "INSERT INTO seen_items (domain, params, item_id, seen_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (domain, params, item_id) DO UPDATE SET seen_at = excluded.seen_at",
            [(domain, params, i, now) for i in ids],
        )
        await self.conn.commit()

    async def filter_new(self, domain: str, params: str, ids: list[int]) -> list[int]:
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        cur = await self.conn.execute(
            f"SELECT item_id FROM seen_items WHERE domain = ? AND params = ? AND item_id IN ({marks})",
            (domain, params, *ids),
        )
        seen = {r["item_id"] for r in await cur.fetchall()}
        return [i for i in ids if i not in seen]

    # ---------- backups ----------
    def _backup_sync(self, raw: str, gz: str) -> None:
        """Consistent copy of the running database (sqlite backup API), compressed."""
        src = sqlite3.connect(self.path)
        try:
            dst = sqlite3.connect(raw)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        with open(raw, "rb") as f_in, gzip.open(gz, "wb") as f_out:
            shutil.copyfileobj(f_in, f_out)
        os.remove(raw)

    async def backup(self, backup_dir: str, keep: int = 7) -> str:
        """Creates a backup and keeps the last `keep` copies. Returns the path to the .db.gz."""
        os.makedirs(backup_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        raw = os.path.join(backup_dir, f"vinted-{stamp}.db")
        gz = raw + ".gz"
        await asyncio.to_thread(self._backup_sync, raw, gz)

        files = sorted(
            f for f in os.listdir(backup_dir) if f.startswith("vinted-") and f.endswith(".db.gz")
        )
        for old in files[:-keep]:
            os.remove(os.path.join(backup_dir, old))
        return gz

    # ---------- maintenance ----------
    async def cleanup_seen(self, max_age_days: int) -> int:
        """Deletes stale records and records of searches that no longer exist."""
        cutoff = int(time.time()) - max_age_days * 86400
        cur = await self.conn.execute("DELETE FROM seen_items WHERE seen_at < ?", (cutoff,))
        deleted = cur.rowcount
        cur = await self.conn.execute(
            "DELETE FROM seen_items WHERE NOT EXISTS ("
            "SELECT 1 FROM searches s "
            "WHERE s.domain = seen_items.domain AND s.params = seen_items.params)"
        )
        deleted += cur.rowcount
        await self.conn.commit()
        return deleted

    async def totals(self) -> dict:
        out = {}
        for name, sql in (
            ("users", "SELECT COUNT(*) AS c FROM accounts WHERE status = 'active'"),
            ("pending", "SELECT COUNT(*) AS c FROM accounts WHERE status = 'pending'"),
            ("blocked", "SELECT COUNT(*) AS c FROM accounts WHERE status = 'blocked'"),
            ("searches", "SELECT COUNT(*) AS c FROM searches WHERE active = 1"),
            ("unique_searches", "SELECT COUNT(*) AS c FROM (SELECT DISTINCT domain, params FROM searches WHERE active = 1)"),
            ("seen", "SELECT COUNT(*) AS c FROM seen_items"),
        ):
            cur = await self.conn.execute(sql)
            out[name] = (await cur.fetchone())["c"]
        return out
