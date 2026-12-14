"""Инлайн-режим: переводы, мешок, биржа, погода и ролевые команды в любом диалоге."""

import contextlib
import secrets

from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQuery,
    InlineQueryResultArticle,
    InputTextMessageContent,
    User,
)

from ..core import wallet
from ..core.context import App
from ..core.db import now
from ..core.rpformat import render
from ..core.targets import remember
from ..core.util import esc, full_name, mention, norm
from ..emoji import e
from .economy import bag_text, may_send
from .exchange import render_book
from .fun import weather_report
from .rp import CATALOG

CURRENCY_WORDS = {"голд": "gold", "од": "donate", "тгзв": "stars"}
RP_TTL = 3600
MAX_AMOUNT = 10**9


def _article(title: str, description: str, text: str, markup: InlineKeyboardMarkup | None = None) -> InlineQueryResultArticle:
    return InlineQueryResultArticle(
        id=secrets.token_hex(6),
        title=title,
        description=description,
        input_message_content=InputTextMessageContent(message_text=text, parse_mode="HTML"),
        reply_markup=markup,
    )


def _transfer(user: User, tokens: list[str]) -> InlineQueryResultArticle | None:
    words = [t for t in tokens if t != "@"]
    currency = "candy"
    if words and words[0] in CURRENCY_WORDS:
        currency = CURRENCY_WORDS[words.pop(0)]
    amounts = [t for t in words if t.isdigit()]
    if not amounts or not 0 < int(amounts[0]) <= MAX_AMOUNT:
        return None
    amount = int(amounts[0])
    nonce = secrets.token_hex(4)
    price = wallet.fmt(currency, amount)
    text = f"{e('check')} {mention(user.id, user.full_name)} передаёт {price}.\nПолучатель должен нажать кнопку."
    markup = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Получить", callback_data=f"ic|{nonce}|{currency}|{amount}|{user.id}")]]
    )
    return _article(f"Передать {amount}", f"{wallet.CURRENCIES[currency][2][1]}, получает первый нажавший", text, markup)


async def _rp(app: App, user: User, text: str) -> InlineQueryResultArticle | None:
    name, _, note = text.partition("\n")
    wanted = norm(name)
    item = next((i for i in CATALOG if norm(i["name"]) == wanted), None)
    if item is None:
        return None
    nonce = secrets.token_hex(4)
    app.memory[f"irp:{nonce}"] = (item, user.id, note.strip()[:200], now())
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Принять", callback_data=f"irp|{nonce}|y"),
                InlineKeyboardButton(text="Отклонить", callback_data=f"irp|{nonce}|n"),
            ]
        ]
    )
    body = f"{item['emoji']} {mention(user.id, user.full_name)} хочет: <b>{esc(item['name'])}</b>"
    if note.strip():
        body += f"\n{e('note')} {esc(note.strip()[:200])}"
    return _article(item["name"].capitalize(), "Ролевое действие — собеседник принимает кнопкой", body, markup)


async def on_inline(app: App, query: InlineQuery) -> None:
    user = query.from_user
    await remember(app, user)
    text = query.query.strip()
    tokens = [t.lower() for t in text.split()]
    results: list[InlineQueryResultArticle] = []
    head = tokens[0] if tokens else ""
    if head in ("передать", "создать") and len(tokens) > 1:
        offer = _transfer(user, tokens[2:] if head == "создать" and tokens[1] == "чек" else tokens[1:])
        results = [offer] if offer else []
    elif head == "мешок":
        row = await app.db.one("SELECT * FROM users WHERE user_id=?", (user.id,))
        if row:
            results = [_article("Мой мешок", "Показать содержимое собеседнику", bag_text(row, mention(user.id, user.full_name)))]
    elif head == "биржа":
        results = [_article("Биржа", "Стакан заявок и курс", await render_book(app.db))]
    elif head == "погода":
        city = " ".join(text.split()[1:]) or await app.db.scalar("SELECT city FROM users WHERE user_id=?", (user.id,), "")
        if city:
            try:
                report = await weather_report(city)
            except LookupError as exc:
                report = f"{e('no')} {exc}"
            results = [_article(f"Погода: {city}", "Прогноз на пять дней", report)]
    elif head:
        rp = await _rp(app, user, text)
        results = [rp] if rp else []
    if not results:
        results = [
            _article(
                "Что умею",
                "передать · мешок · биржа · погода · рп",
                (
                    f"{e('info')} В инлайне доступны:\n«передать 100», «передать голд 5», «мешок», «биржа», «погода Москва» "
                    "и ролевые команды, например «обнять»."
                ),
            )
        ]
    await query.answer(results, cache_time=0, is_personal=True)


