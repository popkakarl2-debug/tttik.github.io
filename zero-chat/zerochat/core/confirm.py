"""Подтверждение действия кнопкой: действие хранится в памяти и живёт несколько минут."""

import secrets
from collections.abc import Awaitable, Callable

from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from ..emoji import label
from .context import App, Ctx
from .db import now

TTL = 300
Action = Callable[[], Awaitable[str]]


def _pending(app: App) -> dict:
    return app.memory.setdefault("confirm", {})


async def ask(ctx: Ctx, text: str, action: Action, *, yes: str = "Подтвердить") -> None:
    """Показывает вопрос с кнопками. Action вызывается один раз и возвращает текст ответа."""
    pending = _pending(ctx.app)
    for token in [t for t, (_, _, until) in pending.items() if until < now()]:
        del pending[token]
    token = secrets.token_hex(4)
    pending[token] = (ctx.user.id, action, now() + TTL)
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=label("ok", yes), callback_data=f"ask|y|{token}"),
                InlineKeyboardButton(text=label("no", "Отмена"), callback_data=f"ask|n|{token}"),
            ]
        ]
    )
    await ctx.reply(text, markup)


async def callback(app: App, query: CallbackQuery) -> bool:
    data = query.data or ""
    if not data.startswith("ask|"):
        return False
    _, answer, token = data.split("|")
    entry = _pending(app).get(token)
    if entry is None or entry[2] < now():
        await query.answer("Запрос устарел.", show_alert=True)
        return True
    owner, action, _ = entry
    if query.from_user.id != owner:
        await query.answer("Это подтверждение не для вас.", show_alert=True)
        return True
    del _pending(app)[token]
    if query.message is None:
        return True
    if answer == "n":
        await query.message.edit_text("Отменено.")
    else:
        await query.message.edit_text(await action())
    await query.answer()
    return True
