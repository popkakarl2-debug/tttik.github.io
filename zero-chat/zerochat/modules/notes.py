"""Закладки, заметки и таймеры."""

import logging
import re
from datetime import datetime, timedelta

from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

from ..core import access, dispatch, pager, targets
from ..core.context import App, Ctx
from ..core.db import now
from ..core.router import Router
from ..core.synthetic import message_from
from ..core.util import MSK, esc, fmt_dt, human_period, parse_period
from ..emoji import e
from .bonuses import pay
from .common import is_on, is_vip
from .ranks_mod import is_premium_chat

log = logging.getLogger("zero")

router = Router("закладки и заметки", "Закладки, заметки и таймеры", "закладки", "заметки", "таймеры")

TITLE_LIMIT = 40
NOTE_LIMIT = 4000
NOTES_MAX, NOTES_MAX_PREMIUM = 100, 1000
MEDIA_PRICE = 5
TIMERS_MAX, TIMERS_MAX_PREMIUM = 5, 20
TIMER_MIN, TIMER_MAX = 60, 365 * 86400
MEDIA_KINDS = ("photo", "document", "video", "animation", "audio")


def message_link(chat_id: int, username: str | None, message_id: int) -> str:
    if username:
        return f"https://t.me/{username}/{message_id}"
    return f"https://t.me/c/{str(chat_id).removeprefix('-100')}/{message_id}"


def _body_html(ctx: Ctx) -> str:
    """Всё после первой строки сообщения, с сохранением разметки."""
    html = ctx.message.html_text or ""
    return html.partition("\n")[2].strip()


async def _rank_or_author(ctx: Ctx, author_id: int) -> None:
    if author_id == ctx.user.id:
        return
    required = await access.requirement(ctx, ctx.command)
    await ctx.need_rank(max(1, required))


# закладки


async def _bookmark(ctx: Ctx, number: str):
    if not number.isdigit():
        raise ctx.fail("Укажите номер закладки.")
    row = await ctx.db.one("SELECT * FROM bookmarks WHERE chat_id=? AND num=?", (ctx.chat_id, int(number)))
    if row is None:
        raise ctx.fail(f"Закладки №{number} нет.")
    return row


async def _bookmark_lines(ctx: Ctx, rows, show_author: bool) -> list[str]:
    username = await ctx.db.scalar("SELECT username FROM chats WHERE chat_id=?", (ctx.chat_id,))
    lines = []
    for row in rows:
        link = message_link(ctx.chat_id, username, row["message_id"])
        author = f" · {await ctx.display(row['user_id'])}" if show_author else ""
        lines.append(f'<b>{row["num"]}.</b> <a href="{link}">{esc(row["title"])}</a>{author}')
    return lines


async def _bookmark_page(ctx: Ctx, command: str, title: str, rows, show_author: bool, extra: str = "") -> None:
    page, _ = pager.parse_page(ctx.tokens)
    part, page, pages = pager.slice_page(rows, page)
    lines = await _bookmark_lines(ctx, part, show_author)
    text = f"{e('bookmark')} <b>{title}</b> · {len(rows)}\n\n" + ("\n".join(lines) or "Пока пусто.")
    await ctx.reply(text, pager.keyboard(command, page, pages, extra), disable_web_page_preview=True)


@router.cmd("+закладка", key="добавить закладку", scope="group")
async def bookmark_add(ctx: Ctx):
    title = ctx.args.strip()
    if not title:
        raise ctx.fail("Формат: «+Закладка название» и описание на следующей строке.")
    if len(title) > TITLE_LIMIT:
        raise ctx.fail(f"Название не длиннее {TITLE_LIMIT} символов.")
    reply = ctx.reply_msg
    message_id = reply.message_id if reply else ctx.message.message_id
    number = await ctx.db.scalar("SELECT COALESCE(MAX(num),0)+1 FROM bookmarks WHERE chat_id=?", (ctx.chat_id,), 1)
    await ctx.db.execute(
        "INSERT INTO bookmarks(chat_id, num, user_id, title, message_id, body, created_at) VALUES(?,?,?,?,?,?,?)",
        (ctx.chat_id, number, ctx.user.id, title, message_id, _body_html(ctx)[:NOTE_LIMIT] or None, now()),
    )
    await ctx.done(f"Закладка №{number} «{esc(title)}» создана.")


