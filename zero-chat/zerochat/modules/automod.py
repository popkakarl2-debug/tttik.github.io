"""Автоматические наказания: ссылки, капс, стикеры, голосовые, медленный режим, мат, каналы."""

import contextlib
import logging
import re
import time
from collections import defaultdict, deque
from pathlib import Path

from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

from ..core.context import App, Ctx, rank_of
from ..core.db import now
from ..core.router import Router
from ..core.util import esc, norm
from . import triggers

log = logging.getLogger("zero")

router = Router("автонаказания", "Автоматические наказания", "автомодерация")

BADWORDS = Path(__file__).resolve().parent.parent / "data" / "badwords.txt"
_URL = re.compile(
    r"(?:https?://|www\.)\S+|(?<![\w@])(?:[\w-]+\.)+(?:ru|com|net|org|io|me|xyz|su|info|cc|tk|top|site|online|club|app|dev|gg)\b\S*", re.I
)
_INVITE = re.compile(r"(?:t\.me|telegram\.me|telegram\.dog)/(?:\+|joinchat/)\S+", re.I)
_TG_LINK = re.compile(r"(?:t\.me|telegram\.me|telegram\.dog)/\S+|(?<![\w])@[A-Za-z][\w]{4,}", re.I)
_LATIN = str.maketrans("abcehkmoptyx", "авсенкмортух")

_streak: dict[tuple[int, int], int] = defaultdict(int)
_recent: dict[tuple[int, int], deque] = defaultdict(deque)
_bad_re: re.Pattern | None = None


def bad_pattern() -> re.Pattern | None:
    global _bad_re
    if _bad_re is None and BADWORDS.exists():
        roots = [w.strip() for w in BADWORDS.read_text(encoding="utf-8").splitlines() if w.strip() and not w.startswith("#")]
        if roots:
            _bad_re = re.compile(r"\w*(?:" + "|".join(map(re.escape, roots)) + r")\w*", re.I)
    return _bad_re


def link_kinds(message: Message) -> set[str]:
    text = message.text or message.caption or ""
    ents = message.entities or message.caption_entities or []
    extra = [en.url for en in ents if en.type == "text_link" and en.url]
    found: set[str] = set()
    blob = " ".join([text, *extra])
    if _INVITE.search(blob):
        found.add("чаты")
    if _TG_LINK.search(blob):
        found.add("теги")
    cleaned = _TG_LINK.sub(" ", blob)
    if _URL.search(cleaned):
        found.add("сайты")
    return found


def caps_ratio(text: str) -> tuple[float, int]:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return 0.0, 0
    upper = sum(1 for c in letters if c.isupper())
    return upper / len(letters) * 100, len(text)


async def punish_violation(app: App, message: Message, event: str, reason: str, default: dict) -> bool:
    chat_id = message.chat.id
    user_id = message.from_user.id
    with contextlib.suppress(TelegramAPIError):
        await message.delete()
    if await triggers.fire(app, chat_id, event, user_id, reason):
        return True
    action = dict(default)
    action["reason"] = reason
    try:
        notice = await triggers.execute(app, chat_id, user_id, action)
    except TelegramAPIError as exc:
        log.warning("автонаказание %s: %s", event, exc)
        return True
    await app.bot.send_message(chat_id, notice, message_thread_id=message.message_thread_id if message.is_topic_message else None)
    return True


async def link_exempt(app: App, message: Message, settings: dict) -> bool:
    chat_id, user_id = message.chat.id, message.from_user.id
    row = await app.db.one("SELECT first_seen, plus FROM chat_members WHERE chat_id=? AND user_id=?", (chat_id, user_id))
    if not row:
        return False
    days = settings.get("links_days")
    if days and now() - row["first_seen"] >= days * 86400:
        return True
    plus = settings.get("links_plus")
    return bool(plus and row["plus"] >= plus)


