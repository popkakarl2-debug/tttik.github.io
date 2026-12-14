"""Анкета пользователя: профиль, ник, звание, девиз, гражданство, подписки, ачивки."""

import re

from ..core import pager, ranks, targets
from ..core.context import Ctx
from ..core.db import now
from ..core.router import Router
from ..core.util import ago, day_number, esc, fmt_date, full_name, mention, msk, plural, short_number, spark
from ..emoji import e
from .common import ensure_member, guard, member
from .ranks_mod import is_premium_chat

router = Router("анкета", "Анкета пользователя", "профиль")

GENDERS = {"м": "м", "муж": "м", "мужской": "м", "ж": "ж", "жен": "ж", "женский": "ж", "др": "др", "другой": "др"}
GENDER_TITLE = {"м": "мужской", "ж": "женский", "др": "другой"}
ONLINE_RECENT = 600


async def user_row(ctx: Ctx, user_id: int):
    row = await ctx.db.one("SELECT * FROM users WHERE user_id=?", (user_id,))
    if row is None:
        raise ctx.fail("Я не знаю этого пользователя.")
    return row


async def hourly_graph(ctx: Ctx, user_id: int) -> str:
    days = day_number()
    daily = await ctx.db.all("SELECT day, cnt FROM msg_daily WHERE chat_id=? AND user_id=? AND day>?", (ctx.chat_id, user_id, days - 14))
    by_day = {r["day"]: r["cnt"] for r in daily}
    return spark([by_day.get(d, 0) for d in range(days - 13, days + 1)])


def birthday_text(row) -> str | None:
    if not row["birthday"]:
        return None
    d, m, y = (row["birthday"].split(".") + ["", "", ""])[:3]
    mode = row["birthday_mode"]
    age = ""
    if y:
        try:
            today = msk()
            years = today.year - int(y) - ((today.month, today.day) < (int(m), int(d)))
            age = f" ({years} {plural(years, 'год', 'года', 'лет')})"
        except ValueError:
            pass
    if mode == "год" and y:
        return f"{y}{age}"
    if mode == "месяц":
        return f"{d}.{m}"
    return f"{d}.{m}.{y}{age}" if y else f"{d}.{m}"


async def online_text(row, in_chat_last: int | None = None) -> str:
    mode = row["online_mode"]
    if mode == "выкл":
        return "не в сети"
    last = max(row["last_seen"], in_chat_last or 0)
    delta = now() - last
    if mode == "частично":
        if delta < 14400:
            return "был(а) недавно"
        if delta < 86400:
            return "был(а) сегодня"
        if delta < 172800:
            return "был(а) вчера"
        if delta < 604800:
            return "был(а) на неделе"
        if delta < 2592000:
            return "был(а) в этом месяце"
        return "был(а) давно"
    return "в сети" if delta < ONLINE_RECENT else f"был(а) {ago(delta)}"


