"""Настройка чата: оформление, ссылки, правила, права участников, безопасность."""

import contextlib
import re

from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    ChatMemberRestricted,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from ..core import targets
from ..core.context import App, Ctx, rank_of
from ..core.router import Router
from ..core.track import refresh_chat
from ..core.util import esc, human_period, mention, parse_period
from ..emoji import char, e
from .common import ensure_member, guard

router = Router("чат", "Настройка чата", "унб", "настройки чата")


# закреп, название, описание
@router.cmd("закреп", "пин", "pin", key="закреп", rank=2, scope="group", need_prefix=True)
async def pin(ctx: Ctx):
    reply = ctx.reply_msg
    if ctx.tokens and ctx.tokens[0].isdigit():
        message_id = int(ctx.tokens[0])
    elif reply is not None:
        message_id = reply.message_id
    else:
        raise ctx.fail("Ответьте на сообщение или укажите его ID: «!закреп 1234».")
    await ctx.bot.pin_chat_message(ctx.chat_id, message_id, disable_notification=True)
    await ctx.done("Сообщение закреплено.")


@router.cmd("открепить", "анпин", "unpin", key="закреп", rank=2, scope="group", need_prefix=True)
async def unpin(ctx: Ctx):
    if ctx.tokens and ctx.tokens[0].isdigit():
        await ctx.bot.unpin_chat_message(ctx.chat_id, int(ctx.tokens[0]))
    elif ctx.reply_msg is not None:
        await ctx.bot.unpin_chat_message(ctx.chat_id, ctx.reply_msg.message_id)
    else:
        await ctx.bot.unpin_chat_message(ctx.chat_id)
    await ctx.done("Сообщение откреплено.")


@router.cmd("название", key="унб", rank=3, scope="group", need_prefix=True)
async def chat_title(ctx: Ctx):
    if not ctx.args:
        raise ctx.fail("Укажите название: «!название Мой чат».")
    await ctx.bot.set_chat_title(ctx.chat_id, ctx.args[:128])
    await ctx.done("Название чата изменено.")


@router.cmd("топик название", key="унб", rank=3, scope="group", need_prefix=True)
async def topic_title(ctx: Ctx):
    thread = ctx.message.message_thread_id
    if not thread or not ctx.message.is_topic_message:
        raise ctx.fail("Команду нужно писать внутри темы форума.")
    await ctx.bot.edit_forum_topic(ctx.chat_id, thread, name=ctx.args[:128])
    await ctx.done("Название темы изменено.")


@router.cmd("+описание чата", key="унб", rank=3, scope="group")
async def set_description(ctx: Ctx):
    text = ctx.extra or ctx.args
    if not text:
        raise ctx.fail("Напишите описание на следующей строке.")
    await ctx.bot.set_chat_description(ctx.chat_id, text[:255])
    await ctx.done("Описание чата обновлено.")


@router.cmd("-описание чата", key="унб", rank=3, scope="group")
async def clear_description(ctx: Ctx):
    await ctx.bot.set_chat_description(ctx.chat_id, "")
    await ctx.done("Описание чата удалено.")


# чат-ссылка
async def _make_link(ctx: Ctx, by_request: bool) -> None:
    old = await ctx.db.scalar("SELECT link FROM chats WHERE chat_id=?", (ctx.chat_id,))
    if old:
        with contextlib.suppress(TelegramAPIError):
            await ctx.bot.revoke_chat_invite_link(ctx.chat_id, old)
    link = await ctx.bot.create_chat_invite_link(ctx.chat_id, name="Zero - Chat", creates_join_request=by_request)
    await ctx.db.execute("UPDATE chats SET link=? WHERE chat_id=?", (link.invite_link, ctx.chat_id))
    await ctx.reply(f"{e('link')} Ссылка на чат: {esc(link.invite_link)}")


@router.cmd("+чат ссылка", key="установка чатссылки", rank=3, scope="group")
async def link_set(ctx: Ctx):
    await _make_link(ctx, False)


@router.cmd("+чат ссылка по заявкам", key="установка чатссылки", rank=3, scope="group")
async def link_set_requests(ctx: Ctx):
    await _make_link(ctx, True)


@router.cmd("-чат ссылка", key="установка чатссылки", rank=3, scope="group")
async def link_clear(ctx: Ctx):
    old = await ctx.db.scalar("SELECT link FROM chats WHERE chat_id=?", (ctx.chat_id,))
    if old:
        with contextlib.suppress(TelegramAPIError):
            await ctx.bot.revoke_chat_invite_link(ctx.chat_id, old)
    await ctx.db.execute("UPDATE chats SET link=NULL WHERE chat_id=?", (ctx.chat_id,))
    await ctx.done("Ссылка на чат удалена.")