async def _edit(app: App, query: CallbackQuery, text: str) -> None:
    try:
        if query.inline_message_id:
            await app.bot.edit_message_text(text, inline_message_id=query.inline_message_id, reply_markup=None)
        elif query.message:
            await query.message.edit_text(text, reply_markup=None)
    except TelegramAPIError:
        pass


async def callback(app: App, query: CallbackQuery) -> bool:
    data = query.data or ""
    if data.startswith("ic|"):
        await _claim(app, query, data)
        return True
    if data.startswith("irp|"):
        await _answer_rp(app, query, data)
        return True
    return False


async def _claim(app: App, query: CallbackQuery, data: str) -> None:
    _, nonce, currency, amount, sender = data.split("|")
    amount, sender, taker = int(amount), int(sender), query.from_user
    if taker.id == sender:
        await query.answer("Свой перевод получить нельзя.", show_alert=True)
        return
    await remember(app, taker)
    if not await may_send(app, sender, taker.id):
        await query.answer("Этот получатель закрыл переводы от вас.", show_alert=True)
        return
    fresh = await app.db.count(
        "INSERT OR IGNORE INTO inline_claims(nonce, sender_id, taker_id, currency, amount, at) VALUES(?,?,?,?,?,?)",
        (nonce, sender, taker.id, currency, amount, now()),
    )
    if not fresh:
        await query.answer("Перевод уже получен.", show_alert=True)
        return
    if not await wallet.change(app.db, sender, currency, -amount, f"инлайн-перевод для {taker.id}"):
        await app.db.execute("DELETE FROM inline_claims WHERE nonce=?", (nonce,))
        await query.answer("У отправителя не хватает средств.", show_alert=True)
        return
    await wallet.change(app.db, taker.id, currency, amount, f"инлайн-перевод от {sender}")
    price = wallet.fmt(currency, amount)
    await _edit(app, query, f"{e('ok')} {await app.mention_of(sender)} передал(а) {price} → {mention(taker.id, taker.full_name)}")
    await query.answer("Получено!")
    with contextlib.suppress(TelegramAPIError):
        await app.bot.send_message(sender, f"{e('check')} {mention(taker.id, taker.full_name)} получил(а) {price}.")


async def _answer_rp(app: App, query: CallbackQuery, data: str) -> None:
    _, nonce, answer = data.split("|")
    pending = app.memory.get(f"irp:{nonce}")
    if pending is None or now() - pending[3] > RP_TTL:
        await query.answer("Запрос устарел.", show_alert=True)
        return
    item, sender, note, _ = pending
    taker = query.from_user
    if taker.id == sender:
        await query.answer("Ответить должен собеседник.", show_alert=True)
        return
    app.memory.pop(f"irp:{nonce}", None)
    who = await app.mention_of(sender)
    if answer == "n":
        await _edit(app, query, f"{e('no')} {mention(taker.id, taker.full_name)} отклоняет: {esc(item['name'])}.")
    else:
        gender = await app.db.scalar("SELECT gender FROM users WHERE user_id=?", (sender,), "м")
        body = render(item["text"], gender=gender, target=full_name(taker.first_name, taker.last_name), wrap=lambda n: mention(taker.id, n))
        await _edit(app, query, f"{item['emoji']} {who} {body}" + (f"\n{e('note')} {esc(note)}" if note else ""))
    await query.answer()
