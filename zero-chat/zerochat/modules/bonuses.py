"""Бонусы чата: VIP, банхаммер, плюсопад, минусит, анонимки."""

import hashlib

from aiogram.exceptions import TelegramAPIError

from ..core import confirm, punish, targets, wallet
from ..core.access import DISABLED
from ..core.context import App, Ctx, rank_of
from ..core.db import now
from ..core.router import Router
from ..core.util import esc, fmt_date, human_period
from ..emoji import e
from .economy import mention_of, to_piggy

router = Router("бонусы", "Бонусы и VIP", "бонус")

VIP_MONTH = 30 * 86400
VIP_DEFAULT_PRICE = 100
VIP_RANGE = (10, 10_000)
HAMMER_MIN = 20
HAMMER_MAX_RANK = 3
HAMMER_TIME = 86400
STOCK_TIME = 30 * 86400
PLUS_RANGE = (5, 100)
SETTER_RANK = 4
TG_BONUS_NOTE = "Telegram-бонусы (Premium, подарки, звёзды) требуют внешней выдачи и в этой сборке не подключены."


# цены и оплата
async def price(ctx: Ctx, kind: str, chat_id: int | None = None) -> int:
    default = VIP_DEFAULT_PRICE if kind == "vip" else 0
    value = await ctx.db.get(chat_id or ctx.chat_id, f"price:{kind}", default)
    return value[0] if isinstance(value, list) else value


async def pay(app: App, payer: int, chat_id: int, amount: int, note: str) -> bool:
    if not await wallet.change(app.db, payer, "candy", -amount, note):
        return False
    await to_piggy(app, chat_id, amount)
    return True


async def _enabled(ctx: Ctx, kind: str) -> int:
    cost = await price(ctx, kind)
    if cost <= 0:
        raise ctx.fail("Этот бонус в чате не включён: его цену задают модераторы.")
    return cost


async def _setter_rank(ctx: Ctx) -> None:
    required = (await ctx.db.settings(ctx.chat_id)).get("дк:установка бонусов", SETTER_RANK)
    if required >= DISABLED:
        raise ctx.fail("Установка цен бонусов отключена в этом чате.")
    await ctx.need_rank(required)


async def bonus_qty(app: App, chat_id: int, user_id: int, kind: str) -> int:
    """Сколько дополнительных плюсов/минусов у пользователя сейчас."""
    row = await app.db.one("SELECT qty, until FROM bonus_stock WHERE chat_id=? AND user_id=? AND kind=?", (chat_id, user_id, kind))
    return row["qty"] if row and row["until"] > now() else 0


# общий список
@router.cmd("бонусы", key="бонусы", scope="group")
async def bonus_list(ctx: Ctx):
    def line(title: str, cost: int, extra: str = "") -> str:
        state = f"{cost} {e('candy')}{extra}" if cost else "выключен"
        return f"{e('dot')}{title}: {state}"

    plus = await ctx.db.get(ctx.chat_id, "price:plus", [0, 0])
    minus = await ctx.db.get(ctx.chat_id, "price:minus", [0, 0])
    await ctx.reply(
        f"{e('gift')} <b>Бонусы чата</b>\n\n"
        + "\n".join(
            [
                line("VIP (месяц)", await price(ctx, "vip")),
                line("Банхаммер", await price(ctx, "hammer")),
                line("Плюсопад", plus[0], f" · +{plus[1]} плюсов"),
                line("Минусит", minus[0], f" · {minus[1]} минусов"),
                line("Анонимка", await price(ctx, "anon")),
                line("Анонимка РП", await price(ctx, "anon_rp")),
            ]
        )
        + "\n\nНастройка цен — модераторы чата. Описание: «Вип», «Банхаммер», «Плюсопад», «Минусит», «Анонимка»."
    )


