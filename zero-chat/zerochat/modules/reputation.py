"""Репутация (плюсы, минусы, звёзды) и награды."""

import re

from ..core import targets, wallet
from ..core.context import Ctx
from ..core.db import now
from ..core.router import Router
from ..core.util import esc, fmt_date, human_period, parse_period, short_number
from ..emoji import e
from .bonuses import bonus_qty
from .common import guard

router = Router("репутация", "Репутация и награды", "награды")

PER_ACTION = (1, 3, 5, 10, 20, 50)  # единиц за раз по рангу
DAILY_PLUS, DAILY_MINUS = 10, 5
DAY = 86400
PLUS_WORDS = (
    "лайк",
    "респект",
    "f",
    "уважение",
    "увожение",
    "жиза",
    "жыза",
    "плюс",
    "красавчик",
    "справедливо",
    "meine respektierung",
)
MEDALS = ("🥉", "🥈", "🥇", "🎖", "🏅", "🏆", "👑", "💎")
AWARD_RANK_LIMIT = {0: 0, 1: 1, 2: 2, 3: 4, 4: 6, 5: 8}
GIVERS_MAX = 10


# плюсы, минусы, звёзды
def _amount(text: str) -> int:
    digits = re.sub(r"\D", "", text)
    return int(digits) if digits else len(text)


async def _given_today(ctx: Ctx, kind: str) -> int:
    value = await ctx.db.scalar(
        "SELECT COALESCE(SUM(delta),0) FROM ledger WHERE user_id=? AND currency=? AND at>?",
        (ctx.user.id, kind, now() - DAY),
        0,
    )
    return value


async def _reply_target(ctx: Ctx) -> targets.Person | None:
    reply = ctx.reply_msg
    if reply is None or reply.from_user is None or reply.from_user.is_bot:
        return None
    user = reply.from_user
    await targets.remember(ctx, user)
    return targets.Person(user.id, user.full_name)


async def _change_plus(ctx: Ctx, kind: str, sign: int, wanted: int) -> None:
    person = await _reply_target(ctx)
    if person is None:
        return
    if person.id == ctx.user.id:
        raise ctx.fail("Себе репутацию не накрутить.")
    rank = await ctx.rank()
    top = PER_ACTION[min(rank, 5)]
    if sign < 0 and rank == 0 and not await bonus_qty(ctx.app, ctx.chat_id, ctx.user.id, "minus"):
        raise ctx.fail("Минусы доступны модераторам и владельцам бонуса «Минусит».")
    extra = await bonus_qty(ctx.app, ctx.chat_id, ctx.user.id, "plus" if sign > 0 else "minus")
    limit = (DAILY_PLUS if sign > 0 else DAILY_MINUS) + extra
    left = limit - await _given_today(ctx, kind)
    amount = min(wanted, top, left)
    if amount <= 0:
        raise ctx.fail("Суточный лимит исчерпан. Увеличить можно бонусом «Плюсопад»." if sign > 0 else "Суточный лимит минусов исчерпан.")
    await ctx.db.execute("UPDATE chat_members SET plus=plus+? WHERE chat_id=? AND user_id=?", (sign * amount, ctx.chat_id, person.id))
    await ctx.db.execute(
        "INSERT INTO ledger(user_id, currency, delta, note, at) VALUES(?,?,?,?,?)",
        (ctx.user.id, kind, amount, f"{ctx.chat_id}:{person.id}", now()),
    )
    total = await ctx.db.scalar("SELECT plus FROM chat_members WHERE chat_id=? AND user_id=?", (ctx.chat_id, person.id), 0)
    verb, icon = ("повышает", e("up")) if sign > 0 else ("понижает", e("down"))
    await ctx.reply(f"{icon} {await ctx.display(ctx.user.id)} {verb} репутацию {await ctx.display(person.id)} на {amount} (теперь {total})")


@router.regex(rf"(?:\++|\+\d{{1,3}}|{'|'.join(re.escape(w) for w in PLUS_WORDS)})", key="плюсы", scope="group")
async def plus(ctx: Ctx):
    await _change_plus(ctx, "plus_given", 1, _amount(ctx.match.group(0)) if ctx.match.group(0)[0] == "+" else 1)


