"""Русская рулетка, дуэли и кубы."""

import asyncio
import contextlib
import json
import random

from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from ..core import targets, wallet
from ..core.context import App, Ctx
from ..core.db import now
from ..core.router import Router
from ..core.util import human_period, norm
from ..emoji import e, label
from .punishments import apply_outcome

router = Router("игры", "Рулетка, дуэли и кубы", "игра")

INVITE_TTL = 600
ROULETTE_ODDS = 6
SHOTS_LIMIT = 12
AIM_STEP, AIM_MAX = 0.15, 3
BASE_HIT = 0.30
AIM_COST, RESET_COST, CANCEL_COST = 0.005, 0.007, 0.02
DICE_DELAY = 4.5
MEDALS = ("🥇", "🥈", "🥉")

OUTCOME_WORDS = {"минута": 60, "минуту": 60, "10": 600, "час": 3600, "сутки": 86400, "навсегда": 0}


# исходы
def parse_outcome(tokens: list[str]) -> str | None:
    words = [norm(t) for t in tokens]
    if words == ["0"]:
        return "0"
    if words == ["кик"]:
        return "кик"
    if words and words[0] == "бан" and len(words) >= 2:
        key = words[1]
        if key == "10" and len(words) > 2 and words[2].startswith("мин"):
            return f"бан:{OUTCOME_WORDS['10']}"
        if key in OUTCOME_WORDS and key != "10":
            return f"бан:{OUTCOME_WORDS[key]}"
    return None


def outcome_title(mode: str) -> str:
    if mode == "0":
        return "без наказания"
    if mode == "кик":
        return "исключение из чата"
    seconds = int(mode.split(":")[1])
    return "бан " + ("навсегда" if not seconds else f"на {human_period(seconds)}")


async def _outcome_setting(ctx: Ctx, key: str) -> None:
    if not ctx.tokens:
        mode = await ctx.setting(key, "кик")
        await ctx.reply(f"{e('settings')} Исход проигрыша: {outcome_title(mode)}.")
        return
    await ctx.need_rank(3)
    mode = parse_outcome(ctx.tokens)
    if mode is None:
        raise ctx.fail("Варианты: 0, кик, бан минута, бан 10 минут, бан час, бан сутки, бан навсегда.")
    await ctx.db.put(ctx.chat_id, key, mode)
    await ctx.done(f"Исход проигрыша: {outcome_title(mode)}.")


async def _punish_loser(app: App, chat_id: int, user_id: int, key: str, game: str) -> str:
    mode = await app.db.get(chat_id, key, "кик")
    try:
        result = await apply_outcome(app, chat_id, user_id, mode, game)
    except TelegramAPIError:
        return f"{e('shield')} Проигрыш не засчитан наказанием: у бота нет прав на этого участника."
    return {
        "kick": f"{e('kick')} Проигравший исключён из чата.",
        "ban": f"{e('ban')} Проигравший заблокирован ({outcome_title(mode)}).",
    }.get(result, "")


# статистика
async def record(app: App, chat_id: int, game: str, gold: bool, winner: int | None, loser: int | None, bet: int = 0) -> None:
    flag = int(gold)

    async def bump(user_id: int, column: str, delta: int = 0) -> None:
        await app.db.execute(
            "INSERT OR IGNORE INTO game_stats(chat_id, user_id, game, gold) VALUES(?,?,?,?)", (chat_id, user_id, game, flag)
        )
        await app.db.execute(
            f"UPDATE game_stats SET {column}={column}+1, gold_delta=gold_delta+? WHERE chat_id=? AND user_id=? AND game=? AND gold=?",
            (delta, chat_id, user_id, game, flag),
        )

    if winner is not None and loser is not None:
        await bump(winner, "wins", bet)
        await bump(loser, "losses", -bet)


async def record_draw(app: App, chat_id: int, game: str, gold: bool, users: tuple[int, int]) -> None:
    for user_id in users:
        await app.db.execute(
            "INSERT OR IGNORE INTO game_stats(chat_id, user_id, game, gold) VALUES(?,?,?,?)", (chat_id, user_id, game, int(gold))
        )
        await app.db.execute(
            "UPDATE game_stats SET draws=draws+1 WHERE chat_id=? AND user_id=? AND game=? AND gold=?",
            (chat_id, user_id, game, int(gold)),
        )