@router.cmd("сброс ссылок", key="установка чатссылки", rank=4, scope="group", need_prefix=True)
async def links_reset(ctx: Ctx):
    old = await ctx.db.scalar("SELECT link FROM chats WHERE chat_id=?", (ctx.chat_id,))
    if old:
        with contextlib.suppress(TelegramAPIError):
            await ctx.bot.revoke_chat_invite_link(ctx.chat_id, old)
    await ctx.db.execute("UPDATE chats SET link=NULL WHERE chat_id=?", (ctx.chat_id,))
    await ctx.done("Ссылки, созданные ботом, сброшены.")


@router.cmd("чат ссылка", "чат-ссылка", "чатссылка", key="вызов чатссылки", rank=0, scope="chat")
async def link_show(ctx: Ctx):
    link = await ctx.db.scalar("SELECT link FROM chats WHERE chat_id=?", (ctx.chat_id,))
    if not link:
        raise ctx.fail("Ссылка не установлена. Модератор может создать её командой «+Чат ссылка».")
    await ctx.reply(f"{e('link')} {esc(link)}")


# правила и приветствие
def _body(ctx: Ctx) -> str:
    text = ctx.extra or ctx.args
    if not text:
        raise ctx.fail("Напишите текст на следующей строке.")
    return text[:3500]


@router.cmd("+правила", key="установка правил", rank=3, scope="chat")
async def rules_set(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "rules", _body(ctx))
    await ctx.done("Правила установлены.")


@router.cmd("-правила", "правила удалить", key="установка правил", rank=3, scope="chat")
async def rules_clear(ctx: Ctx):
    await ctx.db.drop(ctx.chat_id, "rules")
    await ctx.done("Правила удалены.")


@router.cmd("правила", key="вызов правил", rank=0, scope="chat")
async def rules_show(ctx: Ctx):
    text = await ctx.setting("rules")
    if not text:
        raise ctx.fail("Правила не установлены.")
    link = await ctx.db.scalar("SELECT link FROM chats WHERE chat_id=?", (ctx.chat_id,)) or ""
    await ctx.reply(f"{e('rules')} <b>Правила</b>\n{text.replace('{ссылка}', esc(link))}")


@router.cmd("+приветствие", key="установка приветствия", rank=3, scope="chat")
async def hello_set(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "welcome", _body(ctx))
    await ctx.done("Приветствие установлено. Переменные: {имя}, {ж|м|мн}, например «{имя}, рад{а|}, что ты заш{ла|ёл|ли}».")


@router.cmd("-приветствие", "приветствие удалить", key="установка приветствия", rank=3, scope="chat")
async def hello_clear(ctx: Ctx):
    await ctx.db.drop(ctx.chat_id, "welcome")
    await ctx.done("Приветствие удалено.")


@router.cmd("приветствие", key="вызов приветствия", rank=0, scope="chat")
async def hello_show(ctx: Ctx):
    text = await ctx.setting("welcome")
    if not text:
        raise ctx.fail("Приветствие не установлено.")
    await ctx.reply(await render_welcome(ctx.app, ctx.chat_id, ctx.user.id, text))


@router.cmd("приветствие помощь", "правила помощь", key="вызов приветствия", rank=0)
async def hello_help(ctx: Ctx):
    await ctx.reply(
        f"{e('hello')} <b>Правила и приветствие</b>\n"
        "<code>+Правила\nТекст правил</code>\n<code>+Приветствие\nТекст приветствия</code>\n"
        "Переменные приветствия: {имя}, {ж|м|мн} — вариант для женщины, мужчины и нескольких людей.\n"
        "В правилах: {ссылка} — ссылка на чат.\n"
        "Дополнительно: «+Коротко про», «+Автокик молчунов 3 дня», «+Автоудаление приветствий 1 час», "
        "«Зеро приветствуй всех снова»."
    )


GENDER_RE = re.compile(r"\{([^{}|]*)\|([^{}|]*)(?:\|([^{}|]*))?\}")


async def render_welcome(app: App, chat_id: int, user_id: int, template: str, count: int = 1) -> str:
    row = await app.db.one("SELECT first_name, last_name, gender FROM users WHERE user_id=?", (user_id,))
    gender = row["gender"] if row else "м"
    name = (f"{row['first_name']} {row['last_name']}").strip() if row else str(user_id)

    def pick(m: re.Match) -> str:
        female, male, many = m.group(1), m.group(2), m.group(3)
        if count > 1 and many is not None:
            return many
        return female if gender == "ж" else male

    text = GENDER_RE.sub(pick, esc(template))
    return text.replace("{имя}", mention(user_id, name))


@router.cmd("приветствуй", "поприветствуй", key="установка приветствия", rank=1, scope="group")
async def hello_user(ctx: Ctx):
    person, _ = await targets.need(ctx)
    text = await ctx.setting("welcome")
    if not text:
        raise ctx.fail("Приветствие не установлено.")
    await ctx.reply(await render_welcome(ctx.app, ctx.chat_id, person.id, text))


