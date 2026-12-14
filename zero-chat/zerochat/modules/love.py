"""Отношения (уровни, HP, действия) и браки."""

from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from ..core import pager, targets, wallet
from ..core.context import App, Ctx
from ..core.db import now
from ..core.router import Router
from ..core.util import bar, esc, fmt_date, human_period, msk, plural
from ..emoji import e, label
from .bonuses import pay
from .common import is_on

router = Router("отношения", "Отношения и браки", "браки", "отн")

PROPOSAL_TTL = 86400
RESTORE_RELATION = 30 * 86400
RESTORE_MARRIAGE = 3 * 86400
LEVEL_XP = (0, 50, 150, 300, 500, 800, 1200, 1800, 2600, 3600, 5000, 7000, 10000)
# имя -> (xp, откат в секундах, цена в коинах, эмодзи, текст)
ACTIONS = {
    "обнять": (5, 3600, 0, "🤗", "обнимает"),
    "поцеловать": (8, 3600, 0, "😘", "целует"),
    "позаботиться": (4, 1800, 0, "🫶", "заботится о"),
    "комплимент": (3, 1800, 0, "💬", "делает комплимент"),
    "свидание": (20, 43200, 0, "🍷", "зовёт на свидание"),
    "цветы": (15, 21600, 10, "💐", "дарит цветы"),
    "подарок": (30, 86400, 50, "🎁", "делает подарок"),
}
DIVORCE_MODES = {"выключить": "off", "один": "one", "оба": "both"}


# предложения
def _buttons(kind: str, sender: int, target: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=label("ok", "Согласиться"), callback_data=f"prop|{kind}|y|{sender}|{target}"),
                InlineKeyboardButton(text=label("no", "Отказаться"), callback_data=f"prop|{kind}|n|{sender}|{target}"),
            ]
        ]
    )


async def propose(ctx: Ctx, kind: str, person: targets.Person, text: str) -> None:
    await ctx.db.execute(
        "INSERT OR REPLACE INTO proposals(kind, chat_id, from_id, to_id, at) VALUES(?,?,?,?,?)",
        (kind, ctx.chat_id, ctx.user.id, person.id, now()),
    )
    await ctx.reply(text, _buttons(kind, ctx.user.id, person.id))


async def _pending(app: App, kind: str, chat_id: int, to_id: int, from_id: int | None = None):
    sql = "SELECT * FROM proposals WHERE kind=? AND chat_id=? AND to_id=? AND at>?"
    params: list = [kind, chat_id, to_id, now() - PROPOSAL_TTL]
    if from_id is not None:
        sql += " AND from_id=?"
        params.append(from_id)
    return await app.db.one(sql + " ORDER BY at DESC", params)


async def _answer(ctx: Ctx, kind: str, accept: bool) -> None:
    row = await _pending(ctx.app, kind, ctx.chat_id, ctx.user.id)
    if row is None:
        raise ctx.fail("Для вас нет активных предложений.")
    await ctx.db.execute(
        "DELETE FROM proposals WHERE kind=? AND chat_id=? AND from_id=? AND to_id=?", (kind, ctx.chat_id, row["from_id"], ctx.user.id)
    )
    if not accept:
        await ctx.reply(f"{e('no')} {await ctx.display(ctx.user.id)} отказывается.")
        return
    text = await (finalize_relation if kind == "rel" else finalize_marriage)(ctx.app, ctx.chat_id, row["from_id"], ctx.user.id)
    await ctx.reply(text)


