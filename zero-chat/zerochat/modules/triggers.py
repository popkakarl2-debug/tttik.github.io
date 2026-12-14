"""Триггеры: автоматические действия бота на события в чате."""

import json
import logging

from aiogram.exceptions import TelegramAPIError

from ..core import punish
from ..core.context import App, Ctx, rank_of
from ..core.router import Router
from ..core.util import esc, human_period, norm, parse_period
from ..emoji import e

log = logging.getLogger("zero")

router = Router("триггеры", "Триггеры")

EVENTS = {
    "русская рулетка": "русская рулетка",
    "рулетка": "русская рулетка",
    "дуэль": "дуэль",
    "дуэли": "дуэль",
    "кубы": "кубы",
    "кубики": "кубы",
    "маты": "маты",
    "варнлимит": "варнлимит",
    "варны лимит": "варнлимит",
    "ссылки": "ссылки",
    "стикеры": "стикеры",
    "капс": "капс",
    "мр": "мр",
    "медленный режим": "мр",
    "гостевые боты": "гостевые боты",
    "гс": "гс",
}

KINDS = {
    "варн": "warn",
    "пред": "warn",
    "предупреждение": "warn",
    "кик": "kick",
    "бан": "ban",
    "чс": "ban",
    "мут": "mute",
}
KIND_LABEL = {"warn": "Варн", "kick": "Кик", "ban": "Бан", "mute": "Мут"}

_depth = 0


def parse_action(line: str) -> dict | None:
    head, _, why = line.partition("/")
    tokens = head.split()
    if not tokens or norm(tokens[0]) not in KINDS:
        return None
    kind = KINDS[norm(tokens[0])]
    seconds, _ = parse_period(tokens[1:], None)
    return {"kind": kind, "seconds": seconds, "reason": why.strip() or None}


async def execute(app: App, chat_id: int, user_id: int, action: dict, by_id: int | None = None) -> str:
    by = by_id or app.bot_id
    who = await app.display(chat_id, user_id)
    reason = action.get("reason")
    tail = f"\n{e('note')} Причина: {esc(reason)}" if reason else ""
    kind = action["kind"]
    seconds = action.get("seconds")
    if kind == "warn":
        total, limit = await punish.warn(app, chat_id, user_id, by, reason, seconds)
        text = f"{e('warning')} {who} получает предупреждение ({total}/{limit}){tail}"
        if total >= limit:
            outcome = await punish.punish_limit(app, chat_id, user_id, by)
            if outcome == "ban":
                text += f"\n{e('ban')} Лимит предупреждений — блокировка."
            elif outcome == "kick":
                text += f"\n{e('kick')} Лимит предупреждений — исключение."
        return text
    if kind == "kick":
        await punish.kick(app, chat_id, user_id)
        return f"{e('kick')} {who} исключён из чата.{tail}"
    if kind == "ban":
        await punish.ban(app, chat_id, user_id, by, reason, seconds)
        return f"{e('ban')} {who} заблокирован на {human_period(seconds)}.{tail}"
    await punish.mute(app, chat_id, user_id, by, reason, seconds if seconds else 3600)
    return f"{e('mute')} {who} лишён слова на {human_period(seconds if seconds else 3600)}.{tail}"


async def fire(app: App, chat_id: int, event: str, user_id: int, default_reason: str = "") -> bool:
    """Выполняет триггер события. True — триггер есть и сработал (стандартный исход не нужен)."""
    global _depth
    row = await app.db.one("SELECT priority, actions FROM triggers WHERE chat_id=? AND event=?", (chat_id, event))
    if row is None or _depth >= 3:
        return False
    if await rank_of(app, chat_id, user_id) > row["priority"]:
        return True
    _depth += 1
    try:
        lines = []
        for action in json.loads(row["actions"]):
            action.setdefault("reason", None)
            if not action["reason"]:
                action["reason"] = default_reason or None
            try:
                lines.append(await execute(app, chat_id, user_id, action))
            except TelegramAPIError as exc:
                log.warning("триггер %s: %s", event, exc)
        if lines:
            await app.bot.send_message(chat_id, "\n".join(lines))
    finally:
        _depth -= 1
    return True


