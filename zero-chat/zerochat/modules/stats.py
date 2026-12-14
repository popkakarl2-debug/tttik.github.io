"""Статистика чата и участников, списки, массовые упоминания."""

import time

from ..core import pager, targets, wallet
from ..core.context import Ctx
from ..core.db import now
from ..core.router import Router
from ..core.util import (
    ago,
    bar,
    day_number,
    esc,
    fmt_date,
    fmt_dt,
    human_period,
    mention,
    msk,
    plural,
    short_number,
    spark,
)
from ..emoji import e
from .common import is_on
from .themes import glyphs

router = Router("статистика", "Статистика", "стата")

ONLINE_WINDOW = 600
MENTION_CAP = 200
PERIODS = {
    "сутки": 1,
    "день": 1,
    "неделя": 7,
    "неделю": 7,
    "месяц": 30,
    "вся": None,
    "все": None,
    "всё": None,
}
PERIOD_TITLE = {1: "за сутки", 7: "за неделю", 30: "за месяц", None: "за всё время"}


# служебное
async def _names(ctx: Ctx, ids: list[int]) -> list[str]:
    return [await ctx.display(i) for i in ids]


async def _paged(ctx: Ctx, command: str, title: str, lines: list[str], per_page: int = 15) -> None:
    page = int(ctx.tokens[-1]) if ctx.tokens and ctx.tokens[-1].isdigit() else 1
    chunk, page, pages = pager.slice_page(lines, page, per_page)
    if not chunk:
        await ctx.reply(f"{e('list')} {title}: список пуст.")
        return
    body = "\n".join(chunk)
    await ctx.reply(f"{e('list')} <b>{title}</b> · {len(lines)}\n\n{body}", pager.keyboard(command, page, pages))


async def _active_since(ctx: Ctx, seconds: int):
    return await ctx.db.all(
        "SELECT user_id FROM chat_members WHERE chat_id=? AND in_chat=1 AND last_msg_at>? ORDER BY last_msg_at DESC",
        (ctx.chat_id, now() - seconds),
    )


# Актив бота
@router.cmd("актив зеро", "актив ириса", "актив бота", key="актив зеро", need_prefix=True)
async def bot_status(ctx: Ctx):
    started = time.perf_counter()
    await ctx.bot.get_me()
    ping = int((time.perf_counter() - started) * 1000)
    info = await ctx.bot.get_webhook_info()
    queue = info.pending_update_count
    heart = e("heart") if ping < 400 else ("💛" if ping < 1200 else "💔")
    chats = await ctx.db.scalar("SELECT COUNT(*) FROM chats", default=0)
    users = await ctx.db.scalar("SELECT COUNT(*) FROM users", default=0)
    await ctx.reply(
        f"{e('bot')} <b>{esc(ctx.cfg.name)}</b>\n"
        f"{heart} Ответ Telegram: {ping} мс\n"
        f"{e('wait')} Очередь: {queue}\n"
        f"{e('calendar')} Работаю: {human_period(max(60, now() - ctx.app.started))}\n"
        f"{e('chat')} Чатов: {short_number(chats)} · пользователей: {short_number(users)}"
    )


# график в «Чат инфо» и профиле
@router.cmd("+стата", "-стата", key="стата график", rank=3, scope="group", title="График активности")
async def toggle_graph(ctx: Ctx):
    on = is_on(ctx)
    await ctx.db.put(ctx.chat_id, "stat_graph", on)
    await ctx.done(f"График активности в «Чат инфо» и анкете {'включён' if on else 'выключен'}.")


