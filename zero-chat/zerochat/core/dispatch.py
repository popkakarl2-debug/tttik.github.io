import contextlib
import logging
import traceback

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError
from aiogram.types import CallbackQuery, Message

from ..emoji import e
from . import access, router
from .context import App, Ctx
from .errors import CommandError
from .targets import remember
from .track import ANON_ADMIN

log = logging.getLogger("zero")

BAD_REQUEST_HINTS = {
    "not enough rights": "У бота не хватает прав администратора для этого действия.",
    "chat_admin_required": "Боту нужны права администратора.",
    "can't remove chat owner": "Нельзя применить это к создателю чата Telegram.",
    "user is an administrator": "Telegram не даёт боту наказывать администраторов чата.",
    "can't restrict self": "Нельзя применить это к самому боту.",
    "user_not_participant": "Пользователя нет в чате.",
    "participant_id_invalid": "Не удалось найти такого пользователя в чате.",
    "message to delete not found": "Сообщение уже удалено.",
    "right_forbidden": "У бота недостаточно прав. Выдайте ему все права администратора.",
    "bot_channels_na": "Telegram не позволяет боту изменить права этого администратора.",
    "user_admin_invalid": "Telegram не позволяет боту изменить этого администратора.",
}


def explain(exc: TelegramAPIError) -> str:
    text = str(exc).lower()
    for needle, hint in BAD_REQUEST_HINTS.items():
        if needle in text:
            return hint
    return f"Telegram отклонил запрос: {exc.message if hasattr(exc, 'message') else exc}"


async def bind_chat(ctx: Ctx) -> None:
    chat = ctx.message.chat
    if chat.type != "private":
        ctx._chat_id = chat.id
        return
    bound = await ctx.db.scalar("SELECT bound_chat FROM users WHERE user_id=?", (ctx.user.id,))
    ctx._chat_id = bound


async def run(ctx: Ctx, command: router.Command) -> None:
    try:
        await access.check(ctx, command)
        await command.handler(ctx)
    except CommandError as exc:
        if not exc.silent and exc.text:
            await _safe_reply(ctx, exc.text)
    except TelegramForbiddenError as exc:
        log.warning("запрещено: %s", exc)
        if ctx._chat_id is not None:
            await _safe_reply(ctx, f"{e('no')} У бота нет прав на это действие.")
    except TelegramBadRequest as exc:
        log.warning("bad request в %s: %s", command.key, exc)
        await _safe_reply(ctx, f"{e('no')} {explain(exc)}")
    except TelegramAPIError as exc:
        log.warning("ошибка Telegram в %s: %s", command.key, exc)
        await _safe_reply(ctx, f"{e('no')} {explain(exc)}")
    except Exception:
        log.error("сбой в команде %s\n%s", command.key, traceback.format_exc())
        await _safe_reply(ctx, f"{e('no')} Что-то пошло не так. Попробуйте позже.")


async def _safe_reply(ctx: Ctx, text: str) -> None:
    with contextlib.suppress(TelegramAPIError):
        await ctx.reply(text)


async def prefix_filter(app: App, message: Message, parsed: router.Parsed) -> router.Parsed | None:
    """Обязательный премиум-префикс чата: без него команды не срабатывают."""
    if message.chat.type == "private":
        return parsed
    prefix = await app.db.get(message.chat.id, "cmd_prefix")
    if not prefix or parsed.prefixed:
        return parsed
    text = (message.text or message.caption or "").strip()
    if text.lower().startswith(prefix.lower()):
        rest = text[len(prefix) :].strip()
        if rest:
            again = router.parse(rest, app.username)
            again.prefixed = True
            again.bangs = max(again.bangs, 1)
            return again
    return None


async def handle_message(app: App, message: Message, *, business: bool = False) -> bool:
    """Возвращает True, если сообщение было командой."""
    user = message.from_user
    if user is None or user.is_bot or user.id == ANON_ADMIN:
        return False
    if message.chat.type == "channel":
        return False

    text = message.text or message.caption
    if not text or (business and not text.lstrip().startswith("!")):
        return False
    parsed = router.parse(text, app.username)
    parsed = await prefix_filter(app, message, parsed)
    if parsed is None:
        return False
    found = app.registry.match(parsed)
    if found is None:
        return False
    command, used, match = found
    if command.need_prefix and not parsed.prefixed:
        return False

    ctx = Ctx(
        app=app, message=message, user=user, command=command, prefixed=parsed.prefixed, bangs=parsed.bangs, match=match, parsed=parsed
    )
    await bind_chat(ctx)
    private = ctx.is_private
    if command.scope == "private" and not private:
        return False
    if command.scope == "group" and private:
        await _safe_reply(ctx, f"{e('no')} Эта команда работает только в чате.")
        return True
    if command.scope == "chat" and ctx._chat_id is None:
        await _safe_reply(ctx, f"{e('no')} Команда работает в чате. В личных сообщениях сначала привяжите чат: «!привязать {{код чата}}».")
        return True

    fill_args(ctx, parsed, used)
    ctx.phrase = " ".join(t[0] for t in parsed.tokens[:used]).lower()
    await run(ctx, command)
    return True


def fill_args(ctx: Ctx, parsed: router.Parsed, used: int) -> None:
    if used and used <= len(parsed.tokens):
        end = parsed.tokens[used - 1][2]
        rest = parsed.body[end:]
    elif used == 0:
        rest = parsed.body if ctx.match is None else ""
    else:
        rest = ""
    first, _, tail = rest.lstrip(" \t").partition("\n")
    ctx.args = first.strip()
    ctx.extra = tail.strip()


async def handle_callback(app: App, query: CallbackQuery) -> bool:
    """Повторный запуск команды по кнопке листания."""
    data = query.data or ""
    if not data.startswith("pg|") or query.message is None:
        return False
    _, base, page, extra = (data.split("|") + [""])[:4]
    text = f"{base.replace('_', ' ')} {extra + ' ' if extra else ''}{page}"
    parsed = router.parse(text, app.username)
    found = app.registry.match(parsed)
    if found is None:
        await query.answer("Список устарел", show_alert=False)
        return True
    command, used, match = found
    await remember(app, query.from_user)
    ctx = Ctx(
        app=app,
        message=query.message,
        user=query.from_user,
        command=command,
        prefixed=True,
        bangs=1,
        match=match,
        callback=query,
        parsed=parsed,
    )
    await bind_chat(ctx)
    fill_args(ctx, parsed, used)
    await run(ctx, command)
    await query.answer()
    return True
