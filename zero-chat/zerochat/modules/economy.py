"""Мешок, переводы, чеки, ферма, кубышка, очки доната."""

import math
import random
import secrets
import string
from datetime import datetime

from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from ..core import confirm, targets, wallet
from ..core.context import App, Ctx
from ..core.db import now
from ..core.router import Router
from ..core.util import esc, fmt_dt, human_period, msk, short_number
from ..emoji import e, label
from .antispam import scam_note
from .common import is_on

router = Router("ириски", "Ириски, чеки и ферма", "экономика", "мешок")

FEE = 0.05
OD_SHARE = 0.8
FARM_COOLDOWN = 4 * 3600
FARM_MIN = 5
FARM_BASE_MAX = 50
STAR_TAX_PERIOD = 5 * 86400
BOX_MIN = 100
CHECK_FEE = 0.15
OD_RATE = 20
CANDY_PURCHASE_NOTE = (
    "Покупка ирисок за реальные деньги в этой сборке не подключена. "
    "Ириски начисляет владелец бота командой «!выдать ириски {число} {ссылка}»."
)


def mention_of(person: targets.Person) -> str:
    return f'<a href="tg://user?id={person.id}">{esc(person.name)}</a>'


def _number(ctx: Ctx, tokens: list[str], what: str = "число") -> int:
    for token in tokens:
        if token.isdigit() and len(token) < 12:
            return int(token)
    raise ctx.fail(f"Укажите {what}.")


def _strip(tokens: list[str], value: int) -> list[str]:
    out, dropped = [], False
    for token in tokens:
        if not dropped and token.isdigit() and int(token) == value and len(token) < 12:
            dropped = True
            continue
        out.append(token)
    return out


# мешок
def bag_text(row, owner: str) -> str:
    lines = [
        f"{e('bag')} <b>Мешок</b> · {owner}",
        f"{e('dot')}{wallet.fmt('candy', row['candy'])}",
        f"{e('dot')}{wallet.fmt('coins', row['coins'])}",
        f"{e('dot')}{wallet.fmt('gold', row['gold'])}",
        f"{e('dot')}{wallet.fmt('donate', row['donate'])}",
        f"{e('dot')}{wallet.fmt('stars', row['stars_bag'])}",
    ]
    return "\n".join(lines)


@router.cmd("мешок", key="мешок", title="Мешок")
async def bag(ctx: Ctx):
    person, _ = await targets.self_or_target(ctx)
    row = await ctx.db.one("SELECT * FROM users WHERE user_id=?", (person.id,))
    if row is None:
        raise ctx.fail("Я не знаю этого пользователя.")
    if person.id != ctx.user.id and not row["bag_open"]:
        raise ctx.fail("Мешок скрыт владельцем.")
    await ctx.reply(bag_text(row, mention_of(person)))


@router.cmd("+мешок", "-мешок", key="мешок", title="Видимость мешка")
async def bag_visibility(ctx: Ctx):
    on = is_on(ctx)
    await ctx.db.execute("UPDATE users SET bag_open=? WHERE user_id=?", (int(on), ctx.user.id))
    await ctx.done("Мешок виден всем." if on else "Мешок скрыт.")


@router.cmd("где мои ириски", "куда пропали мои ириски", "!история ирисок", "!путешествие ирисок", key="история ирисок")
async def candy_history(ctx: Ctx):
    rows = await wallet.history(ctx.db, ctx.user.id, "candy")
    if not rows:
        await ctx.reply(f"{e('candy')} История пока пуста.")
        return
    lines = [f"<code>{fmt_dt(r['at'])}</code> {'+' if r['delta'] > 0 else '−'}{abs(r['delta'])} · {esc(r['note'])}" for r in rows]
    await ctx.reply(f"{e('candy')} <b>Путешествие ирисок</b>\n\n" + "\n".join(lines))


@router.cmd("где мои очки доната", key="история ирисок")
async def donate_history(ctx: Ctx):
    rows = await wallet.history(ctx.db, ctx.user.id, "donate")
    lines = [f"<code>{fmt_dt(r['at'])}</code> {'+' if r['delta'] > 0 else '−'}{abs(r['delta'])} · {esc(r['note'])}" for r in rows]
    await ctx.reply(f"{e('donut')} <b>Очки доната</b>\n\n" + ("\n".join(lines) or "История пока пуста."))