async def _stats(ctx: Ctx, game: str, gold: bool, title: str) -> None:
    rows = await ctx.db.all(
        "SELECT user_id, wins, draws, losses, gold_delta FROM game_stats WHERE chat_id=? AND game=? AND gold=? "
        "ORDER BY wins DESC, losses ASC LIMIT 15",
        (ctx.chat_id, game, int(gold)),
    )
    if not rows:
        await ctx.reply(f"{e('trophy')} {title}: пока никто не играл.")
        return
    lines = []
    for i, r in enumerate(rows):
        place = MEDALS[i] if i < 3 else f"{i + 1}."
        delta = f" · {r['gold_delta']:+d} {e('gold')}" if gold else ""
        lines.append(f"{place} {await ctx.display(r['user_id'])} — {r['wins']} | {r['draws']} | {r['losses']}{delta}")
    await ctx.reply(f"{e('trophy')} <b>{title}</b> (победы | ничьи | поражения)\n\n" + "\n".join(lines))


async def _reset_stats(ctx: Ctx, game: str) -> None:
    await ctx.need_rank(4)
    await ctx.db.execute("DELETE FROM game_stats WHERE chat_id=? AND game=?", (ctx.chat_id, game))
    await ctx.done("Статистика сброшена.")


# русская рулетка
@router.cmd("русская рулетка", "ирис рулетка", "зеро рулетка", "!рулетка", key="русская рулетка", need_prefix=True, scope="group")
async def roulette(ctx: Ctx):
    who = await ctx.display(ctx.user.id)
    if random.randint(1, ROULETTE_ODDS) != 1:
        await ctx.reply(f"{e('roulette')} {who} нажимает на спуск… <b>щелчок</b>. Повезло.")
        return
    await ctx.reply(f"{e('roulette')} {who} нажимает на спуск… <b>бах!</b>")
    try:
        result = await apply_outcome(ctx.app, ctx.chat_id, ctx.user.id, "кик", "русская рулетка")
    except TelegramAPIError:
        await ctx.reply(f"{e('shield')} Но у администратора оказался бронежилет: я не могу его исключить.")
        return
    if result == "kick":
        await ctx.reply(f"{e('kick')} Проигравший исключён, вернуться можно по ссылке.")


# общие помощники для приглашений
async def _busy(ctx: Ctx, user_id: int, kind: str):
    return await ctx.db.one(
        "SELECT * FROM duels WHERE chat_id=? AND kind=? AND state IN ('wait','active') AND (a_id=? OR b_id=?) AND created_at>?",
        (ctx.chat_id, kind, user_id, user_id, now() - INVITE_TTL * 3),
    )


def _parse_bet(tokens: list[str]) -> tuple[int, list[str]]:
    if tokens and tokens[0].isdigit() and len(tokens[0]) < 7:
        return int(tokens[0]), tokens[1:]
    return 0, tokens


async def _invite(ctx: Ctx, kind: str, open_call: bool) -> None:
    bet, rest = _parse_bet(ctx.tokens)
    target = None
    if not open_call:
        person, _ = await targets.need(ctx, rest)
        if person.id in (ctx.user.id, ctx.app.bot_id) or person.is_bot:
            raise ctx.fail("Играть можно только с другим участником.")
        target = person.id
    if await _busy(ctx, ctx.user.id, kind):
        raise ctx.fail("У вас уже есть незавершённая игра. Отменить: «… отмена».")
    if bet and await wallet.balance(ctx.db, ctx.user.id, "gold") < bet:
        raise ctx.fail("Не хватает Ирис-голд на такую ставку.")
    game_id = await ctx.db.execute(
        "INSERT INTO duels(chat_id, a_id, b_id, bet, kind, created_at) VALUES(?,?,?,?,?,?)",
        (ctx.chat_id, ctx.user.id, target, bet, kind, now()),
    )
    title = "дуэль" if kind == "duel" else "игру в кубы"
    stake = f" на {wallet.fmt('gold', bet)}" if bet else ""
    opponent = await ctx.display(target) if target else "любого желающего"
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=label("ok", "Принять"), callback_data=f"game|accept|{game_id}"),
                InlineKeyboardButton(text=label("no", "Отказаться"), callback_data=f"game|decline|{game_id}"),
            ]
        ]
    )
    await ctx.reply(
        f"{e('duel' if kind == 'duel' else 'dice')} {await ctx.display(ctx.user.id)} вызывает {opponent} на {title}{stake}!\n"
        f"Ответ: «{'Дуэль' if kind == 'duel' else 'Кубы'} да» или «нет». Вызов живёт {INVITE_TTL // 60} минут.",
        markup,
    )