@router.cmd("закладка", key="вызвать закладку", scope="group")
async def bookmark_show(ctx: Ctx):
    row = await _bookmark(ctx, ctx.args.split()[0] if ctx.args else "")
    username = await ctx.db.scalar("SELECT username FROM chats WHERE chat_id=?", (ctx.chat_id,))
    link = message_link(ctx.chat_id, username, row["message_id"])
    text = (
        f'{e("bookmark")} <b>Закладка №{row["num"]}</b> · <a href="{link}">{esc(row["title"])}</a>\n'
        f"{e('user')} {await ctx.display(row['user_id'])} · {fmt_dt(row['created_at'])}"
    )
    if row["body"]:
        text += f"\n\n{row['body']}"
    await ctx.reply(text, disable_web_page_preview=True)


@router.cmd("чатбук", key="чатбук", scope="group")
async def chatbook(ctx: Ctx):
    rows = await ctx.db.all("SELECT * FROM bookmarks WHERE chat_id=? AND hidden=0 ORDER BY num", (ctx.chat_id,))
    await _bookmark_page(ctx, "чатбук", "Чатбук", rows, show_author=True)


@router.cmd("мои закладки", key="вызвать закладку", scope="group")
async def my_bookmarks(ctx: Ctx):
    rows = await ctx.db.all("SELECT * FROM bookmarks WHERE chat_id=? AND user_id=? ORDER BY num", (ctx.chat_id, ctx.user.id))
    await _bookmark_page(ctx, "мои закладки", "Ваши закладки", rows, show_author=False)


@router.cmd("закладки", key="вызвать закладку", scope="group")
async def user_bookmarks(ctx: Ctx):
    person, _ = await targets.need(ctx)
    rows = await ctx.db.all("SELECT * FROM bookmarks WHERE chat_id=? AND user_id=? ORDER BY num", (ctx.chat_id, person.id))
    await _bookmark_page(ctx, "закладки", f"Закладки: {esc(person.name)}", rows, show_author=False, extra=str(person.id))


@router.cmd("удалить закладку", "-закладка", key="модерация закладок", scope="group")
async def bookmark_delete(ctx: Ctx):
    row = await _bookmark(ctx, ctx.args.split()[0] if ctx.args else "")
    await _rank_or_author(ctx, row["user_id"])
    await ctx.db.execute("DELETE FROM bookmarks WHERE id=?", (row["id"],))
    await ctx.done(f"Закладка №{row['num']} удалена.")


@router.cmd("исключить закладку", "убрать закладку", key="модерация закладок", scope="group")
async def bookmark_hide(ctx: Ctx):
    row = await _bookmark(ctx, ctx.args.split()[0] if ctx.args else "")
    await _rank_or_author(ctx, row["user_id"])
    await ctx.db.execute("UPDATE bookmarks SET hidden=1 WHERE id=?", (row["id"],))
    await ctx.done(f"Закладка №{row['num']} убрана из чатбука.")


@router.cmd(
    "+кладмен",
    "-кладмен",
    "вернуть кладмена",
    "освободить кладмена",
    "закрыть кладмена",
    "убрать кладмена",
    key="модерация закладок",
    rank=1,
    scope="group",
)
async def bookmarker_toggle(ctx: Ctx):
    person, _ = await targets.need(ctx)
    returned = is_on(ctx) or ctx.phrase.startswith(("вернуть", "освободить"))
    count = await ctx.db.count(
        "UPDATE bookmarks SET hidden=? WHERE chat_id=? AND user_id=?", (0 if returned else 1, ctx.chat_id, person.id)
    )
    verb = "возвращены в чатбук" if returned else "исключены из чатбука"
    await ctx.done(f"Закладки {await ctx.display(person.id)} {verb}: {count}.")