async def love_callback(app: App, query: CallbackQuery) -> bool:
    data = query.data or ""
    if not data.startswith("prop|") or query.message is None:
        return False
    _, kind, answer, sender, target = data.split("|")
    if query.from_user.id != int(target):
        await query.answer("Это предложение не для вас.", show_alert=True)
        return True
    chat_id = query.message.chat.id
    gone = await app.db.count(
        "DELETE FROM proposals WHERE kind=? AND chat_id=? AND from_id=? AND to_id=? AND at>?",
        (kind, chat_id, int(sender), int(target), now() - PROPOSAL_TTL),
    )
    if not gone:
        await query.answer("Предложение устарело.", show_alert=True)
        return True
    if answer == "y":
        text = await (finalize_relation if kind == "rel" else finalize_marriage)(app, chat_id, int(sender), int(target))
    else:
        text = f"{e('no')} {await app.display(chat_id, int(target))} отказывается."
    await query.message.edit_text(text, reply_markup=None)
    await query.answer()
    if await app.db.get(chat_id, "inline_notes", False):
        verdict = "согласился(ась)" if answer == "y" else "отказался(ась)"
        await app.bot.send_message(chat_id, f"{e('info')} {await app.display(chat_id, int(target))} {verdict}.")
    return True


# отношения
def level_of(xp: int) -> int:
    return max(i for i, need in enumerate(LEVEL_XP, 1) if xp >= need)


def max_hp(level: int) -> int:
    return 100 * level


async def _relation(app: App, chat_id: int, a: int, b: int, active: int | None = None):
    sql = "SELECT * FROM relations WHERE chat_id=? AND ((a_id=? AND b_id=?) OR (a_id=? AND b_id=?))"
    params: list = [chat_id, a, b, b, a]
    if active is not None:
        sql += " AND active=?"
        params.append(active)
    return await app.db.one(sql + " ORDER BY id DESC", params)


async def _log(app: App, relation_id: int, actor: int, action: str) -> None:
    await app.db.execute("INSERT INTO relation_log(relation_id, actor_id, action, at) VALUES(?,?,?,?)", (relation_id, actor, action, now()))


async def finalize_relation(app: App, chat_id: int, a: int, b: int) -> str:
    active = await _relation(app, chat_id, a, b, 1)
    if active:
        return f"{e('info')} Эти отношения уже есть."
    old = await _relation(app, chat_id, a, b, 0)
    if old and old["ended_at"] and now() - old["ended_at"] <= RESTORE_RELATION:
        loss = 0.05 + 0.45 * min(1.0, (now() - old["ended_at"]) / RESTORE_RELATION)
        await app.db.execute(
            "UPDATE relations SET active=1, ended_at=NULL, hp=? WHERE id=?", (max(1, int(old["hp"] * (1 - loss))), old["id"])
        )
        await _log(app, old["id"], a, "восстановили отношения")
        return f"{e('heart')} Отношения восстановлены, но разлука стоила {int(loss * 100)}% крепости."
    rid = await app.db.execute("INSERT INTO relations(chat_id, a_id, b_id, created_at) VALUES(?,?,?,?)", (chat_id, a, b, now()))
    await _log(app, rid, a, "начали отношения")
    return f"{e('heart')} {await app.display(chat_id, a)} и {await app.display(chat_id, b)} теперь вместе!"


def _check_pair(ctx: Ctx, person: targets.Person) -> None:
    if person.id in (ctx.user.id, ctx.app.bot_id) or person.is_bot:
        raise ctx.fail("Выберите другого участника.")


@router.cmd("+отн", key="отн/-отн", scope="group")
async def relation_start(ctx: Ctx):
    person, _ = await targets.need(ctx)
    _check_pair(ctx, person)
    if await _relation(ctx.app, ctx.chat_id, ctx.user.id, person.id, 1):
        raise ctx.fail("Вы уже вместе.")
    await propose(ctx, "rel", person, f"{e('heart')} {await ctx.display(ctx.user.id)} предлагает отношения {await ctx.display(person.id)}!")


@router.cmd("отн да", key="отн", scope="group")
async def relation_yes(ctx: Ctx):
    await _answer(ctx, "rel", True)


@router.cmd("отн нет", key="отн", scope="group")
async def relation_no(ctx: Ctx):
    await _answer(ctx, "rel", False)


