"""Ранги модераторов: назначение, снятие, передача, завещание, состав."""

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from ..core import ranks, targets
from ..core.context import Ctx
from ..core.db import now
from ..core.router import Router
from ..core.track import refresh_chat
from ..core.util import esc, fmt_dt, mention
from ..emoji import char, e
from .antispam import scam_note
from .common import ensure_member, guard, member

router = Router("модерация", "Модерация", "ранги")

MOD_LIMIT = 50
MOD_LIMIT_PREMIUM = 500
ONLINE_WINDOW = 600


async def is_premium_chat(ctx: Ctx) -> bool:
    return (await ctx.db.scalar("SELECT premium_until FROM chats WHERE chat_id=?", (ctx.chat_id,), 0)) > now()


async def set_rank(ctx: Ctx, user_id: int, new_rank: int) -> None:
    await ensure_member(ctx, user_id)
    old = (await member(ctx, user_id))["rank"]
    await ctx.db.execute(
        "UPDATE chat_members SET rank=?, rank_by=?, rank_at=? WHERE chat_id=? AND user_id=?",
        (new_rank, ctx.user.id, now(), ctx.chat_id, user_id),
    )
    await ctx.db.execute(
        "INSERT INTO rank_log(chat_id, user_id, by_id, old_rank, new_rank, at) VALUES(?,?,?,?,?,?)",
        (ctx.chat_id, user_id, ctx.user.id, old, new_rank, now()),
    )


async def assign(ctx: Ctx, person: targets.Person, new_rank: int) -> None:
    actor = await ctx.rank()
    if not 0 <= new_rank <= 5:
        raise ctx.fail("Ранг должен быть от 0 до 5.")
    if person.id == ctx.app.bot_id or person.is_bot:
        raise ctx.fail("Ботам ранги не выдаются.")
    row = await member(ctx, person.id)
    current = row["rank"] if row else 0
    if actor < 5 and (new_rank >= actor or current >= actor):
        raise ctx.fail("Можно назначать только ранг ниже своего и только тем, кто ниже вас.")
    if new_rank > 0 and current == 0:
        limit = MOD_LIMIT_PREMIUM if await is_premium_chat(ctx) else MOD_LIMIT
        total = await ctx.db.scalar("SELECT COUNT(*) FROM chat_members WHERE chat_id=? AND rank>0", (ctx.chat_id,), 0)
        if total >= limit:
            raise ctx.fail(f"Достигнут лимит состава модерации: {limit}. Premium-чат расширяет его до {MOD_LIMIT_PREMIUM}.")
    await set_rank(ctx, person.id, new_rank)
    who = await ctx.display(person.id)
    if new_rank == 0:
        await ctx.reply(f"{e('mod')} {who} больше не в составе модерации.")
        return
    name = await ranks.rank_name(ctx.db, ctx.chat_id, new_rank, "и")
    await ctx.reply(f"{e('mod')} {who} теперь {esc(name)} (ранг {new_rank}).{await scam_note(ctx, person.id)}")


@router.cmd("+модер", "+админ", "модер", key="повысить", rank=2)
async def set_moderator(ctx: Ctx):
    person, rest = await targets.need(ctx)
    if rest and rest[0].isdigit():
        new_rank = int(rest[0])
    elif ctx.phrase == "модер":
        new_rank = max(ctx.bangs, 1)
    else:
        new_rank = 1
    await assign(ctx, person, new_rank)


@router.cmd("повысить", key="повысить", rank=2)
async def promote(ctx: Ctx):
    person, rest = await targets.need(ctx)
    row = await member(ctx, person.id)
    current = row["rank"] if row else 0
    new_rank = int(rest[0]) if rest and rest[0].isdigit() else current + 1
    await assign(ctx, person, new_rank)


@router.cmd("понизить", key="повысить", rank=2)
async def demote(ctx: Ctx):
    person, _ = await targets.need(ctx)
    row = await member(ctx, person.id)
    current = row["rank"] if row else 0
    if current == 0:
        raise ctx.fail("У пользователя и так нет ранга.")
    await assign(ctx, person, current - 1)