async def card(ctx: Ctx, user_id: int, *, brief: bool = False) -> str:
    row = await user_row(ctx, user_id)
    m = await member(ctx, user_id) if ctx._chat_id else None
    name = full_name(row["first_name"], row["last_name"]) or str(user_id)
    badge = ""
    if m and m["vip_emoji"] and m["vip_until"] > now():
        badge = m["vip_emoji"] + " "
    head = f"{e('user')} {badge}{mention(user_id, m['nick'] if m and m['nick'] else name)}"
    if row["is_scam"]:
        head += f" {e('scam')}"
    if row["is_spam"]:
        head += f" {e('spam')}"
    lines = [head]
    if m and m["title"]:
        lines.append(f"{e('medal')} {esc(m['title'])}")
    if row["motto"]:
        lines.append(f"<i>«{esc(row['motto'])}»</i>")
    lines.append(f"{e('online')} {await online_text(row, m['last_msg_at'] if m else None)}")
    if m and m["rank"]:
        lines.append(f"{e('mod')} {esc(await ranks.rank_name(ctx.db, ctx.chat_id, m['rank']))} (ранг {m['rank']})")
    lines.append(f"{e('id')} <code>{user_id}</code>")
    lines.append(f"{e('calendar')} В боте с {fmt_date(row['registered_at'])}")
    if not brief:
        lines.append(f"{e('user')} Пол: {GENDER_TITLE.get(row['gender'], '—')}")
        if bd := birthday_text(row):
            lines.append(f"{e('calendar')} Дата рождения: {bd}")
        if row["city"]:
            lines.append(f"{e('globe')} Город: {esc(row['city'])}")
    total = await ctx.db.scalar("SELECT COALESCE(SUM(msg_count),0) FROM chat_members WHERE user_id=?", (user_id,), 0)
    here = m["msg_count"] if m else 0
    lines.append(f"{e('chat')} Сообщений: {short_number(here)} здесь · {short_number(total)} всего")
    lines.append(f"{e('stars')} Звёздность: {row['star_rep']}" + (f" · плюсов: {m['plus']}" if m else ""))
    if m and m["citizen"] and row["citizen_visible"]:
        lines.append(f"{e('house')} Гражданин чата")
    if row["bag_open"]:
        lines.append(
            f"{e('bag')} Мешок: {short_number(row['candy'])} {e('candy')} · {short_number(row['gold'])} {e('gold')} · {short_number(row['coins'])} {e('coins')}"
        )
    if row["about"] and not brief:
        lines.append(f"\n{esc(row['about'][:600])}")
    if ctx._chat_id and await ctx.setting("stat_graph", True):
        lines.append(f"\n{e('chart')} Активность (14 дней): <code>{await hourly_graph(ctx, user_id)}</code>")
    return "\n".join(lines)


async def _show(ctx: Ctx, user_id: int, *, hidden_ok: bool = False) -> None:
    row = await user_row(ctx, user_id)
    if not row["profile_open"] and user_id != ctx.user.id and not hidden_ok:
        await ctx.reply(f"{e('lock')} Анкета скрыта пользователем.")
        return
    await ctx.reply(await card(ctx, user_id))


@router.cmd("моя анкета", "кто я", "профиль", "хто я", key="профиль", scope="any")
async def my_card(ctx: Ctx):
    if ctx.tokens:
        person, _ = await targets.need(ctx)
        await _show(ctx, person.id)
        return
    await _show(ctx, ctx.user.id, hidden_ok=True)


@router.cmd("анкета", "кто ты", key="анкета", scope="any")
async def other_card(ctx: Ctx):
    person, _ = await targets.self_or_target(ctx)
    await _show(ctx, person.id)


@router.cmd("+анкета", key="анкета", scope="any")
async def card_open(ctx: Ctx):
    await ctx.db.execute("UPDATE users SET profile_open=1 WHERE user_id=?", (ctx.user.id,))
    await ctx.done("Анкета открыта для всех.")


@router.cmd("-анкета", key="анкета", scope="any")
async def card_close(ctx: Ctx):
    await ctx.db.execute("UPDATE users SET profile_open=0 WHERE user_id=?", (ctx.user.id,))
    await ctx.done("Анкета скрыта.")


@router.cmd("мой пол", key="анкета", scope="any")
async def set_gender(ctx: Ctx):
    value = GENDERS.get(ctx.args.lower().strip())
    if not value:
        raise ctx.fail("Укажите пол: «Мой пол м», «Мой пол ж» или «Мой пол др».")
    await ctx.db.execute("UPDATE users SET gender=? WHERE user_id=?", (value, ctx.user.id))
    await ctx.done(f"Пол: {GENDER_TITLE[value]}.")


@router.cmd("-мой пол", key="анкета", scope="any")
async def drop_gender(ctx: Ctx):
    await ctx.db.execute("UPDATE users SET gender='м' WHERE user_id=?", (ctx.user.id,))
    await ctx.done("Пол сброшен.")