@router.cmd("установка бонусов", "цены бонусов", key="установка бонусов", rank=0, scope="group")
async def bonus_setup(ctx: Ctx):
    await ctx.reply(
        f"{e('gift')} <b>Установка цен</b>\n\n"
        f"{e('dot')}Вип {{цена}} — от {VIP_RANGE[0]} до {VIP_RANGE[1]}, 0 — отключить\n"
        f"{e('dot')}Банхаммер {{цена}}\n"
        f"{e('dot')}Плюсопад {{цена}} {{плюсов}}\n"
        f"{e('dot')}Минусит {{цена}} {{минусов}}\n"
        f"{e('dot')}Анонимка {{цена}}\n\n"
        f"Менять цены могут участники с рангом {SETTER_RANK} и выше. Текущие цены — «Бонусы»."
    )


# VIP
@router.cmd("вип", key="бонусы", scope="group")
async def vip(ctx: Ctx):
    if ctx.tokens and ctx.tokens[0].isdigit():
        await _setter_rank(ctx)
        value = int(ctx.tokens[0])
        if value == 0:
            await ctx.db.put(ctx.chat_id, "price:vip", 0)
            await ctx.done("VIP-статус в чате отключён.")
            return
        if not VIP_RANGE[0] <= value <= VIP_RANGE[1]:
            raise ctx.fail(f"Цена VIP — от {VIP_RANGE[0]} до {VIP_RANGE[1]} ирисок.")
        await ctx.db.put(ctx.chat_id, "price:vip", value)
        await ctx.done(f"Цена VIP-статуса: {wallet.fmt('candy', value)} за месяц.")
        return
    cost = await price(ctx, "vip")
    state = f"Цена: {wallet.fmt('candy', cost)} за месяц. Купить: «Купить вип»." if cost else "В этом чате VIP отключён."
    await ctx.reply(
        f"{e('vip')} <b>VIP-статус</b>\n{state}\n\n"
        "Значок в нике, личные и глобальные РП-команды, эксклюзивные РП, уведомления об ответах в личные сообщения."
    )


@router.cmd("мой вип", key="бонусы", scope="group")
async def my_vip(ctx: Ctx):
    until = await ctx.db.scalar("SELECT vip_until FROM chat_members WHERE chat_id=? AND user_id=?", (ctx.chat_id, ctx.user.id), 0)
    if until > now():
        await ctx.reply(
            f"{e('vip')} VIP активен до {fmt_date(until)} (осталось {human_period((until - now()) // 86400 * 86400 or 86400)})."
        )
    else:
        await ctx.reply(f"{e('vip')} У вас нет VIP-статуса. Купить: «Купить вип».")


async def grant_vip(app: App, chat_id: int, user_id: int, months: int) -> int:
    await app.db.execute("INSERT OR IGNORE INTO chat_members(chat_id, user_id, first_seen) VALUES(?,?,?)", (chat_id, user_id, now()))
    current = await app.db.scalar("SELECT vip_until FROM chat_members WHERE chat_id=? AND user_id=?", (chat_id, user_id), 0)
    until = max(current, now()) + months * VIP_MONTH
    await app.db.execute("UPDATE chat_members SET vip_until=? WHERE chat_id=? AND user_id=?", (until, chat_id, user_id))
    return until


@router.cmd("купить вип", "подарить вип", key="бонусы", scope="group")
async def buy_vip(ctx: Ctx):
    cost = await _enabled(ctx, "vip")
    months = 1
    tokens = ctx.tokens
    if tokens and tokens[0].isdigit() and len(tokens[0]) < 3:
        months, tokens = max(1, min(int(tokens[0]), 36)), tokens[1:]
    person, _ = await targets.self_or_target(ctx, tokens)
    total = cost * months

    async def run() -> str:
        if not await pay(ctx.app, ctx.user.id, ctx.chat_id, total, f"VIP в чате {ctx.chat_id}"):
            return f"{e('no')} Не хватает ирисок: нужно {total}."
        until = await grant_vip(ctx.app, ctx.chat_id, person.id, months)
        who = "вам" if person.id == ctx.user.id else mention_of(person)
        return f"{e('vip')} VIP-статус выдан {who} до {fmt_date(until)} за {wallet.fmt('candy', total)}."

    if ctx.prefixed:
        await ctx.reply(await run())
        return
    await confirm.ask(ctx, f"{e('vip')} Купить VIP на {months} мес. для {mention_of(person)} за {wallet.fmt('candy', total)}?", run)


