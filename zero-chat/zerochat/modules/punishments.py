"""Предупреждения, муты, баны и исключения."""

import contextlib

from aiogram.exceptions import TelegramAPIError

from ..core import pager, punish, targets
from ..core.context import Ctx
from ..core.db import now
from ..core.router import Router
from ..core.util import esc, fmt_dt, human_period, parse_period
from ..emoji import e
from . import triggers
from .common import guard, mod_suffix, reason

router = Router("наказания", "Наказания", "модерация наказаний")

DEFAULT_MUTE = 7 * 86400


def _tail(rsn: str | None) -> str:
    return f"\n{e('note')} Причина: {esc(rsn)}" if rsn else ""


async def _parse(ctx: Ctx, default: int | None):
    person, rest = await targets.need(ctx)
    seconds, _ = parse_period(rest, default)
    return person, seconds


# предупреждения
@router.cmd("варн", "пред", "предупреждение", "warn", key="выдача варнов", rank=1, scope="group")
async def warn_user(ctx: Ctx):
    person, seconds = await _parse(ctx, None)
    await guard(ctx, person)
    rsn = reason(ctx)
    total, limit = await punish.warn(ctx.app, ctx.chat_id, person.id, ctx.user.id, rsn, seconds)
    who = await ctx.display(person.id)
    text = (
        f"{e('warning')} {who} получает предупреждение ({total}/{limit})"
        + (f" на {human_period(seconds)}" if seconds else "")
        + _tail(rsn)
        + await mod_suffix(ctx)
    )
    await ctx.reply(text)
    if total >= limit:
        outcome = await punish.punish_limit(ctx.app, ctx.chat_id, person.id, ctx.user.id)
        if outcome == "ban":
            await ctx.reply(f"{e('ban')} {who} достиг лимита предупреждений и заблокирован.")
        elif outcome == "kick":
            await ctx.reply(f"{e('kick')} {who} достиг лимита предупреждений и исключён.")


async def _warn_lines(ctx: Ctx, user_id: int) -> list[str]:
    warns = await punish.active_warns(ctx.app, ctx.chat_id, user_id)
    lines = []
    for i, w in enumerate(warns, 1):
        until = f" · до {fmt_dt(w['expires_at'])}" if w["expires_at"] else ""
        why = f" — {esc(w['reason'])}" if w["reason"] else ""
        lines.append(f"{i}. {fmt_dt(w['created_at'])}{until}{why}")
    return lines


@router.cmd("варны", key="предупреждения пользователя", rank=0, scope="group")
async def warns_of(ctx: Ctx):
    person, _ = await targets.self_or_target(ctx)
    limit = await ctx.setting("warn_limit", 3)
    lines = await _warn_lines(ctx, person.id)
    head = f"{e('warning')} Предупреждения {await ctx.display(person.id)} ({len(lines)}/{limit})"
    await ctx.reply(head + ("\n" + "\n".join(lines) if lines else "\nЧисто."))


@router.cmd("мои варны", "мои преды", key="предупреждения пользователя", rank=0, scope="group")
async def my_warns(ctx: Ctx):
    limit = await ctx.setting("warn_limit", 3)
    lines = await _warn_lines(ctx, ctx.user.id)
    await ctx.reply(f"{e('warning')} Ваши предупреждения ({len(lines)}/{limit})" + ("\n" + "\n".join(lines) if lines else "\nЧисто."))


@router.cmd("варнлист", key="предупреждения пользователя", rank=1, scope="group")
async def warn_list(ctx: Ctx):
    page, _ = pager.parse_page(ctx.tokens)
    await punish.active_warns(ctx.app, ctx.chat_id, 0)
    rows = await ctx.db.all(
        "SELECT user_id, COUNT(*) c, MAX(created_at) last FROM warns WHERE chat_id=? GROUP BY user_id ORDER BY last DESC",
        (ctx.chat_id,),
    )
    chunk, page, pages = pager.slice_page(rows, page)
    if not chunk:
        await ctx.reply(f"{e('warning')} Активных предупреждений нет.")
        return
    lines = [f"{e('warning')} <b>Варнлист</b>"]
    for r in chunk:
        lines.append(f"{e('dot')}{await ctx.app.mention_of(r['user_id'])} — {r['c']} · {fmt_dt(r['last'])}")
    await ctx.reply("\n".join(lines), pager.keyboard("варнлист", page, pages))