@router.cmd("мой город", key="анкета", scope="any")
async def set_city(ctx: Ctx):
    if not ctx.args:
        raise ctx.fail("Укажите город: «!Мой город Казань».")
    await ctx.db.execute("UPDATE users SET city=? WHERE user_id=?", (ctx.args[:60], ctx.user.id))
    await ctx.done(f"Город: {esc(ctx.args[:60])}.")


@router.cmd("-мой город", key="анкета", scope="any")
async def drop_city(ctx: Ctx):
    await ctx.db.execute("UPDATE users SET city=NULL WHERE user_id=?", (ctx.user.id,))
    await ctx.done("Город удалён.")


@router.cmd("мой др", "мой день рождения", key="анкета", scope="any")
async def set_birthday(ctx: Ctx):
    t = ctx.tokens
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?", t[0]) if t else None
    if not m:
        raise ctx.fail("Формат: «Мой др 10.10.1990» (можно добавить «год» или «месяц», чтобы скрыть часть).")
    day, month, year = int(m.group(1)), int(m.group(2)), m.group(3)
    if not (1 <= day <= 31 and 1 <= month <= 12):
        raise ctx.fail("Такой даты не бывает.")
    if year and len(year) == 2:
        year = ("20" if int(year) < 30 else "19") + year
    mode = "всё"
    if len(t) > 1:
        mode = {"год": "год", "месяц": "месяц", "всё": "всё", "все": "всё"}.get(t[1].lower(), "всё")
    value = f"{day:02d}.{month:02d}" + (f".{year}" if year else "")
    await ctx.db.execute("UPDATE users SET birthday=?, birthday_mode=? WHERE user_id=?", (value, mode, ctx.user.id))
    row = await user_row(ctx, ctx.user.id)
    await ctx.done(f"Дата рождения: {birthday_text(row)}.")


@router.cmd("-мой др", "-мой день рождения", key="анкета", scope="any")
async def drop_birthday(ctx: Ctx):
    await ctx.db.execute("UPDATE users SET birthday=NULL WHERE user_id=?", (ctx.user.id,))
    await ctx.done("Дата рождения удалена.")


@router.cmd("описание", key="вызвать описание", scope="any")
async def about_show(ctx: Ctx):
    if ctx.extra:
        await about_set(ctx)
        return
    person, _ = await targets.self_or_target(ctx)
    row = await user_row(ctx, person.id)
    await ctx.reply(f"{e('note')} {esc(row['about']) if row['about'] else 'Описание не заполнено.'}")


@router.cmd("о себе", key="установить описание", scope="any")
async def about_set(ctx: Ctx):
    text = ctx.extra or ctx.args
    if not text:
        raise ctx.fail("Напишите описание на следующей строке.")
    if len(text) > 3800:
        raise ctx.fail("Максимум — 3800 символов.")
    await ctx.db.execute("UPDATE users SET about=? WHERE user_id=?", (text, ctx.user.id))
    await ctx.done("Описание сохранено.")


@router.cmd("-о себе", key="установить описание", scope="any")
async def about_drop(ctx: Ctx):
    await ctx.db.execute("UPDATE users SET about=NULL WHERE user_id=?", (ctx.user.id,))
    await ctx.done("Описание удалено.")


async def _premium_assign(ctx: Ctx) -> None:
    if not await is_premium_chat(ctx):
        raise ctx.fail("Назначать профиль участникам можно в Premium-чате («Купить премиум»).")


@router.cmd("назначить описание", key="назначить описание", rank=5, scope="chat", need_prefix=True)
async def about_assign(ctx: Ctx):
    await _premium_assign(ctx)
    person, _ = await targets.need(ctx)
    text = ctx.extra
    if not text:
        raise ctx.fail("Напишите текст описания на следующей строке.")
    await ctx.db.execute("UPDATE users SET about=? WHERE user_id=?", (text[:3800], person.id))
    await ctx.done(f"Описание для {await ctx.display(person.id)} установлено.")


