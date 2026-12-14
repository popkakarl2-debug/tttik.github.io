"""Голосование за команды (ГК) и за бан (ГБ)."""

import contextlib

from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from ..core import dispatch, punish, targets
from ..core.context import App, Ctx, rank_of
from ..core.db import now
from ..core.router import Router
from ..core.synthetic import message_from
from ..core.util import esc, mention
from ..emoji import e, label
from .common import guard

router = Router("голосования", "Голосование за команды", "голосование")

DEFAULT_VOTES = 5
MAX_VOTES = 200
FORBIDDEN_START = ("+гк", "-гк", "гб", "+гб")


def _markup(vote_id: int, ban: bool) -> InlineKeyboardMarkup:
    row = [InlineKeyboardButton(text=label("ok", "За"), callback_data=f"vote|{vote_id}|1")]
    if ban:
        row.append(InlineKeyboardButton(text=label("no", "Против"), callback_data=f"vote|{vote_id}|0"))
    return InlineKeyboardMarkup(inline_keyboard=[row])


async def _tally(app: App, vote_id: int) -> tuple[int, int]:
    rows = await app.db.all("SELECT side, COUNT(*) AS n FROM vote_ballots WHERE vote_id=? GROUP BY side", (vote_id,))
    counts = {r["side"]: r["n"] for r in rows}
    return counts.get(1, 0), counts.get(0, 0)


async def _text(app: App, vote) -> str:
    yes, no = await _tally(app, vote["id"])
    organizer = await app.display(vote["chat_id"], vote["owner_id"])
    if vote["kind"] == "ban":
        target = await app.display(vote["chat_id"], vote["target_id"])
        head = f"{e('vote')} <b>Голосование за бан</b> · <code>{vote['id']}</code>\nПользователь: {target}"
    else:
        head = f"{e('vote')} <b>Голосование за команду</b> · <code>{vote['id']}</code>\n«{esc(vote['subject'])}»"
    tail = f"\nОрганизатор: {organizer}\nНужно голосов: {vote['need']} · ранг от {vote['min_rank']}\n{e('ok')} За: {yes}/{vote['need']}"
    if vote["kind"] == "ban":
        tail += f" · {e('no')} Против: {no}/{vote['need']}"
    return head + tail


def _parse_params(tokens: list[str]) -> tuple[int, int, list[str]]:
    """Число голосов и необязательный ранг из начала списка."""
    need, rank = DEFAULT_VOTES, 0
    rest = list(tokens)
    if rest and rest[0].isdigit() and len(rest[0]) < 5:
        need = int(rest.pop(0))
        if rest and rest[0].isdigit() and int(rest[0]) <= 5 and len(rest) > 1:
            rank = int(rest.pop(0))
    return max(1, min(need, MAX_VOTES)), rank, rest


async def _open(ctx: Ctx, kind: str, subject: str, need: int, rank: int, target: int | None) -> None:
    vote_id = await ctx.db.execute(
        "INSERT INTO votes(chat_id, kind, subject, target_id, owner_id, need, min_rank, created_at) VALUES(?,?,?,?,?,?,?,?)",
        (ctx.chat_id, kind, subject, target, ctx.user.id, need, rank, now()),
    )
    vote = await ctx.db.one("SELECT * FROM votes WHERE id=?", (vote_id,))
    sent = await ctx.send(await _text(ctx.app, vote), _markup(vote_id, kind == "ban"))
    await ctx.db.execute("UPDATE votes SET message_id=? WHERE id=?", (sent.message_id, vote_id))


# голосование за команду
@router.cmd("+гк", key="гк", rank=2, scope="group")
async def start_command_vote(ctx: Ctx):
    need, rank, rest = _parse_params(ctx.tokens)
    subject = " ".join(rest).strip()
    if not subject:
        raise ctx.fail("Формат: «+Гк {число голосов} [ранг] {команда}», например «+Гк 5 бан @user».")
    if subject.lower().lstrip("!./").startswith(FORBIDDEN_START):
        raise ctx.fail("Голосование нельзя запускать из голосования.")
    await _open(ctx, "cmd", subject[:200], need, rank, None)


@router.cmd("-гк", key="гк", rank=0, scope="group")
async def cancel_vote(ctx: Ctx):
    if not ctx.tokens or not ctx.tokens[0].isdigit():
        raise ctx.fail("Укажите номер голосования: «-Гк 12».")
    vote = await ctx.db.one("SELECT * FROM votes WHERE id=? AND chat_id=? AND status='open'", (int(ctx.tokens[0]), ctx.chat_id))
    if vote is None:
        raise ctx.fail("Нет активного голосования с таким номером.")
    if vote["owner_id"] != ctx.user.id and await ctx.rank() < 3:
        raise ctx.fail("Отменить голосование может организатор или администратор.")
    await _close(ctx.app, vote, "cancelled", f"{e('no')} Голосование отменено.")
    await ctx.done("Голосование отменено.")


async def _close(app: App, vote, status: str, note: str) -> None:
    await app.db.execute("UPDATE votes SET status=? WHERE id=?", (status, vote["id"]))
    if vote["message_id"]:
        with contextlib.suppress(TelegramAPIError):
            await app.bot.edit_message_text(
                f"{await _text(app, vote)}\n\n{note}", chat_id=vote["chat_id"], message_id=vote["message_id"], reply_markup=None
            )