# заметки


async def _note(ctx: Ctx, key: str):
    """Заметка по номеру в списке или по названию."""
    key = key.strip()
    if not key:
        raise ctx.fail("Укажите название или номер заметки.")
    rows = await ctx.db.all("SELECT * FROM notes WHERE chat_id=? ORDER BY id", (ctx.chat_id,))
    if key.isdigit() and 0 < int(key) <= len(rows):
        return rows[int(key) - 1]
    wanted = key.lower().replace("ё", "е")
    for row in rows:
        if row["title"].lower().replace("ё", "е") == wanted:
            return row
    raise ctx.fail(f"Заметки «{esc(key)}» нет.")


def _media(message: Message) -> str | None:
    if message.photo:
        return f"photo:{message.photo[-1].file_id}"
    for kind in MEDIA_KINDS[1:]:
        item = getattr(message, kind, None)
        if item:
            return f"{kind}:{item.file_id}"
    return None


def _has_links(message: Message) -> bool:
    entities = message.entities or message.caption_entities or []
    return any(ent.type in ("url", "text_link") for ent in entities)


@router.cmd("+заметка", key="управление заметками", rank=1, scope="group")
async def note_add(ctx: Ctx):
    title = ctx.args.strip()
    body = _body_html(ctx)
    if not title or not (body or _media(ctx.message)):
        raise ctx.fail("Формат: «+Заметка название» и текст на следующей строке.")
    if len(title) > TITLE_LIMIT:
        raise ctx.fail(f"Название не длиннее {TITLE_LIMIT} символов.")
    if len(body) > NOTE_LIMIT:
        raise ctx.fail(f"Описание не длиннее {NOTE_LIMIT} символов.")
    limit = NOTES_MAX_PREMIUM if await is_premium_chat(ctx) else NOTES_MAX
    if await ctx.db.scalar("SELECT COUNT(*) FROM notes WHERE chat_id=?", (ctx.chat_id,), 0) >= limit:
        raise ctx.fail(f"Лимит заметок: {limit}.")
    if await ctx.db.one("SELECT 1 FROM notes WHERE chat_id=? AND lower(title)=lower(?)", (ctx.chat_id, title)):
        raise ctx.fail("Заметка с таким названием уже есть.")
    media = _media(ctx.message)
    if (media or _has_links(ctx.message)) and not await pay(ctx.app, ctx.user.id, ctx.chat_id, MEDIA_PRICE, "заметка со ссылкой"):
        raise ctx.fail(f"Ссылки и вложения в заметках стоят {MEDIA_PRICE} ирисок.")
    await ctx.db.execute(
        "INSERT INTO notes(chat_id, title, body, media, by_id, created_at) VALUES(?,?,?,?,?,?)",
        (ctx.chat_id, title, body, media, ctx.user.id, now()),
    )
    await ctx.done(f"Заметка «{esc(title)}» создана.")


@router.cmd("-заметка", key="управление заметками", rank=1, scope="group")
async def note_delete(ctx: Ctx):
    row = await _note(ctx, ctx.args)
    await ctx.db.execute("DELETE FROM notes WHERE id=?", (row["id"],))
    await ctx.done(f"Заметка «{esc(row['title'])}» удалена.")


@router.cmd("~заметка", key="управление заметками", rank=1, scope="group")
async def note_edit(ctx: Ctx):
    row = await _note(ctx, ctx.args)
    body = _body_html(ctx)
    if not body:
        raise ctx.fail("Новый текст пишите на следующей строке.")
    if len(body) > NOTE_LIMIT:
        raise ctx.fail(f"Описание не длиннее {NOTE_LIMIT} символов.")
    await ctx.db.execute("UPDATE notes SET body=? WHERE id=?", (body, row["id"]))
    await ctx.done(f"Заметка «{esc(row['title'])}» изменена.")