@router.cmd("удалить описание", key="назначить описание", rank=5, scope="chat", need_prefix=True)
async def about_unassign(ctx: Ctx):
    await _premium_assign(ctx)
    person, _ = await targets.need(ctx)
    await ctx.db.execute("UPDATE users SET about=NULL WHERE user_id=?", (person.id,))
    await ctx.done("Описание удалено.")


# ник и звание
def _make_label(column: str, limit: int, word: str, genitive: str, show_key: str, own_key: str):
    set_key = f"установить {word}"

    async def set_own(ctx: Ctx):
        text = ctx.args.strip()
        if not text:
            raise ctx.fail(f"Напишите {genitive}: «+{word.capitalize()} текст».")
        if len(text) > limit:
            raise ctx.fail(f"Максимум — {limit} символов.")
        await ensure_member(ctx, ctx.user.id)
        await ctx.db.execute(f"UPDATE chat_members SET {column}=? WHERE chat_id=? AND user_id=?", (text, ctx.chat_id, ctx.user.id))
        await ctx.done(f"Установлено: {esc(text)}.")

    async def show(ctx: Ctx):
        if ctx.tokens and ctx.tokens[0].lower() in ("удалить",):
            await drop(ctx)
            return
        person, _ = await targets.self_or_target(ctx)
        row = await member(ctx, person.id)
        value = row[column] if row else None
        await ctx.reply(f"{e('tag')} {await ctx.display(person.id)}: {esc(value) if value else 'не установлено'}")

    async def show_own(ctx: Ctx):
        row = await member(ctx, ctx.user.id)
        value = row[column] if row else None
        await ctx.reply(f"{e('tag')} {await ctx.display(ctx.user.id)}: {esc(value) if value else 'не установлено'}")

    async def drop(ctx: Ctx):
        await ctx.db.execute(f"UPDATE chat_members SET {column}=NULL WHERE chat_id=? AND user_id=?", (ctx.chat_id, ctx.user.id))
        await ctx.done("Удалено.")

    async def assign(ctx: Ctx):
        await _premium_assign(ctx)
        person, rest = await targets.need(ctx)
        await guard(ctx, person, allow_self=True)
        text = " ".join(rest).strip()
        if not text or len(text) > limit:
            raise ctx.fail(f"Текст — от 1 до {limit} символов.")
        await ensure_member(ctx, person.id)
        await ctx.db.execute(f"UPDATE chat_members SET {column}=? WHERE chat_id=? AND user_id=?", (text, ctx.chat_id, person.id))
        await ctx.done(f"Для {await ctx.display(person.id)} установлено: {esc(text)}.")

    async def unassign(ctx: Ctx):
        await _premium_assign(ctx)
        person, _ = await targets.need(ctx)
        await ctx.db.execute(f"UPDATE chat_members SET {column}=NULL WHERE chat_id=? AND user_id=?", (ctx.chat_id, person.id))
        await ctx.done("Удалено.")

    router.cmd(f"+{word}", f"установить {word}", key=set_key, scope="chat")(set_own)
    router.cmd(word, key=show_key, scope="chat")(show)
    router.cmd(f"мой {word}", key=own_key, scope="chat")(show_own)
    router.cmd(f"-{word}", f"{word} удалить", key=set_key, scope="chat")(drop)
    router.cmd(f"назначить {word}", key=f"назначить {word}", rank=5, scope="chat", need_prefix=True)(assign)
    router.cmd(f"удалить {word}", key=f"назначить {word}", rank=5, scope="chat", need_prefix=True)(unassign)


_make_label("nick", 30, "ник", "ник", show_key="показать ник", own_key="показать свой ник")
_make_label("title", 30, "звание", "звание", show_key="вызвать звание", own_key="вызвать звание")


@router.cmd("+девиз", key="девиз", scope="any")
async def motto_set(ctx: Ctx):
    if not ctx.args or len(ctx.args) > 100:
        raise ctx.fail("Девиз — от 1 до 100 символов.")
    await ctx.db.execute("UPDATE users SET motto=? WHERE user_id=?", (ctx.args, ctx.user.id))
    await ctx.done("Девиз установлен.")