# чат
@router.cmd("чат инфо", "инфо чата", key="чат инфо", scope="group")
async def chat_info(ctx: Ctx):
    chat = await ctx.db.one("SELECT * FROM chats WHERE chat_id=?", (ctx.chat_id,))
    day = day_number()
    total = await ctx.db.scalar("SELECT COALESCE(SUM(msg_count),0) FROM chat_members WHERE chat_id=?", (ctx.chat_id,), 0)
    today = await ctx.db.scalar("SELECT COALESCE(SUM(cnt),0) FROM msg_daily WHERE chat_id=? AND day=?", (ctx.chat_id, day), 0)
    known = await ctx.db.scalar("SELECT COUNT(*) FROM chat_members WHERE chat_id=? AND in_chat=1", (ctx.chat_id,), 0)
    active = len(await _active_since(ctx, 86400))
    staff = await ctx.db.scalar("SELECT COUNT(*) FROM chat_members WHERE chat_id=? AND rank>0 AND in_chat=1", (ctx.chat_id,), 0)
    vips = await ctx.db.scalar("SELECT COUNT(*) FROM chat_members WHERE chat_id=? AND vip_until>?", (ctx.chat_id, now()), 0)
    lines = [
        f"{e('chat')} <b>{esc(chat['title'])}</b>",
        f"{e('id')} <code>{ctx.chat_id}</code> · код <code>{chat['code']}</code>",
        f"{e('calendar')} В боте с {fmt_date(chat['created_at'])}",
        f"{e('users')} Участников: {short_number(chat['members'] or known)} (известно боту: {known})",
        f"{e('mod')} С рангом: {staff} · {e('vip')} VIP: {vips}",
        f"{e('stat')} Сообщений: {short_number(total)} · сегодня {short_number(today)}",
        f"{e('online')} Писали за 24 часа: {active}",
    ]
    if chat["creator_id"]:
        lines.append(f"{e('crown')} Создатель: {await ctx.display(chat['creator_id'])}")
    if chat["premium_until"] > now():
        lines.append(f"{e('star')} Premium до {fmt_date(chat['premium_until'])}")
    if chat["coins"]:
        lines.append(f"{e('coins')} В казне чата: {short_number(chat['coins'])}")
    if await ctx.setting("stat_graph", True):
        hours = await ctx.db.all("SELECT hour, cnt FROM msg_hourly WHERE chat_id=? AND hour>?", (ctx.chat_id, now() // 3600 - 24))
        by_hour = {r["hour"]: r["cnt"] for r in hours}
        current = now() // 3600
        values = [by_hour.get(h, 0) for h in range(current - 23, current + 1)]
        lines.append(f"\n{e('chart')} 24 часа: <code>{spark(values)}</code>")
    await ctx.reply("\n".join(lines))


def _buckets(values: list[int], size: int) -> list[int]:
    return [sum(values[i : i + size]) for i in range(0, len(values), size)]


@router.cmd("чат стата по часам", key="стата")
async def chat_by_hours(ctx: Ctx):
    current = now() // 3600
    rows = await ctx.db.all("SELECT hour, cnt FROM msg_hourly WHERE chat_id=? AND hour>?", (ctx.chat_id, current - 24))
    by_hour = {r["hour"]: r["cnt"] for r in rows}
    values = [by_hour.get(h, 0) for h in range(current - 23, current + 1)]
    top, g = max(values), await glyphs(ctx)
    lines = []
    for offset, value in enumerate(values):
        label = msk((current - 23 + offset) * 3600).strftime("%H:00")
        lines.append(f"<code>{label}</code> {bar(value, top, 12, g)} {value}")
    await ctx.reply(f"{e('chart')} <b>Сообщения по часам</b> · за 24 часа: {sum(values)}\n\n" + "\n".join(lines))


@router.cmd("чат стата", key="стата")
async def chat_stats(ctx: Ctx):
    days = int(ctx.tokens[0]) if ctx.tokens and ctx.tokens[0].isdigit() else 365
    days = max(30, min(days, 5000))
    today = day_number()
    rows = await ctx.db.all(
        "SELECT day, SUM(cnt) AS cnt FROM msg_daily WHERE chat_id=? AND day>? GROUP BY day", (ctx.chat_id, today - days)
    )
    by_day = {r["day"]: r["cnt"] for r in rows}
    values = [by_day.get(d, 0) for d in range(today - days + 1, today + 1)]
    size = max(1, -(-days // 40))
    total = sum(values)
    best_day = max(by_day, key=by_day.get) if by_day else None
    lines = [
        f"{e('chart')} <b>Статистика чата</b> · {days} дн.",
        f"<code>{spark(_buckets(values, size))}</code>",
        f"{e('dot')}Всего сообщений: {short_number(total)}",
        f"{e('dot')}В среднем: {short_number(total // days)} в день",
    ]
    if best_day is not None:
        lines.append(f"{e('dot')}Рекорд: {by_day[best_day]} — {fmt_date(best_day * 86400)}")
    if size > 1:
        lines.append(f"<i>Один символ графика — {size} {plural(size, 'день', 'дня', 'дней')}.</i>")
    await ctx.reply("\n".join(lines))


# пользователь
@router.cmd("моя стата", key="стата")
async def my_stats(ctx: Ctx):
    person, _ = await targets.self_or_target(ctx)
    today = day_number()
    rows = await ctx.db.all("SELECT day, cnt FROM msg_daily WHERE chat_id=? AND user_id=? AND day>?", (ctx.chat_id, person.id, today - 30))
    by_day = {r["day"]: r["cnt"] for r in rows}
    values = [by_day.get(d, 0) for d in range(today - 29, today + 1)]
    total = await ctx.db.scalar("SELECT msg_count FROM chat_members WHERE chat_id=? AND user_id=?", (ctx.chat_id, person.id), 0)
    place = await ctx.db.scalar(
        "SELECT COUNT(*)+1 FROM chat_members WHERE chat_id=? AND msg_count>(SELECT msg_count FROM chat_members WHERE chat_id=? AND user_id=?)",
        (ctx.chat_id, ctx.chat_id, person.id),
        1,
    )
    await ctx.reply(
        f"{e('chart')} <b>Активность</b> · {await ctx.display(person.id)}\n"
        f"<code>{spark(values)}</code> (30 дней)\n"
        f"{e('dot')}За 30 дней: {short_number(sum(values))}\n"
        f"{e('dot')}Всего: {short_number(total)}\n"
        f"{e('trophy')} Место в чате: {place}"
    )


@router.cmd("стата по часам", key="стата")
async def user_by_hours(ctx: Ctx):
    person, _ = await targets.self_or_target(ctx)
    rows = await ctx.db.all("SELECT hour, cnt FROM user_hours WHERE chat_id=? AND user_id=?", (ctx.chat_id, person.id))
    by_hour = {r["hour"]: r["cnt"] for r in rows}
    values = [by_hour.get(h, 0) for h in range(24)]
    if not any(values):
        await ctx.reply(f"{e('chart')} Нет данных об активности.")
        return
    top, g = max(values), await glyphs(ctx)
    peak = values.index(top)
    lines = [f"<code>{h:02d}</code> {bar(v, top, 12, g)} {v}" for h, v in enumerate(values) if v]
    await ctx.reply(
        f"{e('chart')} <b>Активность по часам (МСК)</b> · {await ctx.display(person.id)}\n"
        f"<code>{spark(values)}</code>\n"
        f"{e('dot')}Самый активный час: {peak:02d}:00\n\n" + "\n".join(lines)
    )


# рейтинг сообщений
@router.cmd("стата", "топ", key="стата", scope="group")
async def top_messages(ctx: Ctx):
    limit, period = 10, 1
    for token in ctx.tokens:
        if token.isdigit():
            limit = max(1, min(int(token), 100))
        elif token.lower() in PERIODS:
            period = PERIODS[token.lower()]
    if period is None:
        rows = await ctx.db.all(
            "SELECT user_id, msg_count AS cnt FROM chat_members WHERE chat_id=? AND msg_count>0 AND in_chat=1 "
            "ORDER BY msg_count DESC LIMIT ?",
            (ctx.chat_id, limit),
        )
    else:
        since = day_number() - period + 1
        rows = await ctx.db.all(
            "SELECT user_id, SUM(cnt) AS cnt FROM msg_daily WHERE chat_id=? AND day>=? GROUP BY user_id ORDER BY cnt DESC LIMIT ?",
            (ctx.chat_id, since, limit),
        )
    if not rows:
        await ctx.reply(f"{e('stat')} За этот период сообщений нет.")
        return
    top, g = rows[0]["cnt"], await glyphs(ctx)
    medals = ("🥇", "🥈", "🥉")
    lines = []
    for i, row in enumerate(rows):
        place = medals[i] if i < 3 else f"{i + 1}."
        lines.append(f"{place} {await ctx.display(row['user_id'])} — {short_number(row['cnt'])} {bar(row['cnt'], top, 6, g)}")
    await ctx.reply(f"{e('stat')} <b>Топ {PERIOD_TITLE[period]}</b>\n\n" + "\n".join(lines))


# вложения в чат
@router.cmd("бкоин", key="бкоин", scope="group")
async def invest(ctx: Ctx):
    if not ctx.tokens or not ctx.tokens[0].isdigit() or int(ctx.tokens[0]) <= 0:
        raise ctx.fail("Укажите количество: «Бкоин 100».")
    amount = int(ctx.tokens[0])
    if not await wallet.change(ctx.db, ctx.user.id, "coins", -amount, f"бкоин в чат {ctx.chat_id}"):
        raise ctx.fail("Не хватает коинов в мешке.")
    await ctx.db.execute("UPDATE chats SET coins=coins+? WHERE chat_id=?", (amount, ctx.chat_id))
    await ctx.db.execute("UPDATE chat_members SET coins_in=coins_in+? WHERE chat_id=? AND user_id=?", (amount, ctx.chat_id, ctx.user.id))
    await ctx.done(f"Зачислено на баланс чата: {wallet.fmt('coins', amount)}.")


@router.cmd("штоп", key="бтоп", scope="group")
async def invest_top(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT user_id, coins_in FROM chat_members WHERE chat_id=? AND coins_in>0 ORDER BY coins_in DESC LIMIT 20",
        (ctx.chat_id,),
    )
    total = await ctx.db.scalar("SELECT coins FROM chats WHERE chat_id=?", (ctx.chat_id,), 0)
    if not rows:
        await ctx.reply(f"{e('coins')} В чат пока никто не вкладывал коины. Используйте «Бкоин {{число}}».")
        return
    lines = [f"{i}. {await ctx.display(r['user_id'])} — {wallet.fmt('coins', r['coins_in'])}" for i, r in enumerate(rows, 1)]
    await ctx.reply(f"{e('coins')} <b>Вложения в чат</b> · баланс {wallet.fmt('coins', total)}\n\n" + "\n".join(lines))


async def _chat_lines(ctx: Ctx, rows) -> list[str]:
    return [f"{i}. {esc(r['title'] or 'Без названия')} — {wallet.fmt('coins', r['coins'])}" for i, r in enumerate(rows, 1)]


@router.cmd("бтоп", "гтоп", key="бтоп")
async def chats_top(ctx: Ctx):
    rows = await ctx.db.all("SELECT title, coins FROM chats WHERE coins>0 ORDER BY coins DESC LIMIT 20")
    if not rows:
        raise ctx.fail("Пока ни в одном чате нет коинов.")
    await ctx.reply(f"{e('trophy')} <b>Топ чатов по коинам</b>\n\n" + "\n".join(await _chat_lines(ctx, rows)))


@router.cmd("бтоп дня", key="бтоп")
async def chats_top_today(ctx: Ctx):
    since = int(msk().replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    notes = await ctx.db.all(
        "SELECT note, -SUM(delta) AS coins FROM ledger WHERE currency='coins' AND note LIKE 'бкоин в чат %' AND at>=? "
        "GROUP BY note ORDER BY coins DESC LIMIT 20",
        (since,),
    )
    rows = []
    for item in notes:
        chat_id = int(item["note"].rsplit(" ", 1)[1])
        title = await ctx.db.scalar("SELECT title FROM chats WHERE chat_id=?", (chat_id,), "")
        rows.append({"title": title, "coins": item["coins"]})
    if not rows:
        raise ctx.fail("Сегодня в чаты ещё не вкладывали коины.")
    await ctx.reply(f"{e('trophy')} <b>Топ чатов по вложениям за сегодня</b>\n\n" + "\n".join(await _chat_lines(ctx, rows)))


# списки участников
@router.cmd("олды", key="олды", scope="group")
async def olds(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT user_id, first_seen, last_msg_at FROM chat_members WHERE chat_id=? AND in_chat=1 ORDER BY first_seen",
        (ctx.chat_id,),
    )
    lines = []
    for i, r in enumerate(rows, 1):
        fire = " 🔥" if r["last_msg_at"] > now() - 30 * 86400 else ""
        lines.append(f"{i}. {await ctx.display(r['user_id'])} — {fmt_date(r['first_seen'])}{fire}")
    await _paged(ctx, "олды", "Старожилы", lines)


@router.cmd("новички", key="новички", scope="group")
async def newbies(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT user_id, first_seen FROM chat_members WHERE chat_id=? AND in_chat=1 ORDER BY first_seen DESC LIMIT 100",
        (ctx.chat_id,),
    )
    lines = [f"{i}. {await ctx.display(r['user_id'])} — {fmt_dt(r['first_seen'])}" for i, r in enumerate(rows, 1)]
    await _paged(ctx, "новички", "Новички", lines)


@router.cmd("кто онлайн", "кто в сети", key="актив", scope="group")
async def who_online(ctx: Ctx):
    rows = await _active_since(ctx, ONLINE_WINDOW)
    if not rows:
        await ctx.reply(f"{e('offline')} Сейчас никто не писал в последние 10 минут.")
        return
    names = await _names(ctx, [r["user_id"] for r in rows][:60])
    await ctx.reply(f"{e('online')} <b>Сейчас в чате</b> · {len(rows)}\n\n" + "\n".join(f"{e('dot')}{n}" for n in names))


@router.cmd("кто вип", key="кто вип", scope="group")
async def who_vip(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT user_id, vip_until FROM chat_members WHERE chat_id=? AND vip_until>? ORDER BY vip_until DESC",
        (ctx.chat_id, now()),
    )
    lines = [f"{i}. {await ctx.display(r['user_id'])} — до {fmt_date(r['vip_until'])}" for i, r in enumerate(rows, 1)]
    await _paged(ctx, "кто вип", "VIP-пользователи", lines)


@router.cmd("кто не вип", key="кто вип", scope="group")
async def who_not_vip(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT user_id FROM chat_members WHERE chat_id=? AND in_chat=1 AND vip_until<=? ORDER BY msg_count DESC",
        (ctx.chat_id, now()),
    )
    lines = [f"{i}. {await ctx.display(r['user_id'])}" for i, r in enumerate(rows, 1)]
    await _paged(ctx, "кто не вип", "Без VIP", lines)


@router.cmd("ники", key="ники", scope="group")
async def nicknames(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT user_id, nick FROM chat_members WHERE chat_id=? AND nick IS NOT NULL AND in_chat=1 ORDER BY nick",
        (ctx.chat_id,),
    )
    lines = [f"{i}. {mention(r['user_id'], r['nick'])}" for i, r in enumerate(rows, 1)]
    await _paged(ctx, "ники", "Никнеймы", lines)


@router.cmd("сброс ников", key="сброс ников", rank=4, need_prefix=True, scope="group")
async def reset_nicks(ctx: Ctx):
    count = await ctx.db.count("UPDATE chat_members SET nick=NULL WHERE chat_id=? AND nick IS NOT NULL", (ctx.chat_id,))
    await ctx.done(f"Никнеймы сброшены: {count}.")


@router.cmd("население", key="население", rank=2, need_prefix=True, scope="group")
async def population(ctx: Ctx):
    chat = await ctx.db.one("SELECT members FROM chats WHERE chat_id=?", (ctx.chat_id,))
    base = "FROM chat_members m JOIN users u ON u.user_id=m.user_id WHERE m.chat_id=? AND m.in_chat=1"
    known = await ctx.db.scalar(f"SELECT COUNT(*) {base}", (ctx.chat_id,), 0)
    bots = await ctx.db.scalar(f"SELECT COUNT(*) {base} AND u.is_bot=1", (ctx.chat_id,), 0)
    premium = await ctx.db.scalar(f"SELECT COUNT(*) {base} AND u.is_premium=1", (ctx.chat_id,), 0)
    silent = await ctx.db.scalar(f"SELECT COUNT(*) {base} AND m.msg_count=0", (ctx.chat_id,), 0)
    left = await ctx.db.scalar("SELECT COUNT(*) FROM chat_members WHERE chat_id=? AND in_chat=0", (ctx.chat_id,), 0)
    await ctx.reply(
        f"{e('users')} <b>Население</b>\n"
        f"{e('dot')}По данным Telegram: {short_number(chat['members'] or 0)}\n"
        f"{e('dot')}Известно боту: {known}\n"
        f"{e('dot')}Боты: {bots} · Premium: {premium}\n"
        f"{e('dot')}Молчуны: {silent} · вышли: {left}"
    )


# данные о самом себе
@router.cmd("мои баны", "мой спам", key="мои баны", scope="private")
async def my_bans(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT b.*, c.title FROM bans b LEFT JOIN chats c ON c.chat_id=b.chat_id WHERE b.user_id=? ORDER BY b.created_at DESC",
        (ctx.user.id,),
    )
    user = await ctx.db.one("SELECT is_spam, is_scam FROM users WHERE user_id=?", (ctx.user.id,))
    lines = []
    if user and user["is_spam"]:
        lines.append(f"{e('spam')} Вы числитесь в базе антиспама.")
    if user and user["is_scam"]:
        lines.append(f"{e('scam')} Вы числитесь в базе SCAM.")
    for r in rows:
        until = "навсегда" if r["until"] is None else f"до {fmt_dt(r['until'])}"
        why = f" — {esc(r['reason'])}" if r["reason"] else ""
        lines.append(f"{e('ban')} {esc(r['title'] or r['chat_id'])}: {until}{why}")
    await ctx.reply(f"{e('ban')} <b>Ваши баны</b>\n\n" + ("\n".join(lines) if lines else "Банов нет."))


@router.cmd("кто меня добавил", "кто добавил", key="кто добавил", scope="group")
async def who_added(ctx: Ctx):
    person, _ = await targets.self_or_target(ctx)
    row = await ctx.db.one("SELECT added_by, first_seen FROM chat_members WHERE chat_id=? AND user_id=?", (ctx.chat_id, person.id))
    if not row or not row["added_by"]:
        await ctx.reply(f"{e('question')} Не знаю, кто добавил {await ctx.display(person.id)}: вход был по ссылке или до моего появления.")
        return
    await ctx.reply(
        f"{e('users')} {await ctx.display(person.id)} добавил(а) {await ctx.display(row['added_by'])} · {fmt_dt(row['first_seen'])}"
    )


@router.cmd("мой актив", key="мой актив", scope="private")
async def my_activity(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT m.chat_id, m.in_chat, m.msg_count, m.last_msg_at, c.title FROM chat_members m "
        "JOIN chats c ON c.chat_id=m.chat_id WHERE m.user_id=? ORDER BY m.last_msg_at DESC LIMIT 20",
        (ctx.user.id,),
    )
    if not rows:
        await ctx.reply(f"{e('chat')} Я не видел вас ни в одном чате.")
        return
    lines = []
    for r in rows:
        state = "" if r["in_chat"] else " (вышли)"
        seen = ago(now() - r["last_msg_at"]) if r["last_msg_at"] else "без сообщений"
        lines.append(f"{e('dot')}{esc(r['title'])}{state} — {short_number(r['msg_count'])} сообщ., {seen}")
    await ctx.reply(f"{e('chat')} <b>Ваши чаты</b>\n\n" + "\n".join(lines))


# упоминания
async def _call(ctx: Ctx, ids: list[int], header: str) -> None:
    if not ids:
        raise ctx.fail("Некого звать.")
    ids = ids[:MENTION_CAP]
    parts = []
    for start in range(0, len(ids), 20):
        group = ids[start : start + 20]
        parts.append(" ".join([mention(i, await ctx.app.name_of(i)) for i in group]))
    first = True
    for part in parts:
        text = (f"{header}\n\n" if first else "") + part
        await ctx.send(text)
        first = False


def _header(ctx: Ctx, default: str) -> str:
    return esc(ctx.extra) if ctx.extra else default


@router.cmd("созвать всех", "общий сбор", key="общий сбор", rank=2, scope="group")
async def call_all(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT m.user_id FROM chat_members m JOIN users u ON u.user_id=m.user_id "
        "WHERE m.chat_id=? AND m.in_chat=1 AND u.is_bot=0 ORDER BY m.last_msg_at DESC",
        (ctx.chat_id,),
    )
    await _call(ctx, [r["user_id"] for r in rows], f"{e('bell')} {_header(ctx, 'Общий сбор!')}")


@router.cmd("созвать онлайн", key="общий сбор", rank=2, scope="group")
async def call_online(ctx: Ctx):
    rows = await _active_since(ctx, ONLINE_WINDOW)
    await _call(ctx, [r["user_id"] for r in rows], f"{e('bell')} {_header(ctx, 'Сбор онлайн!')}")


@router.cmd("позвать молчунов", "созвать молчунов", key="позвать", rank=2, scope="group")
async def call_silent(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT user_id FROM chat_members WHERE chat_id=? AND in_chat=1 AND msg_count=0 ORDER BY first_seen LIMIT ?",
        (ctx.chat_id, MENTION_CAP),
    )
    await _call(ctx, [r["user_id"] for r in rows], f"{e('bell')} {_header(ctx, 'Молчуны, подайте голос!')}")


@router.cmd("позвать", key="позвать", rank=2, scope="group")
async def call_users(ctx: Ctx):
    ids: list[int] = []
    for line in (ctx.args + "\n" + ctx.extra).split():
        person = await targets.from_token(ctx, line)
        if person:
            ids.append(person.id)
    reply = ctx.reply_msg
    if reply is not None:
        for ent in reply.entities or []:
            if ent.type == "text_mention" and ent.user:
                ids.append(ent.user.id)
            elif ent.type == "mention" and reply.text:
                person = await targets.from_token(ctx, reply.text[ent.offset : ent.offset + ent.length])
                if person:
                    ids.append(person.id)
    ids = list(dict.fromkeys(ids))
    await _call(ctx, ids, f"{e('bell')} Вас зовут!")