@router.cmd("+вип значок", "+вип эмодзи", "-вип значок", "-вип эмодзи", key="бонусы", scope="group")
async def vip_badge(ctx: Ctx):
    until = await ctx.db.scalar("SELECT vip_until FROM chat_members WHERE chat_id=? AND user_id=?", (ctx.chat_id, ctx.user.id), 0)
    if until <= now():
        raise ctx.fail("Значок доступен только с активным VIP-статусом.")
    if ctx.phrase.startswith("-"):
        await ctx.db.execute("UPDATE chat_members SET vip_emoji=NULL WHERE chat_id=? AND user_id=?", (ctx.chat_id, ctx.user.id))
        await ctx.done("Значок убран.")
        return
    badge = ctx.args.strip()
    if not badge or len(badge) > 8:
        raise ctx.fail("Укажите один эмодзи: «+Вип значок 🔥».")
    await ctx.db.execute("UPDATE chat_members SET vip_emoji=? WHERE chat_id=? AND user_id=?", (badge, ctx.chat_id, ctx.user.id))
    await ctx.done(f"Ваш значок: {badge}")


# банхаммер
@router.cmd("банхаммер", key="банхаммер", scope="group")
async def hammer_setup(ctx: Ctx):
    if ctx.tokens and ctx.tokens[0].isdigit():
        await _setter_rank(ctx)
        value = int(ctx.tokens[0])
        if value and value < HAMMER_MIN:
            raise ctx.fail(f"Минимальная цена — {HAMMER_MIN} ирисок.")
        await ctx.db.put(ctx.chat_id, "price:hammer", value)
        await ctx.done("Банхаммер выключен." if not value else f"Цена банхаммера: {wallet.fmt('candy', value)}.")
        return
    cost = await price(ctx, "hammer")
    await ctx.reply(
        f"{e('hammer')} <b>Банхаммер</b>\nБан любого участника (ранг не выше {HAMMER_MAX_RANK}) на сутки.\n"
        + (f"Цена: {wallet.fmt('candy', cost)}. Применить: «Применить банхаммер {{ссылка}}»." if cost else "В этом чате выключен.")
    )


@router.cmd("применить банхаммер", key="банхаммер", scope="group")
async def hammer_use(ctx: Ctx):
    cost = await _enabled(ctx, "hammer")
    person, _ = await targets.need(ctx)
    if person.id in (ctx.user.id, ctx.app.bot_id) or person.is_bot:
        raise ctx.fail("Эту цель выбрать нельзя.")
    if await rank_of(ctx.app, ctx.chat_id, person.id) > HAMMER_MAX_RANK:
        raise ctx.fail("Ранг цели слишком высок для банхаммера.")

    async def run() -> str:
        if not await pay(ctx.app, ctx.user.id, ctx.chat_id, cost, "банхаммер"):
            return f"{e('no')} Не хватает ирисок: нужно {cost}."
        try:
            await punish.ban(ctx.app, ctx.chat_id, person.id, ctx.user.id, "банхаммер", HAMMER_TIME)
        except TelegramAPIError:
            await wallet.change(ctx.db, ctx.user.id, "candy", cost, "возврат за банхаммер")
            return f"{e('no')} Забанить не вышло, ириски возвращены: проверьте права бота."
        return f"{e('hammer')} {mention_of(person)} получает бан на сутки от {mention_of(targets.Person(ctx.user.id, ctx.user.full_name))}."

    if ctx.prefixed:
        await ctx.reply(await run())
        return
    await confirm.ask(ctx, f"{e('hammer')} Применить банхаммер к {mention_of(person)} за {wallet.fmt('candy', cost)}?", run)


