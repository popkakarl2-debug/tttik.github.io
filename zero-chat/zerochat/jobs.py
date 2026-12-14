"""Фоновые задачи: таймеры, розыгрыши, затухание отношений, налоги рейтинга, чистка."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError

from .core import punish
from .core.context import App
from .core.db import now
from .modules import giveaways, love, notes

log = logging.getLogger("zero")

TICK = 10
HOUR = 3600
KICKS_PER_PASS = 20
PLUS_TAX = (3 * 86400, 0.05)
COINS_TAX = (2 * 86400, 0.01)
MAX_CATCH_UP = 10


async def _periods(app: App, key: str, period: int) -> int:
    """Сколько полных периодов прошло с прошлого запуска. Первый запуск только ставит отметку."""
    last = await app.db.scalar("SELECT value FROM meta WHERE key=?", (key,))
    if last is None:
        await app.db.execute("INSERT INTO meta(key, value) VALUES(?,?)", (key, now()))
        return 0
    count = min((now() - last) // period, MAX_CATCH_UP)
    if count:
        await app.db.execute("UPDATE meta SET value=value+? WHERE key=?", (count * period, key))
    return count


async def rating_taxes(app: App) -> None:
    for key, column, table, (period, rate) in (
        ("tax_plus", "plus", "chat_members", PLUS_TAX),
        ("tax_coins", "coins_in", "chat_members", COINS_TAX),
    ):
        for _ in range(await _periods(app, key, period)):
            await app.db.execute(f"UPDATE {table} SET {column}={column}-CAST({column}*? AS INTEGER) WHERE {column}>0", (rate,))


async def kick_silent(app: App) -> None:
    """Исключает тех, кто так и не написал за срок, заданный «Автокик молчунов»."""
    rows = await app.db.all("SELECT chat_id, value FROM chat_settings WHERE key='autokick_silent'")
    for row in rows:
        limit = int(row["value"])
        silent = await app.db.all(
            "SELECT m.user_id FROM chat_members m JOIN users u USING(user_id) "
            "WHERE m.chat_id=? AND m.in_chat=1 AND m.rank=0 AND m.msg_count=0 AND u.is_bot=0 "
            "AND m.first_seen<? AND m.vip_until<? LIMIT ?",
            (row["chat_id"], now() - limit, now(), KICKS_PER_PASS),
        )
        for member in silent:
            try:
                await punish.kick(app, row["chat_id"], member["user_id"])
            except TelegramForbiddenError:
                break
            except TelegramAPIError as exc:
                log.warning("автокик молчуна не удался в %s: %s", row["chat_id"], exc)


async def expire(app: App) -> None:
    db = app.db
    await db.execute("DELETE FROM awards WHERE expires_at IS NOT NULL AND expires_at<=?", (now(),))
    await db.execute("DELETE FROM proposals WHERE at<?", (now() - 86400,))
    await db.execute("DELETE FROM inline_claims WHERE at<?", (now() - 30 * 86400,))
    await db.execute(
        "DELETE FROM chat_settings WHERE key IN ('cmd_prefix','mod_icon') AND chat_id IN (SELECT chat_id FROM chats WHERE premium_until<?)",
        (now(),),
    )
    db.invalidate_settings()


JOBS: list[tuple[str, int, Callable[[App], Awaitable[None]]]] = [
    ("timers", 20, notes.fire_due),
    ("giveaways", 30, giveaways.finish_due),
    ("relations", HOUR, love.decay_hp),
    ("taxes", HOUR, rating_taxes),
    ("silent", 600, kick_silent),
    ("expire", HOUR, expire),
]


async def run_forever(app: App) -> None:
    last: dict[str, int] = {}
    while True:
        for name, every, job in JOBS:
            if now() - last.get(name, 0) < every:
                continue
            last[name] = now()
            try:
                await job(app)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("фоновая задача %s упала", name)
        await asyncio.sleep(TICK)