@router.cmd("-варн", key="снятие варнов", rank=1, scope="group")
async def unwarn_last(ctx: Ctx):
    person, _ = await targets.need(ctx)
    last = await ctx.db.scalar("SELECT id FROM warns WHERE chat_id=? AND user_id=? ORDER BY id DESC LIMIT 1", (ctx.chat_id, person.id))
    if not last:
        raise ctx.fail("У пользователя нет предупреждений.")
    await ctx.db.execute("DELETE FROM warns WHERE id=?", (last,))
    await ctx.done(f"Последнее предупреждение снято с {await ctx.display(person.id)}.")


@router.cmd("снять варны", key="снятие варнов", rank=1, scope="group")
async def unwarn_count(ctx: Ctx):
    person, rest = await targets.need(ctx)
    count = int(rest[0]) if rest and rest[0].isdigit() else 1
    ids = await ctx.db.all("SELECT id FROM warns WHERE chat_id=? AND user_id=? ORDER BY id DESC LIMIT ?", (ctx.chat_id, person.id, count))
    for row in ids:
        await ctx.db.execute("DELETE FROM warns WHERE id=?", (row["id"],))
    await ctx.done(f"Снято предупреждений: {len(ids)}.")


@router.cmd("снять варн номер", key="снятие варнов", rank=1, scope="group")
async def unwarn_number(ctx: Ctx):
    person, rest = await targets.need(ctx)
    if not rest or not rest[0].isdigit():
        raise ctx.fail("Укажите номер предупреждения: «Снять варн номер 2 @user».")
    warns = await punish.active_warns(ctx.app, ctx.chat_id, person.id)
    index = int(rest[0])
    if not 1 <= index <= len(warns):
        raise ctx.fail("Предупреждения с таким номером нет.")
    await ctx.db.execute("DELETE FROM warns WHERE id=?", (warns[index - 1]["id"],))
    await ctx.done(f"Предупреждение №{index} снято.")


@router.cmd("снять все варны", key="снятие варнов", rank=1, scope="group")
async def unwarn_all(ctx: Ctx):
    person, _ = await targets.need(ctx)
    n = await ctx.db.count("DELETE FROM warns WHERE chat_id=? AND user_id=?", (ctx.chat_id, person.id))
    await ctx.done(f"Предупреждения сняты ({max(n, 0)}).")


@router.cmd("варны лимит", key="варны настройка", rank=3, scope="chat")
async def warn_limit(ctx: Ctx):
    if not ctx.tokens or not ctx.tokens[0].isdigit() or not 1 <= int(ctx.tokens[0]) <= 50:
        raise ctx.fail("Укажите лимит от 1 до 50: «Варны лимит 3».")
    await ctx.db.put(ctx.chat_id, "warn_limit", int(ctx.tokens[0]))
    await ctx.done(f"Лимит предупреждений: {ctx.tokens[0]}.")


@router.cmd("варны чс", key="варны настройка", rank=3, scope="chat")
async def warn_ban(ctx: Ctx):
    seconds, used = parse_period(ctx.tokens, -1)
    if used == 0:
        raise ctx.fail("Укажите срок: «Варны чс 1 день» или «Варны чс навсегда».")
    if seconds is None:
        await ctx.db.put(ctx.chat_id, "warn_ban_forever", True)
        await ctx.db.drop(ctx.chat_id, "warn_ban")
        await ctx.done("При лимите предупреждений — бан навсегда.")
        return
    await ctx.db.put(ctx.chat_id, "warn_ban", seconds)
    await ctx.db.drop(ctx.chat_id, "warn_ban_forever")
    await ctx.done(f"При лимите предупреждений — бан на {human_period(seconds)}.")


@router.cmd("варны период", key="варны настройка", rank=3, scope="chat")
async def warn_ttl(ctx: Ctx):
    seconds, used = parse_period(ctx.tokens, -1)
    if used == 0:
        raise ctx.fail("Укажите срок: «Варны период 7 дней».")
    if seconds is None:
        await ctx.db.drop(ctx.chat_id, "warn_ttl")
        await ctx.done("Предупреждения хранятся бессрочно.")
        return
    await ctx.db.put(ctx.chat_id, "warn_ttl", seconds)
    await ctx.done(f"Предупреждения хранятся {human_period(seconds)}.")


@router.cmd("варны помощь", key="предупреждения пользователя", rank=0)
async def warn_help(ctx: Ctx):
    await ctx.reply(
        f"{e('warning')} <b>Предупреждения</b>\n"
        "Варн [срок] @user — выдать (причина на следующей строке)\n"
        "Варны @user · Мои варны · Варнлист\n"
        "-Варн @user · Снять варны N @user · Снять варн номер N @user · Снять все варны @user\n"
        "Варны лимит N · Варны чс срок · Варны период срок"
    )


