"""Ирис-биржа: стакан заявок, сделки, графики и уведомления."""

import asyncio
import contextlib
import logging
from datetime import UTC, datetime

from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from ..core import wallet
from ..core.context import App, Ctx
from ..core.db import now
from ..core.router import Router
from ..core.util import bar, esc, fmt_dt, short_number, spark
from ..emoji import e
from .common import is_on
from .themes import glyphs

log = logging.getLogger("zero")

router = Router("биржа", "Ирис-биржа", "ирис-биржа", "ирис биржа")

LOCK = asyncio.Lock()
BOOK_DEPTH = 8
LIMIT = 10**9
DEFAULT_DAYS, MAX_DAYS = 14, 365
VWAP_DAYS = 15
MSK_SHIFT = 3 * 3600
CRYPTO_NOTE = "Курсы внешних активов в этой установке не подключены."


def _positive(ctx: Ctx, token: str | None, what: str) -> int:
    if not token or not token.isdigit() or not 0 < int(token) <= LIMIT:
        raise ctx.fail(f"Укажите {what} целым числом больше нуля.")
    return int(token)


async def _enabled(ctx: Ctx) -> None:
    if ctx.is_private:
        return
    if not await ctx.setting("exchange", True):
        raise ctx.fail("Биржа в этом чате выключена.")


# стакан


async def last_price(db) -> int | None:
    return await db.scalar("SELECT price FROM trades ORDER BY id DESC LIMIT 1")


async def _book_side(db, side: str):
    order = "ASC" if side == "sell" else "DESC"
    return await db.all(
        f"SELECT price, SUM(qty) AS qty FROM orders WHERE side=? GROUP BY price ORDER BY price {order} LIMIT ?",
        (side, BOOK_DEPTH),
    )


def _accumulate(rows) -> list[tuple[int, int]]:
    total, result = 0, []
    for row in rows:
        total += row["qty"]
        result.append((row["price"], total))
    return result


async def render_book(db, cumulative: bool = False) -> str:
    asks = await _book_side(db, "sell")
    bids = await _book_side(db, "buy")
    price = await last_price(db)
    day_ago = await db.scalar("SELECT price FROM trades WHERE at<=? ORDER BY id DESC LIMIT 1", (now() - 86400,))
    head = f"{e('exchange')} <b>Ирис-биржа</b>\n"
    if price is None:
        head += "Сделок пока не было.\n"
    else:
        trend = ""
        if day_ago:
            diff = price - day_ago
            trend = f" ({'+' if diff >= 0 else '−'}{abs(diff)} за сутки)"
        head += f"Курс: {price} {e('candy')} за 1 {e('gold')}{trend}\n"
    ask_rows = _accumulate(asks) if cumulative else [(r["price"], r["qty"]) for r in asks]
    bid_rows = _accumulate(bids) if cumulative else [(r["price"], r["qty"]) for r in bids]
    lines = [f"🔴 <code>{p:>8} │ {short_number(q):>8}</code>" for p, q in reversed(ask_rows)] or ["<i>продавцов нет</i>"]
    lines.append("<code>─────────┼─────────</code>")
    lines += [f"🔵 <code>{p:>8} │ {short_number(q):>8}</code>" for p, q in bid_rows] or ["<i>покупателей нет</i>"]
    note = "\n<i>Объём накопительный.</i>" if cumulative else ""
    return head + "\n" + "\n".join(lines) + note + "\n\n<i>Цена в ирисках за 1 голд · объём в голде</i>"


