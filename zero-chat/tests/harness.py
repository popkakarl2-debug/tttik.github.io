"""Заглушка Telegram для проверки команд без сети."""

import itertools
import time
from pathlib import Path

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import (
    GetChat,
    GetChatAdministrators,
    GetChatMember,
    GetChatMemberCount,
    GetMe,
    SendMessage,
    TelegramMethod,
)
from aiogram.types import (
    Chat,
    ChatFullInfo,
    ChatMemberMember,
    ChatMemberOwner,
    Message,
    Update,
    User,
)

from zerochat.app import build_dispatcher, create_app
from zerochat.config import Config

BOT = User(id=999, is_bot=True, first_name="Zero", username="zero_chat_bot")
CREATOR = User(id=1, is_bot=False, first_name="Создатель")
CHAT_ID = -1001000000001


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls: list[TelegramMethod] = []
        self.ids = itertools.count(1000)

    async def close(self):
        pass

    async def stream_content(self, *a, **k):
        yield b""

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        if isinstance(method, GetMe):
            return BOT
        if isinstance(method, (SendMessage,)) or method.__api_method__.startswith("send") or method.__api_method__.startswith("edit"):
            return Message(
                message_id=next(self.ids),
                date=int(time.time()),
                chat=Chat(id=getattr(method, "chat_id", CHAT_ID), type="supergroup"),
                text=getattr(method, "text", None),
                from_user=BOT,
            )
        if isinstance(method, GetChat):
            return ChatFullInfo(
                id=CHAT_ID,
                type="supergroup",
                title="Тест",
                accent_color_id=0,
                max_reaction_count=11,
                accepted_gift_types={"unlimited_gifts": True, "limited_gifts": True, "unique_gifts": True, "premium_subscription": True},
            )
        if isinstance(method, GetChatAdministrators):
            return [ChatMemberOwner(user=CREATOR, is_anonymous=False)]
        if isinstance(method, GetChatMemberCount):
            return 5
        if isinstance(method, GetChatMember):
            return ChatMemberMember(user=User(id=method.user_id, is_bot=False, first_name="x"))
        return True

    def sent_texts(self) -> list[str]:
        return [c.text for c in self.calls if isinstance(c, SendMessage)]

    def methods(self, name: str) -> list[TelegramMethod]:
        return [c for c in self.calls if c.__api_method__ == name]


class World:
    CHAT_ID = CHAT_ID

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.counter = itertools.count(1)

    async def start(self, owners=()):
        self.session = FakeSession()
        self.bot = Bot("123456:TEST", session=self.session)
        cfg = Config(token="123456:TEST", db_path=self.tmp / "t.db", owner_ids=frozenset(owners), call_words=("зеро", "zero"))
        self.app = await create_app(cfg, self.bot)
        self.dp = build_dispatcher(self.app)
        return self

    async def say(
        self,
        user_id: int,
        text: str,
        *,
        reply_to: dict | None = None,
        name: str = "Юзер",
        username: str | None = None,
        chat_id: int = CHAT_ID,
        private: bool = False,
    ):
        n = next(self.counter)
        msg = {
            "message_id": 100 + n,
            "date": int(time.time()),
            "chat": {
                "id": user_id if private else chat_id,
                "type": "private" if private else "supergroup",
                "title": None if private else "Тест",
            },
            "from": {"id": user_id, "is_bot": False, "first_name": name if user_id != 1 else "Создатель", "username": username},
            "text": text,
        }
        if reply_to:
            msg["reply_to_message"] = reply_to
        before = len(self.session.calls)
        await self.dp.feed_update(self.bot, Update.model_validate({"update_id": n, "message": msg}))
        return self.session.calls[before:]

    async def press(self, user_id: int, data: str, *, chat_id: int = CHAT_ID):
        n = next(self.counter)
        query = {
            "id": str(n),
            "chat_instance": "x",
            "data": data,
            "from": {"id": user_id, "is_bot": False, "first_name": "Юзер"},
            "message": {
                "message_id": 7,
                "date": int(time.time()),
                "chat": {"id": chat_id, "type": "supergroup", "title": "Тест"},
                "from": {"id": BOT.id, "is_bot": True, "first_name": "Zero"},
                "text": "кнопка",
            },
        }
        before = len(self.session.calls)
        await self.dp.feed_update(self.bot, Update.model_validate({"update_id": n, "callback_query": query}))
        return self.session.calls[before:]

    async def connect_business(self, owner_id: int, connection_id: str = "bc1"):
        n = next(self.counter)
        connection = {
            "id": connection_id,
            "user": {"id": owner_id, "is_bot": False, "first_name": "Владелец"},
            "user_chat_id": owner_id,
            "date": int(time.time()),
            "is_enabled": True,
        }
        await self.dp.feed_update(self.bot, Update.model_validate({"update_id": n, "business_connection": connection}))

    async def business_say(self, owner_id: int, sender_id: int, text: str, connection_id: str = "bc1"):
        """Сообщение в личном диалоге владельца бизнес-бота с собеседником sender_id (или самого владельца)."""
        n = next(self.counter)
        peer = sender_id if sender_id != owner_id else 20
        msg = {
            "message_id": 100 + n,
            "date": int(time.time()),
            "business_connection_id": connection_id,
            "chat": {"id": peer, "type": "private"},
            "from": {"id": sender_id, "is_bot": False, "first_name": "Юзер"},
            "text": text,
        }
        before = len(self.session.calls)
        await self.dp.feed_update(self.bot, Update.model_validate({"update_id": n, "business_message": msg}))
        return self.session.calls[before:]

    async def inline(self, user_id: int, text: str):
        n = next(self.counter)
        query = {"id": str(n), "from": {"id": user_id, "is_bot": False, "first_name": "Юзер"}, "query": text, "offset": ""}
        before = len(self.session.calls)
        await self.dp.feed_update(self.bot, Update.model_validate({"update_id": n, "inline_query": query}))
        return self.session.calls[before:]

    async def balance(self, user_id: int, column: str = "candy") -> int:
        return await self.app.db.scalar(f"SELECT {column} FROM users WHERE user_id=?", (user_id,), 0)

    def reply_target(self, user_id: int, name: str = "Цель"):
        return {
            "message_id": 5,
            "date": 1,
            "chat": {"id": CHAT_ID, "type": "supergroup"},
            "from": {"id": user_id, "is_bot": False, "first_name": name},
            "text": "привет",
        }

    async def stop(self):
        await self.app.db.close()