async def _partner(ctx: Ctx, tokens: list[str], *, active: bool = True):
    """Находит отношения по ссылке, а без ссылки — основные или единственные."""
    person, _ = await targets.take(ctx, tokens, required=False)
    if person:
        row = await _relation(ctx.app, ctx.chat_id, ctx.user.id, person.id, 1 if active else None)
        if row is None:
            raise ctx.fail("У вас нет отношений с этим участником.")
        return row
    rows = await ctx.db.all(
        "SELECT * FROM relations WHERE chat_id=? AND active=1 AND (a_id=? OR b_id=?)", (ctx.chat_id, ctx.user.id, ctx.user.id)
    )
    if not rows:
        raise ctx.fail("У вас нет отношений в этом чате.")
    main = [r for r in rows if (r["main_a"] and r["a_id"] == ctx.user.id) or (r["main_b"] and r["b_id"] == ctx.user.id)]
    if main:
        return main[0]
    if len(rows) > 1:
        raise ctx.fail("Отношений несколько: укажите партнёра или выберите основные: «Отн основа {ссылка}».")
    return rows[0]


def _other(row, user_id: int) -> int:
    return row["b_id"] if row["a_id"] == user_id else row["a_id"]


@router.cmd("-отн", "отн разорвать", "отн расстаться", key="отн/-отн", scope="group")
async def relation_end(ctx: Ctx):
    person, _ = await targets.take(ctx, ctx.tokens, required=False)
    if person and await ctx.db.count(
        "DELETE FROM proposals WHERE kind='rel' AND chat_id=? AND from_id=? AND to_id=?", (ctx.chat_id, ctx.user.id, person.id)
    ):
        await ctx.done("Заявка отозвана.")
        return
    row = await _partner(ctx, ctx.tokens)
    await ctx.db.execute("UPDATE relations SET active=0, ended_at=? WHERE id=?", (now(), row["id"]))
    await _log(ctx.app, row["id"], ctx.user.id, "расстались")
    await ctx.reply(
        f"{e('broken')} Отношения {await ctx.display(row['a_id'])} и {await ctx.display(row['b_id'])} закончились. Восстановить можно в течение 30 дней."
    )


@router.cmd("отн основа", key="отн", scope="group")
async def relation_main(ctx: Ctx):
    row = await _partner(ctx, ctx.tokens)
    column = "main_a" if row["a_id"] == ctx.user.id else "main_b"
    await ctx.db.execute(
        "UPDATE relations SET main_a=CASE WHEN a_id=? THEN 0 ELSE main_a END, main_b=CASE WHEN b_id=? THEN 0 ELSE main_b END WHERE chat_id=?",
        (ctx.user.id, ctx.user.id, ctx.chat_id),
    )
    await ctx.db.execute(f"UPDATE relations SET {column}=1 WHERE id=?", (row["id"],))
    await ctx.done("Эти отношения теперь основные.")


@router.cmd("статус отн", "отн статус", "статус отношений", "отношения статус", key="отн", scope="group")
async def relation_status(ctx: Ctx):
    row = await _partner(ctx, ctx.tokens, active=False)
    level = level_of(row["xp"])
    nxt = LEVEL_XP[level] if level < len(LEVEL_XP) else None
    lines = [
        f"{e('heart')} <b>{await ctx.display(row['a_id'])} + {await ctx.display(row['b_id'])}</b>",
        f"{e('chart')} Уровень {level}" + (f" · до следующего {nxt - row['xp']} оп." if nxt else " · максимум"),
        f"{e('shield')} HP: {row['hp']}/{max_hp(level)} {bar(row['hp'], max_hp(level))}",
        f"{e('calendar')} Вместе с {fmt_date(row['created_at'])}" + ("" if row["active"] else " · расстались"),
    ]
    await ctx.reply("\n".join(lines))


@router.cmd("история отн", "история отношений", key="отн", scope="group")
async def relation_history(ctx: Ctx):
    row = await _partner(ctx, ctx.tokens, active=False)
    rows = await ctx.db.all("SELECT * FROM relation_log WHERE relation_id=? ORDER BY at DESC LIMIT 15", (row["id"],))
    lines = [f"<code>{msk(r['at']):%d.%m %H:%M}</code> {await ctx.display(r['actor_id'])}: {esc(r['action'])}" for r in rows]
    await ctx.reply(f"{e('list')} <b>История</b>\n\n" + "\n".join(lines))