async def inspect(app: App, message: Message) -> bool:
    """Проверка сообщения обычного участника. True — сообщение удалено/обработано."""
    user = message.from_user
    chat_id = message.chat.id
    if user is None or message.chat.type == "private":
        return False
    settings = await app.db.settings(chat_id)
    if not settings:
        return False
    if await rank_of(app, chat_id, user.id) >= 1:
        return False
    text = message.text or message.caption or ""
    key = (chat_id, user.id)

    if message.sender_chat and message.sender_chat.id != chat_id and settings.get("no_channels"):
        try:
            await message.delete()
            await app.bot.ban_chat_sender_chat(chat_id, message.sender_chat.id)
        except TelegramAPIError:
            pass
        return True

    if message.via_bot and not settings.get("guest_bots", True):
        allowed = settings.get("guest_allow", [])
        if (message.via_bot.username or "").lower() not in allowed:
            return await punish_violation(
                app, message, "гостевые боты", "Использование гостевых ботов запрещено", {"kind": "ban", "seconds": None}
            )

    if settings.get("no_voice") and (message.voice or message.video_note):
        return await punish_violation(app, message, "гс", "Голосовые сообщения запрещены", {"kind": "warn"})

    limit = settings.get("stickers_limit")
    if limit:
        if message.sticker or message.animation:
            _streak[key] += 1
            if _streak[key] >= limit:
                _streak[key] = 0
                return await punish_violation(app, message, "стикеры", "Отправлять стикеры запрещено", {"kind": "warn"})
        elif text or message.photo or message.video:
            _streak[key] = 0

    if text:
        link_flags = {
            "чаты": settings.get("allow_chats", True),
            "сайты": settings.get("allow_sites", True),
            "теги": settings.get("allow_tags", True),
        }
        if not all(link_flags.values()):
            kinds = link_kinds(message)
            blocked = {k for k in kinds if not link_flags[k]}
            if blocked and not await link_exempt(app, message, settings):
                allowed = {r["link"] for r in await app.db.all("SELECT link FROM allowed_links WHERE chat_id=?", (chat_id,))}
                lowered = text.lower()
                if not any(a in lowered for a in allowed):
                    return await punish_violation(app, message, "ссылки", "Ссылки запрещены", {"kind": "warn"})

        caps = settings.get("caps")
        if caps:
            ratio, length = caps_ratio(text)
            if length >= caps["min"] and ratio >= caps["percent"]:
                return await punish_violation(app, message, "капс", "Слишком много капса в сообщении", {"kind": "warn"})

        if settings.get("mats"):
            pattern = bad_pattern()
            if pattern and pattern.search(norm(text).translate(_LATIN)):
                return await punish_violation(app, message, "маты", "Нецензурная лексика", {"kind": "warn"})

    slow = settings.get("slow")
    if slow:
        window = _recent[key]
        moment = time.monotonic()
        while window and moment - window[0] > slow["seconds"]:
            window.popleft()
        window.append(moment)
        if len(window) > slow["count"]:
            window.clear()
            return await punish_violation(app, message, "мр", "Нарушен медленный режим", {"kind": "warn"})
    return False


# настройки
async def _flag(ctx: Ctx, key: str, value: bool, text: str) -> None:
    await ctx.db.put(ctx.chat_id, key, value)
    await ctx.done(text)


@router.cmd("-маты", key="маты", rank=3, scope="chat")
async def mats_on(ctx: Ctx):
    await _flag(ctx, "mats", True, "Фильтр сквернословия включён.")


@router.cmd("+маты", key="маты", rank=3, scope="chat")
async def mats_off(ctx: Ctx):
    await _flag(ctx, "mats", False, "Фильтр сквернословия выключен.")


@router.cmd("+гс", key="гс", rank=3, scope="chat")
async def voice_allow(ctx: Ctx):
    await _flag(ctx, "no_voice", False, "Голосовые и кружки разрешены.")


@router.cmd("-гс", key="гс", rank=3, scope="chat")
async def voice_deny(ctx: Ctx):
    await _flag(ctx, "no_voice", True, "Голосовые и кружки запрещены (нарушение — предупреждение).")


def _link_switch(name: str, setting: str, allow: bool):
    async def handler(ctx: Ctx):
        await _flag(ctx, setting, allow, f"Ссылки на {name}: {'разрешены' if allow else 'запрещены'}.")

    return handler