# правила переводов
async def may_send(app: App, src: int, dst: int) -> bool:
    rule = await app.db.scalar("SELECT allowed FROM transfer_rules WHERE user_id=? AND from_id=?", (dst, src))
    if rule is not None:
        return bool(rule)
    return (await app.db.scalar("SELECT transfers FROM users WHERE user_id=?", (dst,), "all")) == "all"


@router.cmd("запретить переводы", "разрешить переводы", key="переводы")
async def transfer_rule(ctx: Ctx):
    allow = ctx.phrase.startswith("разрешить")
    if ctx.tokens and ctx.tokens[0].lower() == "всем":
        await ctx.db.execute("UPDATE users SET transfers=? WHERE user_id=?", ("all" if allow else "none", ctx.user.id))
        await ctx.db.execute("DELETE FROM transfer_rules WHERE user_id=?", (ctx.user.id,))
        await ctx.done("Переводы от всех разрешены." if allow else "Переводы от всех запрещены.")
        return
    person, _ = await targets.need(ctx)
    await ctx.db.execute(
        "INSERT OR REPLACE INTO transfer_rules(user_id, from_id, allowed) VALUES(?,?,?)", (ctx.user.id, person.id, int(allow))
    )
    await ctx.done(
        f"{await ctx.display(person.id) if ctx._chat_id else esc(person.name)}: переводы {'разрешены' if allow else 'запрещены'}."
    )


# переводы
async def _own_pair(app: App, a: int, b: int) -> bool:
    row = await app.db.one("SELECT own_user FROM users WHERE user_id=?", (a,))
    return bool(row and row["own_user"] == b)


async def _previous_transfer(app: App, src: int, dst: int) -> bool:
    return bool(await app.db.one("SELECT 1 FROM ledger WHERE user_id=? AND currency='candy' AND note=?", (src, f"передача → {dst}")))


async def _needs_warning(app: App, src: int, dst: int) -> bool:
    me = await app.db.one("SELECT safe_on, safe_stars, safe_reg FROM users WHERE user_id=?", (src,))
    if not me or not me["safe_on"] or await _previous_transfer(app, src, dst):
        return False
    other = await app.db.one("SELECT star_rep, registered_at FROM users WHERE user_id=?", (dst,))
    if other is None:
        return True
    if me["safe_stars"] and other["star_rep"] > me["safe_stars"]:
        return False
    return not (me["safe_reg"] and other["registered_at"] < me["safe_reg"])


async def execute_transfer(app: App, src: int, dst: int, amount: int, od_mode: str, od_manual: int) -> str:
    """Переводит ириски. od_mode: auto | none | manual. Возвращает текст результата."""
    own = await _own_pair(app, src, dst)
    donate = await wallet.balance(app.db, src, "donate")
    if od_mode == "none":
        od_sent = 0
    elif od_mode == "manual":
        od_sent = min(od_manual, amount, donate)
    else:
        od_sent = min(amount, donate)
    fee = 0 if own else math.ceil((amount - od_sent) * FEE)
    if not await wallet.change(app.db, src, "candy", -(amount + fee), f"передача → {dst}"):
        return f"{e('no')} Не хватает ирисок: нужно {short_number(amount + fee)} с учётом комиссии."
    await wallet.change(app.db, dst, "candy", amount, f"получено от {src}")
    od_lines = ""
    if od_sent:
        received = od_sent if own else int(od_sent * OD_SHARE)
        await wallet.change(app.db, src, "donate", -od_sent, f"передача ирисок → {dst}")
        await wallet.change(app.db, dst, "donate", received, f"передача ирисок ← {src}")
        od_lines = f"\n{e('donut')} Очков доната получено: {received}"
    fee_line = f"\n{e('fire')} Комиссия сгорела: {fee}" if fee else ""
    return f"{e('ok')} Переведено {wallet.fmt('candy', amount)}.{od_lines}{fee_line}"


