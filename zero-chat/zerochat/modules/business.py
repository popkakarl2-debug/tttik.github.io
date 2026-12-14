"""Бизнес-режим: предупреждения о собеседниках и команды с «!» в личных диалогах."""

import logging

from aiogram.exceptions import TelegramAPIError
from aiogram.types import BusinessConnection, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from ..core import dispatch, targets
from ..core.context import App, Ctx
from ..core.db import now
from ..core.router import Router
from ..core.util import day_number
from ..emoji import e

log = logging.getLogger("zero")

router = Router("бизнес бот", "Бизнес-бот", "бизнес")

NEW_ACCOUNT = 60 * 86400
MIN_MONTHLY_MESSAGES = 150
FLAGS = {"scam": "SCAM-статус", "spam": "Спамер", "new": "Новорег", "inactive": "Неактив"}


def _flags(raw: str) -> set[str]:
    return {f for f in raw.split(",") if f in FLAGS}


async def on_connection(app: App, connection: BusinessConnection) -> None:
    await app.db.execute(
        "INSERT INTO business(user_id, conn_id, enabled) VALUES(?,?,?) "
        "ON CONFLICT(user_id) DO UPDATE SET conn_id=excluded.conn_id, enabled=excluded.enabled",
        (connection.user.id, connection.id, int(connection.is_enabled)),
    )
    await targets.remember(app, connection.user)


async def warnings(app: App, user_id: int, flags: set[str]) -> list[str]:
    row = await app.db.one("SELECT is_scam, is_spam, registered_at FROM users WHERE user_id=?", (user_id,))
    found = []
    if row is None:
        return ["новый аккаунт: бот видит его впервые"] if "new" in flags else []
    if "scam" in flags and row["is_scam"]:
        found.append(f"{e('scam')} числится в SCAM-базе")
    if "spam" in flags and row["is_spam"]:
        found.append(f"{e('warn')} числится в базе антиспама")
    if "new" in flags and now() - row["registered_at"] < NEW_ACCOUNT:
        found.append("🆕 бот знает его меньше двух месяцев")
    if "inactive" in flags:
        total = await app.db.scalar("SELECT COALESCE(SUM(cnt),0) FROM msg_daily WHERE user_id=? AND day>?", (user_id, day_number() - 30), 0)
        if total < MIN_MONTHLY_MESSAGES:
            found.append(f"💤 мало активности: {total} сообщений за месяц")
    return found


async def _greet(app: App, owner: dict, message: Message) -> None:
    peer = message.from_user
    if peer is None or peer.is_bot:
        return
    fresh = await app.db.count("INSERT OR IGNORE INTO business_seen(owner_id, peer_id) VALUES(?,?)", (owner["user_id"], peer.id))
    if not fresh:
        return
    await targets.remember(app, peer)
    found = await warnings(app, peer.id, _flags(owner["flags"]))
    if not found:
        return
    text = f"{e('shield')} <b>Проверка собеседника</b>\n" + "\n".join(f"{e('dot')}{line}" for line in found)
    try:
        await app.bot.send_message(message.chat.id, text, business_connection_id=message.business_connection_id)
    except TelegramAPIError as exc:
        log.warning("бизнес-сообщение не отправлено: %s", exc)


async def on_message(app: App, message: Message) -> None:
    owner = await app.db.one("SELECT * FROM business WHERE conn_id=?", (message.business_connection_id,))
    if owner is None or not owner["enabled"] or message.from_user is None:
        return
    if message.from_user.id == owner["user_id"]:
        await targets.remember(app, message.from_user)
        await dispatch.handle_message(app, message, business=True)
    else:
        await _greet(app, owner, message)


def _panel(flags: set[str]) -> InlineKeyboardMarkup:
    toggles = [
        InlineKeyboardButton(text=f"{'✅' if key in flags else '▫️'} {title}", callback_data=f"biz|{key}") for key, title in FLAGS.items()
    ]
    return InlineKeyboardMarkup(
        inline_keyboard=[
            toggles[:2],
            toggles[2:],
            [InlineKeyboardButton(text="Всегда", callback_data="biz|all"), InlineKeyboardButton(text="Никогда", callback_data="biz|none")],
        ]
    )


PANEL_TEXT = f"{e('shield')} <b>Бизнес-бот</b>\nО чём предупреждать, когда новый собеседник пишет вам впервые после подключения бота."


@router.cmd("бизнес бот", key="бизнес", need_prefix=True)
async def panel(ctx: Ctx):
    row = await ctx.db.one("SELECT flags FROM business WHERE user_id=?", (ctx.user.id,))
    if row is None:
        raise ctx.fail("Бизнес-бот не подключён. Подключение: «Настройки» → «Telegram для бизнеса» → «Чат-боты».")
    markup = _panel(_flags(row["flags"]))
    if ctx.message.business_connection_id:
        await ctx.bot.send_message(ctx.user.id, PANEL_TEXT, reply_markup=markup)
    else:
        await ctx.reply(PANEL_TEXT, markup)


async def panel_callback(app: App, query: CallbackQuery) -> bool:
    data = query.data or ""
    if not data.startswith("biz|") or query.message is None:
        return False
    row = await app.db.one("SELECT flags FROM business WHERE user_id=?", (query.from_user.id,))
    if row is None:
        await query.answer("Бизнес-бот не подключён.", show_alert=True)
        return True
    flags, action = _flags(row["flags"]), data.split("|")[1]
    if action == "all":
        flags = set(FLAGS)
    elif action == "none":
        flags = set()
    elif action in FLAGS:
        flags ^= {action}
    await app.db.execute("UPDATE business SET flags=? WHERE user_id=?", (",".join(sorted(flags)), query.from_user.id))
    await query.message.edit_reply_markup(reply_markup=_panel(flags))
    await query.answer()
    return True