async def _pending_for(ctx: Ctx, kind: str):
    return await ctx.db.one(
        "SELECT * FROM duels WHERE chat_id=? AND kind=? AND state='wait' AND a_id!=? AND (b_id=? OR b_id IS NULL) "
        "AND created_at>? ORDER BY id DESC",
        (ctx.chat_id, kind, ctx.user.id, ctx.user.id, now() - INVITE_TTL),
    )


async def _answer(ctx: Ctx, kind: str, accept: bool) -> None:
    game = await _pending_for(ctx, kind)
    if game is None:
        raise ctx.fail("Вам никто не бросал вызов.")
    await _respond(ctx.app, ctx, game, ctx.user.id, accept)


async def _cancel(ctx: Ctx, kind: str) -> None:
    game = await ctx.db.one(
        "SELECT * FROM duels WHERE chat_id=? AND kind=? AND state IN ('wait','active') AND (a_id=? OR b_id=?) ORDER BY id DESC",
        (ctx.chat_id, kind, ctx.user.id, ctx.user.id),
    )
    if game is None:
        raise ctx.fail("Активных игр у вас нет.")
    if game["state"] == "wait":
        await ctx.db.execute("UPDATE duels SET state='cancelled' WHERE id=?", (game["id"],))
        await ctx.done("Вызов отменён.")
        return
    await _surrender(ctx, game)


# дуэль
def _hit_chance(aim: int) -> float:
    return min(0.95, BASE_HIT + aim * AIM_STEP)


def _duel_state(game) -> dict:
    return json.loads(game["data"]) if game["data"] else {}


async def _save(app: App, game_id: int, data: dict) -> None:
    await app.db.execute("UPDATE duels SET data=? WHERE id=?", (json.dumps(data), game_id))


def _duel_markup(game_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=label("duel", "Выстрел"), callback_data=f"game|shoot|{game_id}"),
                InlineKeyboardButton(text=label("aim", "Прицелиться"), callback_data=f"game|aim|{game_id}"),
                InlineKeyboardButton(text=label("no", "Сбросить прицел"), callback_data=f"game|drop|{game_id}"),
            ]
        ]
    )


async def _duel_text(app: App, game, data: dict, note: str = "") -> str:
    a, b = game["a_id"], game["b_id"]
    gold = f" · ставка {wallet.fmt('gold', game['bet'])}" if game["bet"] else ""
    turn = await app.display(game["chat_id"], data["turn"])
    return (
        f"{e('duel')} <b>Дуэль</b>{gold}\n"
        f"{await app.display(game['chat_id'], a)} ({e('aim')} {data['aim'][str(a)]}) против "
        f"{await app.display(game['chat_id'], b)} ({e('aim')} {data['aim'][str(b)]})\n"
        f"Ход: {turn} · шанс попадания {int(_hit_chance(data['aim'][str(data['turn'])]) * 100)}%" + (f"\n\n{note}" if note else "")
    )


async def _spend(app: App, game, data: dict, user_id: int, share: float, note: str) -> bool:
    """Списывает долю ставки целым числом; дробная часть копится в остатке."""
    if not game["bet"]:
        return True
    rest = data["rest"].get(str(user_id), 0.0) + game["bet"] * share
    whole = int(rest)
    if whole and not await wallet.change(app.db, user_id, "gold", -whole, note):
        return False
    data["rest"][str(user_id)] = rest - whole
    return True


async def _hold_stakes(app: App, game) -> bool:
    """Замораживает ставки обоих игроков; при нехватке у второго возвращает ставку первому."""
    a, b = game["a_id"], game["b_id"]
    if not await wallet.change(app.db, a, "gold", -game["bet"], f"ставка в игре с {b}"):
        await app.db.execute("UPDATE duels SET state='cancelled' WHERE id=?", (game["id"],))
        return False
    if not await wallet.change(app.db, b, "gold", -game["bet"], f"ставка в игре с {a}"):
        await wallet.change(app.db, a, "gold", game["bet"], "возврат ставки")
        await app.db.execute("UPDATE duels SET state='cancelled' WHERE id=?", (game["id"],))
        return False
    return True


