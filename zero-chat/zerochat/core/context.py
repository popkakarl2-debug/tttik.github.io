from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    Message,
    ReplyParameters,
    User,
)

from ..config import Config
from ..emoji import e
from .db import Database, now
from .errors import CommandError
from .router import Command, Registry
from .util import full_name, mention

if TYPE_CHECKING:
    from .router import Parsed

log = logging.getLogger("zero")


@dataclass
class App:
    bot: Bot
    db: Database
    cfg: Config
    registry: Registry
    username: str = ""
    bot_id: int = 0
    started: int = field(default_factory=now)
    memory: dict[str, Any] = field(default_factory=dict)

    async def name_of(self, user_id: int) -> str:
        row = await self.db.one("SELECT first_name, last_name, username FROM users WHERE user_id=?", (user_id,))
        if not row:
            return str(user_id)
        return full_name(row["first_name"], row["last_name"]) or row["username"] or str(user_id)

    async def mention_of(self, user_id: int) -> str:
        return mention(user_id, await self.name_of(user_id))

    async def display(self, chat_id: int, user_id: int) -> str:
        """Ссылка на пользователя с ником, званием и vip-значком чата."""
        row = await self.db.one(
            "SELECT nick, vip_emoji, vip_until FROM chat_members WHERE chat_id=? AND user_id=?",
            (chat_id, user_id),
        )
        name = (row["nick"] if row and row["nick"] else None) or await self.name_of(user_id)
        badge = ""
        if row and row["vip_emoji"] and row["vip_until"] > now():
            badge = row["vip_emoji"]
        return f"{badge}{mention(user_id, name)}" if badge else mention(user_id, name)


def real_reply(message: Message) -> Message | None:
    """Ответ на сообщение, не считая служебного ответа на корень темы форума."""
    reply = message.reply_to_message
    if reply is None:
        return None
    if reply.forum_topic_created or (message.is_topic_message and reply.message_id == message.message_thread_id):
        return None
    return reply


@dataclass
class Ctx:
    app: App
    message: Message
    user: User
    command: Command | None = None
    phrase: str = ""
    args: str = ""
    extra: str = ""
    prefixed: bool = False
    bangs: int = 0
    match: re.Match | None = None
    callback: CallbackQuery | None = None
    parsed: Parsed | None = None
    _rank: int | None = field(default=None, repr=False)
    _chat_id: int | None = field(default=None, repr=False)

    @property
    def bot(self) -> Bot:
        return self.app.bot

    @property
    def db(self) -> Database:
        return self.app.db

    @property
    def cfg(self) -> Config:
        return self.app.cfg

    @property
    def is_private(self) -> bool:
        return self.message.chat.type == "private"

    @property
    def chat_id(self) -> int:
        if self._chat_id is None:
            raise CommandError(f"{e('no')} Команда работает в чате. В личных сообщениях привяжите чат: «!привязать {{код чата}}».")
        return self._chat_id

    @property
    def raw(self) -> str:
        return (self.args + ("\n" + self.extra if self.extra else "")).strip()

    @property
    def tokens(self) -> list[str]:
        return self.args.split()

    @property
    def reply_msg(self) -> Message | None:
        return real_reply(self.message)

    @property
    def is_owner(self) -> bool:
        return self.user.id in self.cfg.owner_ids

    async def rank(self) -> int:
        if self._rank is None:
            self._rank = await rank_of(self.app, self.chat_id, self.user.id)
        return self._rank

    async def need_rank(self, minimum: int) -> None:
        if await self.rank() < minimum:
            raise CommandError(f"{e('no')} Недостаточно прав. Нужен ранг {minimum} или выше.")

    async def send(self, text: str, markup: InlineKeyboardMarkup | None = None, **kw) -> Message:
        return await self.bot.send_message(
            self.message.chat.id,
            text,
            reply_markup=markup,
            business_connection_id=self.message.business_connection_id,
            message_thread_id=self.message.message_thread_id if self.message.is_topic_message else None,
            reply_parameters=ReplyParameters(message_id=self.message.message_id, allow_sending_without_reply=True),
            **kw,
        )

    async def reply(self, text: str, markup: InlineKeyboardMarkup | None = None, **kw) -> Message | None:
        if self.callback is not None and self.callback.message is not None:
            try:
                return await self.callback.message.edit_text(text, reply_markup=markup, **kw)
            except TelegramBadRequest as exc:
                if "not modified" in str(exc):
                    return None
                raise
        return await self.send(text, markup, **kw)

    async def done(self, text: str) -> None:
        await self.reply(f"{e('ok')} {text}")

    def fail(self, text: str) -> CommandError:
        return CommandError(f"{e('no')} {text}")

    async def display(self, user_id: int) -> str:
        return await self.app.display(self.chat_id, user_id)

    async def setting(self, key: str, default: Any = None) -> Any:
        return await self.db.get(self.chat_id, key, default)


async def rank_of(app: App, chat_id: int, user_id: int) -> int:
    if user_id in app.cfg.owner_ids:
        return 5
    row = await app.db.one("SELECT rank FROM chat_members WHERE chat_id=? AND user_id=?", (chat_id, user_id))
    return row["rank"] if row else 0