@router.regex(r"(?:-+|-\d{1,3})", key="плюсы", scope="group")
async def minus(ctx: Ctx):
    await _change_plus(ctx, "minus_given", -1, _amount(ctx.match.group(0)))


@router.regex(r"(?:[*^]+|[*^]\d{1,3})", key="плюсы", scope="group")
async def star(ctx: Ctx):
    person = await _reply_target(ctx)
    if person is None:
        return
    if person.id == ctx.user.id:
        raise ctx.fail("Звёзды дарят другим.")
    amount = _amount(ctx.match.group(0))
    if not await wallet.change(ctx.db, ctx.user.id, "stars", -amount, f"звёзды → {person.id}"):
        raise ctx.fail("В мешке не хватает звёзд. Купить: «Купить звёзды {число ирисок}».")
    await ctx.db.execute("UPDATE users SET star_rep=star_rep+? WHERE user_id=?", (amount, person.id))
    await ctx.reply(f"{e('stars')} {await ctx.display(ctx.user.id)} выражает особое уважение {await ctx.display(person.id)}: +{amount}")


@router.cmd("повысить звёздность до", key="плюсы", need_prefix=True)
async def raise_stars(ctx: Ctx):
    if not ctx.tokens or not ctx.tokens[0].isdigit():
        raise ctx.fail("Формат: «!Повысить звёздность до 100».")
    target = int(ctx.tokens[0])
    current = await ctx.db.scalar("SELECT star_rep FROM users WHERE user_id=?", (ctx.user.id,), 0)
    if target <= current:
        raise ctx.fail("Вы уже на этом уровне или выше.")
    if not await wallet.change(ctx.db, ctx.user.id, "stars", -(target - current), "повышение звёздности"):
        raise ctx.fail(f"Нужно {target - current} звёзд в мешке.")
    await ctx.db.execute("UPDATE users SET star_rep=? WHERE user_id=?", (target, ctx.user.id))
    await ctx.done(f"Звёздность: {target}.")


@router.cmd("звёздность", "!зв", key="звёздность")
async def stars_of(ctx: Ctx):
    person, _ = await targets.self_or_target(ctx)
    value = await ctx.db.scalar("SELECT star_rep FROM users WHERE user_id=?", (person.id,), 0)
    await ctx.reply(f"{e('stars')} Звёздность {esc(person.name)}: <b>{short_number(value)}</b>")


@router.cmd("моя звёздность", "мзв", key="звёздность")
async def my_stars(ctx: Ctx):
    value = await ctx.db.scalar("SELECT star_rep FROM users WHERE user_id=?", (ctx.user.id,), 0)
    await ctx.reply(f"{e('stars')} Ваша звёздность: <b>{short_number(value)}</b>")


async def _top(ctx: Ctx, title: str, rows: list, formatter) -> None:
    if not rows:
        await ctx.reply(f"{e('trophy')} {title}: пока пусто.")
        return
    medals = ("🥇", "🥈", "🥉")
    lines = []
    for i, row in enumerate(rows):
        place = medals[i] if i < 3 else f"{i + 1}."
        lines.append(f"{place} {await formatter(row)}")
    await ctx.reply(f"{e('trophy')} <b>{title}</b>\n\n" + "\n".join(lines))


@router.cmd("рейтинг", key="вызов рейтинга", scope="group")
async def rating(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT user_id, plus FROM chat_members WHERE chat_id=? AND plus!=0 AND in_chat=1 ORDER BY plus DESC LIMIT 15",
        (ctx.chat_id,),
    )
    await _top(ctx, "Репутация чата", rows, lambda r: _line(ctx, r["user_id"], r["plus"]))


async def _line(ctx: Ctx, user_id: int, value: int) -> str:
    return f"{await ctx.display(user_id)} — {short_number(value)}"


@router.cmd("звёзды чата", key="вызов рейтинга", scope="group")
async def chat_stars(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT u.user_id, u.star_rep FROM users u JOIN chat_members m ON m.user_id=u.user_id "
        "WHERE m.chat_id=? AND m.in_chat=1 AND u.star_rep>0 ORDER BY u.star_rep DESC LIMIT 15",
        (ctx.chat_id,),
    )
    await _top(ctx, "Звёзды чата", rows, lambda r: _line(ctx, r["user_id"], r["star_rep"]))


