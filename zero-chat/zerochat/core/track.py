import logging

from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

from .context import App
from .db import now
from .targets import remember
from .util import day_number, random_code

log = logging.getLogger("zero")

ANON_ADMIN = 1087968824
CHANNEL_BOT = 136817688
SERVICE_USER = 777000


async def ensure_chat(app: App, message: Message) -> None:
    chat = message.chat
    row = await app.db.one("SELECT chat_id, creator_id FROM chats WHERE chat_id=?", (chat.id,))
    if row is None:
        code = random_code()
        while await app.db.one("SELECT 1 FROM chats WHERE code=?", (code,)):
            code = random_code()
        await app.db.execute(
            "INSERT INTO chats(chat_id, title, username, code, created_at, is_forum) VALUES(?,?,?,?,?,?)",
            (chat.id, chat.title or "", chat.username, code, now(), int(bool(chat.is_forum))),
        )
        row = await app.db.one("SELECT chat_id, creator_id FROM chats WHERE chat_id=?", (chat.id,))
    else:
        await app.db.execute(
            "UPDATE chats SET title=?, username=?, is_forum=? WHERE chat_id=?",
            (chat.title or "", chat.username, int(bool(chat.is_forum)), chat.id),
        )
    if row["creator_id"] is None:
        await refresh_chat(app, chat.id)


async def refresh_chat(app: App, chat_id: int) -> None:
    try:
        admins = await app.bot.get_chat_administrators(chat_id)
        count = await app.bot.get_chat_member_count(chat_id)
    except TelegramAPIError as exc:
        log.warning("не удалось обновить чат %s: %s", chat_id, exc)
        return
    creator = next((a for a in admins if a.status == "creator"), None)
    await app.db.execute("UPDATE chats SET members=? WHERE chat_id=?", (count, chat_id))
    if creator is None:
        return
    await remember(app, creator.user)
    old = await app.db.scalar("SELECT creator_id FROM chats WHERE chat_id=?", (chat_id,))
    await app.db.execute("UPDATE chats SET creator_id=? WHERE chat_id=?", (creator.user.id, chat_id))
    await touch_member(app, chat_id, creator.user.id)
    if old != creator.user.id:
        await app.db.execute(
            "UPDATE chat_members SET rank=5, rank_by=?, rank_at=? WHERE chat_id=? AND user_id=? AND rank<5",
            (app.bot_id, now(), chat_id, creator.user.id),
        )


async def touch_member(app: App, chat_id: int, user_id: int, *, inviter: int | None = None) -> None:
    await app.db.execute(
        "INSERT OR IGNORE INTO chat_members(chat_id, user_id, first_seen, added_by) VALUES(?,?,?,?)",
        (chat_id, user_id, now(), inviter),
    )


async def track(app: App, message: Message) -> None:
    user = message.from_user
    if user is None or user.id in (ANON_ADMIN, CHANNEL_BOT, SERVICE_USER):
        return
    await remember(app, user)
    if message.chat.type == "private":
        return
    await ensure_chat(app, message)
    await touch_member(app, message.chat.id, user.id)
    ts = now()
    await app.db.execute(
        "UPDATE chat_members SET msg_count=msg_count+1, last_msg_at=?, in_chat=1 WHERE chat_id=? AND user_id=?",
        (ts, message.chat.id, user.id),
    )
    await app.db.execute(
        "INSERT INTO msg_daily(chat_id, user_id, day, cnt) VALUES(?,?,?,1) ON CONFLICT(chat_id, user_id, day) DO UPDATE SET cnt=cnt+1",
        (message.chat.id, user.id, day_number(ts)),
    )
    await app.db.execute(
        "INSERT INTO msg_hourly(chat_id, hour, cnt) VALUES(?,?,1) ON CONFLICT(chat_id, hour) DO UPDATE SET cnt=cnt+1",
        (message.chat.id, ts // 3600),
    )
    await app.db.execute(
        "INSERT INTO user_hours(chat_id, user_id, hour, cnt) VALUES(?,?,?,1) ON CONFLICT(chat_id, user_id, hour) DO UPDATE SET cnt=cnt+1",
        (message.chat.id, user.id, (ts // 3600 + 3) % 24),
    )
