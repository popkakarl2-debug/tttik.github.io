import re
from dataclasses import dataclass

from aiogram.exceptions import TelegramAPIError

from ..emoji import e
from .context import Ctx
from .db import now
from .errors import CommandError
from .util import full_name

ID_RE = re.compile(r"^\d{5,}$")
LINK_RE = re.compile(r"^(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z][\w]{3,})/?$", re.I)
TG_RE = re.compile(r"^tg://(?:openmessage|user)\?id=(\d+)", re.I)
AT_RE = re.compile(r"^@([A-Za-z][\w]{3,})$")


@dataclass(frozen=True)
class Person:
    id: int
    name: str
    is_bot: bool = False


async def remember(ctx_or_app, user) -> None:
    """Сохраняет/обновляет запись о пользователе."""
    app = getattr(ctx_or_app, "app", ctx_or_app)
    await app.db.execute(
        """
        INSERT INTO users(user_id, first_name, last_name, username, is_bot, is_premium, registered_at, last_seen)
        VALUES(?,?,?,?,?,?,?,?)
        ON CONFLICT(user_id) DO UPDATE SET first_name=excluded.first_name, last_name=excluded.last_name,
            username=excluded.username, is_premium=excluded.is_premium, last_seen=excluded.last_seen
        """,
        (
            user.id,
            user.first_name or "",
            user.last_name or "",
            (user.username or None),
            int(bool(user.is_bot)),
            int(bool(getattr(user, "is_premium", False))),
            now(),
            now(),
        ),
    )


async def by_username(ctx: Ctx, username: str) -> Person | None:
    row = await ctx.db.one("SELECT user_id, first_name, last_name, is_bot FROM users WHERE username=? COLLATE NOCASE", (username,))
    if row:
        return Person(row["user_id"], full_name(row["first_name"], row["last_name"]) or username, bool(row["is_bot"]))
    try:
        chat = await ctx.bot.get_chat("@" + username)
    except TelegramAPIError:
        return None
    if chat.type != "private":
        return None
    name = full_name(chat.first_name, chat.last_name) or username
    await ctx.db.execute(
        "INSERT OR IGNORE INTO users(user_id, first_name, last_name, username, registered_at) VALUES(?,?,?,?,?)",
        (chat.id, chat.first_name or "", chat.last_name or "", username, now()),
    )
    return Person(chat.id, name)


async def by_id(ctx: Ctx, user_id: int) -> Person:
    name = await ctx.app.name_of(user_id)
    return Person(user_id, name)


async def from_token(ctx: Ctx, token: str) -> Person | None:
    token = token.strip().rstrip(",.;")
    if m := AT_RE.match(token):
        return await by_username(ctx, m.group(1))
    if m := LINK_RE.match(token):
        return await by_username(ctx, m.group(1))
    if m := TG_RE.match(token):
        return await by_id(ctx, int(m.group(1)))
    if ID_RE.match(token):
        return await by_id(ctx, int(token))
    return None


def entity_users(ctx: Ctx) -> list[Person]:
    found = []
    for ent in ctx.message.entities or ctx.message.caption_entities or []:
        if ent.type == "text_mention" and ent.user:
            found.append(Person(ent.user.id, full_name(ent.user.first_name, ent.user.last_name), ent.user.is_bot))
    return found


async def take(ctx: Ctx, tokens: list[str], *, required: bool = True) -> tuple[Person | None, list[str]]:
    """Находит пользователя среди токенов (@ник, ссылка, id), иначе берёт автора ответа.

    Возвращает пользователя и токены без найденной ссылки.
    """
    for i, token in enumerate(tokens):
        if token.startswith(("@", "http", "t.me", "tg://")) or ID_RE.match(token):
            person = await from_token(ctx, token)
            if person:
                return person, tokens[:i] + tokens[i + 1 :]
            if token.startswith("@"):
                raise CommandError(f"{e('no')} Не знаю пользователя {token}: его нет в базе бота.")
    mentioned = entity_users(ctx)
    if mentioned:
        person = mentioned[0]
        return person, tokens
    reply = ctx.reply_msg
    if reply is not None and reply.from_user is not None:
        user = reply.from_user
        await remember(ctx, user)
        return Person(user.id, full_name(user.first_name, user.last_name), user.is_bot), tokens
    if required:
        raise CommandError(f"{e('no')} Укажите пользователя: ответьте на его сообщение или напишите @ник / ссылку.")
    return None, tokens


async def need(ctx: Ctx, tokens: list[str] | None = None) -> tuple[Person, list[str]]:
    person, rest = await take(ctx, ctx.tokens if tokens is None else tokens)
    assert person is not None
    return person, rest


async def self_or_target(ctx: Ctx, tokens: list[str] | None = None) -> tuple[Person, list[str]]:
    toks = ctx.tokens if tokens is None else tokens
    person, rest = await take(ctx, toks, required=False)
    if person is None:
        user = ctx.user
        return Person(user.id, full_name(user.first_name, user.last_name), user.is_bot), rest
    return person, rest
