"""События чата: вход и выход участников, заявки, добавление бота."""

import contextlib
import logging

from aiogram.exceptions import TelegramAPIError
from aiogram.types import ChatJoinRequest, ChatMemberUpdated

from ..core import punish
from ..core.context import App, rank_of
from ..core.db import now
from ..core.targets import remember
from ..core.track import refresh_chat, touch_member
from ..core.util import esc, human_period, mention
from ..emoji import e
from . import love
from .chatsettings import render_welcome

log = logging.getLogger("zero")

GONE = ("left", "kicked")
INVITE_WINDOW = 600


def _joined(update: ChatMemberUpdated) -> bool:
    old, new = update.old_chat_member, update.new_chat_member
    was_in = old.status in ("member", "administrator", "creator") or (old.status == "restricted" and getattr(old, "is_member", False))
    is_in = new.status in ("member", "administrator", "creator") or (new.status == "restricted" and getattr(new, "is_member", False))
    return is_in and not was_in


def _left(update: ChatMemberUpdated) -> bool:
    return update.new_chat_member.status in GONE and update.old_chat_member.status not in GONE


async def entry_problems(app: App, chat_id: int, user_id: int, is_premium: bool) -> list[str]:
    settings = await app.db.settings(chat_id)
    row = await app.db.one("SELECT registered_at, star_rep FROM users WHERE user_id=?", (user_id,))
    checks: list[tuple[str, bool]] = []
    if settings.get("minreg"):
        checks.append((f"регистрация в боте меньше {settings['minreg']} дн.", now() - row["registered_at"] >= settings["minreg"] * 86400))
    if settings.get("min_msgs"):
        total = await app.db.scalar("SELECT COALESCE(SUM(msg_count),0) FROM chat_members WHERE user_id=?", (user_id,), 0)
        checks.append((f"меньше {settings['min_msgs']} сообщений", total >= settings["min_msgs"]))
    if settings.get("min_stars"):
        checks.append((f"звёздность ниже {settings['min_stars']}", row["star_rep"] >= settings["min_stars"]))
    if settings.get("need_tg_premium"):
        checks.append(("нет Telegram Premium", is_premium))
    if not checks:
        return []
    failed = [text for text, ok in checks if not ok]
    if settings.get("entry_mode") == "any":
        return failed if len(failed) == len(checks) else []
    return failed


async def blocked_by_bases(app: App, chat_id: int, user_id: int) -> str | None:
    row = await app.db.one("SELECT is_spam FROM users WHERE user_id=?", (user_id,))
    if row and row["is_spam"] and await app.db.get(chat_id, "antispam", True):
        return "база антиспама"
    grid = await app.db.one("SELECT grid_id FROM grid_chats WHERE chat_id=?", (chat_id,))
    if grid and await app.db.one("SELECT 1 FROM grid_punish WHERE grid_id=? AND user_id=? AND kind='ban'", (grid["grid_id"], user_id)):
        return "глобальный бан сетки"
    return None


async def on_member_update(app: App, update: ChatMemberUpdated) -> None:
    chat = update.chat
    if chat.type == "private":
        return
    user = update.new_chat_member.user
    if user.id == app.bot_id:
        return
    await remember(app, user)
    await touch_member(app, chat.id, user.id)
    if _joined(update):
        await handle_join(app, update)
    elif _left(update):
        await handle_leave(app, update)