def _panel(*rows: tuple[tuple[str, str, int], ...]) -> InlineKeyboardMarkup:
    """Кнопки перезапускают команду как «<команда> <число>» через общий обработчик листания."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=title, callback_data=f"pg|{command.replace(' ', '_')}|{arg}|") for title, command, arg in row]
            for row in rows
        ]
    )


MAIN_PANEL = _panel(
    (("Стакан", "биржа", 1), ("Мои заявки", "биржа мои заявки", 1)),
    (("График", "биржа график", 14), ("Объём", "биржа объём", 7)),
    (("Сделки", "биржа последние сделки", 1), ("Расширенная панель", "биржа панель", 1)),
)
EXTRA_PANEL = _panel(
    (("Накопительный объём", "биржа накопительный", 1), ("Средняя цена", "биржа вес", VWAP_DAYS)),
    (("Сделки за 4 ч", "биржа сделки", 4), ("Сделки за 24 ч", "биржа сделки", 24)),
    (("Назад", "биржа", 1),),
)


@router.cmd("биржа", "ирис-биржа", key="биржа", scope="any")
async def book(ctx: Ctx):
    await _enabled(ctx)
    await ctx.reply(await render_book(ctx.db), MAIN_PANEL)


@router.cmd("биржа клава", key="биржа")
async def keyboard(ctx: Ctx):
    await ctx.reply(f"{e('exchange')} Команды биржи:", MAIN_PANEL)


@router.cmd("биржа панель", key="биржа")
async def extended_panel(ctx: Ctx):
    await ctx.reply(f"{e('exchange')} Расширенная панель:", EXTRA_PANEL)


@router.cmd("биржа накопительный", key="биржа")
async def cumulative_book(ctx: Ctx):
    await _enabled(ctx)
    await ctx.reply(await render_book(ctx.db, cumulative=True), EXTRA_PANEL)


# заявки


async def _notify_fills(app: App, fills: dict[int, list[tuple[str, int, int]]]) -> None:
    for user_id, items in fills.items():
        if not await app.db.scalar("SELECT ex_notify FROM users WHERE user_id=?", (user_id,), 0):
            continue
        lines = [f"{'🔴 Продано' if side == 'sell' else '🔵 Куплено'} {qty} {e('gold')} по {price}" for side, qty, price in items]
        with contextlib.suppress(TelegramAPIError):
            await app.bot.send_message(user_id, f"{e('exchange')} Исполнены ваши заявки:\n" + "\n".join(lines))


async def _fire_alerts(app: App, price: int) -> None:
    rows = await app.db.all("SELECT * FROM price_alerts WHERE price=?", (price,))
    for row in rows:
        await app.db.execute("DELETE FROM price_alerts WHERE chat_id=? AND user_id=? AND price=?", (row["chat_id"], row["user_id"], price))
        with contextlib.suppress(TelegramAPIError):
            await app.bot.send_message(
                row["chat_id"], f"{e('exchange')} {await app.mention_of(row['user_id'])}, на бирже появилась заявка по цене {price}."
            )


async def place(app: App, user_id: int, side: str, qty: int, limit: int | None) -> tuple[int, int, int]:
    """Подаёт заявку. limit=None — по рынку.

    Возвращает (исполнено, оборот в ирисках, осталось в стакане).
    """
    db = app.db
    fills: dict[int, list[tuple[str, int, int]]] = {}
    filled = turnover = 0
    async with LOCK:
        if side == "buy":
            cond, order = "side='sell' AND user_id!=?" + (" AND price<=?" if limit else ""), "price ASC, id ASC"
        else:
            cond, order = "side='buy' AND user_id!=?" + (" AND price>=?" if limit else ""), "price DESC, id ASC"
        params = (user_id, limit) if limit else (user_id,)
        while filled < qty:
            row = await db.one(f"SELECT * FROM orders WHERE {cond} ORDER BY {order} LIMIT 1", params)
            if row is None:
                break
            take = min(qty - filled, row["qty"])
            price = row["price"]
            if side == "buy":
                take = min(take, await wallet.balance(db, user_id, "candy") // price)
            else:
                take = min(take, await wallet.balance(db, user_id, "gold"))
            if take <= 0:
                break
            cost = take * price
            buyer, seller = (user_id, row["user_id"]) if side == "buy" else (row["user_id"], user_id)
            if side == "buy":
                await wallet.change(db, user_id, "candy", -cost, "биржа: покупка голда")
                await wallet.change(db, user_id, "gold", take, "биржа: покупка голда")
                await wallet.change(db, seller, "candy", cost, "биржа: продажа голда")
            else:
                await wallet.change(db, user_id, "gold", -take, "биржа: продажа голда")
                await wallet.change(db, user_id, "candy", cost, "биржа: продажа голда")
                await wallet.change(db, buyer, "gold", take, "биржа: покупка голда")
            if take == row["qty"]:
                await db.execute("DELETE FROM orders WHERE id=?", (row["id"],))
            else:
                await db.execute("UPDATE orders SET qty=qty-? WHERE id=?", (take, row["id"]))
            await db.execute(
                "INSERT INTO trades(price, qty, buyer_id, seller_id, at) VALUES(?,?,?,?,?)", (price, take, buyer, seller, now())
            )
            fills.setdefault(row["user_id"], []).append(("sell" if side == "buy" else "buy", take, price))
            filled += take
            turnover += cost
        rest = 0
        if limit and filled < qty:
            rest = qty - filled
            if side == "buy":
                rest = min(rest, await wallet.balance(db, user_id, "candy") // limit)
                held = await wallet.change(db, user_id, "candy", -rest * limit, "биржа: залог заявки") if rest else True
            else:
                rest = min(rest, await wallet.balance(db, user_id, "gold"))
                held = await wallet.change(db, user_id, "gold", -rest, "биржа: залог заявки") if rest else True
            if rest and held:
                await db.execute(
                    "INSERT INTO orders(user_id, side, price, qty, created_at) VALUES(?,?,?,?,?)", (user_id, side, limit, rest, now())
                )
            else:
                rest = 0
    await _notify_fills(app, fills)
    if rest:
        await _fire_alerts(app, limit)
    return filled, turnover, rest


def _report(side: str, qty: int, filled: int, turnover: int, rest: int, market: bool) -> str:
    word = "куплено" if side == "buy" else "продано"
    parts = []
    if filled:
        parts.append(f"{word} {filled} {e('gold')} за {turnover} {e('candy')} (в среднем по {turnover / filled:.1f})")
    if rest:
        parts.append(f"в стакане осталось {rest} {e('gold')}")
    if not parts:
        return "Сделка не состоялась: " + ("нет встречных заявок или не хватает средств." if market else "не хватает средств для залога.")
    return "; ".join(parts).capitalize() + "."


async def _order(ctx: Ctx, side: str) -> None:
    await _enabled(ctx)
    tokens = ctx.tokens
    market = bool(tokens) and tokens[0].lower() == "по" and len(tokens) > 1 and tokens[1].lower() == "рынку"
    if market:
        qty = _positive(ctx, tokens[2] if len(tokens) > 2 else None, "количество")
        price = None
    else:
        qty = _positive(ctx, tokens[0] if tokens else None, "количество")
        price = _positive(ctx, tokens[1] if len(tokens) > 1 else None, "цену за единицу")
    filled, turnover, rest = await place(ctx.app, ctx.user.id, side, qty, price)
    ok = filled or rest
    await ctx.reply(f"{e('ok') if ok else e('no')} {_report(side, qty, filled, turnover, rest, market)}")


@router.cmd("биржа купить", key="биржа")
async def buy(ctx: Ctx):
    await _order(ctx, "buy")


@router.cmd("биржа продать", key="биржа")
async def sell(ctx: Ctx):
    await _order(ctx, "sell")


async def _shortcut(ctx: Ctx, side: str) -> None:
    qty = _positive(ctx, ctx.tokens[0] if ctx.tokens else None, "количество")
    await _enabled(ctx)
    filled, turnover, rest = await place(ctx.app, ctx.user.id, side, qty, None)
    await ctx.reply(f"{e('ok') if filled else e('no')} {_report(side, qty, filled, turnover, rest, True)}")


@router.cmd("купить голд", key="биржа")
async def buy_gold(ctx: Ctx):
    await _shortcut(ctx, "buy")


@router.cmd("продать голд", key="биржа")
async def sell_gold(ctx: Ctx):
    await _shortcut(ctx, "sell")


@router.cmd("биржа мои заявки", key="биржа")
async def my_orders(ctx: Ctx):
    rows = await ctx.db.all("SELECT * FROM orders WHERE user_id=? ORDER BY price DESC", (ctx.user.id,))
    lines = [f"{'🔵 покупка' if r['side'] == 'buy' else '🔴 продажа'} · {r['qty']} {e('gold')} по {r['price']} {e('candy')}" for r in rows]
    await ctx.reply(f"{e('exchange')} <b>Ваши заявки</b>\n\n" + ("\n".join(lines) or "Заявок нет."))


async def _cancel(ctx: Ctx, price: int | None) -> int:
    async with LOCK:
        sql, params = "SELECT * FROM orders WHERE user_id=?", [ctx.user.id]
        if price is not None:
            sql, params = sql + " AND price=?", params + [price]
        rows = await ctx.db.all(sql, params)
        for row in rows:
            if row["side"] == "buy":
                await wallet.change(ctx.db, ctx.user.id, "candy", row["qty"] * row["price"], "биржа: возврат залога")
            else:
                await wallet.change(ctx.db, ctx.user.id, "gold", row["qty"], "биржа: возврат залога")
            await ctx.db.execute("DELETE FROM orders WHERE id=?", (row["id"],))
    return len(rows)


@router.cmd("биржа отменить всё", "биржа отменить все", key="биржа")
async def cancel_all(ctx: Ctx):
    count = await _cancel(ctx, None)
    await ctx.done(f"Снято заявок: {count}. Залог вернулся в мешок.")


@router.cmd("биржа отменить", key="биржа")
async def cancel_price(ctx: Ctx):
    price = _positive(ctx, ctx.tokens[0] if ctx.tokens else None, "цену")
    count = await _cancel(ctx, price)
    await ctx.done(f"Снято заявок по цене {price}: {count}.")


# сделки и графики


def _days(ctx: Ctx, default: int = DEFAULT_DAYS) -> int:
    if ctx.tokens and ctx.tokens[0].isdigit():
        return max(1, min(int(ctx.tokens[0]), MAX_DAYS))
    return default


async def _daily(ctx: Ctx, days: int):
    since = now() - days * 86400
    return await ctx.db.all(
        """
        SELECT d, MIN(price) AS lo, MAX(price) AS hi, SUM(qty) AS vol, SUM(qty*price) AS turn,
               (SELECT price FROM trades x WHERE (x.at+?)/86400=d ORDER BY x.id ASC LIMIT 1) AS first,
               (SELECT price FROM trades x WHERE (x.at+?)/86400=d ORDER BY x.id DESC LIMIT 1) AS last
        FROM (SELECT *, (at+?)/86400 AS d FROM trades WHERE at>?) GROUP BY d ORDER BY d
        """,
        (MSK_SHIFT, MSK_SHIFT, MSK_SHIFT, since),
    )


def _day_label(day: int) -> str:
    return datetime.fromtimestamp(day * 86400, UTC).strftime("%d.%m")


def _line(values: list[int]) -> str:
    low = min(values, default=0)
    return spark([v - low + 1 for v in values])


@router.cmd("биржа график", key="вызов графиков")
async def chart(ctx: Ctx):
    days = _days(ctx)
    rows = await _daily(ctx, days)
    if not rows:
        raise ctx.fail("За этот период сделок не было.")
    lines = []
    for r in rows:
        mark = "🟢" if r["last"] >= r["first"] else "🔴"
        lines.append(f"<code>{_day_label(r['d'])}</code> {mark} {r['first']} → {r['last']} <i>({r['lo']}–{r['hi']})</i>")
    closes = [r["last"] for r in rows]
    await ctx.reply(
        f"{e('chart')} <b>Курс голда за {days} дн.</b>\n<code>{_line(closes)}</code>\n"
        f"Мин {min(r['lo'] for r in rows)} · макс {max(r['hi'] for r in rows)} · сейчас {closes[-1]}\n\n" + "\n".join(lines)
    )


@router.cmd("биржа объём", "биржа объем", "биржа объём ириски", "биржа объём голд", key="вызов графиков")
async def volume(ctx: Ctx):
    in_candy = "ириски" in ctx.phrase
    days = _days(ctx, 7)
    rows = await _daily(ctx, days)
    if not rows:
        raise ctx.fail("За этот период сделок не было.")
    column = "turn" if in_candy else "vol"
    top = max(r[column] for r in rows)
    chars = await glyphs(ctx)
    unit = e("candy") if in_candy else e("gold")
    lines = [f"<code>{_day_label(r['d'])}</code> {bar(r[column], top, 10, chars)} {short_number(r[column])} {unit}" for r in rows]
    await ctx.reply(f"{e('stat')} <b>Объём торгов</b>\n\n" + "\n".join(lines))


@router.cmd("биржа вес", key="вызов графиков")
async def weighted(ctx: Ctx):
    days = _days(ctx, VWAP_DAYS)
    rows = await _daily(ctx, days)
    volume_sum = sum(r["vol"] for r in rows)
    if not volume_sum:
        raise ctx.fail("За этот период сделок не было.")
    average = sum(r["turn"] for r in rows) / volume_sum
    lines = [f"<code>{_day_label(r['d'])}</code> {r['turn'] / r['vol']:.2f}" for r in rows]
    await ctx.reply(f"{e('exchange')} <b>Средняя цена за {days} дн.:</b> {average:.2f}\n\n" + "\n".join(lines))


@router.cmd("биржа последние сделки", key="биржа")
async def recent_trades(ctx: Ctx):
    minimum = int(ctx.tokens[0]) if ctx.tokens and ctx.tokens[0].isdigit() else 0
    rows = await ctx.db.all("SELECT * FROM trades WHERE qty>=? ORDER BY id DESC LIMIT 15", (minimum,))
    lines = [f"<code>{fmt_dt(r['at'])}</code> {r['qty']} {e('gold')} по {r['price']}" for r in rows]
    await ctx.reply(f"{e('exchange')} <b>Последние сделки</b>\n\n" + ("\n".join(lines) or "Сделок нет."))


@router.cmd("биржа сделки", key="биржа")
async def trades_by_price(ctx: Ctx):
    hours = _positive(ctx, ctx.tokens[0] if ctx.tokens else "24", "число часов")
    rows = await ctx.db.all(
        "SELECT price, SUM(qty) AS qty FROM trades WHERE at>? GROUP BY price ORDER BY price DESC LIMIT 15", (now() - hours * 3600,)
    )
    if not rows:
        raise ctx.fail("За этот период сделок не было.")
    top = max(r["qty"] for r in rows)
    chars = await glyphs(ctx)
    lines = [f"<code>{r['price']:>6}</code> {bar(r['qty'], top, 10, chars)} {short_number(r['qty'])}" for r in rows]
    await ctx.reply(f"{e('exchange')} <b>Сделки за {hours} ч.</b>\n\n" + "\n".join(lines))


@router.cmd(
    "биржа тон",
    "биржа тоны",
    "биржа бтс",
    "биржа бтц",
    "биржа биткоин",
    "биржа биток",
    "биржа пепе",
    "биржа плюш пепе",
    "биржа реал голд",
    "биржа ау",
    "биржа сколько тон",
    "биржа сколько бтс",
    "биржа сколько пепе",
    "биржа сколько реал голд",
    key="биржа",
)
async def external_rates(ctx: Ctx):
    await ctx.reply(f"{e('info')} {CRYPTO_NOTE}")


# уведомления


@router.cmd("+биржа уведы", "-биржа уведы", key="биржа")
async def notifications(ctx: Ctx):
    await ctx.db.execute("UPDATE users SET ex_notify=? WHERE user_id=?", (int(is_on(ctx)), ctx.user.id))
    await ctx.done("Уведомления об исполнении заявок включены." if is_on(ctx) else "Уведомления отключены.")


@router.cmd("+биржа увед цена", key="биржа", scope="group")
async def alert_add(ctx: Ctx):
    price = _positive(ctx, ctx.tokens[0] if ctx.tokens else None, "цену")
    await ctx.db.execute("INSERT OR IGNORE INTO price_alerts(chat_id, user_id, price) VALUES(?,?,?)", (ctx.chat_id, ctx.user.id, price))
    await ctx.done(f"Сообщу, когда в стакане появится заявка по цене {price}.")


@router.cmd("биржа уведы цены", key="биржа")
async def alert_list(ctx: Ctx):
    if ctx.is_private:
        rows = await ctx.db.all("SELECT * FROM price_alerts WHERE user_id=? ORDER BY price", (ctx.user.id,))
    else:
        rows = await ctx.db.all("SELECT * FROM price_alerts WHERE user_id=? AND chat_id=? ORDER BY price", (ctx.user.id, ctx.chat_id))
    lines = [f"{e('dot')}{r['price']}" for r in rows]
    await ctx.reply(f"{e('exchange')} <b>Ценовые уведомления</b>\n\n" + ("\n".join(lines) or "Не установлены."))


@router.cmd("-биржа уведы цен", key="биржа")
async def alert_clear(ctx: Ctx):
    if ctx.is_private:
        count = await ctx.db.count("DELETE FROM price_alerts WHERE user_id=?", (ctx.user.id,))
    else:
        count = await ctx.db.count("DELETE FROM price_alerts WHERE user_id=? AND chat_id=?", (ctx.user.id, ctx.chat_id))
    await ctx.done(f"Удалено уведомлений: {count}.")


@router.cmd("-биржа уведы цены", key="биржа")
async def alert_remove(ctx: Ctx):
    price = _positive(ctx, ctx.tokens[0] if ctx.tokens else None, "цену")
    if ctx.is_private:
        count = await ctx.db.count("DELETE FROM price_alerts WHERE user_id=? AND price=?", (ctx.user.id, price))
    else:
        count = await ctx.db.count("DELETE FROM price_alerts WHERE user_id=? AND chat_id=? AND price=?", (ctx.user.id, ctx.chat_id, price))
    await ctx.done(f"Удалено уведомлений: {count}.")


# голд и настройки


@router.cmd("где мой голд", "где моя голда", "биржа история переводов", key="история ирисок")
async def gold_history(ctx: Ctx):
    rows = await wallet.history(ctx.db, ctx.user.id, "gold")
    lines = [f"<code>{fmt_dt(r['at'])}</code> {'+' if r['delta'] > 0 else '−'}{abs(r['delta'])} · {esc(r['note'])}" for r in rows]
    await ctx.reply(f"{e('gold')} <b>Путешествие голда</b>\n\n" + ("\n".join(lines) or "История пока пуста."))


@router.cmd("+биржа", "-биржа", key="настройки биржи", rank=3, scope="group")
async def toggle(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "exchange", is_on(ctx))
    await ctx.done("Биржа включена." if is_on(ctx) else "Биржа выключена.")


@router.cmd("!сплит", key="настройки биржи", owner_only=True, need_prefix=True)
async def split(ctx: Ctx):
    factor = _positive(ctx, ctx.tokens[0] if ctx.tokens else None, "множитель")
    if factor < 2 or factor > 1000:
        raise ctx.fail("Множитель сплита — от 2 до 1000.")
    async with LOCK:
        await ctx.db.execute("UPDATE users SET gold=gold*?", (factor,))
        for row in await ctx.db.all("SELECT * FROM orders"):
            new_price, new_qty = row["price"] // factor, row["qty"] * factor
            if row["side"] == "buy":
                await wallet.change(ctx.db, row["user_id"], "candy", row["qty"] * row["price"] - new_qty * new_price, "сплит")
            if new_price < 1:
                if row["side"] == "sell":
                    await wallet.change(ctx.db, row["user_id"], "gold", new_qty, "сплит")
                await ctx.db.execute("DELETE FROM orders WHERE id=?", (row["id"],))
            else:
                await ctx.db.execute("UPDATE orders SET price=?, qty=? WHERE id=?", (new_price, new_qty, row["id"]))
    await ctx.done(f"Сплит 1:{factor} проведён. Голд на руках и в заявках умножен, цены заявок разделены.")
