import logging

from aiogram.exceptions import TelegramAPIError
from aiogram.types import ChatPermissions

from .context import App, rank_of
from .db import now

log = logging.getLogger("zero")

MUTED = ChatPermissions(
    can_send_messages=False,
    can_send_audios=False,
    can_send_documents=False,
    can_send_photos=False,
    can_send_videos=False,
    can_send_video_notes=False,
    can_send_voice_notes=False,
    can_send_polls=False,
    can_send_other_messages=False,
    can_add_web_page_previews=False,
)

OPEN = ChatPermissions(
    can_send_messages=True,
    can_send_audios=True,
    can_send_documents=True,
    can_send_photos=True,
    can_send_videos=True,
    can_send_video_notes=True,
    can_send_voice_notes=True,
    can_send_polls=True,
    can_send_other_messages=True,
    can_add_web_page_previews=True,
)


def _until(seconds: int | None) -> int | None:
    if seconds is None:
        return None
    return now() + max(seconds, 31)


async def ban(app: App, chat_id: int, user_id: int, by_id: int, reason: str | None = None, seconds: int | None = None) -> None:
    await app.bot.ban_chat_member(chat_id, user_id, until_date=_until(seconds), revoke_messages=False)
    await app.db.execute(
        "INSERT OR REPLACE INTO bans(chat_id, user_id, by_id, reason, created_at, until) VALUES(?,?,?,?,?,?)",
        (chat_id, user_id, by_id, reason, now(), None if seconds is None else now() + seconds),
    )
    await app.db.execute("UPDATE chat_members SET in_chat=0 WHERE chat_id=? AND user_id=?", (chat_id, user_id))


async def unban(app: App, chat_id: int, user_id: int) -> bool:
    await app.bot.unban_chat_member(chat_id, user_id, only_if_banned=True)
    cur = await app.db.count("DELETE FROM bans WHERE chat_id=? AND user_id=?", (chat_id, user_id))
    return cur > 0


async def kick(app: App, chat_id: int, user_id: int) -> None:
    await app.bot.ban_chat_member(chat_id, user_id, revoke_messages=False)
    await app.bot.unban_chat_member(chat_id, user_id, only_if_banned=True)
    await app.db.execute("UPDATE chat_members SET in_chat=0 WHERE chat_id=? AND user_id=?", (chat_id, user_id))


async def mute(app: App, chat_id: int, user_id: int, by_id: int, reason: str | None = None, seconds: int | None = None) -> None:
    await app.bot.restrict_chat_member(chat_id, user_id, permissions=MUTED, until_date=_until(seconds))
    await app.db.execute(
        "INSERT OR REPLACE INTO mutes(chat_id, user_id, by_id, reason, created_at, until) VALUES(?,?,?,?,?,?)",
        (chat_id, user_id, by_id, reason, now(), None if seconds is None else now() + seconds),
    )


async def unmute(app: App, chat_id: int, user_id: int) -> bool:
    try:
        chat = await app.bot.get_chat(chat_id)
        perms = chat.permissions or OPEN
    except TelegramAPIError:
        perms = OPEN
    await app.bot.restrict_chat_member(chat_id, user_id, permissions=perms)
    n = await app.db.count("DELETE FROM mutes WHERE chat_id=? AND user_id=?", (chat_id, user_id))
    return n > 0


async def active_warns(app: App, chat_id: int, user_id: int) -> list:
    await app.db.execute("DELETE FROM warns WHERE expires_at IS NOT NULL AND expires_at<?", (now(),))
    return await app.db.all("SELECT * FROM warns WHERE chat_id=? AND user_id=? ORDER BY id", (chat_id, user_id))


async def warn(app: App, chat_id: int, user_id: int, by_id: int, reason: str | None, seconds: int | None) -> tuple[int, int]:
    """Выдаёт предупреждение. Возвращает (сколько всего, лимит)."""
    settings = await app.db.settings(chat_id)
    ttl = seconds if seconds is not None else settings.get("warn_ttl")
    await app.db.execute(
        "INSERT INTO warns(chat_id, user_id, by_id, reason, created_at, expires_at) VALUES(?,?,?,?,?,?)",
        (chat_id, user_id, by_id, reason, now(), None if not ttl else now() + ttl),
    )
    total = len(await active_warns(app, chat_id, user_id))
    return total, int(settings.get("warn_limit", 3))


async def punish_limit(app: App, chat_id: int, user_id: int, by_id: int) -> str:
    """Исход при достижении лимита предупреждений. Возвращает 'ban' | 'kick' | 'trigger'."""
    from ..modules import triggers

    await app.db.execute("DELETE FROM warns WHERE chat_id=? AND user_id=?", (chat_id, user_id))
    if await triggers.fire(app, chat_id, "варнлимит", user_id, "Лимит предупреждений"):
        return "trigger"
    period = await app.db.get(chat_id, "warn_ban")
    if period:
        await ban(app, chat_id, user_id, by_id, "Лимит предупреждений", period)
        return "ban"
    if await app.db.get(chat_id, "warn_ban_forever", False):
        await ban(app, chat_id, user_id, by_id, "Лимит предупреждений", None)
        return "ban"
    await kick(app, chat_id, user_id)
    return "kick"


async def can_punish(app: App, chat_id: int, actor_id: int, target_id: int) -> bool:
    if target_id == app.bot_id:
        return False
    if actor_id in app.cfg.owner_ids:
        return True
    actor = await rank_of(app, chat_id, actor_id)
    target = await rank_of(app, chat_id, target_id)
    return actor > target