async def _transfer(ctx: Ctx, od_mode: str) -> None:
    tokens = ctx.tokens
    od_manual = 0
    if od_mode == "auto" and "од" in [t.lower() for t in tokens]:
        index = [t.lower() for t in tokens].index("од")
        if index + 1 < len(tokens) and tokens[index + 1].isdigit():
            od_manual, od_mode = int(tokens[index + 1]), "manual"
            tokens = tokens[:index] + tokens[index + 2 :]
    amount = _number(ctx, tokens, "сумму")
    person, _ = await targets.need(ctx, _strip(tokens, amount))
    if amount <= 0:
        raise ctx.fail("Сумма должна быть больше нуля.")
    if person.id in (ctx.user.id, ctx.app.bot_id) or person.is_bot:
        raise ctx.fail("Ириски можно передавать только другим пользователям.")
    if not await may_send(ctx.app, ctx.user.id, person.id):
        raise ctx.fail("Получатель запретил вам переводы.")

    async def run() -> str:
        return await execute_transfer(ctx.app, ctx.user.id, person.id, amount, od_mode, od_manual)

    note = await scam_note(ctx, person.id)
    if ctx.bangs < 2 and await _needs_warning(ctx.app, ctx.user.id, person.id):
        await confirm.ask(
            ctx,
            f"{e('warn')} <b>Первый перевод этому пользователю</b>\n"
            f"Получатель: {mention_of(person)}\nСумма: {wallet.fmt('candy', amount)}\n"
            f"Проверьте анкету и регистрацию: мошенники часто пишут первыми.{note}",
            run,
        )
        return
    await ctx.reply(await run() + f"\nПолучатель: {mention_of(person)}{note}")


@router.cmd("передать", key="передать")
async def transfer(ctx: Ctx):
    await _transfer(ctx, "auto")


@router.cmd("передать без од", key="передать")
async def transfer_no_od(ctx: Ctx):
    await _transfer(ctx, "none")


async def _transfer_other(ctx: Ctx, currency: str) -> None:
    amount = _number(ctx, ctx.tokens, "количество")
    person, _ = await targets.need(ctx, _strip(ctx.tokens, amount))
    if amount <= 0 or person.id in (ctx.user.id, ctx.app.bot_id) or person.is_bot:
        raise ctx.fail("Нужна положительная сумма и другой пользователь.")
    if not await may_send(ctx.app, ctx.user.id, person.id):
        raise ctx.fail("Получатель запретил вам переводы.")
    if not await wallet.change(ctx.db, ctx.user.id, currency, -amount, f"передача → {person.id}"):
        raise ctx.fail("Не хватает средств.")
    await wallet.change(ctx.db, person.id, currency, amount, f"получено от {ctx.user.id}")
    await ctx.reply(f"{e('ok')} Передано {wallet.fmt(currency, amount)} → {mention_of(person)}")


@router.cmd("передать голд", key="передать")
async def transfer_gold(ctx: Ctx):
    await _transfer_other(ctx, "gold")


@router.cmd("передать од", key="передать")
async def transfer_od(ctx: Ctx):
    await _transfer_other(ctx, "donate")


@router.cmd("продать од", key="передать")
async def sell_od(ctx: Ctx):
    amount = _number(ctx, ctx.tokens, "количество")
    if amount <= 0 or amount % OD_RATE:
        raise ctx.fail(f"Обмен возможен суммами, кратными {OD_RATE}.")
    if not await wallet.change(ctx.db, ctx.user.id, "donate", -amount, "обмен на ириски"):
        raise ctx.fail("Не хватает очков доната.")
    await wallet.change(ctx.db, ctx.user.id, "candy", amount // OD_RATE, "обмен очков доната")
    await ctx.done(f"Обменяно: {wallet.fmt('donate', amount)} → {wallet.fmt('candy', amount // OD_RATE)}.")


@router.cmd("+свой", key="свой")
async def set_own(ctx: Ctx):
    person, _ = await targets.need(ctx)
    row = await ctx.db.one("SELECT own_user, own_changed FROM users WHERE user_id=?", (ctx.user.id,))
    if person.id == ctx.user.id or person.is_bot:
        raise ctx.fail("Выберите другого пользователя.")
    if row["own_user"] and now() - row["own_changed"] < 180 * 86400:
        raise ctx.fail("«Своего» можно переназначить раз в 6 месяцев.")
    await ctx.db.execute("UPDATE users SET own_user=?, own_changed=? WHERE user_id=?", (person.id, now(), ctx.user.id))
    await ctx.done(f"«Свой» пользователь: {mention_of(person)}. Переводы ему без комиссии.")


@router.cmd("кто свой", key="свой")
async def who_own(ctx: Ctx):
    row = await ctx.db.one("SELECT own_user FROM users WHERE user_id=?", (ctx.user.id,))
    if not row or not row["own_user"]:
        await ctx.reply(f"{e('question')} «Свой» пользователь не назначен: «+Свой {{ссылка}}».")
        return
    await ctx.reply(f"{e('user')} Ваш «Свой»: {await ctx.app.mention_of(row['own_user'])}")


# безопасные переводы
def _safe_text(row) -> str:
    state = "включены" if row["safe_on"] else "выключены"
    reg = fmt_dt(row["safe_reg"]).split()[0] if row["safe_reg"] else "—"
    return (
        f"{e('shield')} <b>Безопасные переводы</b> {state}\n"
        f"{e('dot')}Звёздность получателя выше: {row['safe_stars'] or '—'}\n"
        f"{e('dot')}Получатель в боте раньше: {reg}\n\n"
        "При первом переводе пользователю я прошу подтверждение. Порог убирает вопрос для надёжных получателей. "
        "Двойной префикс («!!передать») пропускает вопрос всегда."
    )


def _safe_markup(row) -> InlineKeyboardMarkup:
    text = "Выключить" if row["safe_on"] else "Включить"
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label("shield", text), callback_data="safe|toggle")]])