@router.cmd("все звёзды", key="вызов рейтинга")
async def all_stars(ctx: Ctx):
    rows = await ctx.db.all("SELECT user_id, star_rep FROM users WHERE star_rep>0 ORDER BY star_rep DESC LIMIT 15")
    await _top(ctx, "Звёзды Вселенной", rows, lambda r: _line_global(ctx, r["user_id"], r["star_rep"]))


async def _line_global(ctx: Ctx, user_id: int, value: int) -> str:
    return f"{await ctx.app.mention_of(user_id)} — {short_number(value)}"


@router.cmd("золотой рейтинг", key="вызов рейтинга")
async def gold_rating(ctx: Ctx):
    rows = await ctx.db.all("SELECT user_id, gold FROM users WHERE bag_open=1 AND gold>0 ORDER BY gold DESC LIMIT 15")
    await _top(ctx, "Золотой рейтинг", rows, lambda r: _line_global(ctx, r["user_id"], r["gold"]))


@router.cmd("топ шахтеры", "топ шахтёры", key="топ шахтеры")
async def miners(ctx: Ctx):
    rows = await ctx.db.all("SELECT user_id, coins FROM users WHERE bag_open=1 AND coins>0 ORDER BY coins DESC LIMIT 15")
    await _top(ctx, "Топ шахтёров", rows, lambda r: _line_global(ctx, r["user_id"], r["coins"]))


@router.cmd("сбросить рейтинг", "обнулить рейтинг", key="сброс рейтинга", rank=4, need_prefix=True, scope="group")
async def reset_rating(ctx: Ctx):
    await ctx.db.execute("UPDATE chat_members SET plus=0 WHERE chat_id=?", (ctx.chat_id,))
    await ctx.done("Репутация всех участников обнулена.")


# награды
async def _max_degree(ctx: Ctx) -> int:
    rank_limit = AWARD_RANK_LIMIT[min(await ctx.rank(), 5)]
    giver = await ctx.db.scalar("SELECT max_degree FROM award_givers WHERE chat_id=? AND user_id=?", (ctx.chat_id, ctx.user.id), 0)
    return max(rank_limit, giver)


def _award_line(row) -> str:
    until = f" · до {fmt_date(row['expires_at'])}" if row["expires_at"] else ""
    return f"{MEDALS[row['degree'] - 1]} <b>{row['degree']}</b> · {esc(row['text'])}{until}"


@router.cmd("наградить", key="наградить", scope="group")
async def give_award(ctx: Ctx):
    tokens = ctx.tokens
    degree = 1
    if tokens and tokens[0].isdigit() and len(tokens[0]) == 1:
        degree, tokens = int(tokens[0]), tokens[1:]
    if not 1 <= degree <= 8:
        raise ctx.fail("Степень награды — от 1 до 8.")
    person, rest = await targets.need(ctx, tokens)
    await guard(ctx, person, allow_self=False)
    limit = await _max_degree(ctx)
    if degree > limit:
        raise ctx.fail(f"Вам доступны награды до {limit} степени." if limit else "У вас нет права награждать.")
    expires = None
    words = [w.lower() for w in rest]
    if words[:2] == ["удалить", "через"]:
        seconds, used = parse_period(rest[2:], None)
        if used == 0 or seconds is None:
            raise ctx.fail("Формат срока: «Наградить 3 удалить через 7 дней @ник».")
        expires = now() + seconds
    description = ctx.extra.strip()
    if not description:
        raise ctx.fail("Описание обязательно: напишите его на следующей строке.")
    await ctx.db.execute(
        "INSERT INTO awards(chat_id, user_id, by_id, degree, text, created_at, expires_at) VALUES(?,?,?,?,?,?,?)",
        (ctx.chat_id, person.id, ctx.user.id, degree, description[:200], now(), expires),
    )
    tail = f" Снимется через {human_period(expires - now())}." if expires else ""
    await ctx.reply(f"{MEDALS[degree - 1]} {await ctx.display(person.id)} награждён(а): {esc(description[:200])}.{tail}")