@router.cmd("приветствуй всех снова", "приветствуй снова", "приветствуй всех по новой", key="установка приветствия", rank=3, scope="chat")
async def hello_reset(ctx: Ctx):
    await ctx.db.execute("UPDATE chat_members SET welcomed=0 WHERE chat_id=?", (ctx.chat_id,))
    await ctx.done("История приветствий обнулена: участников поприветствуем при следующем входе.")


@router.cmd("+коротко про", "+коротко о", key="установка приветствия", rank=3, scope="chat")
async def brief_on(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "brief_card", True)
    await ctx.done("Карточка «Коротко про» после приветствия включена.")


@router.cmd("-коротко про", "-коротко о", key="установка приветствия", rank=3, scope="chat")
async def brief_off(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "brief_card", False)
    await ctx.done("Карточка «Коротко про» выключена.")


async def _timed(ctx: Ctx, key: str, maximum: int, label: str) -> None:
    seconds, used = parse_period(ctx.tokens, None)
    if used == 0 or not seconds:
        raise ctx.fail(f"Укажите срок: «{ctx.phrase} 1 час».")
    if seconds > maximum:
        raise ctx.fail(f"Максимальный срок — {human_period(maximum)}.")
    await ctx.db.put(ctx.chat_id, key, seconds)
    await ctx.done(f"{label}: {human_period(seconds)}.")


@router.cmd("+автокик молчунов", key="установка приветствия", rank=3, scope="chat")
async def silent_kick_on(ctx: Ctx):
    await _timed(ctx, "autokick_silent", 7 * 86400, "Автокик молчунов")


@router.cmd("-автокик молчунов", key="установка приветствия", rank=3, scope="chat")
async def silent_kick_off(ctx: Ctx):
    await ctx.db.drop(ctx.chat_id, "autokick_silent")
    await ctx.done("Автокик молчунов выключен.")


@router.cmd("+автоудаление приветствий", key="установка приветствия", rank=3, scope="chat")
async def welcome_ttl_on(ctx: Ctx):
    await _timed(ctx, "welcome_ttl", 86400, "Приветствия удаляются через")


@router.cmd("-автоудаление приветствий", key="установка приветствия", rank=3, scope="chat")
async def welcome_ttl_off(ctx: Ctx):
    await ctx.db.drop(ctx.chat_id, "welcome_ttl")
    await ctx.done("Автоудаление приветствий выключено.")


# автокик за выходы
@router.cmd("+автокик", "автокик", key="унб", rank=3, scope="chat")
async def autokick_on(ctx: Ctx):
    t = ctx.tokens
    cfg = {"count": 1, "seconds": 0, "ban": False}
    if t and t[0].isdigit():
        cfg["count"] = int(t[0])
        if len(t) > 1 and t[1].isdigit():
            cfg["seconds"] = int(t[1]) * 60
        cfg["ban"] = bool(t) and t[-1].lower() in ("бан", "ban")
    elif t:
        raise ctx.fail("Формат: «+Автокик 3 60 бан» — 3 выхода за 60 минут.")
    await ctx.db.put(ctx.chat_id, "autokick", cfg)
    await ctx.done(
        "Автокик включён: "
        + (f"{cfg['count']} выход(а) за {cfg['seconds'] // 60} мин — " if cfg["seconds"] else "после выхода — ")
        + ("бан." if cfg["ban"] else "исключение.")
    )


@router.cmd("-автокик", key="унб", rank=3, scope="chat")
async def autokick_off(ctx: Ctx):
    await ctx.db.drop(ctx.chat_id, "autokick")
    await ctx.done("Автокик выключен.")


# закрытие чата и тем
PERM_FIELDS = (
    ("can_send_messages", "Сообщения"),
    ("can_send_photos", "Фото"),
    ("can_send_videos", "Видео"),
    ("can_send_audios", "Музыка"),
    ("can_send_documents", "Файлы"),
    ("can_send_voice_notes", "Голосовые"),
    ("can_send_video_notes", "Кружки"),
    ("can_send_polls", "Опросы"),
    ("can_send_other_messages", "Стикеры и GIF"),
    ("can_add_web_page_previews", "Превью ссылок"),
    ("can_invite_users", "Приглашать"),
    ("can_pin_messages", "Закреплять"),
    ("can_change_info", "Менять инфо"),
)


def _perms_dict(perms) -> dict:
    return {name: bool(getattr(perms, name, False)) for name, _ in PERM_FIELDS}