# плюсопад и минусит
async def _stock_setup(ctx: Ctx, kind: str, title: str) -> None:
    if len(ctx.tokens) >= 2 and ctx.tokens[0].isdigit() and ctx.tokens[1].isdigit():
        await _setter_rank(ctx)
        cost, qty = int(ctx.tokens[0]), int(ctx.tokens[1])
        if cost == 0 and qty == 0:
            await ctx.db.put(ctx.chat_id, f"price:{kind}", [0, 0])
            await ctx.done(f"{title} выключен.")
            return
        if not PLUS_RANGE[0] <= cost <= PLUS_RANGE[1] or qty <= 0:
            raise ctx.fail(f"Формат: «{title} {{цена {PLUS_RANGE[0]}–{PLUS_RANGE[1]}}} {{количество}}».")
        await ctx.db.put(ctx.chat_id, f"price:{kind}", [cost, qty])
        await ctx.done(f"{title}: {wallet.fmt('candy', cost)} за {qty} на месяц.")
        return
    cost, qty = await ctx.db.get(ctx.chat_id, f"price:{kind}", [0, 0])
    state = f"Цена: {wallet.fmt('candy', cost)}, количество: {qty}. Купить: «Купить {title.lower()}»." if cost else "В этом чате выключен."
    await ctx.reply(f"{e('plus' if kind == 'plus' else 'minus')} <b>{title}</b>\n{state}")


async def _stock_buy(ctx: Ctx, kind: str, title: str) -> None:
    cost, qty = await ctx.db.get(ctx.chat_id, f"price:{kind}", [0, 0])
    if cost <= 0:
        raise ctx.fail("Этот бонус в чате не включён.")

    async def run() -> str:
        if not await pay(ctx.app, ctx.user.id, ctx.chat_id, cost, f"{title.lower()} в чате {ctx.chat_id}"):
            return f"{e('no')} Не хватает ирисок: нужно {cost}."
        await ctx.db.execute(
            "INSERT INTO bonus_stock(chat_id, user_id, kind, qty, until) VALUES(?,?,?,?,?) "
            "ON CONFLICT(chat_id, user_id, kind) DO UPDATE SET qty=excluded.qty, until=excluded.until",
            (ctx.chat_id, ctx.user.id, kind, qty, now() + STOCK_TIME),
        )
        return f"{e('ok')} {title} активен месяц: {qty} в сутки сверх обычного лимита."

    if ctx.prefixed:
        await ctx.reply(await run())
        return
    await confirm.ask(ctx, f"{e('gift')} Купить «{title}» за {wallet.fmt('candy', cost)}?", run)


@router.cmd("плюсопад", key="плюсопад", scope="group")
async def plus_setup(ctx: Ctx):
    await _stock_setup(ctx, "plus", "Плюсопад")


@router.cmd("купить плюсопад", key="плюсопад", scope="group")
async def plus_buy(ctx: Ctx):
    await _stock_buy(ctx, "plus", "Плюсопад")


@router.cmd("минусит", key="минусит", scope="group")
async def minus_setup(ctx: Ctx):
    await _stock_setup(ctx, "minus", "Минусит")


@router.cmd("купить минусит", key="минусит", scope="group")
async def minus_buy(ctx: Ctx):
    await _stock_buy(ctx, "minus", "Минусит")


# анонимки
def anon_code(app: App, chat_id: int, user_id: int) -> str:
    digest = hashlib.sha256(f"{app.cfg.token}:{chat_id}:{user_id}".encode()).hexdigest()
    return digest[:6]


async def _chat_for_pm(ctx: Ctx) -> tuple[int, list[str]]:
    tokens = ctx.tokens
    if tokens:
        row = await ctx.db.one("SELECT chat_id FROM chats WHERE code=?", (tokens[0].lower(),))
        if row:
            return row["chat_id"], tokens[1:]
    if ctx._chat_id is None:
        raise ctx.fail("Укажите домен чата или привяжите чат: «!привязать {код чата}».")
    return ctx._chat_id, tokens