@router.cmd("мои отношения", "мои отн", key="отн", scope="group")
async def my_relations(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT * FROM relations WHERE chat_id=? AND active=1 AND (a_id=? OR b_id=?)", (ctx.chat_id, ctx.user.id, ctx.user.id)
    )
    lines = [f"{e('heart')} {await ctx.display(_other(r, ctx.user.id))} · уровень {level_of(r['xp'])} · HP {r['hp']}" for r in rows]
    await ctx.reply(f"{e('heart')} <b>Ваши отношения</b>\n\n" + ("\n".join(lines) or "Пока нет."))


@router.cmd("отны", key="вызов списка отношений", scope="group")
async def relations_list(ctx: Ctx):
    page, _ = pager.parse_page(ctx.tokens)
    rows = await ctx.db.all(
        "SELECT * FROM relations WHERE chat_id=? AND active=1 AND (main_a=1 OR main_b=1 OR "
        "NOT EXISTS (SELECT 1 FROM relations r2 WHERE r2.chat_id=relations.chat_id AND r2.active=1 AND r2.id!=relations.id "
        "AND (r2.a_id=relations.a_id OR r2.b_id=relations.a_id))) ORDER BY xp DESC",
        (ctx.chat_id,),
    )
    part, page, pages = pager.slice_page(rows, page)
    lines = [f"{e('heart')} {await ctx.display(r['a_id'])} + {await ctx.display(r['b_id'])} · ур. {level_of(r['xp'])}" for r in part]
    await ctx.reply(f"{e('heart')} <b>Отношения чата</b>\n\n" + ("\n".join(lines) or "Пока никого."), pager.keyboard("отны", page, pages))


@router.cmd("топ отнов", key="вызов списка отношений")
async def relations_top(ctx: Ctx):
    rows = await ctx.db.all("SELECT * FROM relations WHERE active=1 ORDER BY xp DESC LIMIT 15")
    lines = [
        f"{i}. {await ctx.app.mention_of(r['a_id'])} + {await ctx.app.mention_of(r['b_id'])} · ур. {level_of(r['xp'])} ({r['xp']} оп.)"
        for i, r in enumerate(rows, 1)
    ]
    await ctx.reply(f"{e('trophy')} <b>Топ отношений</b>\n\n" + ("\n".join(lines) or "Пока пусто."))


@router.cmd("отн стата", key="отн", scope="group")
async def relation_stats(ctx: Ctx):
    row = await _partner(ctx, ctx.tokens, active=False)
    rows = await ctx.db.all("SELECT actor_id, COUNT(*) AS n FROM relation_log WHERE relation_id=? GROUP BY actor_id", (row["id"],))
    lines = [f"{await ctx.display(r['actor_id'])}: {r['n']} {plural(r['n'], 'действие', 'действия', 'действий')}" for r in rows]
    await ctx.reply(f"{e('stat')} <b>Статистика пары</b>\n\n" + "\n".join(lines))


@router.cmd("отн подарки", key="отн", scope="group")
async def relation_gifts(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT l.*, r.a_id, r.b_id FROM relation_log l JOIN relations r ON r.id=l.relation_id "
        "WHERE r.chat_id=? AND (r.a_id=? OR r.b_id=?) AND l.action LIKE 'подарок%' ORDER BY l.at DESC LIMIT 15",
        (ctx.chat_id, ctx.user.id, ctx.user.id),
    )
    lines = [f"{e('gift')} {await ctx.display(r['actor_id'])} · {fmt_date(r['at'])}" for r in rows]
    await ctx.reply(f"{e('gift')} <b>Подарки</b>\n\n" + ("\n".join(lines) or "Подарков пока не было."))


async def _cooldown(ctx: Ctx, relation_id: int, name: str, seconds: int) -> int:
    last = await ctx.db.scalar(
        "SELECT MAX(at) FROM relation_log WHERE relation_id=? AND actor_id=? AND action=?", (relation_id, ctx.user.id, name), 0
    )
    return max(0, last + seconds - now())