@router.cmd("безопасные переводы", "порог передачи", key="порог передачи", need_prefix=True)
async def safe_menu(ctx: Ctx):
    tokens = [t.lower() for t in ctx.tokens]
    if tokens and tokens[0] in ("зв", "рег") and len(tokens) > 1:
        if tokens[0] == "зв" and tokens[1].isdigit():
            await ctx.db.execute("UPDATE users SET safe_stars=? WHERE user_id=?", (int(tokens[1]), ctx.user.id))
        elif tokens[0] == "рег":
            try:
                stamp = int(datetime.strptime(tokens[1], "%d.%m.%Y").replace(tzinfo=msk().tzinfo).timestamp())
            except ValueError:
                raise ctx.fail("Дата в формате ДД.ММ.ГГГГ.") from None
            await ctx.db.execute("UPDATE users SET safe_reg=? WHERE user_id=?", (stamp, ctx.user.id))
        else:
            raise ctx.fail("Формат: «!Безопасные переводы зв 100» или «!Безопасные переводы рег 01.01.2024».")
        await ctx.done("Порог сохранён.")
        return
    row = await ctx.db.one("SELECT safe_on, safe_stars, safe_reg FROM users WHERE user_id=?", (ctx.user.id,))
    await ctx.reply(_safe_text(row), _safe_markup(row))


@router.cmd("-безопасные переводы", "-порог передачи", key="порог передачи", need_prefix=True)
async def safe_off(ctx: Ctx):
    await ctx.db.execute("UPDATE users SET safe_on=0 WHERE user_id=?", (ctx.user.id,))
    await ctx.done("Проверки при переводах выключены.")


async def safe_callback(app: App, query) -> bool:
    if (query.data or "") != "safe|toggle":
        return False
    await app.db.execute("UPDATE users SET safe_on=1-safe_on WHERE user_id=?", (query.from_user.id,))
    row = await app.db.one("SELECT safe_on, safe_stars, safe_reg FROM users WHERE user_id=?", (query.from_user.id,))
    if query.message is not None:
        await query.message.edit_text(_safe_text(row), reply_markup=_safe_markup(row))
    await query.answer()
    return True


# чеки
def _code(length: int = 10, mixed: bool = False) -> str:
    alphabet = string.ascii_letters + string.digits if mixed else string.ascii_lowercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


async def _notify(ctx: Ctx, user_id: int, text: str) -> bool:
    try:
        await ctx.bot.send_message(user_id, text)
        return True
    except TelegramAPIError:
        return False


