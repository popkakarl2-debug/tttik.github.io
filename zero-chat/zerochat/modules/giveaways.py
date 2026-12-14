"""Розыгрыши в чатах и каналах."""

import contextlib
import json
import logging
import random
import secrets

from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from ..core import wallet
from ..core.context import App, Ctx
from ..core.db import now
from ..core.router import Router
from ..core.util import esc, fmt_dt, parse_period
from ..emoji import e, label

log = logging.getLogger("zero")

router = Router("розыгрыши", "Розыгрыши", "розыгрыш")

DEFAULT_DURATION = 86400
MAX_DURATION = 30 * 86400
MAX_WINNERS = 50
MODE_NAMES = {
    "button": "кто нажмёт «Участвовать»",
    "all": "все участники чата",
    "recent": "недавно писавшие",
    "ticket": "входной билет",
    "auction": "аукцион удачи",
    "star": "звезда удачи",
}
JOIN_MODES = ("button", "ticket", "auction", "star")


def _markup(row) -> InlineKeyboardMarkup | None:
    if row["mode"] in ("all", "recent"):
        return None
    if row["mode"] in ("ticket", "auction"):
        text = label("gift", f"Купить билет · {row['ticket_price']}")
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=text, callback_data=f"gw|buy|{row['id']}")]])
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=label("gift", "Участвовать"), callback_data=f"gw|join|{row['id']}")]]
    )


def _currency_word(row) -> str:
    return e("gold") if row["currency"] == "gold" else e("candy")


async def _announcement(app: App, row) -> str:
    joined = await app.db.scalar("SELECT COUNT(*) FROM giveaway_tickets WHERE giveaway_id=?", (row["id"],), 0)
    lines = [f"{e('gift')} <b>Розыгрыш</b>"]
    if row["prize"]:
        lines.append(esc(row["prize"]))
    lines.append(f"Победителей: {row['winners']} · режим: {MODE_NAMES[row['mode']]}")
    if row["ticket_price"]:
        lines.append(f"Билет: {row['ticket_price']} {_currency_word(row)}. Призовой фонд делят победители.")
    filters = [
        text
        for flag, text in (
            (row["only_vip"], "только VIP"),
            (row["min_stars"], f"звёздность от {row['min_stars']}"),
            (row["no_mods"], "без модераторов"),
        )
        if flag
    ]
    if filters:
        lines.append("Условия: " + ", ".join(filters))
    if row["mode"] == "recent":
        lines.append(f"Участвуют писавшие за последние {row['recent'] // 3600} ч.")
    if row["mode"] in JOIN_MODES:
        cap = f" из {row['cap']}" if row["cap"] else ""
        lines.append(f"Участников: {joined}{cap}")
    lines.append(f"Итоги: {fmt_dt(row['ends_at'])} (МСК)")
    return "\n".join(lines)


def _parse(ctx: Ctx) -> dict:
    tokens = [t.lower() for t in ctx.tokens]
    params = {
        "cap": 0,
        "winners": 1,
        "mode": "button",
        "ticket_price": 0,
        "currency": "candy",
        "recent": 86400,
        "only_vip": 0,
        "min_stars": 0,
        "no_mods": 0,
        "duration": DEFAULT_DURATION,
    }
    if tokens and tokens[0].isdigit():
        params["cap"] = int(tokens.pop(0))
    i = 0
    while i < len(tokens):
        word, rest = tokens[i], tokens[i + 1 :]
        if word.startswith("победител") and rest and rest[0].isdigit():
            params["winners"] = int(rest[0])
            i += 2
        elif word == "все":
            params["mode"] = "all"
            i += 1
        elif word == "недавно":
            seconds, used = parse_period(rest)
            params["mode"], params["recent"] = "recent", seconds or 86400
            i += 1 + used
        elif word in ("билет", "аукцион") and rest and rest[0].isdigit():
            params["mode"], params["ticket_price"] = ("ticket" if word == "билет" else "auction"), int(rest[0])
            i += 2
            if tokens[i : i + 1] == ["голд"]:
                params["currency"] = "gold"
                i += 1
        elif word == "звезда":
            params["mode"] = "star"
            i += 1
        elif word == "вип":
            params["only_vip"] = 1
            i += 1
        elif word.startswith("звёздност") and rest and rest[0].isdigit():
            params["min_stars"] = int(rest[0])
            i += 2
        elif word == "без" and rest[:1] in (["модеров"], ["модераторов"]):
            params["no_mods"] = 1
            i += 2
        elif word == "через":
            seconds, used = parse_period(rest)
            if not used or not seconds:
                raise ctx.fail("После «через» укажите срок: «через 3 часа».")
            params["duration"] = seconds
            i += 1 + used
        else:
            raise ctx.fail(f"Не понял «{esc(word)}». Пример: «+Розыгрыш 20 победителей 2 билет 10 через 6 часов».")
    params["winners"] = max(1, min(params["winners"], MAX_WINNERS))
    params["duration"] = max(60, min(params["duration"], MAX_DURATION))
    return params