@router.cmd("отн действия", key="отн", scope="group")
async def relation_actions(ctx: Ctx):
    row = await _partner(ctx, ctx.tokens)
    lines = []
    for name, (xp, cooldown, cost, emoji, _) in ACTIONS.items():
        wait = await _cooldown(ctx, row["id"], name, cooldown)
        mark = "🕔" if wait else ("☢️" if cost else "✅")
        tail = f" · откат {human_period(max(60, wait // 60 * 60))}" if wait else (f" · {cost} коинов" if cost else "")
        lines.append(f"{mark} <b>отн {name}</b> {emoji} +{xp} оп.{tail}")
    await ctx.reply(f"{e('list')} <b>Действия</b>\n\n" + "\n".join(lines))


def _register_action(name: str) -> None:
    xp, cooldown, cost, emoji, text = ACTIONS[name]

    async def handler(ctx: Ctx):
        row = await _partner(ctx, ctx.tokens)
        wait = await _cooldown(ctx, row["id"], name, cooldown)
        if wait:
            raise ctx.fail(f"Откат: ещё {human_period(max(60, wait // 60 * 60))}.")
        if cost and not await wallet.change(ctx.db, ctx.user.id, "coins", -cost, f"отношения: {name}"):
            raise ctx.fail(f"Нужно {cost} коинов.")
        level_before = level_of(row["xp"])
        new_xp = row["xp"] + xp
        level = level_of(new_xp)
        hp = min(max_hp(level), row["hp"] + xp)
        await ctx.db.execute("UPDATE relations SET xp=?, hp=? WHERE id=?", (new_xp, hp, row["id"]))
        await _log(ctx.app, row["id"], ctx.user.id, f"подарок: {name}" if name in ("цветы", "подарок") else name)
        partner = _other(row, ctx.user.id)
        up = f"\n{e('up')} Уровень отношений: {level}!" if level > level_before else ""
        await ctx.reply(f"{emoji} {await ctx.display(ctx.user.id)} {text} {await ctx.display(partner)} (+{xp} оп.){up}")

    handler.__name__ = f"relation_{name}"
    router.cmd(f"отн {name}", key="отн", scope="group")(handler)


for _name in ACTIONS:
    _register_action(_name)


async def decay_hp(app: App) -> None:
    """Раз в час: HP падает по формуле 5 × уровень × (3 − присутствие каждого партнёра)."""
    rows = await app.db.all(
        "SELECT r.*, (SELECT in_chat FROM chat_members WHERE chat_id=r.chat_id AND user_id=r.a_id) AS a_in, "
        "(SELECT in_chat FROM chat_members WHERE chat_id=r.chat_id AND user_id=r.b_id) AS b_in FROM relations r WHERE r.active=1"
    )
    for r in rows:
        loss = 5 * level_of(r["xp"]) * (3 - int(bool(r["a_in"])) - int(bool(r["b_in"])))
        hp = r["hp"] - loss
        if hp <= 0:
            await app.db.execute("UPDATE relations SET active=0, hp=0, ended_at=? WHERE id=?", (now(), r["id"]))
            await _log(app, r["id"], r["a_id"], "отношения угасли")
        elif loss:
            await app.db.execute("UPDATE relations SET hp=? WHERE id=?", (hp, r["id"]))


# браки
async def _marriage_enabled(ctx: Ctx) -> None:
    if not await ctx.setting("marriages", True):
        raise ctx.fail("Раздел «Браки» в этом чате выключен.")


async def _active_marriage(app: App, chat_id: int, user_id: int):
    return await app.db.one("SELECT * FROM marriages WHERE chat_id=? AND active=1 AND (a_id=? OR b_id=?)", (chat_id, user_id, user_id))


def _duration(row) -> int:
    end = row["ended_at"] if not row["active"] and row["ended_at"] else now()
    return end - row["created_at"] + row["bonus_seconds"]