async def _create_check(ctx: Ctx, amount: int, for_user: int | None) -> None:
    if amount <= 0:
        raise ctx.fail("Сумма чека должна быть больше нуля.")
    code = _code(12, mixed=True) if for_user else _code()
    if not await wallet.change(ctx.db, ctx.user.id, "candy", -amount, f"чек {code[:4]}…"):
        raise ctx.fail("В мешке не хватает ирисок.")
    check_id = await ctx.db.execute(
        "INSERT INTO checks(code, owner_id, amount, for_user, created_at) VALUES(?,?,?,?,?)",
        (code, ctx.user.id, amount, for_user, now()),
    )
    kind = "Именной чек" if for_user else "Чек"
    text = (
        f"{e('check')} <b>{kind} №{check_id}</b> на {wallet.fmt('candy', amount)}\n"
        f"Код: <code>{code}</code>\nАктивация: «Активировать чек {code}»"
    )
    if for_user:
        text += "\nПередайте код получателю только после выполнения условий сделки. Регистр важен."
    if await _notify(ctx, ctx.user.id, text):
        if not ctx.is_private:
            await ctx.done(f"Чек №{check_id} создан, код отправлен вам в личные сообщения.")
    else:
        await ctx.reply(f"{text}\n\n{e('warn')} Напишите боту в личные сообщения, чтобы коды приходили туда.")


@router.cmd("создать чек", "+чек", key="чеки")
async def check_create(ctx: Ctx):
    await _create_check(ctx, _number(ctx, ctx.tokens, "сумму"), None)


@router.cmd("+именной чек", key="чеки")
async def check_named(ctx: Ctx):
    amount = _number(ctx, ctx.tokens, "сумму")
    person, _ = await targets.need(ctx, _strip(ctx.tokens, amount))
    if person.id == ctx.user.id or person.is_bot:
        raise ctx.fail("Именной чек создаётся для другого пользователя.")
    await _create_check(ctx, amount, person.id)


async def _find_check(ctx: Ctx, ref: str):
    if ref.isdigit():
        row = await ctx.db.one("SELECT * FROM checks WHERE id=? AND owner_id=?", (int(ref), ctx.user.id))
    else:
        row = await ctx.db.one("SELECT * FROM checks WHERE code=?", (ref,))
    if row is None:
        raise ctx.fail("Чек не найден.")
    return row


@router.cmd("мои чеки", key="чеки")
async def my_checks(ctx: Ctx):
    rows = await ctx.db.all("SELECT * FROM checks WHERE owner_id=? ORDER BY id DESC LIMIT 20", (ctx.user.id,))
    titles = {"open": "открыт", "used": "активирован", "cancelled": "отменён"}
    lines = [f"№{r['id']} · {short_number(r['amount'])} · {titles[r['status']]}" + (" · именной" if r["for_user"] else "") for r in rows]
    await ctx.reply(f"{e('check')} <b>Ваши чеки</b>\n\n" + ("\n".join(lines) or "Чеков пока нет."))


@router.cmd("чек", key="чеки")
async def check_info(ctx: Ctx):
    if not ctx.tokens:
        raise ctx.fail("Укажите номер или код: «Чек 12».")
    row = await _find_check(ctx, ctx.tokens[0])
    owner = row["owner_id"] == ctx.user.id
    status = {"open": "открыт", "used": "активирован", "cancelled": "отменён"}[row["status"]]
    text = f"{e('check')} Чек №{row['id']} · {wallet.fmt('candy', row['amount'])} · {status}\nСоздан {fmt_dt(row['created_at'])}"
    if owner:
        text += f"\nКод: <code>{row['code']}</code>"
    await ctx.reply(text)


@router.cmd("отменить чек", "удалить чек", "-чек", key="чеки")
async def check_cancel(ctx: Ctx):
    if not ctx.tokens:
        raise ctx.fail("Укажите номер или код чека.")
    row = await _find_check(ctx, ctx.tokens[0])
    if row["owner_id"] != ctx.user.id:
        raise ctx.fail("Это не ваш чек.")
    if row["for_user"]:
        raise ctx.fail("Именной чек самостоятельно не отменить: обратитесь к владельцу бота (отмена стоит 15%).")
    changed = await ctx.db.count("UPDATE checks SET status='cancelled' WHERE id=? AND status='open'", (row["id"],))
    if changed < 1:
        raise ctx.fail("Чек уже использован или отменён.")
    await wallet.change(ctx.db, ctx.user.id, "candy", row["amount"], f"отмена чека №{row['id']}")
    await ctx.done(f"Чек №{row['id']} отменён, ириски вернулись в мешок.")