@router.cmd("-чат", key="унб", rank=3, scope="group")
async def chat_close(ctx: Ctx):
    chat = await ctx.bot.get_chat(ctx.chat_id)
    if chat.permissions and chat.permissions.can_send_messages:
        await ctx.db.put(ctx.chat_id, "saved_perms", _perms_dict(chat.permissions))
    closed = ChatPermissions(**{name: False for name, _ in PERM_FIELDS})
    await ctx.bot.set_chat_permissions(ctx.chat_id, closed)
    await ctx.reply(f"{e('lock')} Чат закрыт: писать могут только администраторы.")


@router.cmd("+чат", key="унб", rank=3, scope="group")
async def chat_open(ctx: Ctx):
    saved = await ctx.setting("saved_perms") or {n: True for n, _ in PERM_FIELDS}
    saved["can_send_messages"] = True
    await ctx.bot.set_chat_permissions(ctx.chat_id, ChatPermissions(**saved))
    await ctx.reply(f"{e('unlock')} Чат открыт, прежние разрешения восстановлены.")


@router.cmd("-топик", key="унб", rank=3, scope="group")
async def topic_close(ctx: Ctx):
    if not (ctx.message.is_topic_message and ctx.message.message_thread_id):
        raise ctx.fail("Команду нужно писать внутри темы форума.")
    await ctx.bot.close_forum_topic(ctx.chat_id, ctx.message.message_thread_id)
    await ctx.reply(f"{e('lock')} Тема закрыта.")


@router.cmd("+топик", key="унб", rank=3, scope="group")
async def topic_open(ctx: Ctx):
    if not (ctx.message.is_topic_message and ctx.message.message_thread_id):
        raise ctx.fail("Команду нужно писать внутри темы форума.")
    await ctx.bot.reopen_forum_topic(ctx.chat_id, ctx.message.message_thread_id)
    await ctx.reply(f"{e('unlock')} Тема открыта.")