async def finalize_marriage(app: App, chat_id: int, a: int, b: int) -> str:
    if await _active_marriage(app, chat_id, a) or await _active_marriage(app, chat_id, b):
        return f"{e('no')} Один из участников уже состоит в браке."
    old = await app.db.one(
        "SELECT * FROM marriages WHERE chat_id=? AND active=0 AND ((a_id=? AND b_id=?) OR (a_id=? AND b_id=?)) ORDER BY id DESC",
        (chat_id, a, b, b, a),
    )
    if old and old["ended_at"] and now() - old["ended_at"] <= RESTORE_MARRIAGE:
        await app.db.execute(
            "UPDATE marriages SET active=1, created_at=created_at+?, ended_at=NULL WHERE id=?", (now() - old["ended_at"], old["id"])
        )
        return f"{e('ring')} Брак {await app.display(chat_id, a)} и {await app.display(chat_id, b)} восстановлен без потери срока!"
    await app.db.execute("INSERT INTO marriages(chat_id, a_id, b_id, created_at) VALUES(?,?,?,?)", (chat_id, a, b, now()))
    return f"{e('ring')} {await app.display(chat_id, a)} и {await app.display(chat_id, b)} теперь в браке! Совет да любовь."


async def _present(ctx: Ctx, user_id: int) -> bool:
    row = await ctx.db.one("SELECT in_chat FROM chat_members WHERE chat_id=? AND user_id=?", (ctx.chat_id, user_id))
    return bool(row and row["in_chat"])


@router.cmd("брак да", key="брак", scope="group")
async def marriage_yes(ctx: Ctx):
    await _marriage_enabled(ctx)
    await _answer(ctx, "marriage", True)


@router.cmd("брак нет", key="брак", scope="group")
async def marriage_no(ctx: Ctx):
    await _answer(ctx, "marriage", False)


@router.cmd("брак", key="брак", scope="group")
async def marry(ctx: Ctx):
    await _marriage_enabled(ctx)
    person, _ = await targets.need(ctx)
    _check_pair(ctx, person)
    if not await _present(ctx, person.id):
        raise ctx.fail("Для брака нужно присутствие обоих в чате.")
    if await _active_marriage(ctx.app, ctx.chat_id, ctx.user.id) or await _active_marriage(ctx.app, ctx.chat_id, person.id):
        raise ctx.fail("Один из вас уже состоит в браке.")
    await propose(
        ctx, "marriage", person, f"{e('ring')} {await ctx.display(ctx.user.id)} делает предложение {await ctx.display(person.id)}!"
    )


@router.cmd("!развод", "развод", key="брак", scope="group")
async def divorce(ctx: Ctx):
    await _marriage_enabled(ctx)
    row = await _active_marriage(ctx.app, ctx.chat_id, ctx.user.id)
    if row is None:
        raise ctx.fail("Вы не состоите в браке.")
    await ctx.db.execute("UPDATE marriages SET active=0, ended_at=? WHERE id=?", (now(), row["id"]))
    await ctx.reply(f"{e('broken')} Брак расторгнут. Восстановить его можно в течение трёх дней: «Брак {{ссылка}}».")


async def _two_people(ctx: Ctx):
    first, rest = await targets.take(ctx, ctx.tokens, required=False)
    second, _ = await targets.take(ctx, rest, required=False) if first else (None, rest)
    if first is None or second is None:
        raise ctx.fail("Укажите двух участников: «Поженить пару @a @b».")
    return first, second


@router.cmd("поженить пару", key="поженить пару", rank=3, scope="group")
async def marry_pair(ctx: Ctx):
    await _marriage_enabled(ctx)
    a, b = await _two_people(ctx)
    if a.id == b.id:
        raise ctx.fail("Нужны два разных человека.")
    await ctx.reply(await finalize_marriage(ctx.app, ctx.chat_id, a.id, b.id))


