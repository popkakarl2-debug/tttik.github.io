"""Премиум-чат, репорты, каталог чатов и реакции."""

import contextlib
import logging

from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

from ..core import targets, wallet
from ..core.context import App, Ctx, rank_of
from ..core.db import now
from ..core.router import Router
from ..core.util import esc, fmt_date
from ..emoji import e, label
from .common import is_on
from .notes import message_link
from .ranks_mod import is_premium_chat

log = logging.getLogger("zero")

router = Router("прочее", "Премиум, репорты и каталог", "каталог", "репорты", "премиум")

PREMIUM_PRICE = 50
PREMIUM_MONTH = 30 * 86400
PREFIX_LIMIT = 15
REPORT_COOLDOWN = 60
CATALOG_MIN_COINS = 35_000
CATEGORIES = (
    "Общение",
    "Игры",
    "Знакомства",
    "Музыка",
    "Кино и сериалы",
    "Аниме",
    "Спорт",
    "Криптовалюты",
    "Работа и подработка",
    "Учёба",
    "Творчество",
    "Путешествия",
    "Технологии",
    "Юмор",
)


# премиум


@router.cmd("купить премиум", key="премиум", rank=3, scope="group")
async def buy_premium(ctx: Ctx):
    months = 1
    if ctx.tokens:
        if not ctx.tokens[0].isdigit() or not 0 < int(ctx.tokens[0]) <= 120:
            raise ctx.fail("Срок — от 1 до 120 месяцев: «Купить премиум 12».")
        months = int(ctx.tokens[0])
    cost = PREMIUM_PRICE * months
    if not await wallet.change(ctx.db, ctx.user.id, "candy", -cost, f"премиум чата, {months} мес."):
        raise ctx.fail(f"Нужно {wallet.fmt('candy', cost)}.")
    current = await ctx.db.scalar("SELECT premium_until FROM chats WHERE chat_id=?", (ctx.chat_id,), 0)
    until = max(current, now()) + months * PREMIUM_MONTH
    await ctx.db.execute("UPDATE chats SET premium_until=? WHERE chat_id=?", (until, ctx.chat_id))
    await ctx.reply(f"{e('crown')} Premium-статус чата продлён до {fmt_date(until)}.")


@router.cmd("премиум", key="премиум", need_prefix=True, scope="group")
async def premium_info(ctx: Ctx):
    until = await ctx.db.scalar("SELECT premium_until FROM chats WHERE chat_id=?", (ctx.chat_id,), 0)
    if until > now():
        left = (until - now()) // 86400
        await ctx.reply(f"{e('crown')} Premium-статус активен до {fmt_date(until)} (осталось дней: {left}).")
    else:
        await ctx.reply(f"{e('crown')} У чата нет Premium-статуса. Купить: «Купить премиум» — {PREMIUM_PRICE} ирисок в месяц.")


@router.cmd("+префикс", key="префикс", rank=4, scope="group")
async def prefix_set(ctx: Ctx):
    if not await is_premium_chat(ctx):
        raise ctx.fail("Свой префикс доступен в Premium-чатах.")
    value = ctx.args.strip()
    if not value or len(value) > PREFIX_LIMIT:
        raise ctx.fail(f"Префикс — от 1 до {PREFIX_LIMIT} символов.")
    await ctx.db.put(ctx.chat_id, "cmd_prefix", value)
    await ctx.done(f"Префикс «{esc(value)}» установлен. Команды по-прежнему работают и с «!», «/», «.».")


@router.cmd("префикс", key="префикс", need_prefix=True, scope="group")
async def prefix_show(ctx: Ctx):
    value = await ctx.setting("cmd_prefix")
    await ctx.reply(f"{e('info')} Префикс чата: «{esc(value)}»." if value else f"{e('info')} Префикс не установлен.")


@router.cmd("-префикс", key="префикс", rank=4, need_prefix=True, scope="group")
async def prefix_drop(ctx: Ctx):
    await ctx.db.drop(ctx.chat_id, "cmd_prefix")
    await ctx.done("Префикс удалён.")


# репорты


def _report_markup(report_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label("ok", "Рассмотрено"), callback_data=f"rep|{report_id}")]])


async def _sink(ctx: Ctx) -> int:
    return await ctx.setting("report_sink", ctx.chat_id)