async def _start_duel(app: App, game, ctx: Ctx | None, query: CallbackQuery | None, joiner: int) -> None:
    if game["b_id"] is None:
        await app.db.execute("UPDATE duels SET b_id=? WHERE id=?", (joiner, game["id"]))
    game = await app.db.one("SELECT * FROM duels WHERE id=?", (game["id"],))
    if game["bet"] and not await _hold_stakes(app, game):
        await _say(app, ctx, query, f"{e('no')} У участника не хватило Ирис-голд, дуэль отменена.")
        return
    first = random.choice((game["a_id"], game["b_id"]))
    data = {"aim": {str(game["a_id"]): 0, str(game["b_id"]): 0}, "turn": first, "shots": 0, "rest": {}}
    await app.db.execute("UPDATE duels SET state='active', data=? WHERE id=?", (json.dumps(data), game["id"]))
    text = await _duel_text(app, game, data, "Дуэль началась! «Выстрел», «Прицелиться» или «Сбросить прицел».")
    await _say(app, ctx, query, text, _duel_markup(game["id"]))


async def _say(app: App, ctx: Ctx | None, query: CallbackQuery | None, text: str, markup=None) -> None:
    if query is not None and query.message is not None:
        try:
            await query.message.edit_text(text, reply_markup=markup)
            return
        except TelegramAPIError:
            pass
    if ctx is not None:
        await ctx.send(text, markup)
    elif query is not None and query.message is not None:
        await app.bot.send_message(query.message.chat.id, text, reply_markup=markup)


async def _respond(app: App, ctx: Ctx | None, game, user_id: int, accept: bool, query: CallbackQuery | None = None) -> None:
    kind = game["kind"]
    if game["a_id"] == user_id or (game["b_id"] and game["b_id"] != user_id) or game["state"] != "wait":
        if query:
            await query.answer("Этот вызов не для вас.", show_alert=True)
        return
    if now() - game["created_at"] > INVITE_TTL:
        await app.db.execute("UPDATE duels SET state='cancelled' WHERE id=?", (game["id"],))
        await _say(app, ctx, query, f"{e('wait')} Вызов устарел.")
        return
    if not accept:
        await app.db.execute("UPDATE duels SET state='cancelled' WHERE id=?", (game["id"],))
        await _say(app, ctx, query, f"{e('no')} {await app.display(game['chat_id'], user_id)} отказался от игры.")
        return
    if game["bet"] and await wallet.balance(app.db, user_id, "gold") < game["bet"]:
        await _say(app, ctx, query, f"{e('no')} У вас не хватает Ирис-голд на такую ставку.")
        return
    if kind == "duel":
        await _start_duel(app, game, ctx, query, user_id)
    else:
        await _play_dice(app, game, ctx, query, user_id)


async def _finish_duel(app: App, game, data: dict, winner: int | None) -> str:
    chat_id, bet = game["chat_id"], game["bet"]
    await app.db.execute("UPDATE duels SET state='done', data=? WHERE id=?", (json.dumps(data), game["id"]))
    if winner is None:
        await record_draw(app, chat_id, "duel", bool(bet), (game["a_id"], game["b_id"]))
        return f"{e('duel')} Патроны кончились: <b>ничья</b>." + (" Ставки сгорают." if bet else "")
    loser = game["b_id"] if winner == game["a_id"] else game["a_id"]
    if bet:
        await wallet.change(app.db, winner, "gold", bet * 2, "выигрыш в золотой дуэли")
    await record(app, chat_id, "duel", bool(bet), winner, loser, bet)
    text = f"{e('trophy')} Победил {await app.display(chat_id, winner)}!" + (f" Выигрыш: {wallet.fmt('gold', bet * 2)}." if bet else "")
    extra = await _punish_loser(app, chat_id, loser, "duel_outcome", "дуэль")
    return text + (f"\n{extra}" if extra else "")


async def duel_action(app: App, game, user_id: int, action: str) -> tuple[str, bool, bool]:
    """Ход в дуэли. Возвращает (текст, дуэль_завершена, действие_отклонено)."""
    data = _duel_state(game)
    if user_id not in (game["a_id"], game["b_id"]):
        return f"{e('no')} Вы не участвуете в этой дуэли.", False, True
    if data["turn"] != user_id:
        return f"{e('wait')} Сейчас не ваш ход.", False, True
    other = game["b_id"] if user_id == game["a_id"] else game["a_id"]
    key = str(user_id)
    if action == "aim":
        if data["aim"][key] >= AIM_MAX:
            return f"{e('aim')} Прицел уже на максимуме.", False, True
        if not await _spend(app, game, data, user_id, AIM_COST, "прицел в золотой дуэли"):
            return f"{e('no')} Не хватает Ирис-голд на прицеливание.", False, True
        data["aim"][key] += 1
        data["turn"] = other
        await _save(app, game["id"], data)
        return await _duel_text(app, game, data, f"{e('aim')} Прицел улучшен."), False, False
    if action == "drop":
        if not await _spend(app, game, data, user_id, RESET_COST, "сброс прицела в золотой дуэли"):
            return f"{e('no')} Не хватает Ирис-голд на сброс прицела.", False, True
        data["aim"][str(other)] = 0
        data["turn"] = other
        await _save(app, game["id"], data)
        return await _duel_text(app, game, data, f"{e('shield')} Прицел соперника сбит."), False, False
    data["shots"] += 1
    if random.random() < _hit_chance(data["aim"][key]):
        return await _finish_duel(app, game, data, user_id), True, False
    data["aim"][key] = 0
    if data["shots"] >= SHOTS_LIMIT:
        return await _finish_duel(app, game, data, None), True, False
    data["turn"] = other
    await _save(app, game["id"], data)
    return await _duel_text(app, game, data, f"{e('wait')} Мимо!"), False, False