@router.cmd("развести пару", key="развести пару", rank=3, scope="group")
async def divorce_pair(ctx: Ctx):
    a, b = await _two_people(ctx)
    changed = await ctx.db.count(
        "UPDATE marriages SET active=0, ended_at=? WHERE chat_id=? AND active=1 AND ((a_id=? AND b_id=?) OR (a_id=? AND b_id=?))",
        (now(), ctx.chat_id, a.id, b.id, b.id, a.id),
    )
    if not changed:
        raise ctx.fail("Эти двое не состоят в браке.")
    await ctx.done("Брак расторгнут.")


async def _marriage_card(ctx: Ctx, user_id: int) -> None:
    row = await _active_marriage(ctx.app, ctx.chat_id, user_id)
    if row is None:
        raise ctx.fail("В браке не состоит.")
    seconds = _duration(row)
    started = row["created_at"] - row["bonus_seconds"]
    born = msk(row["created_at"])
    today = msk()
    anniversary = born.replace(year=today.year)
    if anniversary < today:
        anniversary = anniversary.replace(year=today.year + 1)
    await ctx.reply(
        f"{e('ring')} <b>{await ctx.display(row['a_id'])} + {await ctx.display(row['b_id'])}</b>\n"
        f"{e('calendar')} Зарегистрирован: {fmt_date(started)}\n"
        f"{e('wait')} Вместе: {human_period(seconds // 86400 * 86400 or 86400)}\n"
        f"{e('gift')} Годовщина: {anniversary:%d.%m.%Y}"
    )


@router.cmd("мой брак", key="брак", scope="group")
async def my_marriage(ctx: Ctx):
    await _marriage_card(ctx, ctx.user.id)


@router.cmd("твой брак", key="брак", scope="group")
async def your_marriage(ctx: Ctx):
    person, _ = await targets.need(ctx)
    await _marriage_card(ctx, person.id)


@router.cmd("браки", key="вызов списка браков", scope="group")
async def marriages_list(ctx: Ctx):
    page, _ = pager.parse_page(ctx.tokens)
    rows = await ctx.db.all("SELECT * FROM marriages WHERE chat_id=? AND active=1 ORDER BY created_at", (ctx.chat_id,))
    part, page, pages = pager.slice_page(rows, page)
    lines = [
        f"{e('ring')} {await ctx.display(r['a_id'])} + {await ctx.display(r['b_id'])} · {human_period(_duration(r) // 86400 * 86400 or 86400)}"
        for r in part
    ]
    await ctx.reply(f"{e('ring')} <b>Браки чата</b>\n\n" + ("\n".join(lines) or "Браков пока нет."), pager.keyboard("браки", page, pages))


@router.cmd("топ браков", key="вызов списка браков")
async def marriages_top(ctx: Ctx):
    page, _ = pager.parse_page(ctx.tokens)
    rows = await ctx.db.all("SELECT * FROM marriages WHERE active=1 AND rating=1")
    rows = sorted(rows, key=_duration, reverse=True)
    part, page, pages = pager.slice_page(rows, page)
    start = (page - 1) * pager.PER_PAGE
    lines = [
        f"{start + i}. {await ctx.app.mention_of(r['a_id'])} + {await ctx.app.mention_of(r['b_id'])} · {_duration(r) // 86400} дн."
        for i, r in enumerate(part, 1)
    ]
    await ctx.reply(f"{e('trophy')} <b>Топ браков</b>\n\n" + ("\n".join(lines) or "Пока пусто."), pager.keyboard("топ браков", page, pages))


@router.cmd("+брак рейтинг", "-брак рейтинг", key="брак", scope="group")
async def marriage_rating(ctx: Ctx):
    row = await _active_marriage(ctx.app, ctx.chat_id, ctx.user.id)
    if row is None:
        raise ctx.fail("Вы не состоите в браке.")
    await ctx.db.execute("UPDATE marriages SET rating=? WHERE id=?", (int(is_on(ctx)), row["id"]))
    await ctx.done("Пара в рейтинге." if is_on(ctx) else "Пара убрана из рейтинга.")