@router.cmd("репорт", key="репорт", need_prefix=True, scope="group")
async def report(ctx: Ctx):
    reply = ctx.reply_msg
    if reply is None or reply.from_user is None:
        raise ctx.fail("Отправьте жалобу ответом на сообщение нарушителя.")
    target = reply.from_user
    if target.id in (ctx.user.id, ctx.app.bot_id) or target.is_bot:
        raise ctx.fail("На этого пользователя пожаловаться нельзя.")
    recent = await ctx.db.scalar("SELECT MAX(created_at) FROM reports WHERE chat_id=? AND from_id=?", (ctx.chat_id, ctx.user.id), 0)
    if now() - recent < REPORT_COOLDOWN:
        raise ctx.fail("Жалобы можно отправлять не чаще раза в минуту.")
    reason = ctx.raw[:500]
    sink = await _sink(ctx)
    report_id = await ctx.db.execute(
        "INSERT INTO reports(chat_id, from_id, target_id, message_id, reason, sink_id, created_at) VALUES(?,?,?,?,?,?,?)",
        (ctx.chat_id, ctx.user.id, target.id, reply.message_id, reason or None, sink, now()),
    )
    username = await ctx.db.scalar("SELECT username FROM chats WHERE chat_id=?", (ctx.chat_id,))
    link = message_link(ctx.chat_id, username, reply.message_id)
    title = await ctx.db.scalar("SELECT title FROM chats WHERE chat_id=?", (ctx.chat_id,), "")
    text = (
        f"{e('report')} <b>Жалоба №{report_id}</b>" + (f" из «{esc(title)}»" if sink != ctx.chat_id else "") + "\n"
        f"От: {await ctx.display(ctx.user.id)}\nНа: {await ctx.display(target.id)}\n"
        f'<a href="{link}">Сообщение</a>' + (f"\nПричина: {esc(reason)}" if reason else "")
    )
    try:
        await ctx.bot.send_message(sink, text, reply_markup=_report_markup(report_id), disable_web_page_preview=True)
    except TelegramAPIError:
        await ctx.db.execute("UPDATE reports SET sink_id=? WHERE id=?", (ctx.chat_id, report_id))
        await ctx.send(text, _report_markup(report_id), disable_web_page_preview=True)
        return
    if sink != ctx.chat_id:
        await ctx.done("Жалоба отправлена модераторам.")


async def report_callback(app: App, query: CallbackQuery) -> bool:
    data = query.data or ""
    if not data.startswith("rep|") or query.message is None:
        return False
    row = await app.db.one("SELECT * FROM reports WHERE id=?", (int(data.split("|")[1]),))
    if row is None or await rank_of(app, query.message.chat.id, query.from_user.id) < 1:
        await query.answer("Нужен ранг модератора.", show_alert=True)
        return True
    await app.db.execute("UPDATE reports SET done=1 WHERE id=?", (row["id"],))
    await query.message.edit_text(
        f"{query.message.html_text}\n\n{e('ok')} Рассмотрено: {await app.display(query.message.chat.id, query.from_user.id)}",
        reply_markup=None,
    )
    await query.answer()
    return True


@router.cmd("репортлист", key="репортлист", rank=1, scope="group")
async def report_list(ctx: Ctx):
    rows = await ctx.db.all("SELECT * FROM reports WHERE sink_id=? AND done=0 ORDER BY id DESC LIMIT 20", (ctx.chat_id,))
    lines = [
        f"<b>№{r['id']}</b> · {await ctx.app.mention_of(r['from_id'])} → {await ctx.app.mention_of(r['target_id'])}"
        + (f" · {esc(r['reason'][:60])}" if r["reason"] else "")
        for r in rows
    ]
    await ctx.reply(f"{e('report')} <b>Нерассмотренные жалобы</b> · {len(rows)}\n\n" + ("\n".join(lines) or "Жалоб нет."))


@router.cmd("!сброс репортов", key="сброс репортов", rank=3, need_prefix=True, scope="group")
async def report_reset(ctx: Ctx):
    count = await ctx.db.count("UPDATE reports SET done=1 WHERE sink_id=? AND done=0", (ctx.chat_id,))
    await ctx.done(f"Жалоб закрыто: {count}.")


async def _link_source(ctx: Ctx, chat_id: int) -> None:
    await ctx.db.put(chat_id, "report_sink", ctx.chat_id)


