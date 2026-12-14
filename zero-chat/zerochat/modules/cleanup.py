"""Чистка чата: удаление сообщений и исключение участников."""

import asyncio
import time

from aiogram.exceptions import TelegramAPIError

from ..core import punish
from ..core.context import Ctx
from ..core.db import now
from ..core.router import Router
from ..core.util import day_number, human_period, mention, parse_period
from ..emoji import e
from .ranks_mod import is_premium_chat

router = Router("чистка", "Чистка чата")

LIMITS = {"normal": (100, 180), "premium": (1000, 60)}
_last_purge: dict[int, float] = {}
DELETED_NAMES = ("deleted account", "удалённый аккаунт", "удаленный аккаунт")


async def delete_ids(ctx: Ctx, ids: list[int]) -> int:
    done = 0
    for i in range(0, len(ids), 100):
        batch = ids[i : i + 100]
        try:
            await ctx.bot.delete_messages(ctx.chat_id, batch)
            done += len(batch)
        except TelegramAPIError:
            for mid in batch:
                try:
                    await ctx.bot.delete_message(ctx.chat_id, mid)
                    done += 1
                except TelegramAPIError:
                    continue
    return done


async def purge_limit(ctx: Ctx, count: int) -> None:
    premium = await is_premium_chat(ctx)
    cap, cooldown = LIMITS["premium" if premium else "normal"]
    if count > cap:
        raise ctx.fail(f"За один раз можно удалить до {cap} сообщений.")
    wait = _last_purge.get(ctx.chat_id, 0) + cooldown - time.monotonic()
    if wait > 0:
        raise ctx.fail(f"Чистку можно запускать раз в {cooldown // 60} мин. Подождите {int(wait)} с.")
    _last_purge[ctx.chat_id] = time.monotonic()


@router.cmd("-смс", key="-смс", rank=1, scope="group")
async def delete_messages(ctx: Ctx):
    tokens = [t.lower() for t in ctx.tokens]
    quiet = "тихо" in tokens
    numbers = [t for t in tokens if t.isdigit()]
    reply = ctx.reply_msg
    if not numbers:
        if reply is None:
            raise ctx.fail("Ответьте на сообщение, которое нужно удалить, или укажите число: «-смс 10».")
        await delete_ids(ctx, [reply.message_id, ctx.message.message_id])
        return
    count = int(numbers[0])
    if count < 1:
        raise ctx.fail("Число сообщений должно быть положительным.")
    await purge_limit(ctx, count)
    top = ctx.message.message_id
    ids = list(range(max(1, top - count), top + 1))
    deleted = await delete_ids(ctx, ids)
    if not quiet:
        await ctx.bot.send_message(
            ctx.chat_id,
            f"{e('broom')} Удалено сообщений: {deleted}.",
            message_thread_id=ctx.message.message_thread_id if ctx.message.is_topic_message else None,
        )


@router.cmd("пург", key="-смс", rank=2, scope="group", need_prefix=True)
async def purge(ctx: Ctx):
    reply = ctx.reply_msg
    if reply is None:
        raise ctx.fail("Команда пишется ответом на сообщение, с которого начинать чистку.")
    tokens = [t.lower() for t in ctx.tokens]
    quiet = "тихо" in tokens
    numbers = [t for t in tokens if t.isdigit()]
    start, end = reply.message_id, ctx.message.message_id
    if numbers:
        end = min(end, start + int(numbers[0]))
    count = end - start + 1
    await purge_limit(ctx, count)
    deleted = await delete_ids(ctx, list(range(start, end + 1)))
    if not quiet:
        await ctx.bot.send_message(
            ctx.chat_id,
            f"{e('broom')} Удалено сообщений: {deleted}.",
            message_thread_id=ctx.message.message_thread_id if ctx.message.is_topic_message else None,
        )


async def _kick_many(ctx: Ctx, rows, title: str) -> None:
    if not rows:
        await ctx.reply(f"{e('info')} Подходящих участников нет.")
        return
    kicked = 0
    for row in rows:
        try:
            await punish.kick(ctx.app, ctx.chat_id, row["user_id"])
            kicked += 1
        except TelegramAPIError:
            continue
        await asyncio.sleep(0.05)
    await ctx.reply(f"{e('broom')} {title}: исключено {kicked} из {len(rows)}.")


def _members_sql(extra: str) -> str:
    return (
        "SELECT m.user_id, u.first_name, u.last_name, m.last_msg_at, m.msg_count, m.first_seen "
        "FROM chat_members m JOIN users u ON u.user_id=m.user_id "
        f"WHERE m.chat_id=? AND m.in_chat=1 AND m.rank=0 AND u.is_bot=0 {extra}"
    )


async def _inactive(ctx: Ctx, tokens: list[str]):
    if (
        tokens
        and tokens[0].isdigit()
        and (
            len(tokens) == 1
            or tokens[1].lower()
            not in (
                "минута",
                "минуту",
                "минут",
                "час",
                "часа",
                "часов",
                "день",
                "дня",
                "дней",
                "сутки",
                "неделя",
                "недели",
                "недель",
                "месяц",
                "месяца",
                "месяцев",
                "год",
                "года",
                "лет",
                "мин",
                "ч",
                "д",
                "м",
            )
        )
    ):
        return await ctx.db.all(_members_sql("ORDER BY m.last_msg_at ASC, m.first_seen ASC LIMIT ?"), (ctx.chat_id, int(tokens[0])))
    seconds, used = parse_period(tokens, None)
    if used == 0 or seconds is None:
        raise ctx.fail("Укажите период или число: «Кик неактив 2 месяца», «Кик неактив 10».")
    if seconds < 86400:
        raise ctx.fail("Минимальный период — 24 часа.")
    border = now() - seconds
    return await ctx.db.all(_members_sql("AND MAX(m.last_msg_at, m.first_seen)<?"), (ctx.chat_id, border))