async def _surrender(ctx: Ctx, game) -> None:
    data = _duel_state(game) if game["kind"] == "duel" else {"rest": {}}
    if game["bet"]:
        await _spend(ctx.app, game, data, ctx.user.id, CANCEL_COST, "штраф за отмену дуэли")
    other = game["b_id"] if ctx.user.id == game["a_id"] else game["a_id"]
    if game["kind"] == "duel":
        text = await _finish_duel(ctx.app, game, data, other)
        await ctx.reply(f"{e('no')} {await ctx.display(ctx.user.id)} сдался.\n{text}")
    else:
        await ctx.db.execute("UPDATE duels SET state='cancelled' WHERE id=?", (game["id"],))
        await ctx.done("Игра отменена.")


async def _duel_command(ctx: Ctx, action: str) -> None:
    game = await ctx.db.one(
        "SELECT * FROM duels WHERE chat_id=? AND kind='duel' AND state='active' AND (a_id=? OR b_id=?) ORDER BY id DESC",
        (ctx.chat_id, ctx.user.id, ctx.user.id),
    )
    if game is None:
        raise ctx.fail("Вы сейчас не в дуэли.")
    text, finished, refused = await duel_action(ctx.app, game, ctx.user.id, action)
    await ctx.reply(text, None if finished or refused else _duel_markup(game["id"]))


@router.cmd("дуэль", "золотая дуэль", key="дуэль", scope="group")
async def duel(ctx: Ctx):
    word = norm(ctx.tokens[0]) if ctx.tokens else ""
    if word in ("да", "нет", "отмена"):
        if word == "отмена":
            await _cancel(ctx, "duel")
        else:
            await _answer(ctx, "duel", word == "да")
        return
    await _invite(ctx, "duel", False)


@router.cmd("кто дуэль", key="дуэль", scope="group")
async def duel_open(ctx: Ctx):
    await _invite(ctx, "duel", True)


@router.cmd("выстрел", key="играть в дуэль", scope="group")
async def shoot(ctx: Ctx):
    await _duel_command(ctx, "shoot")


@router.cmd("прицелиться", key="играть в дуэль", scope="group")
async def aim(ctx: Ctx):
    await _duel_command(ctx, "aim")


@router.cmd("сбросить прицел", "сбить прицел", key="играть в дуэль", scope="group")
async def drop_aim(ctx: Ctx):
    await _duel_command(ctx, "drop")


@router.cmd("дуэли исход", "дуэль исход", key="исход дуэли", scope="group")
async def duel_outcome(ctx: Ctx):
    await _outcome_setting(ctx, "duel_outcome")


@router.cmd("дуэли стата", key="статистика дуэлей", scope="group")
async def duel_stats(ctx: Ctx):
    await _stats(ctx, "duel", False, "Дуэли")


@router.cmd("золотые дуэли стата", key="статистика дуэлей", scope="group")
async def duel_gold_stats(ctx: Ctx):
    await _stats(ctx, "duel", True, "Золотые дуэли")


@router.cmd("дуэли сброс", "сброс дуэлей", key="сброс дуэлей", need_prefix=True, scope="group")
async def duel_reset(ctx: Ctx):
    await _reset_stats(ctx, "duel")