@router.cmd("+репорты из чата", key="настройка репортов", rank=3, scope="group")
async def reports_from_chat(ctx: Ctx):
    code = ctx.args.strip().lower()
    row = await ctx.db.one("SELECT chat_id, title FROM chats WHERE code=?", (code,)) if code else None
    if row is None:
        raise ctx.fail("Укажите код чата: «+Репорты из чата {код}». Код показывает команда «Код чата».")
    if await rank_of(ctx.app, row["chat_id"], ctx.user.id) < 3:
        raise ctx.fail("В том чате нужен ранг администратора.")
    await _link_source(ctx, row["chat_id"])
    await ctx.done(f"Жалобы из «{esc(row['title'])}» будут приходить сюда.")


@router.cmd("+репорты из сетки", key="настройка репортов", rank=3, scope="group")
async def reports_from_grid(ctx: Ctx):
    grid = await ctx.db.one("SELECT grid_id FROM grid_chats WHERE chat_id=?", (ctx.chat_id,))
    if grid is None:
        raise ctx.fail("Этот чат не состоит в сетке.")
    chats = await ctx.db.all("SELECT chat_id FROM grid_chats WHERE grid_id=?", (grid["grid_id"],))
    for row in chats:
        await _link_source(ctx, row["chat_id"])
    await ctx.done(f"Жалобы из всех чатов сетки ({len(chats)}) будут приходить сюда.")


@router.cmd("+репорты сюда", key="настройка репортов", rank=3, scope="group")
async def reports_here(ctx: Ctx):
    await _link_source(ctx, ctx.chat_id)
    await ctx.done("Жалобы этого чата принимаются здесь.")


# каталог


def _spaced(number: int) -> str:
    return f"{number:,}".replace(",", " ")


async def _catalog_row(ctx: Ctx):
    return await ctx.db.one("SELECT * FROM catalog WHERE chat_id=?", (ctx.chat_id,))


async def _submit(ctx: Ctx) -> None:
    coins = await ctx.db.scalar("SELECT coins FROM chats WHERE chat_id=?", (ctx.chat_id,), 0)
    if coins < CATALOG_MIN_COINS:
        raise ctx.fail(
            f"На балансе чата должно быть {_spaced(CATALOG_MIN_COINS)} коинов (сейчас {_spaced(coins)}). Пожертвовать: «Бкоин {{число}}»."
        )
    description = ctx.extra.strip()[:500]
    old = await _catalog_row(ctx)
    await ctx.db.execute(
        "INSERT INTO catalog(chat_id, status, description, updated_at) VALUES(?,?,?,?) "
        "ON CONFLICT(chat_id) DO UPDATE SET status='pending', description=COALESCE(NULLIF(excluded.description,''), description), updated_at=excluded.updated_at",
        (ctx.chat_id, "pending", description, now()),
    )
    await ctx.done(
        "Заявка на обновление карточки отправлена." if old else "Заявка на добавление в каталог отправлена. Её рассмотрят вручную."
    )


@router.cmd("каталог добавить", "каталог обновить", key="управление каталогом", rank=3, scope="group")
async def catalog_submit(ctx: Ctx):
    await _submit(ctx)


@router.cmd("каталог отменить", key="управление каталогом", rank=3, scope="group")
async def catalog_cancel(ctx: Ctx):
    removed = await ctx.db.count("DELETE FROM catalog WHERE chat_id=? AND status='pending'", (ctx.chat_id,))
    if not removed:
        raise ctx.fail("Активной заявки нет.")
    await ctx.done("Заявка отменена.")


@router.cmd("каталог удалить", key="управление каталогом", rank=3, scope="group")
async def catalog_remove(ctx: Ctx):
    if not await ctx.db.count("DELETE FROM catalog WHERE chat_id=?", (ctx.chat_id,)):
        raise ctx.fail("Чата нет в каталоге.")
    await ctx.done("Чат удалён из каталога.")


def _category_names(raw: str) -> list[str]:
    return [CATEGORIES[int(n) - 1] for n in raw.split() if n.isdigit() and 0 < int(n) <= len(CATEGORIES)]


@router.cmd("каталог", key="управление каталогом", scope="group")
async def catalog_card(ctx: Ctx):
    row = await _catalog_row(ctx)
    if row is None:
        raise ctx.fail("Чата нет в каталоге. Подать заявку: «Каталог добавить».")
    states = {"pending": "ожидает рассмотрения", "approved": "размещён", "rejected": "отклонён"}
    lines = [f"{e('catalog')} <b>Карточка в каталоге</b>", f"Статус: {states.get(row['status'], row['status'])}"]
    if row["description"]:
        lines.append(esc(row["description"]))
    names = _category_names(row["categories"])
    if names:
        lines.append("Категории: " + ", ".join(names))
    lines.append("Модераторы на сайте: " + ("показаны" if row["show_mods"] else "скрыты"))
    await ctx.reply("\n".join(lines))