@router.cmd("кик неактив", key="кик неактив", rank=3, scope="group")
async def kick_inactive(ctx: Ctx):
    await _kick_many(ctx, await _inactive(ctx, ctx.tokens), "Неактивные")


@router.cmd("кик актив", key="кик актив", rank=3, scope="group")
async def kick_active(ctx: Ctx):
    seconds, used = parse_period(ctx.tokens, 600)
    seconds = min(seconds or 600, 600)
    rows = await ctx.db.all(_members_sql("AND m.last_msg_at>=?"), (ctx.chat_id, now() - seconds))
    await _kick_many(ctx, rows, f"Активные за {human_period(seconds)}")


@router.cmd("кик новичков", key="кик новичков", rank=3, scope="group")
async def kick_new(ctx: Ctx):
    seconds, used = parse_period(ctx.tokens, None)
    if used == 0 or seconds is None:
        raise ctx.fail("Укажите период: «Кик новичков 1 час».")
    rows = await ctx.db.all(_members_sql("AND m.first_seen>=?"), (ctx.chat_id, now() - seconds))
    await _kick_many(ctx, rows, f"Новички за {human_period(seconds)}")


def _deleted_rows_sql() -> str:
    names = ",".join(f"'{n}'" for n in DELETED_NAMES)
    return _members_sql(f"AND (LOWER(u.first_name) IN ({names}) OR (u.first_name='' AND u.last_name=''))")


@router.cmd("кто удалён", "кто удален", "кто собака", key="кик актив", rank=1, scope="group")
async def who_deleted(ctx: Ctx):
    rows = await ctx.db.all(_deleted_rows_sql(), (ctx.chat_id,))
    if not rows:
        await ctx.reply(f"{e('dog')} Удалённых аккаунтов в чате нет.")
        return
    await ctx.reply(
        f"{e('dog')} <b>Удалённые аккаунты</b> · {len(rows)}\n" + "\n".join(f"{e('dot')}<code>{r['user_id']}</code>" for r in rows[:60])
    )


@router.cmd("кик удалённых", "кик удаленных", "кик собак", key="кик актив", rank=3, scope="group")
async def kick_deleted(ctx: Ctx):
    await _kick_many(ctx, await ctx.db.all(_deleted_rows_sql(), (ctx.chat_id,)), "Удалённые аккаунты")


async def _silent(ctx: Ctx, days: int):
    return await ctx.db.all(_members_sql("AND m.msg_count=0 AND m.first_seen<?"), (ctx.chat_id, now() - days * 86400))


@router.cmd("кик молчунов", key="кик молчунов", rank=3, scope="group")
async def kick_silent(ctx: Ctx):
    days = int(ctx.tokens[0]) if ctx.tokens and ctx.tokens[0].isdigit() else 1
    await _kick_many(ctx, await _silent(ctx, days), "Молчуны")


async def _by_messages(ctx: Ctx):
    tokens = ctx.tokens
    if not tokens or not tokens[0].isdigit():
        raise ctx.fail("Формат: «Кик по смс 10 неделя».")
    need = int(tokens[0])
    seconds, _ = parse_period(tokens[1:], 7 * 86400)
    since = day_number(now() - (seconds or 7 * 86400))
    rows = await ctx.db.all(
        _members_sql(
            "AND COALESCE((SELECT SUM(d.cnt) FROM msg_daily d WHERE d.chat_id=m.chat_id AND d.user_id=m.user_id AND d.day>=?),0)<?"
        ),
        (ctx.chat_id, since, need),
    )
    return rows


@router.cmd("кик по смс", "кик по сообщениям", key="кик по смс", rank=3, scope="group")
async def kick_by_messages(ctx: Ctx):
    await _kick_many(ctx, await _by_messages(ctx), "Слишком мало сообщений")


async def _list(ctx: Ctx, rows, title: str) -> None:
    if not rows:
        await ctx.reply(f"{e('info')} {title}: никого.")
        return
    short = await ctx.setting("short_lists", False)
    lines = []
    for r in rows[:60]:
        name = (f"{r['first_name']} {r['last_name']}").strip() or str(r["user_id"])
        lines.append(f"{e('dot')}{mention(r['user_id'], name)}")
    more = f"\n… и ещё {len(rows) - 60}" if len(rows) > 60 else ""
    body = "\n".join(lines)
    if short:
        body = f"<blockquote expandable>{body}</blockquote>"
    await ctx.reply(f"{e('list')} <b>{title}</b> · {len(rows)}\n{body}{more}")


@router.cmd("список неактив", "кто неактив", key="неактив", rank=1, scope="group")
async def list_inactive(ctx: Ctx):
    await _list(ctx, await _inactive(ctx, ctx.tokens), "Неактивные")


@router.cmd("список молчунов", "кто молчун", key="молчуны", rank=1, scope="group")
async def list_silent(ctx: Ctx):
    seconds, used = parse_period(ctx.tokens, 86400)
    await _list(ctx, await _silent(ctx, max(1, (seconds or 86400) // 86400)), "Молчуны")


@router.cmd("список по смс", key="по смс", rank=1, scope="group")
async def list_by_messages(ctx: Ctx):
    await _list(ctx, await _by_messages(ctx), "Мало сообщений")