async def _execute_command(app: App, vote) -> None:
    subject = vote["subject"]
    text = subject if subject[0] in "!./" else "!" + subject
    message = await message_from(app, vote["chat_id"], vote["owner_id"], text, vote["message_id"] or 0)
    if not await dispatch.handle_message(app, message):
        await app.bot.send_message(vote["chat_id"], f"{e('no')} Не удалось выполнить «{esc(vote['subject'])}»: такой команды нет.")


# голосование за бан
async def _active_ban(ctx: Ctx, user_id: int):
    return await ctx.db.one("SELECT * FROM votes WHERE chat_id=? AND kind='ban' AND target_id=? AND status='open'", (ctx.chat_id, user_id))


@router.cmd("гб список", key="гб список", scope="group")
async def ban_votes_list(ctx: Ctx):
    rows = await ctx.db.all("SELECT * FROM votes WHERE chat_id=? AND kind='ban' AND status='open'", (ctx.chat_id,))
    if not rows:
        await ctx.reply(f"{e('vote')} Активных голосований за бан нет.")
        return
    lines = []
    for r in rows:
        yes, no = await _tally(ctx.app, r["id"])
        lines.append(f"{e('dot')}<code>{r['id']}</code> · {await ctx.display(r['target_id'])} — за {yes}/{r['need']}, против {no}")
    await ctx.reply(f"{e('vote')} <b>Голосования за бан</b>\n\n" + "\n".join(lines))


@router.cmd("гб инфо", key="гб список", scope="group")
async def ban_vote_info(ctx: Ctx):
    person, _ = await targets.need(ctx)
    vote = await _active_ban(ctx, person.id)
    if vote is None:
        raise ctx.fail("Для этого пользователя нет активного голосования.")
    await ctx.reply(await _text(ctx.app, vote), _markup(vote["id"], True))


@router.cmd("гб стоп", key="гб начать", rank=2, scope="group")
async def ban_vote_stop(ctx: Ctx):
    person, _ = await targets.need(ctx)
    vote = await _active_ban(ctx, person.id)
    if vote is None:
        raise ctx.fail("Для этого пользователя нет активного голосования.")
    await _close(ctx.app, vote, "cancelled", f"{e('no')} Голосование остановлено модератором.")
    await ctx.done("Голосование остановлено.")


@router.cmd("гб", key="гб начать", scope="group")
async def ban_vote_start(ctx: Ctx):
    need, rank, rest = _parse_params(ctx.tokens)
    person, _ = await targets.need(ctx, rest)
    await guard(ctx, person)
    if await _active_ban(ctx, person.id):
        raise ctx.fail("Голосование за бан этого пользователя уже идёт.")
    if await rank_of(ctx.app, ctx.chat_id, person.id) > 0:
        raise ctx.fail("Модераторов банить голосованием нельзя.")
    await _open(ctx, "ban", f"бан {person.id}", need, rank, person.id)


# кнопки
async def vote_callback(app: App, query: CallbackQuery) -> bool:
    data = query.data or ""
    if not data.startswith("vote|"):
        return False
    _, raw_id, raw_side = data.split("|")
    vote = await app.db.one("SELECT * FROM votes WHERE id=?", (int(raw_id),))
    if vote is None or vote["status"] != "open":
        await query.answer("Голосование завершено.", show_alert=True)
        return True
    if await rank_of(app, vote["chat_id"], query.from_user.id) < vote["min_rank"]:
        await query.answer(f"Нужен ранг {vote['min_rank']} или выше.", show_alert=True)
        return True
    if vote["kind"] == "ban" and query.from_user.id == vote["target_id"]:
        await query.answer("За себя голосовать нельзя.", show_alert=True)
        return True
    await targets.remember(app, query.from_user)
    changed = await app.db.count(
        "INSERT OR IGNORE INTO vote_ballots(vote_id, user_id, side) VALUES(?,?,?)",
        (vote["id"], query.from_user.id, int(raw_side)),
    )
    if changed < 1:
        await query.answer("Вы уже проголосовали.", show_alert=True)
        return True
    yes, no = await _tally(app, vote["id"])
    if yes >= vote["need"]:
        await _finish(app, vote, True)
    elif vote["kind"] == "ban" and no >= vote["need"]:
        await _finish(app, vote, False)
    else:
        with contextlib.suppress(TelegramAPIError):
            await query.message.edit_text(await _text(app, vote), reply_markup=_markup(vote["id"], vote["kind"] == "ban"))
    await query.answer("Голос принят.")
    return True


async def _finish(app: App, vote, passed: bool) -> None:
    if vote["kind"] == "cmd":
        await _close(app, vote, "done", f"{e('ok')} Решение принято, команда выполняется.")
        await _execute_command(app, vote)
        return
    if not passed:
        await _close(app, vote, "done", f"{e('amnesty')} Пользователь помилован.")
        return
    try:
        await punish.ban(app, vote["chat_id"], vote["target_id"], vote["owner_id"], "голосование участников")
        note = f"{e('ban')} {mention(vote['target_id'], await app.name_of(vote['target_id']))} заблокирован по итогам голосования."
    except TelegramAPIError:
        note = f"{e('no')} Голосов хватило, но заблокировать не вышло: проверьте права бота."
    await _close(app, vote, "done", note)