@router.cmd("-девиз", key="девиз", scope="any")
async def motto_drop(ctx: Ctx):
    await ctx.db.execute("UPDATE users SET motto=NULL WHERE user_id=?", (ctx.user.id,))
    await ctx.done("Девиз удалён.")


@router.cmd("девиз", key="девиз", scope="any", need_prefix=True)
async def motto_show(ctx: Ctx):
    row = await user_row(ctx, ctx.user.id)
    await ctx.reply(f"{e('note')} {esc(row['motto']) if row['motto'] else 'Девиз не установлен.'}")


# гражданство
@router.cmd("+гражданство", key="гражданство", scope="group")
async def citizen_set(ctx: Ctx):
    await ensure_member(ctx, ctx.user.id)
    row = await user_row(ctx, ctx.user.id)
    if row["citizen_chat"] and row["citizen_chat"] != ctx.chat_id and "!" not in ctx.args and ctx.bangs < 2:
        title = await ctx.db.scalar("SELECT title FROM chats WHERE chat_id=?", (row["citizen_chat"],), "другого чата")
        raise ctx.fail(f"Вы уже гражданин чата «{esc(title)}». Чтобы сменить, напишите «!!+гражданство» — прежний срок будет потерян.")
    if row["citizen_chat"] and row["citizen_chat"] != ctx.chat_id:
        await ctx.db.execute("UPDATE chat_members SET citizen=0 WHERE chat_id=? AND user_id=?", (row["citizen_chat"], ctx.user.id))
    await ctx.db.execute("UPDATE chat_members SET citizen=1 WHERE chat_id=? AND user_id=?", (ctx.chat_id, ctx.user.id))
    await ctx.db.execute("UPDATE users SET citizen_chat=? WHERE user_id=?", (ctx.chat_id, ctx.user.id))
    await ctx.reply(f"{e('house')} {await ctx.display(ctx.user.id)} теперь гражданин этого чата.")


@router.cmd("-гражданство", key="гражданство", scope="group")
async def citizen_drop(ctx: Ctx):
    await ctx.db.execute("UPDATE chat_members SET citizen=0 WHERE chat_id=? AND user_id=?", (ctx.chat_id, ctx.user.id))
    await ctx.db.execute("UPDATE users SET citizen_chat=NULL WHERE user_id=? AND citizen_chat=?", (ctx.user.id, ctx.chat_id))
    await ctx.done("Гражданство снято.")


@router.cmd("гражданство", key="гражданство", scope="group", need_prefix=True)
async def citizen_check(ctx: Ctx):
    row = await member(ctx, ctx.user.id)
    yes = bool(row and row["citizen"])
    await ctx.reply(f"{e('house')} " + ("Вы гражданин этого чата." if yes else "Вы не гражданин этого чата."))


@router.cmd("все граждане", "кто гражданин", "кто граждане", key="гражданство", scope="group")
async def citizens(ctx: Ctx):
    page, _ = pager.parse_page(ctx.tokens)
    rows = await ctx.db.all(
        "SELECT m.user_id, u.first_name, u.last_name FROM chat_members m JOIN users u ON u.user_id=m.user_id "
        "WHERE m.chat_id=? AND m.citizen=1 AND m.in_chat=1 ORDER BY m.msg_count DESC",
        (ctx.chat_id,),
    )
    chunk, page, pages = pager.slice_page(rows, page, 30)
    if not chunk:
        await ctx.reply(f"{e('house')} У чата пока нет граждан.")
        return
    lines = [f"{e('house')} <b>Граждане чата</b> · {len(rows)}"] + [
        f"{e('dot')}{mention(r['user_id'], full_name(r['first_name'], r['last_name']))}" for r in chunk
    ]
    await ctx.reply("\n".join(lines), pager.keyboard("все граждане", page, pages))