async def _create(ctx: Ctx, channel: str | None) -> None:
    if await ctx.db.one("SELECT 1 FROM giveaways WHERE chat_id=? AND status='open'", (ctx.chat_id,)):
        raise ctx.fail("В чате уже идёт розыгрыш.")
    params = _parse(ctx)
    target = ctx.chat_id
    if channel:
        try:
            target = (await ctx.bot.get_chat(channel)).id
        except TelegramAPIError:
            raise ctx.fail("Не нашёл канал. Добавьте бота в канал администратором.") from None
    giveaway_id = await ctx.db.execute(
        "INSERT INTO giveaways(chat_id, owner_id, winners, cap, mode, channel, target_chat, ticket_price, currency, recent, "
        "only_vip, min_stars, no_mods, prize, ends_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            ctx.chat_id,
            ctx.user.id,
            params["winners"],
            params["cap"],
            params["mode"],
            channel,
            target,
            params["ticket_price"],
            params["currency"],
            params["recent"],
            params["only_vip"],
            params["min_stars"],
            params["no_mods"],
            ctx.extra.strip()[:500] or None,
            now() + params["duration"],
        ),
    )
    row = await ctx.db.one("SELECT * FROM giveaways WHERE id=?", (giveaway_id,))
    try:
        sent = await ctx.bot.send_message(target, await _announcement(ctx.app, row), reply_markup=_markup(row))
    except TelegramAPIError:
        await ctx.db.execute("DELETE FROM giveaways WHERE id=?", (giveaway_id,))
        raise ctx.fail("Не удалось опубликовать розыгрыш. Проверьте права бота.") from None
    await ctx.db.execute("UPDATE giveaways SET message_id=? WHERE id=?", (sent.message_id, giveaway_id))
    if channel:
        await ctx.done("Розыгрыш опубликован в канале.")


@router.cmd("+розыгрыш", key="розыгрыш", rank=3, scope="group")
async def create(ctx: Ctx):
    await _create(ctx, None)


@router.cmd("+розыгрыш в канал", key="розыгрыш", rank=3, scope="group")
async def create_in_channel(ctx: Ctx):
    tokens = ctx.tokens
    channel = next((t for t in tokens if t.startswith("@")), None)
    if channel is None:
        raise ctx.fail("Укажите канал: «+Розыгрыш в канал 20 @канал».")
    ctx.args = " ".join(t for t in tokens if t != channel)
    await _create(ctx, channel)


# участие


async def refusal(app: App, row, user_id: int) -> str | None:
    """Причина, по которой пользователь не проходит условия розыгрыша."""
    member = await app.db.one("SELECT rank, vip_until FROM chat_members WHERE chat_id=? AND user_id=?", (row["chat_id"], user_id))
    if row["only_vip"] and not (member and member["vip_until"] > now()):
        return "Нужен VIP-статус."
    if row["no_mods"] and member and member["rank"] >= 1:
        return "Модераторы не участвуют."
    if row["min_stars"]:
        stars = await app.db.scalar("SELECT star_rep FROM users WHERE user_id=?", (user_id,), 0)
        if stars < row["min_stars"]:
            return f"Нужна звёздность от {row['min_stars']}."
    return None


async def _refresh(app: App, row) -> None:
    fresh = await app.db.one("SELECT * FROM giveaways WHERE id=?", (row["id"],))
    with contextlib.suppress(TelegramAPIError):
        await app.bot.edit_message_text(
            await _announcement(app, fresh), chat_id=row["target_chat"], message_id=row["message_id"], reply_markup=_markup(fresh)
        )


