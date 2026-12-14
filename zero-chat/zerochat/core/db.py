import json
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import aiosqlite

SCHEMA = Path(__file__).with_name("schema.sql")


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._conn: aiosqlite.Connection | None = None
        self._settings: dict[int, dict[str, Any]] = {}

    async def connect(self) -> None:
        self._conn = await aiosqlite.connect(self.path, isolation_level=None)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA foreign_keys=OFF")
        await self._conn.executescript(SCHEMA.read_text(encoding="utf-8"))

    async def close(self) -> None:
        if self._conn:
            await self._conn.close()

    @property
    def conn(self) -> aiosqlite.Connection:
        assert self._conn is not None, "база не подключена"
        return self._conn

    async def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        cur = await self.conn.execute(sql, tuple(params))
        last = cur.lastrowid or 0
        await cur.close()
        return last

    async def count(self, sql: str, params: Iterable[Any] = ()) -> int:
        cur = await self.conn.execute(sql, tuple(params))
        n = cur.rowcount
        await cur.close()
        return n

    async def one(self, sql: str, params: Iterable[Any] = ()):
        async with self.conn.execute(sql, tuple(params)) as cur:
            return await cur.fetchone()

    async def all(self, sql: str, params: Iterable[Any] = ()):
        async with self.conn.execute(sql, tuple(params)) as cur:
            return await cur.fetchall()

    async def scalar(self, sql: str, params: Iterable[Any] = (), default: Any = None) -> Any:
        row = await self.one(sql, params)
        return default if row is None or row[0] is None else row[0]

    async def settings(self, chat_id: int) -> dict[str, Any]:
        cached = self._settings.get(chat_id)
        if cached is None:
            rows = await self.all("SELECT key, value FROM chat_settings WHERE chat_id=?", (chat_id,))
            cached = {r["key"]: json.loads(r["value"]) for r in rows}
            self._settings[chat_id] = cached
        return cached

    def invalidate_settings(self) -> None:
        self._settings.clear()

    async def get(self, chat_id: int, key: str, default: Any = None) -> Any:
        return (await self.settings(chat_id)).get(key, default)

    async def put(self, chat_id: int, key: str, value: Any) -> None:
        await self.execute(
            "INSERT INTO chat_settings(chat_id, key, value) VALUES(?,?,?) ON CONFLICT(chat_id, key) DO UPDATE SET value=excluded.value",
            (chat_id, key, json.dumps(value, ensure_ascii=False)),
        )
        (await self.settings(chat_id))[key] = value

    async def drop(self, chat_id: int, key: str) -> None:
        await self.execute("DELETE FROM chat_settings WHERE chat_id=? AND key=?", (chat_id, key))
        (await self.settings(chat_id)).pop(key, None)

    async def drop_prefix(self, chat_id: int, prefix: str) -> None:
        await self.execute("DELETE FROM chat_settings WHERE chat_id=? AND key LIKE ?", (chat_id, prefix + "%"))
        cache = await self.settings(chat_id)
        for k in [k for k in cache if k.startswith(prefix)]:
            del cache[k]


def now() -> int:
    return int(time.time())