@router.cmd("снять", "разжаловать", key="повысить", rank=2)
async def remove_rank(ctx: Ctx):
    person, _ = await targets.need(ctx)
    await assign(ctx, person, 0)


@router.cmd("снять вышедших", key="повысить", rank=3)
async def remove_left(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT user_id FROM chat_members WHERE chat_id=? AND rank>0 AND in_chat=0 AND rank<?",
        (ctx.chat_id, max(await ctx.rank(), 1) + (1 if await ctx.rank() == 5 else 0)),
    )
    for row in rows:
        await set_rank(ctx, row["user_id"], 0)
    await ctx.done(f"Снят статус с вышедших модераторов: {len(rows)}.")


@router.cmd("снять всех", "разжаловать всех", key="снять всех", rank=5, need_prefix=True)
async def remove_everyone(ctx: Ctx):
    rows = await ctx.db.all("SELECT user_id FROM chat_members WHERE chat_id=? AND rank>0", (ctx.chat_id,))
    for row in rows:
        await set_rank(ctx, row["user_id"], 0)
    await ctx.done(f"Модерация сброшена, снято рангов: {len(rows)}. Создатель вернёт права командой «Восстановить создателя».")


@router.cmd("снимаю полномочия", "ухожу в отставку", "разжаловать меня", key="снимаю полномочия", need_prefix=True)
async def resign(ctx: Ctx):
    if await ctx.rank() == 0:
        raise ctx.fail("У вас и так нет ранга.")
    await set_rank(ctx, ctx.user.id, 0)
    await ctx.done("Вы сложили полномочия.")


@router.cmd(
    "восстановить создателя",
    "восстановить владельца",
    "восстановить права",
    "хозяин вернулся",
    "хв",
    key="восстановить создателя",
    need_prefix=False,
)
async def restore_creator(ctx: Ctx):
    await refresh_chat(ctx.app, ctx.chat_id)
    creator = await ctx.db.scalar("SELECT creator_id FROM chats WHERE chat_id=?", (ctx.chat_id,))
    heir = await ctx.db.get(ctx.chat_id, "creator_pending")
    if ctx.user.id not in (creator, heir) and not ctx.is_owner:
        raise ctx.fail("Восстановить права может только создатель чата.")
    await set_rank(ctx, ctx.user.id, 5)
    await ctx.db.drop(ctx.chat_id, "creator_pending")
    await ctx.done("Права создателя восстановлены.")


@router.cmd("передать создателя", key="передать создателя", rank=5, need_prefix=True)
async def transfer_creator(ctx: Ctx):
    person, _ = await targets.need(ctx)
    await guard(ctx, person)
    await ctx.db.put(ctx.chat_id, "creator_pending", person.id)
    await set_rank(ctx, ctx.user.id, 0)
    await ctx.reply(
        f"{e('crown')} Права создателя переданы: {await ctx.display(person.id)} должен написать «Восстановить создателя».\n"
        f"{e('warn')} Не забудьте передать владение чатом и в самом Telegram. Вернуть права самостоятельно не получится."
    )


@router.cmd("+завещание", "+наследство", key="завещание", scope="any")
async def will_set(ctx: Ctx):
    person, _ = await targets.need(ctx)
    if person.id == ctx.user.id or person.is_bot:
        raise ctx.fail("Нужен другой живой пользователь.")
    await ctx.db.execute("UPDATE users SET will_to=? WHERE user_id=?", (person.id, ctx.user.id))
    await ctx.done(f"Завещание оставлено на {mention(person.id, person.name)}.")


@router.cmd("моё завещание", "мое завещание", key="завещание", scope="any")
async def will_show(ctx: Ctx):
    to = await ctx.db.scalar("SELECT will_to FROM users WHERE user_id=?", (ctx.user.id,))
    if not to:
        await ctx.reply(f"{e('note')} Завещания нет. Оставить: «+Завещание @пользователь».")
        return
    await ctx.reply(f"{e('note')} Ваше завещание оформлено на {await ctx.app.mention_of(to)}.")


@router.cmd("-завещание", "-наследство", key="завещание", scope="any")
async def will_drop(ctx: Ctx):
    await ctx.db.execute("UPDATE users SET will_to=NULL WHERE user_id=?", (ctx.user.id,))
    await ctx.done("Завещание аннулировано.")