async def giveaway_callback(app: App, query: CallbackQuery) -> bool:
    data = query.data or ""
    if not data.startswith("gw|"):
        return False
    _, action, raw_id = data.split("|")
    row = await app.db.one("SELECT * FROM giveaways WHERE id=?", (int(raw_id),))
    if row is None:
        await query.answer("Розыгрыш не найден.", show_alert=True)
        return True
    if action == "fair":
        await _fairness(app, query, row)
        return True
    if row["status"] != "open":
        await query.answer("Розыгрыш уже завершён.", show_alert=True)
        return True
    user_id = query.from_user.id
    await app.db.execute("INSERT OR IGNORE INTO users(user_id, registered_at) VALUES(?,?)", (user_id, now()))
    reason = await refusal(app, row, user_id)
    if reason:
        await query.answer(reason, show_alert=True)
        return True
    have = await app.db.scalar("SELECT tickets FROM giveaway_tickets WHERE giveaway_id=? AND user_id=?", (row["id"], user_id), 0)
    if action == "join":
        if have:
            await query.answer("Вы уже участвуете.")
            return True
        await app.db.execute("INSERT INTO giveaway_tickets(giveaway_id, user_id, tickets) VALUES(?,?,1)", (row["id"], user_id))
        await query.answer("Вы участвуете!")
    else:
        if row["mode"] == "ticket" and have:
            await query.answer("Билет у вас уже есть.")
            return True
        if not await wallet.change(app.db, user_id, row["currency"], -row["ticket_price"], f"билет розыгрыша №{row['id']}"):
            await query.answer("Не хватает средств на билет.", show_alert=True)
            return True
        await app.db.execute(
            "INSERT INTO giveaway_tickets(giveaway_id, user_id, tickets) VALUES(?,?,1) "
            "ON CONFLICT(giveaway_id, user_id) DO UPDATE SET tickets=tickets+1",
            (row["id"], user_id),
        )
        await query.answer(f"Билетов у вас: {have + 1}")
    joined = await app.db.scalar("SELECT COUNT(*) FROM giveaway_tickets WHERE giveaway_id=?", (row["id"],), 0)
    if row["cap"] and joined >= row["cap"]:
        await finish(app, row["id"])
    else:
        await _refresh(app, row)
    return True


async def _fairness(app: App, query: CallbackQuery, row) -> None:
    winners = json.loads(row["result"] or "[]")
    names = [await app.name_of(uid) for uid in winners]
    total = await app.db.scalar("SELECT COALESCE(SUM(tickets),0) FROM giveaway_tickets WHERE giveaway_id=?", (row["id"],), 0)
    text = f"Победители: {', '.join(names) or '—'}\nСид: {row['seed']}\nБилетов в игре: {total}"
    await query.answer(text[:200], show_alert=True)


# итоги


async def _candidates(app: App, row) -> dict[int, int]:
    """Участники с весами."""
    if row["mode"] in ("all", "recent"):
        since = now() - row["recent"] if row["mode"] == "recent" else 0
        rows = await app.db.all(
            "SELECT m.user_id FROM chat_members m JOIN users u USING(user_id) "
            "WHERE m.chat_id=? AND m.in_chat=1 AND u.is_bot=0 AND m.last_msg_at>=?",
            (row["chat_id"], since),
        )
        pool = {r["user_id"]: 1 for r in rows}
    else:
        rows = await app.db.all("SELECT user_id, tickets FROM giveaway_tickets WHERE giveaway_id=?", (row["id"],))
        pool = {r["user_id"]: r["tickets"] for r in rows}
    result = {}
    for user_id, weight in pool.items():
        if await refusal(app, row, user_id):
            continue
        if row["mode"] == "star":
            weight = max(1, await app.db.scalar("SELECT star_rep FROM users WHERE user_id=?", (user_id,), 0))
        result[user_id] = weight
    return result


def draw(pool: dict[int, int], count: int, seed: str) -> list[int]:
    rng = random.Random(seed)
    pool = dict(pool)
    winners = []
    while pool and len(winners) < count:
        pick = rng.choices(list(pool), weights=list(pool.values()))[0]
        winners.append(pick)
        del pool[pick]
    return winners