@router.cmd("~название заметки", key="управление заметками", rank=1, scope="group")
async def note_rename(ctx: Ctx):
    row = await _note(ctx, ctx.args)
    title = ctx.extra.strip().split("\n")[0].strip()
    if not title or len(title) > TITLE_LIMIT:
        raise ctx.fail(f"Новое название пишите на следующей строке, до {TITLE_LIMIT} символов.")
    await ctx.db.execute("UPDATE notes SET title=? WHERE id=?", (title, row["id"]))
    await ctx.done(f"Название изменено на «{esc(title)}».")


@router.cmd("текст заметки", key="управление заметками", rank=1, scope="group")
async def note_plain_text(ctx: Ctx):
    row = await _note(ctx, ctx.args)
    text = ctx.extra.strip()
    if not text or len(text) > NOTE_LIMIT:
        raise ctx.fail("Новый текст пишите на следующей строке.")
    await ctx.db.execute("UPDATE notes SET body=? WHERE id=?", (esc(text), row["id"]))
    await ctx.done(f"Текст заметки «{esc(row['title'])}» заменён.")


@router.cmd("заметки", key="вызов списка заметок", scope="group")
async def notes_list(ctx: Ctx):
    page, _ = pager.parse_page(ctx.tokens)
    rows = await ctx.db.all("SELECT title FROM notes WHERE chat_id=? ORDER BY id", (ctx.chat_id,))
    part, page, pages = pager.slice_page(rows, page)
    start = (page - 1) * pager.PER_PAGE
    lines = [f"<b>{start + i}.</b> {esc(row['title'])}" for i, row in enumerate(part, 1)]
    text = f"{e('note')} <b>Заметки</b> · {len(rows)}\n\n" + ("\n".join(lines) or "Заметок пока нет.")
    await ctx.reply(text, pager.keyboard("заметки", page, pages))


@router.cmd("заметка", key="вызвать заметку", scope="group")
async def note_show(ctx: Ctx):
    row = await _note(ctx, ctx.args)
    text = f"{e('note')} <b>{esc(row['title'])}</b>\n\n{row['body']}".strip()
    if row["media"]:
        kind, file_id = row["media"].split(":", 1)
        sender = getattr(ctx.bot, f"send_{kind}")
        try:
            await sender(ctx.message.chat.id, file_id, caption=text[:1024])
            return
        except TelegramAPIError:
            log.warning("не удалось отправить вложение заметки %s", row["id"])
    await ctx.reply(text)


# таймеры

DATE_RE = re.compile(r"^(\d{1,2})\.(\d{1,2})(?:\.(\d{2}|\d{4}))?$")
TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


def parse_moment(tokens: list[str]) -> int | None:
    """«дд.мм.гг чч:мм» с любыми пропущенными частями. Время московское."""
    today = datetime.now(MSK)
    day = month = year = None
    hour = minute = None
    for token in tokens:
        if m := DATE_RE.match(token):
            day, month = int(m.group(1)), int(m.group(2))
            if m.group(3):
                year = int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0)
        elif m := TIME_RE.match(token):
            hour, minute = int(m.group(1)), int(m.group(2))
        else:
            return None
    if day is None and hour is None:
        return None
    try:
        if day is None:
            moment = today.replace(hour=hour, minute=minute, second=0, microsecond=0)
            return int((moment if moment > today else moment + timedelta(days=1)).timestamp())
        moment = datetime(year or today.year, month, day, hour or 0, minute or 0, tzinfo=MSK)
        if year is None and moment <= today:
            moment = moment.replace(year=today.year + 1)
        return int(moment.timestamp())
    except ValueError:
        return None


async def _timer_access(ctx: Ctx) -> int:
    if await ctx.rank() < 1 and not await is_vip(ctx):
        raise ctx.fail("Таймеры доступны модераторам и VIP.")
    limit = TIMERS_MAX_PREMIUM if await is_premium_chat(ctx) else TIMERS_MAX
    if await ctx.db.scalar("SELECT COUNT(*) FROM timers WHERE chat_id=?", (ctx.chat_id,), 0) >= limit:
        raise ctx.fail(f"В чате уже {limit} таймеров — это максимум.")
    return limit