# муты
@router.cmd("мут", "заткнуть", "mute", key="выдача мута", rank=1, scope="group")
async def mute_user(ctx: Ctx):
    default = await ctx.setting("mute_period", DEFAULT_MUTE)
    person, seconds = await _parse(ctx, default)
    await guard(ctx, person)
    rsn = reason(ctx)
    await punish.mute(ctx.app, ctx.chat_id, person.id, ctx.user.id, rsn, seconds)
    await ctx.reply(
        f"{e('mute')} {await ctx.display(person.id)} лишён слова на {human_period(seconds)}" + _tail(rsn) + await mod_suffix(ctx)
    )


@router.cmd("-мут", "снять мут", "говори", "unmute", "размут", key="выдача мута", rank=1, scope="group")
async def unmute_user(ctx: Ctx):
    person, _ = await targets.need(ctx)
    if not await punish.can_punish(ctx.app, ctx.chat_id, ctx.user.id, person.id) and person.id != ctx.user.id:
        raise ctx.fail("Ранг этого пользователя не ниже вашего.")
    await punish.unmute(ctx.app, ctx.chat_id, person.id)
    await ctx.reply(f"{e('unmute')} {await ctx.display(person.id)} снова может писать.")


@router.cmd("муты", key="список мутов", rank=1, scope="group")
async def mute_list(ctx: Ctx):
    page, _ = pager.parse_page(ctx.tokens)
    await ctx.db.execute("DELETE FROM mutes WHERE until IS NOT NULL AND until<?", (now(),))
    rows = await ctx.db.all("SELECT * FROM mutes WHERE chat_id=? ORDER BY created_at DESC", (ctx.chat_id,))
    chunk, page, pages = pager.slice_page(rows, page)
    if not chunk:
        await ctx.reply(f"{e('mute')} Замученных нет.")
        return
    lines = [f"{e('mute')} <b>Муты</b>"]
    for r in chunk:
        until = f"до {fmt_dt(r['until'])}" if r["until"] else "бессрочно"
        why = f" — {esc(r['reason'])}" if r["reason"] else ""
        lines.append(f"{e('dot')}{await ctx.app.mention_of(r['user_id'])} · {until}{why}")
    await ctx.reply("\n".join(lines), pager.keyboard("муты", page, pages))


@router.cmd("проверить мут", key="проверить мут", rank=1, scope="group")
async def check_mute(ctx: Ctx):
    person, _ = await targets.need(ctx)
    row = await ctx.db.one("SELECT * FROM mutes WHERE chat_id=? AND user_id=?", (ctx.chat_id, person.id))
    if row and (row["until"] is None or row["until"] > now()):
        until = f"до {fmt_dt(row['until'])}" if row["until"] else "бессрочно"
        await ctx.reply(f"{e('mute')} {await ctx.display(person.id)} в муте {until}.")
    else:
        await ctx.reply(f"{e('unmute')} {await ctx.display(person.id)} может писать.")


@router.cmd("мут период", key="выдача мута", rank=3, scope="chat")
async def mute_period(ctx: Ctx):
    seconds, used = parse_period(ctx.tokens, -1)
    if used == 0 or seconds is None or seconds < 60:
        raise ctx.fail("Укажите срок не меньше минуты: «Мут период 1 час».")
    await ctx.db.put(ctx.chat_id, "mute_period", seconds)
    await ctx.done(f"Срок мута по умолчанию: {human_period(seconds)}.")


# баны
@router.cmd("бан", "чс", "ban", "permban", key="бан", rank=2, scope="group")
async def ban_user(ctx: Ctx):
    default = await ctx.setting("ban_period")
    person, rest = await targets.need(ctx)
    seconds, _ = parse_period(rest, default)
    if ctx.phrase == "permban":
        seconds = None
    await guard(ctx, person)
    rsn = reason(ctx)
    await punish.ban(ctx.app, ctx.chat_id, person.id, ctx.user.id, rsn, seconds)
    await ctx.reply(
        f"{e('ban')} {await ctx.display(person.id)} заблокирован на {human_period(seconds)}" + _tail(rsn) + await mod_suffix(ctx)
    )


@router.cmd("бан период", key="бан", rank=3, scope="chat")
async def ban_period(ctx: Ctx):
    seconds, used = parse_period(ctx.tokens, -1)
    if used == 0:
        raise ctx.fail("Укажите срок: «Бан период 1 день» или «Бан период навсегда».")
    if seconds is None:
        await ctx.db.drop(ctx.chat_id, "ban_period")
        await ctx.done("Баны по умолчанию бессрочные.")
        return
    await ctx.db.put(ctx.chat_id, "ban_period", seconds)
    await ctx.done(f"Срок бана по умолчанию: {human_period(seconds)}.")