@router.cmd("отменить именной чек", key="чеки", owner_only=True, need_prefix=True)
async def check_cancel_named(ctx: Ctx):
    if not ctx.tokens or not ctx.tokens[0].isdigit():
        raise ctx.fail("Укажите номер чека.")
    row = await ctx.db.one("SELECT * FROM checks WHERE id=? AND for_user IS NOT NULL", (int(ctx.tokens[0]),))
    if row is None or row["status"] != "open":
        raise ctx.fail("Открытого именного чека с таким номером нет.")
    await ctx.db.execute("UPDATE checks SET status='cancelled' WHERE id=?", (row["id"],))
    back = row["amount"] - math.ceil(row["amount"] * CHECK_FEE)
    await wallet.change(ctx.db, row["owner_id"], "candy", back, f"отмена именного чека №{row['id']}")
    await ctx.done(f"Чек отменён, владельцу возвращено {wallet.fmt('candy', back)} (удержано 15%).")


@router.cmd("активировать чек", key="чеки")
async def check_use(ctx: Ctx):
    if not ctx.tokens:
        raise ctx.fail("Укажите код: «Активировать чек {код}».")
    row = await ctx.db.one("SELECT * FROM checks WHERE code=?", (ctx.tokens[0],))
    if row is None or row["status"] != "open":
        raise ctx.fail("Чек не найден или уже использован.")
    if row["for_user"] and row["for_user"] != ctx.user.id:
        raise ctx.fail("Этот именной чек выписан на другого пользователя.")
    changed = await ctx.db.count("UPDATE checks SET status='used', used_by=? WHERE id=? AND status='open'", (ctx.user.id, row["id"]))
    if changed < 1:
        raise ctx.fail("Чек уже использован.")
    await wallet.change(ctx.db, ctx.user.id, "candy", row["amount"], f"чек №{row['id']}")
    await ctx.reply(f"{e('ok')} Чек активирован: {wallet.fmt('candy', row['amount'])} в вашем мешке.")
    await _notify(ctx, row["owner_id"], f"{e('check')} Чек №{row['id']} на {wallet.fmt('candy', row['amount'])} активирован.")


# ферма
def harvest_factor(idle_seconds: int) -> float:
    """Урожайность растёт с простоем, но всё медленнее: от 1,1 до 3."""
    hours = max(0.0, idle_seconds / 3600)
    return min(3.0, 1.1 + 0.55 * math.log1p(hours / 4))