@router.cmd("+видимость гражданства", key="гражданство", scope="any")
async def citizen_visible(ctx: Ctx):
    await ctx.db.execute("UPDATE users SET citizen_visible=1 WHERE user_id=?", (ctx.user.id,))
    await ctx.done("Гражданство отображается в анкете.")


@router.cmd("-видимость гражданства", key="гражданство", scope="any")
async def citizen_hidden(ctx: Ctx):
    await ctx.db.execute("UPDATE users SET citizen_visible=0 WHERE user_id=?", (ctx.user.id,))
    await ctx.done("Гражданство скрыто из анкеты.")


@router.cmd("+видимость гражданства в чате", key="гражданство", rank=3, scope="chat")
async def citizen_chat_visible(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "citizen_visible", True)
    await ctx.done("Гражданство показывается в анкетах этого чата.")


@router.cmd("-видимость гражданства в чате", key="гражданство", rank=3, scope="chat")
async def citizen_chat_hidden(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "citizen_visible", False)
    await ctx.done("Гражданство скрыто в анкетах этого чата.")


# ачивки
async def achievements(ctx: Ctx, user_id: int) -> list[tuple[str, bool]]:
    row = await user_row(ctx, user_id)
    total = await ctx.db.scalar("SELECT COALESCE(SUM(msg_count),0) FROM chat_members WHERE user_id=?", (user_id,), 0)
    days = (now() - row["registered_at"]) // 86400
    married = await ctx.db.scalar("SELECT COUNT(*) FROM marriages WHERE (a_id=?1 OR b_id=?1) AND active=1", (user_id,), 0)
    subs = await ctx.db.scalar("SELECT COUNT(*) FROM subs WHERE target_id=?", (user_id,), 0)
    return [
        ("Первое слово — 1 сообщение", total >= 1),
        ("Болтун — 1 000 сообщений", total >= 1000),
        ("Легенда чата — 10 000 сообщений", total >= 10000),
        ("Месяц с нами — 30 дней в боте", days >= 30),
        ("Ветеран — год в боте", days >= 365),
        ("Звезда — 10 звёзд репутации", row["star_rep"] >= 10),
        ("Сверхновая — 100 звёзд репутации", row["star_rep"] >= 100),
        ("В браке", married > 0),
        ("Популярный — 10 подписчиков", subs >= 10),
        ("Состоятельный — 1 000 ирисок", row["candy"] >= 1000),
        ("Гражданин мира", bool(row["citizen_chat"])),
    ]


@router.cmd("мои ачивки", key="профиль", scope="any")
async def my_achievements(ctx: Ctx):
    items = await achievements(ctx, ctx.user.id)
    done = sum(1 for _, ok in items if ok)
    lines = [f"{e('trophy')} <b>Ваши ачивки</b> · {done}/{len(items)}"]
    lines += [f"{e('ok') if ok else e('no')} {title}" for title, ok in items]
    await ctx.reply("\n".join(lines))


@router.cmd("твои ачивки", "покажи ачивки", key="профиль", scope="any")
async def other_achievements(ctx: Ctx):
    person, _ = await targets.need(ctx)
    row = await user_row(ctx, person.id)
    if not row["achievements_open"]:
        raise ctx.fail("Пользователь скрыл свои ачивки.")
    items = await achievements(ctx, person.id)
    lines = [f"{e('trophy')} <b>Ачивки {mention(person.id, person.name)}</b> · {sum(1 for _, ok in items if ok)}/{len(items)}"]
    lines += [f"{e('ok') if ok else e('no')} {title}" for title, ok in items]
    await ctx.reply("\n".join(lines))


@router.cmd("+ачивки", key="профиль", scope="any")
async def achievements_open(ctx: Ctx):
    await ctx.db.execute("UPDATE users SET achievements_open=1 WHERE user_id=?", (ctx.user.id,))
    await ctx.done("Ачивки видны другим пользователям.")


@router.cmd("-ачивки", key="профиль", scope="any")
async def achievements_close(ctx: Ctx):
    await ctx.db.execute("UPDATE users SET achievements_open=0 WHERE user_id=?", (ctx.user.id,))
    await ctx.done("Ачивки скрыты.")


