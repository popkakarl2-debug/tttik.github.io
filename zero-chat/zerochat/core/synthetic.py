"""Сообщение от имени пользователя для отложенных команд (голосования, таймеры)."""

from datetime import datetime

from aiogram.types import Chat, Message, User

from .context import App


async def message_from(app: App, chat_id: int, user_id: int, text: str, message_id: int = 0) -> Message:
    row = await app.db.one("SELECT first_name, last_name, username FROM users WHERE user_id=?", (user_id,))
    user = User(
        id=user_id,
        is_bot=False,
        first_name=(row["first_name"] if row else "") or "user",
        last_name=(row["last_name"] if row else None) or None,
        username=row["username"] if row else None,
    )
    kind = "private" if chat_id > 0 else "supergroup"
    return Message(message_id=message_id, date=datetime.now(), chat=Chat(id=chat_id, type=kind), from_user=user, text=text)