# панели разрешений
def _perm_keyboard(scope: str, state: dict) -> InlineKeyboardMarkup:
    rows, row = [], []
    for name, title in PERM_FIELDS:
        mark = char("ok") if state.get(name) else char("no")
        row.append(InlineKeyboardButton(text=f"{mark} {title}", callback_data=f"perm|{scope}|{name}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.cmd("тг разрешения чата", key="унб", rank=3, scope="group")
async def perms_chat(ctx: Ctx):
    chat = await ctx.bot.get_chat(ctx.chat_id)
    await ctx.reply(
        f"{e('settings')} <b>Разрешения участников</b>\nНажмите, чтобы переключить.",
        _perm_keyboard("c", _perms_dict(chat.permissions or ChatPermissions())),
    )


@router.cmd("тг разрешения", key="унб", rank=3, scope="group")
async def perms_user(ctx: Ctx):
    person, _ = await targets.need(ctx)
    await guard(ctx, person)
    member = await ctx.bot.get_chat_member(ctx.chat_id, person.id)
    chat = await ctx.bot.get_chat(ctx.chat_id)
    base = member if isinstance(member, ChatMemberRestricted) else chat.permissions
    await ctx.reply(
        f"{e('settings')} <b>Разрешения {await ctx.display(person.id)}</b>",
        _perm_keyboard(f"u{person.id}", _perms_dict(base or ChatPermissions())),
    )


async def perm_callback(app: App, query) -> bool:
    data = (query.data or "").split("|")
    if data[0] != "perm" or query.message is None:
        return False
    chat_id = query.message.chat.id
    if await rank_of(app, chat_id, query.from_user.id) < 3:
        await query.answer("Нужен ранг 3 или выше", show_alert=True)
        return True
    _, scope, field = data
    try:
        if scope == "c":
            chat = await app.bot.get_chat(chat_id)
            state = _perms_dict(chat.permissions or ChatPermissions())
            state[field] = not state[field]
            await app.bot.set_chat_permissions(chat_id, ChatPermissions(**state))
        else:
            user_id = int(scope[1:])
            member = await app.bot.get_chat_member(chat_id, user_id)
            chat = await app.bot.get_chat(chat_id)
            base = member if isinstance(member, ChatMemberRestricted) else chat.permissions
            state = _perms_dict(base or ChatPermissions())
            state[field] = not state[field]
            await app.bot.restrict_chat_member(chat_id, user_id, permissions=ChatPermissions(**state))
        await query.message.edit_reply_markup(reply_markup=_perm_keyboard(scope, state))
    except TelegramAPIError as exc:
        await query.answer(str(exc)[:150], show_alert=True)
        return True
    await query.answer()
    return True


# telegram-администраторы и теги
ADMIN_RIGHTS = {
    "can_manage_chat": True,
    "can_delete_messages": True,
    "can_restrict_members": True,
    "can_invite_users": True,
    "can_pin_messages": True,
}


async def make_tg_admin(app: App, chat_id: int, user_id: int, title: str | None) -> None:
    await app.bot.promote_chat_member(chat_id, user_id, **ADMIN_RIGHTS)
    if title:
        await app.bot.set_chat_administrator_custom_title(chat_id, user_id, title[:16])


async def drop_tg_admin(app: App, chat_id: int, user_id: int) -> None:
    await app.bot.promote_chat_member(
        chat_id,
        user_id,
        can_manage_chat=False,
        can_delete_messages=False,
        can_restrict_members=False,
        can_invite_users=False,
        can_pin_messages=False,
        can_change_info=False,
        can_promote_members=False,
        can_manage_video_chats=False,
        can_manage_topics=False,
    )


@router.cmd("+тг админ", key="унб", rank=4, scope="group")
async def tg_admin_add(ctx: Ctx):
    person, rest = await targets.need(ctx)
    await guard(ctx, person)
    title = " ".join(rest).strip() or None
    await make_tg_admin(ctx.app, ctx.chat_id, person.id, title)
    await ctx.done(f"{await ctx.display(person.id)} назначен администратором Telegram" + (f" («{esc(title)}»)." if title else "."))


@router.cmd("-тг админ", key="унб", rank=4, scope="group")
async def tg_admin_remove(ctx: Ctx):
    person, _ = await targets.need(ctx)
    await guard(ctx, person)
    await drop_tg_admin(ctx.app, ctx.chat_id, person.id)
    await ctx.done(f"С {await ctx.display(person.id)} снят статус администратора Telegram.")


RIGHT_FIELDS = (
    ("can_delete_messages", "Удалять"),
    ("can_restrict_members", "Банить"),
    ("can_invite_users", "Приглашать"),
    ("can_pin_messages", "Закреплять"),
    ("can_change_info", "Менять инфо"),
    ("can_manage_video_chats", "Эфиры"),
    ("can_manage_topics", "Темы"),
    ("can_promote_members", "Назначать админов"),
)


def _rights_keyboard(user_id: int, member) -> InlineKeyboardMarkup:
    rows, row = [], []
    for name, title in RIGHT_FIELDS:
        mark = char("ok") if getattr(member, name, False) else char("no")
        row.append(InlineKeyboardButton(text=f"{mark} {title}", callback_data=f"right|{user_id}|{name}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.cmd("тг права", key="унб", rank=4, scope="group")
async def tg_rights(ctx: Ctx):
    person, _ = await targets.need(ctx)
    member = await ctx.bot.get_chat_member(ctx.chat_id, person.id)
    if member.status != "administrator":
        raise ctx.fail("Пользователь не администратор Telegram.")
    await ctx.reply(f"{e('settings')} <b>Права {await ctx.display(person.id)}</b>", _rights_keyboard(person.id, member))


async def rights_callback(app: App, query) -> bool:
    data = (query.data or "").split("|")
    if data[0] != "right" or query.message is None:
        return False
    chat_id = query.message.chat.id
    if await rank_of(app, chat_id, query.from_user.id) < 4:
        await query.answer("Нужен ранг 4 или выше", show_alert=True)
        return True
    user_id, field = int(data[1]), data[2]
    try:
        member = await app.bot.get_chat_member(chat_id, user_id)
        current = {name: bool(getattr(member, name, False)) for name, _ in RIGHT_FIELDS}
        current[field] = not current[field]
        await app.bot.promote_chat_member(chat_id, user_id, can_manage_chat=True, **current)
        member = await app.bot.get_chat_member(chat_id, user_id)
        await query.message.edit_reply_markup(reply_markup=_rights_keyboard(user_id, member))
    except TelegramAPIError as exc:
        await query.answer(str(exc)[:150], show_alert=True)
        return True
    await query.answer()
    return True


@router.cmd("+тг тег", key="унб", rank=3, scope="group")
async def tag_set(ctx: Ctx):
    person, rest = await targets.need(ctx)
    text = " ".join(rest).strip()
    if not text or len(text) > 16:
        raise ctx.fail("Тег — от 1 до 16 символов: «+Тг тег Новичок @user».")
    await ensure_member(ctx, person.id)
    with contextlib.suppress(TelegramAPIError):
        await ctx.bot.set_chat_member_tag(ctx.chat_id, person.id, text)
    await ctx.db.execute("UPDATE chat_members SET tag=? WHERE chat_id=? AND user_id=?", (text, ctx.chat_id, person.id))
    await ctx.done(f"Тег «{esc(text)}» установлен для {await ctx.display(person.id)}.")


@router.cmd("-тг тег", key="унб", rank=3, scope="group")
async def tag_clear(ctx: Ctx):
    person, _ = await targets.need(ctx)
    with contextlib.suppress(TelegramAPIError):
        await ctx.bot.set_chat_member_tag(ctx.chat_id, person.id, None)
    await ctx.db.execute("UPDATE chat_members SET tag=NULL WHERE chat_id=? AND user_id=?", (ctx.chat_id, person.id))
    await ctx.done("Тег удалён.")


# уведомления о входах и выходах
def _switch(key: str, value, text: str):
    async def handler(ctx: Ctx):
        await ctx.db.put(ctx.chat_id, key, value)
        await ctx.done(text)

    return handler


for _sign, _flag in (("+", True), ("-", False)):
    word = "включены" if _flag else "выключены"
    router.cmd(f"{_sign}входы", key="унб", rank=3, scope="chat")(_switch("notify_join", _flag, f"Уведомления о входах {word}."))
    router.cmd(f"{_sign}входы-выходы", key="унб", rank=3, scope="chat")(
        _switch("notify_both", _flag, f"Уведомления о входах и выходах {word}.")
    )
    router.cmd(f"{_sign}инлайны", key="унб", rank=3, scope="chat")(
        _switch("inline_notes", _flag, f"Текстовые оповещения о нажатиях кнопок {word}.")
    )
    router.cmd(f"{_sign}короткие списки", key="унб", rank=3, scope="chat")(_switch("short_lists", _flag, f"Сворачиваемые списки {word}."))


@router.cmd("+выходы", key="унб", rank=3, scope="chat")
async def leaves_on(ctx: Ctx):
    threshold = int(ctx.tokens[0]) if ctx.tokens and ctx.tokens[0].isdigit() else 0
    await ctx.db.put(ctx.chat_id, "notify_leave", threshold)
    await ctx.done("Уведомления о выходах включены" + (f" (от {threshold} сообщений)." if threshold else "."))


@router.cmd("-выходы", key="унб", rank=3, scope="chat")
async def leaves_off(ctx: Ctx):
    await ctx.db.drop(ctx.chat_id, "notify_leave")
    await ctx.done("Уведомления о выходах выключены.")


# фильтры на вход
@router.cmd("+минрег", key="унб", rank=3, scope="chat")
async def minreg_on(ctx: Ctx):
    if not ctx.tokens or not ctx.tokens[0].isdigit() or int(ctx.tokens[0]) < 1:
        raise ctx.fail("Укажите число дней: «+Минрег 30».")
    await ctx.db.put(ctx.chat_id, "minreg", int(ctx.tokens[0]))
    await ctx.done(f"Минимальный срок регистрации в боте: {ctx.tokens[0]} дн.")


@router.cmd("-минрег", key="унб", rank=3, scope="chat")
async def minreg_off(ctx: Ctx):
    await ctx.db.drop(ctx.chat_id, "minreg")
    await ctx.done("Фильтр по сроку регистрации выключен.")


@router.cmd("минрег", key="унб", rank=1, scope="chat")
async def minreg_show(ctx: Ctx):
    days = await ctx.setting("minreg")
    await ctx.reply(f"{e('info')} Минимальная регистрация: " + (f"{days} дн." if days else "не установлена."))


@router.cmd("мин смс", key="унб", rank=3, scope="chat")
async def min_messages(ctx: Ctx):
    if ctx.tokens and ctx.tokens[0].isdigit():
        await ctx.db.put(ctx.chat_id, "min_msgs", int(ctx.tokens[0]))
        await ctx.done(f"Минимум сообщений в боте для входа: {ctx.tokens[0]}.")
        return
    await ctx.reply(f"{e('info')} Минимум сообщений: {await ctx.setting('min_msgs') or 'не установлен'}.")


@router.cmd("-мин смс", key="унб", rank=3, scope="chat")
async def min_messages_off(ctx: Ctx):
    await ctx.db.drop(ctx.chat_id, "min_msgs")
    await ctx.done("Фильтр по сообщениям выключен.")


@router.cmd("мин зв", key="унб", rank=3, scope="chat")
async def min_stars(ctx: Ctx):
    if ctx.tokens and ctx.tokens[0].isdigit():
        await ctx.db.put(ctx.chat_id, "min_stars", int(ctx.tokens[0]))
        await ctx.done(f"Минимальная звёздность для входа: {ctx.tokens[0]}.")
        return
    await ctx.reply(f"{e('info')} Минимальная звёздность: {await ctx.setting('min_stars') or 'не установлена'}.")


@router.cmd("-мин зв", key="унб", rank=3, scope="chat")
async def min_stars_off(ctx: Ctx):
    await ctx.db.drop(ctx.chat_id, "min_stars")
    await ctx.done("Фильтр по звёздности выключен.")


@router.cmd("+входы с тг прем", key="унб", rank=3, scope="chat")
async def tg_premium_only(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "need_tg_premium", True)
    await ctx.done("Вход только с Telegram Premium.")


@router.cmd("-входы с тг прем", key="унб", rank=3, scope="chat")
async def tg_premium_free(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "need_tg_premium", False)
    await ctx.done("Фильтр по Telegram Premium выключен.")


@router.cmd("фильтры на вход все", key="унб", rank=3, scope="chat")
async def filters_all(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "entry_mode", "all")
    await ctx.done("Нужно соответствовать всем условиям.")


@router.cmd("фильтры на вход любой", key="унб", rank=3, scope="chat")
async def filters_any(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "entry_mode", "any")
    await ctx.done("Достаточно соответствовать любому условию.")


@router.cmd("+уведы фильтров на вход", key="унб", rank=3, scope="chat")
async def filter_notes_on(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "entry_notes", True)
    await ctx.done("Уведомления о неудачных входах включены.")


@router.cmd("-уведы фильтров на вход", key="унб", rank=3, scope="chat")
async def filter_notes_off(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "entry_notes", False)
    await ctx.done("Уведомления о неудачных входах выключены.")


@router.cmd("фильтры на вход", key="унб", rank=1, scope="chat")
async def filters_show(ctx: Ctx):
    s = await ctx.db.settings(ctx.chat_id)
    lines = [
        f"{e('shield')} <b>Фильтры на вход</b> · режим: {'любой' if s.get('entry_mode') == 'any' else 'все'}",
        f"{e('dot')}Минимальная регистрация: {s.get('minreg') or '—'}",
        f"{e('dot')}Минимум сообщений: {s.get('min_msgs') or '—'}",
        f"{e('dot')}Минимальная звёздность: {s.get('min_stars') or '—'}",
        f"{e('dot')}Только Telegram Premium: {'да' if s.get('need_tg_premium') else 'нет'}",
        f"{e('dot')}Антиспам-база: {'вкл' if s.get('antispam', True) else 'выкл'}",
        f"{e('dot')}Автозаявки: {'вкл' if s.get('auto_requests') else 'выкл'}",
    ]
    await ctx.reply("\n".join(lines))


@router.cmd("+автозаявки", key="унб", rank=3, scope="chat")
async def auto_requests_on(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "auto_requests", True)
    await ctx.done("Заявки на вступление принимаются автоматически (кроме пользователей из антиспам-базы).")


@router.cmd("-автозаявки", key="унб", rank=3, scope="chat")
async def auto_requests_off(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "auto_requests", False)
    await ctx.done("Автоприём заявок выключен.")


# безопасность
@router.cmd("инвайты", key="унб", rank=3, scope="chat")
async def invites_limit(ctx: Ctx):
    if not ctx.tokens or not ctx.tokens[0].isdigit():
        raise ctx.fail("Укажите число: «Инвайты 5». 0 — снять ограничение.")
    n = int(ctx.tokens[0])
    if n:
        await ctx.db.put(ctx.chat_id, "invite_limit", n)
        await ctx.done(f"Одновременно можно пригласить до {n} пользователей, иначе — исключение.")
    else:
        await ctx.db.drop(ctx.chat_id, "invite_limit")
        await ctx.done("Ограничение приглашений снято.")


@router.cmd("антирейд", key="унб", rank=3, scope="chat")
async def antiraid(ctx: Ctx):
    if not ctx.tokens or not ctx.tokens[0].isdigit():
        raise ctx.fail("Укажите число попыток: «Антирейд 2». 0 — выключить.")
    n = int(ctx.tokens[0])
    if n:
        await ctx.db.put(ctx.chat_id, "antiraid", n)
        await ctx.done(f"Лимит приглашений забаненных: {n}.")
    else:
        await ctx.db.drop(ctx.chat_id, "antiraid")
        await ctx.done("Антирейд выключен.")


@router.cmd("+антирейд", "+чп", key="унб", rank=3, scope="chat")
async def antiraid_on(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "antiraid", 1)
    await ctx.done("Антирейд включён: пригласивший забаненного сразу блокируется.")


@router.cmd("-антирейд", "-чп", key="унб", rank=3, scope="chat")
async def antiraid_off(ctx: Ctx):
    await ctx.db.drop(ctx.chat_id, "antiraid")
    await ctx.done("Антирейд выключен.")


# служебное
@router.cmd("обновить чат", key="унб", rank=1, scope="group")
async def update_chat(ctx: Ctx):
    await ctx.db.execute("UPDATE chats SET creator_id=NULL WHERE chat_id=?", (ctx.chat_id,))
    await refresh_chat(ctx.app, ctx.chat_id)
    members = await ctx.db.scalar("SELECT members FROM chats WHERE chat_id=?", (ctx.chat_id,), 0)
    await ctx.done(f"Данные чата обновлены. Участников: {members}.")


@router.cmd("код чата", "код беседы", key="код беседы", rank=1, scope="chat")
async def chat_code(ctx: Ctx):
    code = await ctx.db.scalar("SELECT code FROM chats WHERE chat_id=?", (ctx.chat_id,))
    await ctx.reply(f"{e('id')} Код чата: <code>{esc(code)}</code>")


@router.cmd("чат ид", key="код беседы", rank=1, scope="chat", need_prefix=True)
async def chat_id_cmd(ctx: Ctx):
    await ctx.reply(f"{e('id')} ID чата: <code>{ctx.chat_id}</code>")


@router.cmd("сообщество ид", key="код беседы", rank=1, scope="chat", need_prefix=True)
async def community_id(ctx: Ctx):
    row = await ctx.db.one("SELECT grid_id FROM grid_chats WHERE chat_id=?", (ctx.chat_id,))
    await ctx.reply(f"{e('id')} ID сообщества: <code>{row['grid_id'] if row else '—'}</code>")


@router.cmd("привязать", key="привязать", rank=0, need_prefix=True)
async def bind(ctx: Ctx):
    if ctx.is_private:
        code = ctx.args.strip().lower()
        row = await ctx.db.one("SELECT chat_id, title FROM chats WHERE code=?", (code,))
        if not row:
            raise ctx.fail("Чат с таким кодом не найден. Код показывает команда «Код чата».")
        if await rank_of(ctx.app, row["chat_id"], ctx.user.id) < 1:
            raise ctx.fail("Привязать можно только чат, где у вас есть ранг модератора.")
        await ctx.db.execute("UPDATE users SET bound_chat=? WHERE user_id=?", (row["chat_id"], ctx.user.id))
        await ctx.done(f"Личные сообщения привязаны к чату «{esc(row['title'])}».")
        return
    await ctx.db.execute("UPDATE users SET bound_chat=? WHERE user_id=?", (ctx.chat_id, ctx.user.id))
    await ctx.done("Личные сообщения с ботом привязаны к этому чату.")


@router.cmd("смс ид", key="код беседы", rank=0, scope="group")
async def message_id(ctx: Ctx):
    reply = ctx.reply_msg
    target = reply.message_id if reply else ctx.message.message_id
    await ctx.reply(f"{e('id')} ID сообщения: <code>{target}</code>")


@router.cmd("перейти к смс", key="код беседы", rank=0, scope="group")
async def goto_message(ctx: Ctx):
    if not ctx.tokens or not ctx.tokens[0].isdigit():
        raise ctx.fail("Укажите ID сообщения.")
    chat = ctx.message.chat
    base = f"https://t.me/{chat.username}" if chat.username else f"https://t.me/c/{str(chat.id)[4:]}"
    await ctx.reply(f"{e('link')} {base}/{ctx.tokens[0]}")


@router.cmd("ветка", key="код беседы", rank=0, scope="group", need_prefix=True)
async def thread_link(ctx: Ctx):
    reply = ctx.reply_msg
    if reply is None:
        raise ctx.fail("Напишите команду ответом на сообщение.")
    chat = ctx.message.chat
    base = f"https://t.me/{chat.username}" if chat.username else f"https://t.me/c/{str(chat.id)[4:]}"
    await ctx.reply(f"{e('link')} {base}/{reply.message_id}?thread={reply.message_id}")


@router.cmd("проверить в чате", key="унб", rank=1, scope="group")
async def verify_present(ctx: Ctx):
    reply = ctx.reply_msg
    ids: set[int] = set()
    if reply is not None:
        for ent in (reply.entities or []) + (reply.caption_entities or []):
            if ent.type == "text_mention" and ent.user:
                ids.add(ent.user.id)
            elif ent.type == "text_link" and ent.url:
                m = re.search(r"user\?id=(\d+)|openmessage\?user_id=(\d+)", ent.url)
                if m:
                    ids.add(int(m.group(1) or m.group(2)))
        if reply.from_user:
            ids.add(reply.from_user.id)
    else:
        ids.add(ctx.user.id)
    gone = 0
    for uid in ids:
        try:
            m = await ctx.bot.get_chat_member(ctx.chat_id, uid)
            present = m.status not in ("left", "kicked")
        except TelegramAPIError:
            present = False
        await ensure_member(ctx, uid)
        await ctx.db.execute("UPDATE chat_members SET in_chat=? WHERE chat_id=? AND user_id=?", (int(present), ctx.chat_id, uid))
        gone += 0 if present else 1
    await ctx.done(f"Проверено: {len(ids)}, вышли из чата: {gone}.")


@router.cmd("помощь", "команды", "help", "start", "старт", key="помощь", rank=0)
async def help_cmd(ctx: Ctx):
    lines = [f"{e('bot')} <b>{esc(ctx.cfg.name)}</b> — менеджер чатов", ""]
    for r in ctx.app.registry.routers:
        lines.append(f"{e('dot')}{esc(r.title)}")
    lines.append(f"\n{e('info')} Все команды работают с префиксами «!», «.», «/», «{ctx.cfg.call_words[0]}» и часто без префикса.")
    lines.append("Настройка доступа: «Доступ команд». Привязать ЛС к чату: «!привязать код».")
    await ctx.reply("\n".join(lines))