@router.cmd("каталог категории", key="настройки каталога", rank=3, scope="group")
async def categories_list(ctx: Ctx):
    row = await _catalog_row(ctx)
    chosen = set((row["categories"] if row else "").split())
    lines = [f"{'✅' if str(i) in chosen else '▫️'} <b>{i}.</b> {name}" for i, name in enumerate(CATEGORIES, 1)]
    await ctx.reply(f"{e('catalog')} <b>Категории каталога</b>\n\n" + "\n".join(lines))


@router.cmd("+каталог категории", "-каталог категории", key="настройки каталога", rank=3, scope="group")
async def categories_edit(ctx: Ctx):
    row = await _catalog_row(ctx)
    if row is None:
        raise ctx.fail("Сначала подайте заявку: «Каталог добавить».")
    numbers = {t for t in ctx.tokens if t.isdigit() and 0 < int(t) <= len(CATEGORIES)}
    if not numbers:
        raise ctx.fail(f"Укажите номера категорий (1–{len(CATEGORIES)}).")
    current = set(row["categories"].split())
    current = current | numbers if is_on(ctx) else current - numbers
    await ctx.db.execute("UPDATE catalog SET categories=? WHERE chat_id=?", (" ".join(sorted(current, key=int)), ctx.chat_id))
    await ctx.done("Категории обновлены.")


@router.cmd("+каталог модераторы", "-каталог модераторы", key="настройки каталога", rank=3, scope="group")
async def catalog_mods(ctx: Ctx):
    if await _catalog_row(ctx) is None:
        raise ctx.fail("Чата нет в каталоге.")
    await ctx.db.execute("UPDATE catalog SET show_mods=? WHERE chat_id=?", (int(is_on(ctx)), ctx.chat_id))
    await ctx.done("Модераторы будут показаны в карточке." if is_on(ctx) else "Модераторы скрыты.")


@router.cmd("!каталог заявки", key="каталог заявки", owner_only=True, need_prefix=True)
async def catalog_queue(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT c.chat_id, c.updated_at, ch.title, ch.code, ch.coins FROM catalog c JOIN chats ch USING(chat_id) "
        "WHERE c.status='pending' ORDER BY ch.coins DESC LIMIT 30"
    )
    lines = [f"<code>{r['code']}</code> · {esc(r['title'])} · {r['coins']} коинов" for r in rows]
    await ctx.reply(f"{e('catalog')} <b>Заявки в каталог</b>\n\n" + ("\n".join(lines) or "Очередь пуста."))


async def _decide(ctx: Ctx, status: str) -> None:
    row = await ctx.db.one("SELECT chat_id, title FROM chats WHERE code=?", (ctx.args.strip().lower(),))
    if row is None or not await ctx.db.count("UPDATE catalog SET status=? WHERE chat_id=?", (status, row["chat_id"])):
        raise ctx.fail("Заявки с таким кодом нет.")
    verdict = "одобрена" if status == "approved" else "отклонена"
    with contextlib.suppress(TelegramAPIError):
        await ctx.bot.send_message(row["chat_id"], f"{e('catalog')} Заявка на размещение в каталоге {verdict}.")
    await ctx.done(f"Заявка «{esc(row['title'])}» {verdict}.")


@router.cmd("!каталог одобрить", key="каталог заявки", owner_only=True, need_prefix=True)
async def catalog_approve(ctx: Ctx):
    await _decide(ctx, "approved")


@router.cmd("!каталог отклонить", key="каталог заявки", owner_only=True, need_prefix=True)
async def catalog_reject(ctx: Ctx):
    await _decide(ctx, "rejected")


# реакции


@router.cmd("+реакции", "-реакции", "-все реакции от", key="реакции", rank=3, scope="group")
async def reactions(ctx: Ctx):
    await targets.need(ctx)
    await ctx.reply(
        f"{e('info')} Telegram не позволяет ботам запрещать реакции отдельным людям и стирать чужие. "
        "Ограничьте их в настройках чата: «Разрешения» → «Реакции»."
    )