async def handle_join(app: App, update: ChatMemberUpdated) -> None:
    chat_id = update.chat.id
    user = update.new_chat_member.user
    by = update.from_user
    inviter = by.id if by and by.id != user.id else None
    await app.db.execute(
        "INSERT OR IGNORE INTO chats(chat_id, title, created_at, code) VALUES(?,?,?,hex(randomblob(3)))",
        (chat_id, update.chat.title or "", now()),
    )
    await app.db.execute(
        "UPDATE chat_members SET in_chat=1, added_by=COALESCE(?, added_by) WHERE chat_id=? AND user_id=?", (inviter, chat_id, user.id)
    )
    settings = await app.db.settings(chat_id)
    await app.db.execute("INSERT INTO join_log(chat_id, user_id, at) VALUES(?,?,?)", (chat_id, user.id, now()))

    if user.is_bot:
        if settings.get("no_bots") and inviter and await rank_of(app, chat_id, inviter) < 3:
            await _safe(punish.kick(app, chat_id, user.id))
        return

    reason = await blocked_by_bases(app, chat_id, user.id)
    if reason:
        await _safe(punish.ban(app, chat_id, user.id, app.bot_id, reason, None))
        await _say(app, chat_id, f"{e('spam')} {mention(user.id, user.full_name)} не допущен: {reason}.")
        return

    if inviter:
        await app.db.execute("INSERT INTO invites(chat_id, inviter_id, invited_id, at) VALUES(?,?,?,?)", (chat_id, inviter, user.id, now()))
        if await _inviter_violation(app, chat_id, inviter, user.id, settings):
            return

    problems = await entry_problems(app, chat_id, user.id, bool(user.is_premium))
    if problems:
        await _safe(punish.kick(app, chat_id, user.id))
        if settings.get("entry_notes"):
            await _say(app, chat_id, f"{e('shield')} {mention(user.id, user.full_name)} не прошёл фильтры входа: {', '.join(problems)}.")
        return

    await _apply_grid_mute(app, chat_id, user.id)
    await welcome(app, chat_id, user, settings)


async def _apply_grid_mute(app: App, chat_id: int, user_id: int) -> None:
    row = await app.db.one(
        "SELECT p.by_id FROM grid_chats c JOIN grid_punish p ON p.grid_id=c.grid_id WHERE c.chat_id=? AND p.user_id=? AND p.kind='mute'",
        (chat_id, user_id),
    )
    if row:
        await _safe(punish.mute(app, chat_id, user_id, row["by_id"], "глобальный мут сетки", None))


async def _inviter_violation(app: App, chat_id: int, inviter: int, invited: int, settings: dict) -> bool:
    if await rank_of(app, chat_id, inviter) >= 1:
        return False
    limit = settings.get("antiraid")
    if limit and await app.db.one("SELECT 1 FROM bans WHERE chat_id=? AND user_id=?", (chat_id, invited)):
        tries = await app.db.scalar(
            "SELECT COUNT(*) FROM invites WHERE chat_id=? AND inviter_id=? AND invited_id=?", (chat_id, inviter, invited), 0
        )
        if tries >= limit:
            await _safe(punish.ban(app, chat_id, inviter, app.bot_id, "Приглашение забаненного", None))
            await _say(app, chat_id, f"{e('ban')} {await app.mention_of(inviter)} заблокирован за приглашение забаненного.")
            return True
    cap = settings.get("invite_limit")
    if cap:
        recent = await app.db.scalar(
            "SELECT COUNT(*) FROM invites WHERE chat_id=? AND inviter_id=? AND at>?", (chat_id, inviter, now() - INVITE_WINDOW), 0
        )
        if recent > cap:
            await _safe(punish.kick(app, chat_id, inviter))
            await _say(app, chat_id, f"{e('kick')} {await app.mention_of(inviter)} исключён: превышен лимит приглашений ({cap}).")
            return True
    return False


async def welcome(app: App, chat_id: int, user, settings: dict) -> None:
    row = await app.db.one("SELECT welcomed FROM chat_members WHERE chat_id=? AND user_id=?", (chat_id, user.id))
    notify = settings.get("notify_join") or settings.get("notify_both")
    template = settings.get("welcome")
    if row and row["welcomed"] and not notify:
        return
    if not template and not notify:
        return
    if row and row["welcomed"] and not notify:
        return
    parts = []
    if template and not (row and row["welcomed"]):
        parts.append(await render_welcome(app, chat_id, user.id, template))
    elif notify:
        parts.append(f"{e('hello')} {mention(user.id, user.full_name)} вошёл(а) в чат.")
    if settings.get("autokick_silent"):
        parts.append(f"{e('wait')} Напишите сообщение в течение {human_period(settings['autokick_silent'])}, иначе вас исключат.")
    if settings.get("brief_card"):
        parts.append(await brief(app, chat_id, user.id))
    if not parts:
        return
    sent = await _say(app, chat_id, "\n\n".join(parts))
    await app.db.execute("UPDATE chat_members SET welcomed=1 WHERE chat_id=? AND user_id=?", (chat_id, user.id))
    ttl = settings.get("welcome_ttl")
    if sent and ttl:
        await app.db.execute(
            "INSERT INTO timers(chat_id, user_id, fire_at, command) VALUES(?,?,?,?)",
            (chat_id, app.bot_id, now() + ttl, f"!!del:{sent.message_id}"),
        )