@router.cmd("вступить в наследство", key="завещание", scope="any")
async def will_claim(ctx: Ctx):
    person, _ = await targets.need(ctx)
    to = await ctx.db.scalar("SELECT will_to FROM users WHERE user_id=?", (person.id,))
    if to != ctx.user.id:
        raise ctx.fail("Этот пользователь не оставлял на вас завещание.")
    if not ctx.cfg.owner_ids:
        raise ctx.fail("В боте не назначены владельцы, подтвердить наследство некому.")
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Подтвердить", callback_data=f"will|ok|{person.id}|{ctx.user.id}"),
                InlineKeyboardButton(text="Отклонить", callback_data=f"will|no|{person.id}|{ctx.user.id}"),
            ]
        ]
    )
    for owner in ctx.cfg.owner_ids:
        try:
            await ctx.bot.send_message(
                owner,
                f"{e('note')} Заявка на наследство: {mention(ctx.user.id, ctx.user.full_name)} "
                f"просит права от {mention(person.id, person.name)}.",
                reply_markup=markup,
            )
        except Exception:
            continue
    await ctx.done("Заявка отправлена владельцам бота. Они подтвердят права после проверки.")


async def will_callback(app, query) -> bool:
    data = (query.data or "").split("|")
    if data[0] != "will" or len(data) != 4:
        return False
    if query.from_user.id not in app.cfg.owner_ids:
        await query.answer("Только для владельцев бота", show_alert=True)
        return True
    _, verdict, testator, heir = data
    testator, heir = int(testator), int(heir)
    if verdict == "ok":
        rows = await app.db.all("SELECT chat_id FROM chats WHERE creator_id=?", (testator,))
        for row in rows:
            await app.db.execute(
                "INSERT OR IGNORE INTO chat_members(chat_id, user_id, first_seen) VALUES(?,?,?)", (row["chat_id"], heir, now())
            )
            await app.db.execute("UPDATE chat_members SET rank=5 WHERE chat_id=? AND user_id=?", (row["chat_id"], heir))
            await app.db.put(row["chat_id"], "creator_pending", heir)
        await app.db.execute(
            "UPDATE users SET candy=candy+(SELECT candy FROM users WHERE user_id=?1), "
            "coins=coins+(SELECT coins FROM users WHERE user_id=?1), gold=gold+(SELECT gold FROM users WHERE user_id=?1) "
            "WHERE user_id=?2",
            (testator, heir),
        )
        await app.db.execute("UPDATE users SET candy=0, coins=0, gold=0, will_to=NULL WHERE user_id=?", (testator,))
        text = "Наследство подтверждено."
        await app.bot.send_message(
            heir,
            f"{e('ok')} Наследство подтверждено: вы получили права и содержимое мешка. В каждом чате напишите «Восстановить создателя».",
        )
    else:
        text = "Заявка отклонена."
    await query.message.edit_text(f"{e('note')} {text}")
    await query.answer()
    return True


@router.cmd(
    "кто админ", "а судьи кто", "кто здесь власть", "!staff", "staff", "управляющие", "админы", key="кто админ", rank=0, scope="chat"
)
async def who_is_admin(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT m.user_id, m.rank, m.in_chat, m.last_msg_at, u.first_name, u.last_name, u.online_mode "
        "FROM chat_members m JOIN users u ON u.user_id=m.user_id WHERE m.chat_id=? AND m.rank>0 "
        "ORDER BY m.rank DESC, m.in_chat DESC, u.first_name",
        (ctx.chat_id,),
    )
    if not rows:
        await ctx.reply(f"{e('mod')} В чате пока нет модераторов.")
        return
    table = await ranks.names(ctx.db, ctx.chat_id)
    icon = await ranks.moderator_icon(ctx.db, ctx.chat_id)
    lines = [f"{icon} <b>Состав модерации</b>"]
    current = None
    for row in rows:
        if row["rank"] != current:
            current = row["rank"]
            lines.append(f"\n<b>{esc(table[current]['и'].capitalize())}</b> · ранг {current}")
        if not row["in_chat"]:
            mark = e("left")
        elif row["online_mode"] != "выкл" and now() - row["last_msg_at"] < ONLINE_WINDOW:
            mark = e("online")
        else:
            mark = e("offline")
        name = f"{row['first_name']} {row['last_name']}".strip() or str(row["user_id"])
        lines.append(f"{mark} {mention(row['user_id'], name)}")
    lines.append(f"\n{e('online')} онлайн · {e('offline')} оффлайн · {e('left')} не в чате")
    await ctx.reply("\n".join(lines))