@router.cmd("брак цена продления", key="управление браками", scope="group")
async def extension_price(ctx: Ctx):
    if ctx.tokens and ctx.tokens[0].isdigit():
        await ctx.need_rank(4)
        await ctx.db.put(ctx.chat_id, "marriage_price", int(ctx.tokens[0]))
        await ctx.done(f"Цена продления: {wallet.fmt('candy', int(ctx.tokens[0]))} за сутки.")
        return
    price = await ctx.setting("marriage_price", 0)
    await ctx.reply(f"{e('ring')} Продление брака: " + (f"{wallet.fmt('candy', price)} за сутки." if price else "не включено."))


@router.cmd("брак продлить", "продлить брак", key="брак", scope="group")
async def extend(ctx: Ctx):
    await _marriage_enabled(ctx)
    if not ctx.tokens or not ctx.tokens[0].isdigit() or not 0 < int(ctx.tokens[0]) <= 3650:
        raise ctx.fail("Формат: «Брак продлить 30» (дней).")
    price = await ctx.setting("marriage_price", 0)
    if price <= 0:
        raise ctx.fail("Продление в этом чате не включено: цену ставит модератор.")
    row = await _active_marriage(ctx.app, ctx.chat_id, ctx.user.id)
    if row is None:
        raise ctx.fail("Вы не состоите в браке.")
    days = int(ctx.tokens[0])
    if not await pay(ctx.app, ctx.user.id, ctx.chat_id, days * price, "продление брака"):
        raise ctx.fail(f"Не хватает ирисок: нужно {days * price}.")
    await ctx.db.execute("UPDATE marriages SET bonus_seconds=bonus_seconds+? WHERE id=?", (days * 86400, row["id"]))
    await ctx.done(f"Срок брака увеличен на {days} дн.")


@router.cmd("!сброс браков", "сброс браков", key="управление браками", rank=4, need_prefix=True, scope="group")
async def reset_marriages(ctx: Ctx):
    count = await ctx.db.count("DELETE FROM marriages WHERE chat_id=?", (ctx.chat_id,))
    await ctx.done(f"Удалено браков: {count}.")


@router.cmd("развести вышедших", key="развести пару", rank=3, scope="group")
async def divorce_left(ctx: Ctx):
    count = await ctx.db.count(
        "UPDATE marriages SET active=0, ended_at=? WHERE chat_id=? AND active=1 AND "
        "(a_id IN (SELECT user_id FROM chat_members WHERE chat_id=? AND in_chat=0) OR "
        "b_id IN (SELECT user_id FROM chat_members WHERE chat_id=? AND in_chat=0))",
        (now(), ctx.chat_id, ctx.chat_id, ctx.chat_id),
    )
    await ctx.done(f"Расторгнуто браков: {count}.")


@router.cmd("брак режим развода", key="управление браками", rank=4, scope="group")
async def divorce_mode(ctx: Ctx):
    word = ctx.tokens[0].lower() if ctx.tokens else ""
    if word not in DIVORCE_MODES:
        raise ctx.fail("Режимы: выключить, один, оба.")
    await ctx.db.put(ctx.chat_id, "marriage_divorce", DIVORCE_MODES[word])
    await ctx.done(f"Режим авторазвода: {word}.")


@router.cmd("+браки", "-браки", key="управление браками", rank=4, scope="group")
async def marriages_toggle(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "marriages", is_on(ctx))
    await ctx.done("Раздел «Браки» включён." if is_on(ctx) else "Раздел «Браки» выключен.")


async def on_leave(app: App, chat_id: int, user_id: int) -> None:
    """Авторазвод при выходе супруга из чата — по режиму чата."""
    mode = await app.db.get(chat_id, "marriage_divorce", "off")
    row = await _active_marriage(app, chat_id, user_id)
    if mode == "off" or row is None:
        return
    partner = row["b_id"] if row["a_id"] == user_id else row["a_id"]
    if mode == "both":
        present = await app.db.scalar("SELECT in_chat FROM chat_members WHERE chat_id=? AND user_id=?", (chat_id, partner), 0)
        if present:
            return
    await app.db.execute("UPDATE marriages SET active=0, ended_at=? WHERE id=?", (now(), row["id"]))