for _title, _flag_key in (("частные чаты", "allow_chats"), ("сторонние сайты", "allow_sites"), ("ресурсы Telegram", "allow_tags")):
    _word = {"allow_chats": "чаты", "allow_sites": "сайты", "allow_tags": "теги"}[_flag_key]
    router.cmd(f"+{_word}", key="ссылки", rank=3, scope="chat")(_link_switch(_title, _flag_key, True))
    router.cmd(f"-{_word}", key="ссылки", rank=3, scope="chat")(_link_switch(_title, _flag_key, False))


@router.cmd("+ссылки", key="ссылки", rank=3, scope="chat")
async def links_allow_all(ctx: Ctx):
    for key in ("allow_chats", "allow_sites", "allow_tags"):
        await ctx.db.put(ctx.chat_id, key, True)
    await ctx.done("Все ссылки разрешены.")


@router.cmd("-ссылки", key="ссылки", rank=3, scope="chat")
async def links_deny_all(ctx: Ctx):
    for key in ("allow_chats", "allow_sites", "allow_tags"):
        await ctx.db.put(ctx.chat_id, key, False)
    await ctx.done("Все ссылки запрещены. Исключения: «!Разрешить ссылку», «Ссылки срок», «Ссылки рейтинг».")


@router.cmd("+боты", key="ссылки", rank=3, scope="chat")
async def bots_allow(ctx: Ctx):
    await _flag(ctx, "no_bots", False, "Приглашать ботов можно.")


@router.cmd("-боты", key="ссылки", rank=3, scope="chat")
async def bots_deny(ctx: Ctx):
    await _flag(ctx, "no_bots", True, "Приглашать ботов запрещено.")


@router.cmd("ссылки срок", key="ссылки", rank=3, scope="chat")
async def links_days(ctx: Ctx):
    if not ctx.tokens or not ctx.tokens[0].isdigit():
        raise ctx.fail("Укажите число дней: «Ссылки срок 7». 0 — выключить.")
    days = int(ctx.tokens[0])
    if days:
        await ctx.db.put(ctx.chat_id, "links_days", days)
        await ctx.done(f"Ссылки разрешены тем, кто в чате дольше {days} дн.")
    else:
        await ctx.db.drop(ctx.chat_id, "links_days")
        await ctx.done("Исключение по сроку убрано.")


@router.cmd("ссылки рейтинг", key="ссылки", rank=3, scope="chat")
async def links_rating(ctx: Ctx):
    if not ctx.tokens or not ctx.tokens[0].isdigit():
        raise ctx.fail("Укажите число плюсов: «Ссылки рейтинг 20». 0 — выключить.")
    n = int(ctx.tokens[0])
    if n:
        await ctx.db.put(ctx.chat_id, "links_plus", n)
        await ctx.done(f"Ссылки разрешены тем, у кого {n}+ плюсов.")
    else:
        await ctx.db.drop(ctx.chat_id, "links_plus")
        await ctx.done("Исключение по рейтингу убрано.")


@router.cmd("разрешить ссылку", key="ссылки", rank=3, scope="chat", need_prefix=True)
async def link_allow(ctx: Ctx):
    link = ctx.args.strip().lower()
    link = re.sub(r"^https?://", "", link).rstrip("/")
    if not link:
        raise ctx.fail("Укажите ссылку.")
    await ctx.db.execute("INSERT OR IGNORE INTO allowed_links(chat_id, link) VALUES(?,?)", (ctx.chat_id, link))
    await ctx.done(f"Ссылка <code>{esc(link)}</code> разрешена.")


@router.cmd("удалить ссылку", key="ссылки", rank=3, scope="chat", need_prefix=True)
async def link_remove(ctx: Ctx):
    link = re.sub(r"^https?://", "", ctx.args.strip().lower()).rstrip("/")
    await ctx.db.execute("DELETE FROM allowed_links WHERE chat_id=? AND link=?", (ctx.chat_id, link))
    await ctx.done("Ссылка убрана из списка разрешённых.")