async def finish(app: App, giveaway_id: int) -> None:
    row = await app.db.one("SELECT * FROM giveaways WHERE id=? AND status='open'", (giveaway_id,))
    if row is None:
        return
    await app.db.execute("UPDATE giveaways SET status='done' WHERE id=?", (giveaway_id,))
    seed = secrets.token_hex(8)
    winners = draw(await _candidates(app, row), row["winners"], seed)
    await app.db.execute("UPDATE giveaways SET seed=?, result=? WHERE id=?", (seed, json.dumps(winners), giveaway_id))
    total = await app.db.scalar("SELECT COALESCE(SUM(tickets),0) FROM giveaway_tickets WHERE giveaway_id=?", (giveaway_id,), 0)
    pot = total * row["ticket_price"]
    lines = [f"{e('gift')} <b>Розыгрыш завершён</b>"]
    if row["prize"]:
        lines.append(esc(row["prize"]))
    if winners:
        share, extra = divmod(pot, len(winners))
        for place, user_id in enumerate(winners):
            prize = share + (extra if place == 0 else 0)
            if prize:
                await wallet.change(app.db, user_id, row["currency"], prize, f"выигрыш в розыгрыше №{giveaway_id}")
            lines.append(f"{place + 1}. {await app.mention_of(user_id)}" + (f" — {prize} {_currency_word(row)}" if prize else ""))
    else:
        lines.append("Подходящих участников не нашлось.")
    markup = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=label("shield", "Контроль честности"), callback_data=f"gw|fair|{giveaway_id}")]]
    )
    try:
        await app.bot.send_message(row["target_chat"], "\n".join(lines), reply_markup=markup)
        if row["message_id"]:
            await app.bot.edit_message_reply_markup(chat_id=row["target_chat"], message_id=row["message_id"], reply_markup=None)
    except TelegramAPIError as exc:
        log.warning("итоги розыгрыша %s не отправлены: %s", giveaway_id, exc)


async def finish_due(app: App) -> None:
    for row in await app.db.all("SELECT id FROM giveaways WHERE status='open' AND ends_at<=?", (now(),)):
        await finish(app, row["id"])


async def _open(ctx: Ctx):
    row = await ctx.db.one("SELECT * FROM giveaways WHERE chat_id=? AND status='open'", (ctx.chat_id,))
    if row is None:
        raise ctx.fail("Сейчас розыгрыша нет.")
    return row


@router.cmd("розыгрыш завершить", key="розыгрыш", rank=3, scope="group")
async def finish_now(ctx: Ctx):
    row = await _open(ctx)
    await finish(ctx.app, row["id"])


@router.cmd("розыгрыш отменить", key="розыгрыш", rank=3, scope="group")
async def cancel(ctx: Ctx):
    row = await _open(ctx)
    for ticket in await ctx.db.all("SELECT * FROM giveaway_tickets WHERE giveaway_id=?", (row["id"],)):
        if row["ticket_price"]:
            await wallet.change(
                ctx.db, ticket["user_id"], row["currency"], ticket["tickets"] * row["ticket_price"], "возврат: розыгрыш отменён"
            )
    await ctx.db.execute("UPDATE giveaways SET status='cancelled' WHERE id=?", (row["id"],))
    await ctx.done("Розыгрыш отменён, билеты возвращены.")


@router.cmd("розыгрыш статус", key="розыгрыш статус", scope="group")
async def status(ctx: Ctx):
    row = await _open(ctx)
    await ctx.reply(await _announcement(ctx.app, row))


@router.cmd("победители розыгрыша", key="розыгрыш статус", scope="group")
async def winners(ctx: Ctx):
    row = await ctx.db.one("SELECT * FROM giveaways WHERE chat_id=? AND status='done' ORDER BY id DESC", (ctx.chat_id,))
    if row is None:
        raise ctx.fail("Завершённых розыгрышей пока нет.")
    ids = json.loads(row["result"] or "[]")
    lines = [f"{i}. {await ctx.display(uid)}" for i, uid in enumerate(ids, 1)]
    await ctx.reply(f"{e('trophy')} <b>Победители розыгрыша №{row['id']}</b>\n\n" + ("\n".join(lines) or "Победителей не было."))


@router.cmd("розыгрыш топ билетов", key="розыгрыш статус", scope="group")
async def top_tickets(ctx: Ctx):
    row = await ctx.db.one("SELECT * FROM giveaways WHERE chat_id=? AND status IN ('open','done') ORDER BY id DESC", (ctx.chat_id,))
    if row is None:
        raise ctx.fail("Розыгрышей пока не было.")
    rows = await ctx.db.all(
        "SELECT user_id, tickets FROM giveaway_tickets WHERE giveaway_id=? ORDER BY tickets DESC LIMIT 15", (row["id"],)
    )
    lines = [f"{i}. {await ctx.display(r['user_id'])} — {r['tickets']}" for i, r in enumerate(rows, 1)]
    await ctx.reply(f"{e('gift')} <b>Больше всего билетов</b>\n\n" + ("\n".join(lines) or "Билетов пока нет."))