@router.cmd("разбан", "вернуть", "unban", key="разбан", rank=2, scope="group")
async def unban_user(ctx: Ctx):
    person, _ = await targets.need(ctx)
    await punish.unban(ctx.app, ctx.chat_id, person.id)
    await ctx.reply(f"{e('ok')} {await ctx.display(person.id)} разблокирован. Вернуться можно по ссылке-приглашению.")


@router.cmd("причина", key="причина бана", rank=1, scope="group")
async def ban_reason(ctx: Ctx):
    person, _ = await targets.need(ctx)
    row = await ctx.db.one("SELECT * FROM bans WHERE chat_id=? AND user_id=?", (ctx.chat_id, person.id))
    if not row:
        raise ctx.fail("Бан этого пользователя не найден.")
    await ctx.reply(
        f"{e('ban')} {await ctx.display(person.id)}\n"
        f"{e('note')} Причина: {esc(row['reason']) if row['reason'] else 'не указана'}\n"
        f"{e('mod')} Забанил: {await ctx.app.mention_of(row['by_id'])}\n"
        f"{e('calendar')} {fmt_dt(row['created_at'])}"
    )


@router.cmd("кик", "kick", key="кик", rank=2, scope="group")
async def kick_user(ctx: Ctx):
    person, _ = await targets.need(ctx)
    await guard(ctx, person)
    await punish.kick(ctx.app, ctx.chat_id, person.id)
    await ctx.reply(f"{e('kick')} {await ctx.display(person.id)} исключён из чата." + _tail(reason(ctx)) + await mod_suffix(ctx))


@router.cmd("кик тихо", key="кик", rank=2, scope="group")
async def kick_quiet(ctx: Ctx):
    person, _ = await targets.need(ctx)
    await guard(ctx, person)
    await punish.kick(ctx.app, ctx.chat_id, person.id)
    with contextlib.suppress(TelegramAPIError):
        await ctx.message.delete()


@router.cmd("амнистия", key="амнистия", rank=4, scope="group", need_prefix=True)
async def amnesty(ctx: Ctx):
    rows = await ctx.db.all("SELECT user_id FROM bans WHERE chat_id=?", (ctx.chat_id,))
    freed = 0
    for row in rows:
        try:
            await punish.unban(ctx.app, ctx.chat_id, row["user_id"])
            freed += 1
        except Exception:
            continue
    await ctx.reply(f"{e('amnesty')} Амнистия: разблокировано {freed} из {len(rows)}.")


@router.cmd("банлист", key="банлист", rank=1, scope="group")
async def ban_list(ctx: Ctx):
    page, _ = pager.parse_page(ctx.tokens)
    await ctx.db.execute("DELETE FROM bans WHERE until IS NOT NULL AND until<?", (now(),))
    rows = await ctx.db.all("SELECT * FROM bans WHERE chat_id=? ORDER BY created_at DESC", (ctx.chat_id,))
    chunk, page, pages = pager.slice_page(rows, page)
    if not chunk:
        await ctx.reply(f"{e('ban')} Банлист пуст.")
        return
    lines = [f"{e('ban')} <b>Банлист</b> · {len(rows)}"]
    for r in chunk:
        until = f"до {fmt_dt(r['until'])}" if r["until"] else "навсегда"
        why = f" — {esc(r['reason'])}" if r["reason"] else ""
        lines.append(f"{e('dot')}{await ctx.app.mention_of(r['user_id'])} · {until}{why}")
    await ctx.reply("\n".join(lines), pager.keyboard("банлист", page, pages))


@router.cmd("+модер теги", key="модер теги", rank=4, scope="chat")
async def tags_on(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "mod_tags", True)
    await ctx.done("Теги модераторов в ответах бота включены.")


@router.cmd("-модер теги", key="модер теги", rank=4, scope="chat")
async def tags_off(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "mod_tags", False)
    await ctx.done("Теги модераторов в ответах бота выключены.")


# исходы игр по настройке «исход»
async def apply_outcome(app, chat_id: int, user_id: int, mode: str, game: str) -> str:
    """Применяет настроенный исход проигрыша. mode: '0' | 'кик' | 'бан:<сек|0>'."""
    if await triggers.fire(app, chat_id, game, user_id, "Проигрыш"):
        return "trigger"
    if mode == "кик":
        await punish.kick(app, chat_id, user_id)
        return "kick"
    if mode.startswith("бан:"):
        seconds = int(mode.split(":", 1)[1])
        await punish.ban(app, chat_id, user_id, app.bot_id, "Проигрыш в игре", seconds or None)
        return "ban"
    return "none"