async def brief(app: App, chat_id: int, user_id: int) -> str:
    row = await app.db.one("SELECT * FROM users WHERE user_id=?", (user_id,))
    total = await app.db.scalar("SELECT COALESCE(SUM(msg_count),0) FROM chat_members WHERE user_id=?", (user_id,), 0)
    days = max(0, (now() - row["registered_at"]) // 86400)
    lines = [
        f"{e('info')} <b>Коротко про {esc(row['first_name'])}</b>",
        f"{e('dot')}В боте: {days} дн.",
        f"{e('dot')}Сообщений во всех чатах: {total}",
        f"{e('dot')}Звёздность: {row['star_rep']}",
    ]
    if row["is_scam"]:
        lines.append(f"{e('scam')} В базе SCAM!")
    if row["bag_open"]:
        lines.append(f"{e('dot')}Мешок: {row['candy']} {e('candy')} {row['gold']} {e('gold')}")
    return "\n".join(lines)


async def handle_leave(app: App, update: ChatMemberUpdated) -> None:
    chat_id = update.chat.id
    user = update.new_chat_member.user
    await app.db.execute("UPDATE chat_members SET in_chat=0 WHERE chat_id=? AND user_id=?", (chat_id, user.id))
    await app.db.execute("INSERT INTO leaves(chat_id, user_id, at) VALUES(?,?,?)", (chat_id, user.id, now()))
    await love.on_leave(app, chat_id, user.id)
    settings = await app.db.settings(chat_id)
    if update.new_chat_member.status == "kicked":
        return
    cfg = settings.get("autokick")
    if cfg:
        since = now() - cfg["seconds"] if cfg["seconds"] else 0
        count = await app.db.scalar("SELECT COUNT(*) FROM leaves WHERE chat_id=? AND user_id=? AND at>=?", (chat_id, user.id, since), 0)
        if count >= cfg["count"]:
            if cfg["ban"]:
                await _safe(punish.ban(app, chat_id, user.id, app.bot_id, "Автокик за выходы", None))
                await _say(app, chat_id, f"{e('ban')} {mention(user.id, user.full_name)} заблокирован автокиком.")
            else:
                await _safe(punish.kick(app, chat_id, user.id))
    if "notify_leave" in settings or settings.get("notify_both"):
        msgs = await app.db.scalar("SELECT msg_count FROM chat_members WHERE chat_id=? AND user_id=?", (chat_id, user.id), 0)
        if msgs >= settings.get("notify_leave", 0):
            await _say(app, chat_id, f"{e('left')} {mention(user.id, user.full_name)} покинул(а) чат.")


async def on_join_request(app: App, request: ChatJoinRequest) -> None:
    chat_id = request.chat.id
    settings = await app.db.settings(chat_id)
    if not settings.get("auto_requests"):
        return
    user = request.from_user
    await remember(app, user)
    reason = await blocked_by_bases(app, chat_id, user.id)
    try:
        if reason:
            await request.decline()
            with contextlib.suppress(TelegramAPIError):
                await app.bot.send_message(user.id, f"{e('no')} Заявка отклонена: {reason}.")
        else:
            await request.approve()
    except TelegramAPIError as exc:
        log.warning("заявка %s: %s", user.id, exc)


async def on_bot_status(app: App, update: ChatMemberUpdated) -> None:
    """Бота добавили в чат или убрали из него."""
    chat = update.chat
    if chat.type == "private":
        return
    if update.new_chat_member.status in ("administrator", "member"):
        await app.db.execute(
            "INSERT OR IGNORE INTO chats(chat_id, title, username, code, created_at) VALUES(?,?,?,hex(randomblob(3)),?)",
            (chat.id, chat.title or "", chat.username, now()),
        )
        await refresh_chat(app, chat.id)
        if update.new_chat_member.status == "member":
            await _say(
                app,
                chat.id,
                f"{e('hello')} Привет! Выдайте мне права администратора со всеми разрешениями — и можно работать. Список команд: «Помощь».",
            )


async def _say(app: App, chat_id: int, text: str):
    try:
        return await app.bot.send_message(chat_id, text)
    except TelegramAPIError as exc:
        log.warning("не удалось написать в %s: %s", chat_id, exc)
        return None


async def _safe(coro) -> None:
    try:
        await coro
    except TelegramAPIError as exc:
        log.warning("%s", exc)