async def _star_tax(ctx: Ctx, row) -> int:
    stars = row["star_rep"]
    if stars <= 0 or now() - row["star_tax_at"] < STAR_TAX_PERIOD:
        if not row["star_tax_at"]:
            await ctx.db.execute("UPDATE users SET star_tax_at=? WHERE user_id=?", (now(), ctx.user.id))
        return stars
    periods = (now() - row["star_tax_at"]) // STAR_TAX_PERIOD if row["star_tax_at"] else 1
    for _ in range(min(periods, 20)):
        stars -= max(1, stars // 100)
    stars = max(0, stars)
    await ctx.db.execute("UPDATE users SET star_rep=?, star_tax_at=? WHERE user_id=?", (stars, now(), ctx.user.id))
    return stars


@router.cmd("ферма", "!бизнес", "фарма", "фармить", "!работа", "!работать", key="ферма")
async def farm(ctx: Ctx):
    await wallet.balance(ctx.db, ctx.user.id, "coins")
    row = await ctx.db.one("SELECT * FROM users WHERE user_id=?", (ctx.user.id,))
    wait = row["farm_at"] + FARM_COOLDOWN - now()
    if wait > 0:
        await ctx.reply(f"{e('farm')} Урожай ещё не созрел. Приходите через {human_period(max(60, wait // 60 * 60))}.")
        return
    stars = await _star_tax(ctx, row)
    ceiling = FARM_BASE_MAX + stars // 2
    roll = random.randint(FARM_MIN, ceiling)
    idle = now() - row["farm_at"] - FARM_COOLDOWN if row["farm_at"] else 0
    factor = harvest_factor(idle) if row["farm_at"] else 1.0
    income = max(FARM_MIN, int(roll * factor))
    percent = (roll - FARM_MIN) / max(1, ceiling - FARM_MIN) * 100
    await wallet.change(ctx.db, ctx.user.id, "coins", income, "ферма")
    await ctx.db.execute("UPDATE users SET farm_at=? WHERE user_id=?", (now(), ctx.user.id))
    await ctx.reply(
        f"{e('farm')} Собрано: {wallet.fmt('coins', income)} ({percent:.1f}% от максимума)\n"
        f"{e('chart')} Урожайность: ×{factor:.2f}\n"
        f"{e('wait')} Следующий сбор через 4 часа"
    )


# покупки за ириски
@router.cmd("купить", key="купить")
async def buy_candy(ctx: Ctx):
    await ctx.reply(f"{e('candy')} {CANDY_PURCHASE_NOTE}")


@router.cmd("купить коины", key="купить")
async def buy_coins(ctx: Ctx):
    amount = _number(ctx, ctx.tokens, "количество")
    cost = max(1, math.ceil(amount / 100))
    if not await wallet.change(ctx.db, ctx.user.id, "candy", -cost, "покупка коинов"):
        raise ctx.fail(f"Не хватает ирисок: {amount} коинов стоят {cost}.")
    await wallet.change(ctx.db, ctx.user.id, "coins", amount, "покупка за ириски")
    await ctx.done(f"Куплено {wallet.fmt('coins', amount)} за {wallet.fmt('candy', cost)}.")


@router.cmd("купить звёзды", "купить звезды", key="купить")
async def buy_stars(ctx: Ctx):
    cost = _number(ctx, ctx.tokens, "число ирисок")
    if not await wallet.change(ctx.db, ctx.user.id, "candy", -cost, "покупка звёзд"):
        raise ctx.fail("Не хватает ирисок.")
    await wallet.change(ctx.db, ctx.user.id, "stars", cost * 10, "покупка за ириски")
    await ctx.done(f"В мешок добавлено {wallet.fmt('stars', cost * 10)}.")


# кубышка чата
@router.cmd("кубышка", key="кубышка", scope="group")
async def piggy(ctx: Ctx):
    box = await ctx.db.scalar("SELECT candy_box FROM chats WHERE chat_id=?", (ctx.chat_id,), 0)
    note = "" if box >= BOX_MIN else f"\nВывод откроется при {BOX_MIN} ирисках."
    await ctx.reply(f"{e('candy')} В кубышке чата: {wallet.fmt('candy', box)}\n40% от покупок бонусов копится здесь.{note}")


@router.cmd("кубышка в ириски", key="кубышка", rank=5, scope="group")
async def piggy_withdraw(ctx: Ctx):
    box = await ctx.db.scalar("SELECT candy_box FROM chats WHERE chat_id=?", (ctx.chat_id,), 0)
    if box < BOX_MIN:
        raise ctx.fail(f"Вывод доступен от {BOX_MIN} ирисок в кубышке.")
    amount = int(ctx.tokens[0]) if ctx.tokens and ctx.tokens[0].isdigit() else box
    if amount <= 0 or amount > box:
        raise ctx.fail("Нельзя вывести столько.")
    await ctx.db.execute("UPDATE chats SET candy_box=candy_box-? WHERE chat_id=?", (amount, ctx.chat_id))
    await wallet.change(ctx.db, ctx.user.id, "candy", amount, "вывод из кубышки")
    await ctx.done(f"В мешок переведено {wallet.fmt('candy', amount)}.")


async def to_piggy(app: App, chat_id: int, spent: int) -> int:
    """Откладывает 40% потраченных на бонусы ирисок в кубышку чата."""
    share = spent * 40 // 100
    if share:
        await app.db.execute("UPDATE chats SET candy_box=candy_box+? WHERE chat_id=?", (share, chat_id))
    return share


# выдача валюты владельцем бота
GRANTS = {"ириски": "candy", "коины": "coins", "голд": "gold", "од": "donate", "звёзды": "stars", "звезды": "stars"}


@router.cmd("выдать", key="выдача валюты", owner_only=True, need_prefix=True)
async def grant(ctx: Ctx):
    tokens = ctx.tokens
    if not tokens or tokens[0].lower() not in GRANTS:
        raise ctx.fail("Формат: «!выдать ириски 100 @ник». Валюты: " + ", ".join(sorted(set(GRANTS))) + ".")
    currency = GRANTS[tokens[0].lower()]
    amount = _number(ctx, tokens[1:], "количество")
    person, _ = await targets.self_or_target(ctx, _strip(tokens[1:], amount))
    await wallet.change(ctx.db, person.id, currency, amount, f"выдано владельцем {ctx.user.id}")
    if currency == "candy":
        await wallet.change(ctx.db, person.id, "donate", amount, "очки за выдачу ирисок")
    await ctx.done(f"{mention_of(person)} получает {wallet.fmt(currency, amount)}.")