@router.cmd("+медленный режим", key="медленный режим", rank=3, scope="chat")
async def slow_on(ctx: Ctx):
    t = ctx.tokens
    if len(t) < 2 or not (t[0].isdigit() and t[1].isdigit()) or int(t[0]) < 1 or int(t[1]) < 1:
        raise ctx.fail("Формат: «+Медленный режим 3 60» — не больше 3 сообщений за 60 секунд.")
    await ctx.db.put(ctx.chat_id, "slow", {"count": int(t[0]), "seconds": int(t[1])})
    await ctx.done(f"Медленный режим: до {t[0]} сообщений за {t[1]} с.")


@router.cmd("-медленный режим", key="медленный режим", rank=3, scope="chat")
async def slow_off(ctx: Ctx):
    await ctx.db.drop(ctx.chat_id, "slow")
    await ctx.done("Медленный режим выключен.")


@router.cmd("+гостевые боты", key="гостевые боты", rank=3, scope="chat")
async def guest_on(ctx: Ctx):
    await _flag(ctx, "guest_bots", True, "Гостевых ботов вызывать можно.")


@router.cmd("-гостевые боты", key="гостевые боты", rank=3, scope="chat")
async def guest_off(ctx: Ctx):
    await _flag(ctx, "guest_bots", False, "Гостевых ботов вызывать нельзя.")


async def _guest_toggle(ctx: Ctx, allow: bool) -> None:
    username = ctx.args.lstrip("@").strip().lower().split("/")[-1]
    if not username:
        raise ctx.fail("Укажите бота: «+гостевой бот @имя».")
    allowed = list(await ctx.setting("guest_allow", []))
    if allow and username not in allowed:
        allowed.append(username)
    if not allow and username in allowed:
        allowed.remove(username)
    await ctx.db.put(ctx.chat_id, "guest_allow", allowed)
    await ctx.done(f"Бот @{esc(username)}: {'разрешён' if allow else 'не разрешён'}.")


@router.cmd("+гостевой бот", "+гостьбот", key="гостевые боты", rank=3, scope="chat")
async def guest_allow(ctx: Ctx):
    await _guest_toggle(ctx, True)


@router.cmd("-гостевой бот", "-гостьбот", key="гостевые боты", rank=3, scope="chat")
async def guest_deny(ctx: Ctx):
    await _guest_toggle(ctx, False)


@router.cmd("-стикеры", key="стикеры", rank=3, scope="chat")
async def stickers_limit(ctx: Ctx):
    n = int(ctx.tokens[0]) if ctx.tokens and ctx.tokens[0].isdigit() else 1
    await ctx.db.put(ctx.chat_id, "stickers_limit", max(1, n))
    await ctx.done("Стикеры запрещены полностью." if n <= 1 else f"Нарушение — {n} стикера(ов) подряд.")


@router.cmd("+стикеры", key="стикеры", rank=3, scope="chat")
async def stickers_free(ctx: Ctx):
    await ctx.db.drop(ctx.chat_id, "stickers_limit")
    await ctx.done("Ограничения на стикеры сняты.")


@router.cmd("-капс", key="капс", rank=3, scope="chat")
async def caps_limit(ctx: Ctx):
    t = ctx.tokens
    percent = int(t[0]) if t and t[0].isdigit() else 80
    length = int(t[1]) if len(t) > 1 and t[1].isdigit() else 5
    if not 10 <= percent <= 100:
        raise ctx.fail("Процент капса — от 10 до 100.")
    await ctx.db.put(ctx.chat_id, "caps", {"percent": percent, "min": length})
    await ctx.done(f"Капс: от {percent}% в сообщениях длиннее {length} символов — нарушение.")


@router.cmd("+капс", key="капс", rank=3, scope="chat")
async def caps_free(ctx: Ctx):
    await ctx.db.drop(ctx.chat_id, "caps")
    await ctx.done("Ограничение на капс снято.")


@router.cmd("+каналы", key="унб", rank=3, scope="chat")
async def channels_on(ctx: Ctx):
    await _flag(ctx, "no_channels", False, "Писать от имени каналов разрешено.")


@router.cmd("-каналы", key="унб", rank=3, scope="chat")
async def channels_off(ctx: Ctx):
    await _flag(ctx, "no_channels", True, "Писать от имени каналов запрещено: такие сообщения удаляются, канал блокируется.")