@router.cmd("+награждающий", key="управление наградами", rank=4, scope="group")
async def add_giver(ctx: Ctx):
    tokens = ctx.tokens
    degree = int(tokens[0]) if tokens and tokens[0].isdigit() else 0
    if not 1 <= degree <= 8:
        raise ctx.fail("Формат: «+Награждающий 5 @ник» (степень от 1 до 8).")
    person, _ = await targets.need(ctx, tokens[1:])
    count = await ctx.db.scalar("SELECT COUNT(*) FROM award_givers WHERE chat_id=?", (ctx.chat_id,), 0)
    exists = await ctx.db.one("SELECT 1 FROM award_givers WHERE chat_id=? AND user_id=?", (ctx.chat_id, person.id))
    if count >= GIVERS_MAX and not exists:
        raise ctx.fail(f"Награждающих не больше {GIVERS_MAX}.")
    await ctx.db.execute(
        "INSERT OR REPLACE INTO award_givers(chat_id, user_id, max_degree) VALUES(?,?,?)", (ctx.chat_id, person.id, degree)
    )
    await ctx.done(f"{await ctx.display(person.id)} может награждать до {degree} степени.")


@router.cmd("-награждающий", key="управление наградами", rank=4, scope="group")
async def drop_giver(ctx: Ctx):
    person, _ = await targets.need(ctx)
    await ctx.db.execute("DELETE FROM award_givers WHERE chat_id=? AND user_id=?", (ctx.chat_id, person.id))
    await ctx.done("Право награждать снято.")


@router.cmd("кто награждающий", key="управление наградами", scope="group")
async def givers(ctx: Ctx):
    rows = await ctx.db.all("SELECT user_id, max_degree FROM award_givers WHERE chat_id=?", (ctx.chat_id,))
    lines = [f"{e('dot')}{await ctx.display(r['user_id'])} — до {r['max_degree']} степени" for r in rows]
    await ctx.reply(f"{e('medal')} <b>Награждающие</b>\n\n" + ("\n".join(lines) or "Список пуст."))


async def _awards_of(ctx: Ctx, person: targets.Person) -> None:
    rows = await ctx.db.all(
        "SELECT * FROM awards WHERE chat_id=? AND user_id=? AND (expires_at IS NULL OR expires_at>?) ORDER BY id",
        (ctx.chat_id, person.id, now()),
    )
    lines = [f"<code>{r['id']}</code> {_award_line(r)}" for r in rows]
    await ctx.reply(f"{e('medal')} <b>Награды</b> · {await ctx.display(person.id)}\n\n" + ("\n".join(lines) or "Наград пока нет."))


@router.cmd("награды", key="вызов наград", scope="group")
async def awards_of(ctx: Ctx):
    person, _ = await targets.need(ctx)
    await _awards_of(ctx, person)


@router.cmd("мои награды", key="вызов наград", scope="group")
async def my_awards(ctx: Ctx):
    await _awards_of(ctx, targets.Person(ctx.user.id, ctx.user.full_name))


@router.cmd("снять все награды", key="снятие наград", rank=3, scope="group")
async def drop_all_awards(ctx: Ctx):
    person, _ = await targets.need(ctx)
    count = await ctx.db.count("DELETE FROM awards WHERE chat_id=? AND user_id=?", (ctx.chat_id, person.id))
    await ctx.done(f"Снято наград: {count}.")


@router.cmd("снять награды от", key="снятие наград", rank=3, scope="group")
async def drop_awards_by(ctx: Ctx):
    person, _ = await targets.need(ctx)
    count = await ctx.db.count("DELETE FROM awards WHERE chat_id=? AND by_id=?", (ctx.chat_id, person.id))
    await ctx.done(f"Снято наград, выданных {await ctx.display(person.id)}: {count}.")


@router.cmd("снять награду", "-награда", key="снятие наград", rank=3, scope="group")
async def drop_award(ctx: Ctx):
    if not ctx.tokens or not ctx.tokens[0].isdigit():
        raise ctx.fail("Формат: «Снять награду {номер} {ссылка}».")
    person, _ = await targets.need(ctx, ctx.tokens[1:])
    count = await ctx.db.count("DELETE FROM awards WHERE id=? AND chat_id=? AND user_id=?", (int(ctx.tokens[0]), ctx.chat_id, person.id))
    if not count:
        raise ctx.fail("У пользователя нет награды с таким номером.")
    await ctx.done("Награда снята.")