async def _timer_create(ctx: Ctx, fire_at: int) -> None:
    command = ctx.extra.strip()
    if not command:
        raise ctx.fail("Команду или текст пишите на следующей строке.")
    delay = fire_at - now()
    if not TIMER_MIN <= delay <= TIMER_MAX:
        raise ctx.fail("Таймер можно поставить от 1 минуты до 1 года.")
    await ctx.db.execute(
        "INSERT INTO timers(chat_id, user_id, fire_at, command) VALUES(?,?,?,?)", (ctx.chat_id, ctx.user.id, fire_at, command)
    )
    await ctx.done(f"Таймер сработает {fmt_dt(fire_at)} (МСК), через {human_period(max(60, delay // 60 * 60))}.")


@router.cmd("таймер через", key="таймер", scope="group")
async def timer_after(ctx: Ctx):
    await _timer_access(ctx)
    seconds, used = parse_period(ctx.tokens)
    if not used or seconds is None:
        raise ctx.fail("Формат: «Таймер через 30 минут» и команда на следующей строке.")
    await _timer_create(ctx, now() + seconds)


@router.cmd("таймер на", key="таймер", scope="group")
async def timer_at(ctx: Ctx):
    await _timer_access(ctx)
    fire_at = parse_moment(ctx.tokens)
    if fire_at is None:
        raise ctx.fail("Формат: «Таймер на 25.12.26 18:30» и команда на следующей строке.")
    await _timer_create(ctx, fire_at)


@router.cmd("таймеры", key="таймер", scope="group")
async def timers_list(ctx: Ctx):
    rows = await ctx.db.all("SELECT * FROM timers WHERE chat_id=? AND user_id=? ORDER BY fire_at", (ctx.chat_id, ctx.user.id))
    lines = [f"<b>{i}.</b> {fmt_dt(r['fire_at'])} — <code>{esc(r['command'][:60])}</code>" for i, r in enumerate(rows, 1)]
    await ctx.reply(f"{e('timer')} <b>Ваши таймеры</b> · {len(rows)}\n\n" + ("\n".join(lines) or "Таймеров нет."))


@router.cmd("-таймер", key="таймер", scope="group")
async def timer_delete(ctx: Ctx):
    rows = await ctx.db.all("SELECT id FROM timers WHERE chat_id=? AND user_id=? ORDER BY fire_at", (ctx.chat_id, ctx.user.id))
    if not ctx.args.isdigit() or not 0 < int(ctx.args) <= len(rows):
        raise ctx.fail("Укажите номер таймера из списка «Таймеры».")
    await ctx.db.execute("DELETE FROM timers WHERE id=?", (rows[int(ctx.args) - 1]["id"],))
    await ctx.done("Таймер удалён.")


@router.cmd("!сбросить таймеры", "!удалить все таймеры", key="таймер", need_prefix=True, scope="group")
async def timers_reset(ctx: Ctx):
    if await ctx.rank() >= 3:
        count = await ctx.db.count("DELETE FROM timers WHERE chat_id=?", (ctx.chat_id,))
    else:
        count = await ctx.db.count("DELETE FROM timers WHERE chat_id=? AND user_id=?", (ctx.chat_id, ctx.user.id))
    await ctx.done(f"Удалено таймеров: {count}.")


async def fire_due(app: App) -> None:
    """Исполняет сработавшие таймеры от имени их авторов."""
    rows = await app.db.all("SELECT * FROM timers WHERE fire_at<=? ORDER BY fire_at", (now(),))
    for row in rows:
        await app.db.execute("DELETE FROM timers WHERE id=?", (row["id"],))
        text = row["command"]
        try:
            message = await message_from(app, row["chat_id"], row["user_id"], text if text[0] in "!./" else "!" + text)
            if not await dispatch.handle_message(app, message):
                await app.bot.send_message(row["chat_id"], f"{e('timer')} {esc(text)}")
        except TelegramAPIError as exc:
            log.warning("таймер %s не сработал: %s", row["id"], exc)