def canonical(tokens: list[str]) -> str | None:
    return EVENTS.get(norm(" ".join(tokens)))


@router.cmd("+триггер", key="унб", rank=4, scope="chat")
async def add_trigger(ctx: Ctx):
    tokens = ctx.tokens
    priority = 0
    if tokens and tokens[-1].isdigit():
        priority = int(tokens[-1])
        tokens = tokens[:-1]
    event = canonical(tokens)
    if event is None:
        raise ctx.fail("Не знаю такого события. Доступны: " + ", ".join(sorted(set(EVENTS.values()))) + ".")
    if not 0 <= priority <= 5:
        raise ctx.fail("Приоритет — число от 0 до 5.")
    if priority > await ctx.rank():
        raise ctx.fail("Нельзя поставить приоритет выше своего ранга.")
    lines = [ln.strip() for ln in ctx.extra.split("\n") if ln.strip()][:3]
    if not lines:
        raise ctx.fail("Напишите действие на следующей строке, например: «Мут 10 минут / Не флудите».")
    actions = []
    for line in lines:
        action = parse_action(line)
        if action is None:
            raise ctx.fail(f"Не понял действие «{esc(line)}». Доступны: варн, кик, бан, мут.")
        actions.append(action)
    await ctx.db.execute(
        "INSERT OR REPLACE INTO triggers(chat_id, event, priority, actions) VALUES(?,?,?,?)",
        (ctx.chat_id, event, priority, json.dumps(actions, ensure_ascii=False)),
    )
    await ctx.done(f"Триггер «{event}» установлен.")


def describe(row) -> str:
    lines = [
        f"{e('dot')}{KIND_LABEL[a['kind']]}"
        + (f" {human_period(a['seconds'])}" if a.get("seconds") else "")
        + (f" / {esc(a['reason'])}" if a.get("reason") else "")
        for a in json.loads(row["actions"])
    ]
    return "\n".join(lines)


@router.cmd("триггеры", "триги", key="унб", rank=4, scope="chat")
async def list_triggers(ctx: Ctx):
    rows = await ctx.db.all("SELECT * FROM triggers WHERE chat_id=? ORDER BY event", (ctx.chat_id,))
    if not rows:
        await ctx.reply(f"{e('warning')} Триггеров нет. Пример:\n<code>+триггер дуэль 1\nМут 10 минут / Ты проиграл</code>")
        return
    await ctx.reply(f"{e('warning')} <b>Триггеры</b>\n" + "\n".join(f"{e('dot')}{r['event']} · приоритет {r['priority']}" for r in rows))


@router.cmd("триггер", key="унб", rank=4, scope="chat")
async def show_trigger(ctx: Ctx):
    event = canonical(ctx.tokens)
    row = await ctx.db.one("SELECT * FROM triggers WHERE chat_id=? AND event=?", (ctx.chat_id, event)) if event else None
    if row is None:
        raise ctx.fail("Такого триггера нет.")
    await ctx.reply(f"{e('warning')} <b>Триггер «{event}»</b> · приоритет {row['priority']}\n{describe(row)}")


@router.cmd("-триггер", key="унб", rank=4, scope="chat")
async def drop_trigger(ctx: Ctx):
    event = canonical(ctx.tokens)
    if event is None:
        raise ctx.fail("Укажите событие: «-триггер дуэль».")
    n = await ctx.db.count("DELETE FROM triggers WHERE chat_id=? AND event=?", (ctx.chat_id, event))
    if n < 1:
        raise ctx.fail("Такого триггера нет.")
    await ctx.done(f"Триггер «{event}» удалён.")


@router.cmd("триггер помощь", key="унб", rank=0)
async def trigger_help(ctx: Ctx):
    await ctx.reply(
        f"{e('warning')} <b>Триггеры</b>\n"
        "<code>+триггер (событие) {приоритет 0-5}\nКоманда / причина</code>\n"
        "До трёх команд в одном триггере. Команды: варн, кик, бан, мут.\n"
        "События: " + ", ".join(sorted(set(EVENTS.values()))) + ".\n"
        "Просмотр: «Триггеры», «Триггер дуэль». Удаление: «-Триггер дуэль»."
    )