async def anon_check(ctx: Ctx, chat_id: int, kind: str) -> int:
    """Проверка запрета и оплата анонимного действия. Возвращает стоимость."""
    cost = await price(ctx, kind, chat_id)
    if cost <= 0:
        raise ctx.fail("В этом чате анонимки выключены.")
    if await ctx.db.one("SELECT 1 FROM anon_bans WHERE chat_id=? AND user_id=?", (chat_id, ctx.user.id)):
        raise ctx.fail("Вам запретили писать анонимно в этот чат.")
    if not await pay(ctx.app, ctx.user.id, chat_id, cost, "анонимка"):
        raise ctx.fail(f"Не хватает ирисок: нужно {cost}.")
    return cost


@router.cmd("анонимка", key="анонимка")
async def anonymous(ctx: Ctx):
    if not ctx.is_private:
        if not ctx.tokens or not ctx.tokens[0].isdigit():
            await ctx.reply(f"{e('anon')} Анонимка пишется боту в личные сообщения: «Анонимка {{домен}} {{текст}}».")
            return
        await _setter_rank(ctx)
        value = int(ctx.tokens[0])
        await ctx.db.put(ctx.chat_id, "price:anon", value)
        await ctx.done("Анонимки выключены." if not value else f"Цена анонимки: {wallet.fmt('candy', value)}.")
        return
    chat_id, words = await _chat_for_pm(ctx)
    text = " ".join(words + ([ctx.extra] if ctx.extra else [])).strip()
    if not text:
        raise ctx.fail("Напишите текст после домена: «Анонимка {домен} {текст}».")
    await anon_check(ctx, chat_id, "anon")
    code = anon_code(ctx.app, chat_id, ctx.user.id)
    await ctx.bot.send_message(chat_id, f"{e('anon')} <b>Анонимное сообщение</b> <code>[{code}]</code>\n\n{esc(text[:3500])}")
    await ctx.done("Отправлено анонимно.")


@router.cmd("анонимка рп", key="анонимные рп", scope="group")
async def anon_rp_setup(ctx: Ctx):
    await _setter_rank(ctx)
    if not ctx.tokens or not ctx.tokens[0].isdigit():
        raise ctx.fail("Формат: «Анонимка рп {цена}».")
    value = int(ctx.tokens[0])
    await ctx.db.put(ctx.chat_id, "price:anon_rp", value)
    await ctx.done("Анонимные РП выключены." if not value else f"Цена анонимной РП-команды: {wallet.fmt('candy', value)}.")


@router.cmd("+анонимки", "-анонимки", key="анонимка", rank=2, scope="group")
async def anon_ban(ctx: Ctx):
    allow = ctx.phrase.startswith("+")
    ref = ctx.tokens[0] if ctx.tokens else ""
    user_id = None
    if len(ref) == 6 and not ref.isdigit():
        rows = await ctx.db.all("SELECT user_id FROM chat_members WHERE chat_id=?", (ctx.chat_id,))
        user_id = next((r["user_id"] for r in rows if anon_code(ctx.app, ctx.chat_id, r["user_id"]) == ref.lower()), None)
    else:
        person, _ = await targets.take(ctx, ctx.tokens)
        user_id = person.id if person else None
    if user_id is None:
        raise ctx.fail("Не нашёл такого автора: укажите код из квадратных скобок или ссылку.")
    if allow:
        await ctx.db.execute("DELETE FROM anon_bans WHERE chat_id=? AND user_id=?", (ctx.chat_id, user_id))
        await ctx.done("Автору снова можно писать анонимно.")
    else:
        await ctx.db.execute("INSERT OR IGNORE INTO anon_bans(chat_id, user_id) VALUES(?,?)", (ctx.chat_id, user_id))
        await ctx.done("Автору запрещены анонимки в этом чате.")


# telegram-бонусы
@router.cmd(
    "купить тг прем",
    "подарить тг прем",
    "тгп",
    "купить тг подарок",
    "подарить тг гифт",
    "купить тг гифт",
    "купить тгзв",
    "купить тг зв",
    "передать тгзв",
    "передать тг зв",
    "где мои тгзв",
    "где мои тг зв",
    key="телеграм бонусы",
)
async def telegram_bonuses(ctx: Ctx):
    await ctx.reply(f"{e('gift')} {TG_BONUS_NOTE}")