# подписки
MAX_SUBS = 50


@router.cmd("+подписка", key="подписчики пользователя", scope="any")
async def subscribe(ctx: Ctx):
    person, _ = await targets.need(ctx)
    if person.id == ctx.user.id or person.is_bot:
        raise ctx.fail("Подписаться можно на другого пользователя.")
    count = await ctx.db.scalar("SELECT COUNT(*) FROM subs WHERE follower_id=?", (ctx.user.id,), 0)
    if count >= MAX_SUBS:
        raise ctx.fail(f"Можно подписаться максимум на {MAX_SUBS} пользователей.")
    await ctx.db.execute("INSERT OR IGNORE INTO subs(follower_id, target_id) VALUES(?,?)", (ctx.user.id, person.id))
    await ctx.done(f"Вы подписались на {mention(person.id, person.name)}.")


@router.cmd("-подписка", key="подписчики пользователя", scope="any")
async def unsubscribe(ctx: Ctx):
    person, _ = await targets.need(ctx)
    await ctx.db.execute("DELETE FROM subs WHERE follower_id=? AND target_id=?", (ctx.user.id, person.id))
    await ctx.done(f"Вы отписались от {mention(person.id, person.name)}.")


@router.cmd("созвать своих", "позвать своих", key="вызов админов", scope="group")
async def call_followers(ctx: Ctx):
    vip = await ctx.db.scalar("SELECT vip_until FROM chat_members WHERE chat_id=? AND user_id=?", (ctx.chat_id, ctx.user.id), 0) > now()
    limit = 120 if vip else 20
    rows = await ctx.db.all(
        "SELECT s.follower_id, u.first_name, u.last_name FROM subs s JOIN users u ON u.user_id=s.follower_id "
        "JOIN chat_members m ON m.user_id=s.follower_id AND m.chat_id=? AND m.in_chat=1 "
        "WHERE s.target_id=? LIMIT ?",
        (ctx.chat_id, ctx.user.id, limit),
    )
    if not rows:
        raise ctx.fail("У вас нет подписчиков в этом чате.")
    names = " ".join(mention(r["follower_id"], "•") for r in rows)
    await ctx.reply(f"{e('bell')} {await ctx.display(ctx.user.id)} зовёт своих подписчиков!\n{names}")


async def _subs_list(ctx: Ctx, where: str, params: tuple, title: str) -> None:
    rows = await ctx.db.all(f"SELECT u.user_id, u.first_name, u.last_name FROM subs s JOIN users u ON u.user_id={where} LIMIT 60", params)
    if not rows:
        await ctx.reply(f"{e('info')} {title}: пусто.")
        return
    lines = [f"{e('users')} <b>{title}</b> · {len(rows)}"] + [
        f"{e('dot')}{mention(r['user_id'], full_name(r['first_name'], r['last_name']))}" for r in rows
    ]
    await ctx.reply("\n".join(lines))


@router.cmd("мои подписки", key="подписчики пользователя", scope="any")
async def my_subscriptions(ctx: Ctx):
    await _subs_list(ctx, "s.target_id WHERE s.follower_id=?", (ctx.user.id,), "Ваши подписки")


@router.cmd("мои сабы", key="подписчики пользователя", scope="any")
async def my_followers(ctx: Ctx):
    await _subs_list(ctx, "s.follower_id WHERE s.target_id=?", (ctx.user.id,), "Ваши подписчики")


@router.cmd("подписки", key="подписчики пользователя", scope="any")
async def user_followers(ctx: Ctx):
    person, _ = await targets.need(ctx)
    await _subs_list(ctx, "s.follower_id WHERE s.target_id=?", (person.id,), "Подписчики")