# кубы
async def _play_dice(app: App, game, ctx: Ctx | None, query: CallbackQuery | None, joiner: int) -> None:
    chat_id, bet = game["chat_id"], game["bet"]
    if game["b_id"] is None:
        await app.db.execute("UPDATE duels SET b_id=? WHERE id=?", (joiner, game["id"]))
        game = await app.db.one("SELECT * FROM duels WHERE id=?", (game["id"],))
    a, b = game["a_id"], game["b_id"]
    if bet and not await _hold_stakes(app, game):
        await _say(app, ctx, query, f"{e('no')} У участника не хватило Ирис-голд, игра отменена.")
        return
    await app.db.execute("UPDATE duels SET state='active' WHERE id=?", (game["id"],))
    await _say(app, ctx, query, f"{e('dice')} {await app.display(chat_id, a)} и {await app.display(chat_id, b)} бросают кубики…")
    first = await app.bot.send_dice(chat_id, emoji="🎲")
    second = await app.bot.send_dice(chat_id, emoji="🎲")
    await asyncio.sleep(DICE_DELAY)
    one, two = first.dice.value, second.dice.value
    await app.db.execute("UPDATE duels SET state='done' WHERE id=?", (game["id"],))
    header = f"{e('dice')} {await app.display(chat_id, a)}: <b>{one}</b> · {await app.display(chat_id, b)}: <b>{two}</b>\n"
    if one == two:
        if bet:
            for user_id in (a, b):
                await wallet.change(app.db, user_id, "gold", bet, "возврат ставки за ничью")
        await record_draw(app, chat_id, "dice", bool(bet), (a, b))
        await app.bot.send_message(chat_id, header + f"{e('wait')} Ничья" + (", ставки возвращены." if bet else "."))
        return
    winner, loser = (a, b) if one > two else (b, a)
    if bet:
        await wallet.change(app.db, winner, "gold", bet * 2, "выигрыш в золотых кубах")
    await record(app, chat_id, "dice", bool(bet), winner, loser, bet)
    text = (
        header
        + f"{e('trophy')} Побеждает {await app.display(chat_id, winner)}!"
        + (f" Выигрыш: {wallet.fmt('gold', bet * 2)}." if bet else "")
    )
    extra = await _punish_loser(app, chat_id, loser, "dice_outcome", "кубы")
    await app.bot.send_message(chat_id, text + (f"\n{extra}" if extra else ""))


@router.cmd("кубы", "кубики", key="кубы", scope="group")
async def dice(ctx: Ctx):
    word = norm(ctx.tokens[0]) if ctx.tokens else ""
    if word in ("да", "нет", "отмена"):
        if word == "отмена":
            await _cancel(ctx, "dice")
        else:
            await _answer(ctx, "dice", word == "да")
        return
    await _invite(ctx, "dice", False)


@router.cmd("кто кубы", "кто кубики", key="кубы", scope="group")
async def dice_open(ctx: Ctx):
    await _invite(ctx, "dice", True)


@router.cmd("кубы исход", "кубики исход", key="кубы", scope="group")
async def dice_outcome(ctx: Ctx):
    await _outcome_setting(ctx, "dice_outcome")


@router.cmd("кубы стата", "кубики стата", key="кубы", scope="group")
async def dice_stats(ctx: Ctx):
    await _stats(ctx, "dice", False, "Кубы")


@router.cmd("золотые кубы стата", key="кубы", scope="group")
async def dice_gold_stats(ctx: Ctx):
    await _stats(ctx, "dice", True, "Золотые кубы")


@router.cmd("кубы сброс", "сброс кубов", "кубики сброс", "сброс кубиков", key="кубы", need_prefix=True, scope="group")
async def dice_reset(ctx: Ctx):
    await _reset_stats(ctx, "dice")


# кнопки
async def game_callback(app: App, query: CallbackQuery) -> bool:
    data = query.data or ""
    if not data.startswith("game|"):
        return False
    _, act, raw_id = data.split("|")
    game = await app.db.one("SELECT * FROM duels WHERE id=?", (int(raw_id),))
    if game is None:
        await query.answer("Игра уже закончилась.", show_alert=True)
        return True
    await targets.remember(app, query.from_user)
    if act in ("accept", "decline"):
        await _respond(app, None, game, query.from_user.id, act == "accept", query)
        await query.answer()
        return True
    if game["state"] != "active" or game["kind"] != "duel":
        await query.answer("Дуэль уже закончилась.", show_alert=True)
        return True
    text, finished, refused = await duel_action(app, game, query.from_user.id, act)
    if refused:
        await query.answer(text.split(" ", 1)[1][:180], show_alert=True)
        return True
    if query.message is not None:
        with contextlib.suppress(TelegramAPIError):
            await query.message.edit_text(text, reply_markup=None if finished else _duel_markup(game["id"]))
    await query.answer()
    return True
