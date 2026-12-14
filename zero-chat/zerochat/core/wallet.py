from ..emoji import e
from .db import Database, now
from .util import plural, short_number

# валюта -> (колонка в users, эмодзи, формы слова)
CURRENCIES = {
    "candy": ("candy", "candy", ("ириска", "ириски", "ирисок")),
    "coins": ("coins", "coins", ("коин", "коина", "коинов")),
    "gold": ("gold", "gold", ("голд", "голда", "голда")),
    "donate": ("donate", "donut", ("очко доната", "очка доната", "очков доната")),
    "stars": ("stars_bag", "stars", ("звезда", "звезды", "звёзд")),
}


def fmt(currency: str, amount: int) -> str:
    _, emoji, (one, few, many) = CURRENCIES[currency]
    return f"{short_number(amount)} {e(emoji)} {plural(amount, one, few, many)}"


async def _ensure(db: Database, user_id: int) -> None:
    await db.execute("INSERT OR IGNORE INTO users(user_id, registered_at) VALUES(?,?)", (user_id, now()))


async def balance(db: Database, user_id: int, currency: str) -> int:
    await _ensure(db, user_id)
    return await db.scalar(f"SELECT {CURRENCIES[currency][0]} FROM users WHERE user_id=?", (user_id,), 0)


async def change(db: Database, user_id: int, currency: str, delta: int, note: str) -> bool:
    """Меняет баланс. Если средств не хватает, возвращает False и ничего не делает."""
    column = CURRENCIES[currency][0]
    await _ensure(db, user_id)
    changed = await db.count(f"UPDATE users SET {column}={column}+? WHERE user_id=? AND {column}+?>=0", (delta, user_id, delta))
    if changed < 1:
        return False
    await db.execute("INSERT INTO ledger(user_id, currency, delta, note, at) VALUES(?,?,?,?,?)", (user_id, currency, delta, note, now()))
    return True


async def history(db: Database, user_id: int, currency: str, limit: int = 15):
    return await db.all(
        "SELECT delta, note, at FROM ledger WHERE user_id=? AND currency=? ORDER BY id DESC LIMIT ?",
        (user_id, currency, limit),
    )