@router.cmd("все сабы", key="подписчики пользователя", scope="any")
async def top_followed(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT s.target_id, COUNT(*) c, u.first_name, u.last_name FROM subs s JOIN users u ON u.user_id=s.target_id "
        "GROUP BY s.target_id ORDER BY c DESC LIMIT 15"
    )
    if not rows:
        await ctx.reply(f"{e('info')} Подписок пока нет.")
        return
    lines = [f"{e('fire')} <b>Самые популярные</b>"] + [
        f"{i}. {mention(r['target_id'], full_name(r['first_name'], r['last_name']))} — {r['c']}" for i, r in enumerate(rows, 1)
    ]
    await ctx.reply("\n".join(lines))


@router.cmd("сабы чата", key="подписчики пользователя", scope="group")
async def chat_followed(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT s.target_id, COUNT(*) c, u.first_name, u.last_name FROM subs s JOIN users u ON u.user_id=s.target_id "
        "JOIN chat_members m ON m.user_id=s.target_id AND m.chat_id=? AND m.in_chat=1 "
        "GROUP BY s.target_id ORDER BY c DESC LIMIT 15",
        (ctx.chat_id,),
    )
    if not rows:
        await ctx.reply(f"{e('info')} В этом чате подписок пока нет.")
        return
    lines = [f"{e('fire')} <b>Популярные в чате</b>"] + [
        f"{i}. {mention(r['target_id'], full_name(r['first_name'], r['last_name']))} — {r['c']}" for i, r in enumerate(rows, 1)
    ]
    await ctx.reply("\n".join(lines))


# прочее
@router.cmd("регистрация", "рег", key="рег", scope="any", need_prefix=True)
async def registered(ctx: Ctx):
    person, _ = await targets.self_or_target(ctx)
    row = await user_row(ctx, person.id)
    await ctx.reply(
        f"{e('calendar')} {mention(person.id, person.name)} в боте с {fmt_date(row['registered_at'])} "
        f"({ago(now() - row['registered_at']).replace(' назад', '')})"
    )


@router.cmd("ид", "id", key="ид", scope="any", need_prefix=True)
async def show_id(ctx: Ctx):
    reply = ctx.reply_msg
    if reply is not None and reply.sender_chat:
        await ctx.reply(f"{e('id')} {esc(reply.sender_chat.title or '')}: <code>{reply.sender_chat.id}</code>")
        return
    person, _ = await targets.self_or_target(ctx)
    await ctx.reply(f"{e('id')} {mention(person.id, person.name)}: <code>{person.id}</code>")


# онлайн
@router.cmd("мой онлайн", key="профиль", scope="any")
async def my_online(ctx: Ctx):
    row = await user_row(ctx, ctx.user.id)
    await ctx.reply(f"{e('online')} Ваш статус: {await online_text(row)} (режим «{row['online_mode']}»).")


@router.cmd("+мой онлайн", key="профиль", scope="any")
async def online_full(ctx: Ctx):
    await ctx.db.execute("UPDATE users SET online_mode='полный' WHERE user_id=?", (ctx.user.id,))
    await ctx.done("Полный статус в сети включён.")


@router.cmd("+мой онлайн частично", key="профиль", scope="any")
async def online_partial(ctx: Ctx):
    await ctx.db.execute("UPDATE users SET online_mode='частично' WHERE user_id=?", (ctx.user.id,))
    await ctx.done("Частичный статус в сети: «был недавно», «был вчера» и т.п.")


@router.cmd("-мой онлайн", key="профиль", scope="any")
async def online_off(ctx: Ctx):
    await ctx.db.execute("UPDATE users SET online_mode='выкл' WHERE user_id=?", (ctx.user.id,))
    await ctx.done("Статус в сети скрыт: вас будут видеть как оффлайн.")


@router.cmd("покажи онлайн", key="профиль", scope="any")
async def show_online(ctx: Ctx):
    person, _ = await targets.need(ctx)
    row = await user_row(ctx, person.id)
    m = await member(ctx, person.id) if ctx._chat_id else None
    await ctx.reply(f"{e('online')} {mention(person.id, person.name)}: {await online_text(row, m['last_msg_at'] if m else None)}")