@router.cmd("кто назначил", "роль", key="кто добавил", rank=0, scope="chat")
async def who_appointed(ctx: Ctx):
    person, _ = await targets.need(ctx)
    row = await member(ctx, person.id)
    if not row or not row["rank"]:
        raise ctx.fail("У пользователя нет ранга.")
    by = row["rank_by"]
    if by == ctx.app.bot_id or by is None:
        by_text = "автоматически (создатель чата)"
    else:
        by_text = await ctx.app.mention_of(by)
    name = await ranks.rank_name(ctx.db, ctx.chat_id, row["rank"])
    await ctx.reply(f"{e('mod')} {mention(person.id, person.name)} — {esc(name)}, назначил(а): {by_text}\n{fmt_dt(row['rank_at'])}")


async def log_lines(ctx: Ctx, where: str, params: tuple) -> str:
    rows = await ctx.db.all(f"SELECT * FROM rank_log WHERE chat_id=? {where} ORDER BY id DESC LIMIT 15", (ctx.chat_id, *params))
    if not rows:
        return f"{e('list')} Записей нет."
    lines = [f"{e('list')} <b>Лог рангов</b>"]
    for r in rows:
        lines.append(
            f"{e('dot')}{fmt_dt(r['at'])} · {await ctx.app.mention_of(r['by_id'])} → "
            f"{await ctx.app.mention_of(r['user_id'])}: {r['old_rank']} → {r['new_rank']}"
        )
    return "\n".join(lines)


@router.cmd("модер лог", key="модер лог", rank=1, scope="chat")
async def rank_log(ctx: Ctx):
    await ctx.reply(await log_lines(ctx, "", ()))


@router.cmd("твой модер лог", key="модер лог", rank=1, scope="chat")
async def rank_log_user(ctx: Ctx):
    person, _ = await targets.need(ctx)
    await ctx.reply(await log_lines(ctx, "AND user_id=?", (person.id,)))


@router.cmd("мой модер лог", key="модер лог", rank=0, scope="chat")
async def rank_log_me(ctx: Ctx):
    await ctx.reply(await log_lines(ctx, "AND user_id=?", (ctx.user.id,)))


@router.cmd("модер лог от", key="модер лог", rank=1, scope="chat")
async def rank_log_by(ctx: Ctx):
    person, _ = await targets.need(ctx)
    await ctx.reply(await log_lines(ctx, "AND by_id=?", (person.id,)))


@router.cmd("созвать модеров", "позвать админов", "позвать модеров", "созвать админов", key="вызов админов", rank=0, scope="group")
async def call_moderators(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT m.user_id, u.first_name, u.last_name FROM chat_members m JOIN users u ON u.user_id=m.user_id "
        "WHERE m.chat_id=? AND m.rank>0 AND m.in_chat=1 AND u.online_mode!='выкл' "
        "ORDER BY m.last_msg_at DESC LIMIT 20",
        (ctx.chat_id,),
    )
    if not rows:
        await ctx.reply(f"{e('mod')} Некого звать: модераторы скрыли онлайн или их нет.")
        return
    names = " ".join(mention(r["user_id"], (f"{r['first_name']} {r['last_name']}").strip()) for r in rows)
    markup = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=f"{char('minus')} Удалить упоминания", callback_data="del|call")]]
    )
    await ctx.reply(f"{e('bell')} Модерация, вас зовут!\n{names}", markup)


async def delete_callback(app, query) -> bool:
    if query.data != "del|call" or query.message is None:
        return False
    chat_id = query.message.chat.id
    from ..core.context import rank_of

    if await rank_of(app, chat_id, query.from_user.id) < 1:
        await query.answer("Только для модераторов", show_alert=True)
        return True
    await query.message.delete()
    await query.answer("Удалено")
    return True
