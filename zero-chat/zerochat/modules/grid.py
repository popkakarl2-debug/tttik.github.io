"""Сетки чатов: общее управление несколькими чатами."""

import re

from aiogram.exceptions import TelegramAPIError

from ..core import punish, targets
from ..core.context import Ctx
from ..core.db import now
from ..core.router import Command, Router
from ..core.util import esc, fmt_dt, human_period, mention, norm, parse_period
from ..emoji import e
from .chatsettings import drop_tg_admin, make_tg_admin

router = Router("сетка", "Сетка чатов", "сетки")

NAME_RE = re.compile(r"^[\w\-]{1,24}$")
MOD, ADMIN, OWNER = 1, 2, 3
ROLE_OF = {"мод": MOD, "админ": ADMIN}
ROLE_TITLE = {0: "нет", MOD: "глобальный модератор", ADMIN: "глобальный администратор", OWNER: "создатель сетки"}
DEFAULT_MUTE = 7 * 86400


# поиск сетки и ролей
async def grid_by_arg(ctx: Ctx, arg: str):
    arg = arg.strip()
    if arg.isdigit():
        row = await ctx.db.one("SELECT * FROM grids WHERE grid_id=?", (int(arg),))
    else:
        row = await ctx.db.one("SELECT * FROM grids WHERE name=? COLLATE NOCASE", (arg,))
    if row is None:
        raise ctx.fail("Не нашёл такую сетку. Свои сетки показывает «Чатнет» в личных сообщениях.")
    return row


async def grid_of(ctx: Ctx):
    row = await ctx.db.one("SELECT g.*, c.hidden FROM grid_chats c JOIN grids g ON g.grid_id=c.grid_id WHERE c.chat_id=?", (ctx.chat_id,))
    if row is None:
        raise ctx.fail("Этот чат не входит в сетку. Подключить: «Установить сетку {название}».")
    return row


async def role_in(ctx: Ctx, grid, user_id: int | None = None) -> int:
    user_id = user_id or ctx.user.id
    if user_id in ctx.cfg.owner_ids or grid["owner_id"] == user_id:
        return OWNER
    role = await ctx.db.scalar("SELECT role FROM grid_roles WHERE grid_id=? AND user_id=?", (grid["grid_id"], user_id))
    return ROLE_OF.get(role, 0)


async def need_role(ctx: Ctx, grid, minimum: int) -> None:
    if await role_in(ctx, grid) < minimum:
        raise ctx.fail("Недостаточно прав в сетке. Если вы создатель, но бот вас не узнаёт, попробуйте «Сетка восстановить создателя».")


async def grid_chats(ctx: Ctx, grid_id: int, *, include_hidden: bool = True) -> list:
    sql = (
        "SELECT g.chat_id, g.hidden, g.description, c.title, c.link, c.username FROM grid_chats g "
        "LEFT JOIN chats c ON c.chat_id=g.chat_id WHERE g.grid_id=?"
    )
    if not include_hidden:
        sql += " AND g.hidden=0"
    return await ctx.db.all(sql + " ORDER BY g.rowid", (grid_id,))


async def everywhere(ctx: Ctx, grid_id: int, action) -> tuple[int, int]:
    """Выполняет действие в каждом чате сетки. Возвращает (успешно, всего)."""
    chats = await grid_chats(ctx, grid_id)
    done = 0
    for row in chats:
        try:
            await action(row["chat_id"])
            done += 1
        except TelegramAPIError:
            continue
    return done, len(chats)


async def ensure_row(ctx: Ctx, chat_id: int, user_id: int) -> None:
    await ctx.db.execute("INSERT OR IGNORE INTO chat_members(chat_id, user_id, first_seen) VALUES(?,?,?)", (chat_id, user_id, now()))


def _score(done: int, total: int) -> str:
    return f"выполнено в {done} из {total} чатов"


# создание и подключение
@router.cmd("создать сетку", key="создать сетку", scope="private")
async def create_grid(ctx: Ctx):
    name = ctx.args.strip()
    if not NAME_RE.match(name):
        raise ctx.fail("Название — до 24 символов, без пробелов: «Создать сетку моя-сеть».")
    if await ctx.db.one("SELECT 1 FROM grids WHERE name=? COLLATE NOCASE", (name,)):
        raise ctx.fail("Сетка с таким названием уже есть.")
    grid_id = await ctx.db.execute("INSERT INTO grids(owner_id, name) VALUES(?,?)", (ctx.user.id, name))
    await ctx.reply(
        f"{e('grid')} Сетка «{esc(name)}» создана, номер <code>{grid_id}</code>.\n"
        f"В каждом своём чате напишите: <code>Установить сетку {esc(name)}</code>"
    )


@router.cmd("чатнет", key="чатнет", scope="private")
async def my_grids(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT g.grid_id, g.name, g.owner_id, (SELECT COUNT(*) FROM grid_chats c WHERE c.grid_id=g.grid_id) AS n "
        "FROM grids g WHERE g.owner_id=? OR g.grid_id IN (SELECT grid_id FROM grid_roles WHERE user_id=?) ORDER BY g.grid_id",
        (ctx.user.id, ctx.user.id),
    )
    if not rows:
        await ctx.reply(f"{e('grid')} У вас нет сеток. Создать: «Создать сетку {{название}}».")
        return
    lines = [f"{e('dot')}<code>{r['grid_id']}</code> · {esc(r['name'])} — чатов: {r['n']}" for r in rows]
    await ctx.reply(f"{e('grid')} <b>Ваши сетки</b>\n\n" + "\n".join(lines))


async def _attach(ctx: Ctx, hidden: bool) -> None:
    if ctx.message.chat.type == "private":
        raise ctx.fail("Эту команду нужно писать в подключаемом чате.")
    if not ctx.args:
        raise ctx.fail("Укажите сетку: «Установить сетку {название или номер}».")
    grid = await grid_by_arg(ctx, ctx.args)
    description = ctx.extra.strip()[:200] or None
    existing = await ctx.db.one("SELECT grid_id FROM grid_chats WHERE chat_id=?", (ctx.chat_id,))
    if existing and existing["grid_id"] != grid["grid_id"]:
        raise ctx.fail("Чат уже входит в другую сетку. Сначала: «Удалить из сетки».")
    await ctx.db.execute(
        "INSERT INTO grid_chats(grid_id, chat_id, hidden, description) VALUES(?,?,?,?) "
        "ON CONFLICT(chat_id) DO UPDATE SET hidden=excluded.hidden, description=COALESCE(excluded.description, description)",
        (grid["grid_id"], ctx.chat_id, int(hidden), description),
    )
    await ctx.done(f"Чат подключён к сетке «{esc(grid['name'])}»" + (" и скрыт из списка." if hidden else "."))


@router.cmd("установить сетку", "+сетка", key="установить сетку", rank=5, scope="group")
async def attach(ctx: Ctx):
    await _attach(ctx, False)


@router.cmd("+скрытая сетка", key="установить сетку", rank=5, scope="group")
async def attach_hidden(ctx: Ctx):
    await _attach(ctx, True)


@router.cmd("удалить из сетки", key="установить сетку", rank=5, scope="group")
async def detach(ctx: Ctx):
    removed = await ctx.db.count("DELETE FROM grid_chats WHERE chat_id=?", (ctx.chat_id,))
    await ctx.done("Чат убран из сетки." if removed else "Чат и так не входил в сетку.")


@router.cmd("удалить сетку", key="создать сетку", scope="private")
async def delete_grid(ctx: Ctx):
    grid = await grid_by_arg(ctx, ctx.args)
    if await role_in(ctx, grid) < OWNER:
        raise ctx.fail("Удалить сетку может только её создатель.")
    for table in ("grid_chats", "grid_roles", "grid_punish"):
        await ctx.db.execute(f"DELETE FROM {table} WHERE grid_id=?", (grid["grid_id"],))
    await ctx.db.execute("DELETE FROM grids WHERE grid_id=?", (grid["grid_id"],))
    await ctx.done(f"Сетка «{esc(grid['name'])}» удалена вместе со связями чатов.")


# просмотр
def _chat_line(row, number: int | None = None) -> str:
    title = esc(row["title"] or row["chat_id"])
    link = row["link"] or (f"https://t.me/{row['username']}" if row["username"] else None)
    label = f'<a href="{esc(link)}">{title}</a>' if link else title
    prefix = f"{number}. " if number else f"{e('dot')}"
    hidden = f" {e('lock')}" if row["hidden"] else ""
    desc = f"\n   <i>{esc(row['description'])}</i>" if row["description"] else ""
    return f"{prefix}{label}{hidden}{desc}"


async def _show_chats(ctx: Ctx, full: bool) -> None:
    grid = await grid_of(ctx)
    if full:
        await need_role(ctx, grid, MOD)
    rows = await grid_chats(ctx, grid["grid_id"], include_hidden=full)
    lines = [_chat_line(r) for r in rows]
    await ctx.reply(f"{e('grid')} <b>{esc(grid['name'])}</b> · чатов: {len(rows)}\n\n" + "\n".join(lines))


@router.cmd("чаты", key="чаты", scope="group")
async def chats(ctx: Ctx):
    await _show_chats(ctx, False)


@router.cmd("чаты фулл", key="чаты", scope="group")
async def chats_full(ctx: Ctx):
    await _show_chats(ctx, True)


@router.cmd("сетка", key="сетка", scope="any")
async def grid_info(ctx: Ctx):
    """«Сетка {название}» и «Сетка {название} удалить {номер}» (ЛС)."""
    tokens = ctx.tokens
    if not tokens:
        raise ctx.fail("Укажите сетку: «Сетка {название или номер}».")
    grid = await grid_by_arg(ctx, tokens[0])
    if await role_in(ctx, grid) < MOD:
        raise ctx.fail("Состав сетки видят только её модераторы.")
    rows = await grid_chats(ctx, grid["grid_id"])
    if len(tokens) >= 3 and norm(tokens[1]) == "удалить" and tokens[2].isdigit():
        if await role_in(ctx, grid) < OWNER:
            raise ctx.fail("Убирать чаты из сетки заочно может только её создатель.")
        index = int(tokens[2])
        if not 1 <= index <= len(rows):
            raise ctx.fail("Нет чата с таким номером.")
        await ctx.db.execute("DELETE FROM grid_chats WHERE chat_id=?", (rows[index - 1]["chat_id"],))
        await ctx.done("Чат убран из сетки.")
        return
    lines = [_chat_line(r, i) for i, r in enumerate(rows, 1)]
    await ctx.reply(f"{e('grid')} <b>{esc(grid['name'])}</b> · чатов: {len(rows)}\n\n" + "\n".join(lines))


# роли
async def _set_role(ctx: Ctx, role: str | None, need: int) -> None:
    grid = await grid_of(ctx)
    await need_role(ctx, grid, need)
    person, _ = await targets.need(ctx)
    if person.is_bot or person.id == grid["owner_id"]:
        raise ctx.fail("Этому пользователю роль не назначить.")
    if role is None:
        await ctx.db.execute("DELETE FROM grid_roles WHERE grid_id=? AND user_id=?", (grid["grid_id"], person.id))
        await ctx.done(f"{await ctx.display(person.id)} больше не имеет роли в сетке.")
        return
    await ctx.db.execute("INSERT OR REPLACE INTO grid_roles(grid_id, user_id, role) VALUES(?,?,?)", (grid["grid_id"], person.id, role))
    await ctx.done(f"{await ctx.display(person.id)} — {ROLE_TITLE[ROLE_OF[role]]} сетки «{esc(grid['name'])}».")


@router.cmd("+глмодер", key="сетка роли", scope="group")
async def add_gmod(ctx: Ctx):
    await _set_role(ctx, "мод", ADMIN)


@router.cmd("-глмодер", key="сетка роли", scope="group")
async def drop_gmod(ctx: Ctx):
    await _set_role(ctx, None, ADMIN)


@router.cmd("+гладмин", key="сетка роли", scope="group")
async def add_gadmin(ctx: Ctx):
    await _set_role(ctx, "админ", OWNER)


@router.cmd("-гладмин", key="сетка роли", scope="group")
async def drop_gadmin(ctx: Ctx):
    await _set_role(ctx, None, OWNER)


@router.cmd("сетка модеры", key="сетка роли", scope="group")
async def staff(ctx: Ctx):
    grid = await grid_of(ctx)
    await need_role(ctx, grid, MOD)
    rows = await ctx.db.all("SELECT user_id, role FROM grid_roles WHERE grid_id=? ORDER BY role", (grid["grid_id"],))
    lines = [f"{e('crown')} {await ctx.display(grid['owner_id'])} — создатель"] if grid["owner_id"] else []
    for r in rows:
        lines.append(f"{e('mod')} {await ctx.display(r['user_id'])} — {ROLE_TITLE[ROLE_OF[r['role']]]}")
    await ctx.reply(f"{e('grid')} <b>Состав сетки «{esc(grid['name'])}»</b>\n\n" + "\n".join(lines))


@router.regex(r"сетка\s+(!+)\s*модер(?:\s+(.+))?", key="сетка роли", scope="group")
async def grid_rank(ctx: Ctx):
    grid = await grid_of(ctx)
    await need_role(ctx, grid, ADMIN)
    rank = min(len(ctx.match.group(1)), 4)
    person, _ = await targets.need(ctx, (ctx.match.group(2) or "").split())
    if person.is_bot:
        raise ctx.fail("Ботам ранги не выдаются.")

    async def apply(chat_id: int) -> None:
        await ensure_row(ctx, chat_id, person.id)
        await ctx.db.execute(
            "UPDATE chat_members SET rank=?, rank_by=?, rank_at=? WHERE chat_id=? AND user_id=? AND rank<5",
            (rank, ctx.user.id, now(), chat_id, person.id),
        )

    done, total = await everywhere(ctx, grid["grid_id"], apply)
    await ctx.done(f"{await ctx.display(person.id)}: ранг {rank} в сетке, {_score(done, total)}.")


@router.cmd("сетка разжаловать", key="сетка роли", scope="group")
async def grid_demote(ctx: Ctx):
    grid = await grid_of(ctx)
    await need_role(ctx, grid, ADMIN)
    person, _ = await targets.need(ctx)

    async def apply(chat_id: int) -> None:
        await ctx.db.execute("UPDATE chat_members SET rank=0 WHERE chat_id=? AND user_id=? AND rank<5", (chat_id, person.id))

    done, total = await everywhere(ctx, grid["grid_id"], apply)
    await ctx.done(f"{await ctx.display(person.id)} разжалован в сетке, {_score(done, total)}.")


# глобальные наказания
async def _target(ctx: Ctx, grid):
    person, rest = await targets.need(ctx)
    if person.id == ctx.app.bot_id or person.id == ctx.user.id:
        raise ctx.fail("Это действие к себе и ко мне не применить.")
    if await role_in(ctx, grid, person.id) >= await role_in(ctx, grid):
        raise ctx.fail("Роль этого пользователя в сетке не ниже вашей.")
    return person, rest


@router.cmd("глобан", key="глобальные наказания", scope="group")
async def global_ban(ctx: Ctx):
    grid = await grid_of(ctx)
    await need_role(ctx, grid, MOD)
    person, _ = await _target(ctx, grid)
    await ctx.db.execute(
        "INSERT OR REPLACE INTO grid_punish(grid_id, user_id, kind, by_id, at) VALUES(?,?,'ban',?,?)",
        (grid["grid_id"], person.id, ctx.user.id, now()),
    )
    done, total = await everywhere(
        ctx, grid["grid_id"], lambda chat: punish.ban(ctx.app, chat, person.id, ctx.user.id, "глобальный бан сетки")
    )
    await ctx.reply(f"{e('ban')} {await ctx.display(person.id)} заблокирован в сетке, {_score(done, total)}.")


@router.cmd("глоразбан", key="глобальные наказания", scope="group")
async def global_unban(ctx: Ctx):
    grid = await grid_of(ctx)
    await need_role(ctx, grid, MOD)
    person, _ = await targets.need(ctx)
    await ctx.db.execute("DELETE FROM grid_punish WHERE grid_id=? AND user_id=? AND kind='ban'", (grid["grid_id"], person.id))
    done, total = await everywhere(ctx, grid["grid_id"], lambda chat: punish.unban(ctx.app, chat, person.id))
    await ctx.reply(f"{e('ok')} {await ctx.display(person.id)} разблокирован в сетке, {_score(done, total)}.")


@router.cmd("гломут", key="глобальные наказания", scope="group")
async def global_mute(ctx: Ctx):
    grid = await grid_of(ctx)
    await need_role(ctx, grid, MOD)
    person, rest = await _target(ctx, grid)
    seconds, _ = parse_period(rest, DEFAULT_MUTE)
    await ctx.db.execute(
        "INSERT OR REPLACE INTO grid_punish(grid_id, user_id, kind, by_id, at) VALUES(?,?,'mute',?,?)",
        (grid["grid_id"], person.id, ctx.user.id, now()),
    )
    done, total = await everywhere(
        ctx, grid["grid_id"], lambda chat: punish.mute(ctx.app, chat, person.id, ctx.user.id, "глобальный мут сетки", seconds)
    )
    await ctx.reply(f"{e('mute')} {await ctx.display(person.id)} в глобальном муте на {human_period(seconds)}, {_score(done, total)}.")


@router.cmd("глоразмут", key="глобальные наказания", scope="group")
async def global_unmute(ctx: Ctx):
    grid = await grid_of(ctx)
    await need_role(ctx, grid, MOD)
    person, _ = await targets.need(ctx)
    await ctx.db.execute("DELETE FROM grid_punish WHERE grid_id=? AND user_id=? AND kind='mute'", (grid["grid_id"], person.id))
    done, total = await everywhere(ctx, grid["grid_id"], lambda chat: punish.unmute(ctx.app, chat, person.id))
    await ctx.reply(f"{e('unmute')} {await ctx.display(person.id)} размучен в сетке, {_score(done, total)}.")


@router.cmd("сетка кик", key="глобальные наказания", scope="group")
async def global_kick(ctx: Ctx):
    grid = await grid_of(ctx)
    await need_role(ctx, grid, MOD)
    person, _ = await _target(ctx, grid)
    done, total = await everywhere(ctx, grid["grid_id"], lambda chat: punish.kick(ctx.app, chat, person.id))
    await ctx.reply(f"{e('kick')} {await ctx.display(person.id)} исключён из сетки, {_score(done, total)}.")


async def _punish_list(ctx: Ctx, kind: str, title: str) -> None:
    grid = await grid_of(ctx)
    await need_role(ctx, grid, MOD)
    rows = await ctx.db.all(
        "SELECT user_id, by_id, at FROM grid_punish WHERE grid_id=? AND kind=? ORDER BY at DESC LIMIT 50",
        (grid["grid_id"], kind),
    )
    if not rows:
        await ctx.reply(f"{e('list')} {title}: список пуст.")
        return
    lines = [f"{e('dot')}{mention(r['user_id'], await ctx.app.name_of(r['user_id']))} · {fmt_dt(r['at'])}" for r in rows]
    await ctx.reply(f"{e('list')} <b>{title}</b> · {len(rows)}\n\n" + "\n".join(lines))


@router.cmd("сетка баны", key="глобальные наказания", scope="group")
async def grid_bans(ctx: Ctx):
    await _punish_list(ctx, "ban", "Баны сетки")


@router.cmd("сетка муты", key="глобальные наказания", scope="group")
async def grid_mutes(ctx: Ctx):
    await _punish_list(ctx, "mute", "Муты сетки")


# глобальный доступ команд
async def _grid_access(ctx: Ctx, rank: int | None) -> None:
    grid = await grid_of(ctx)
    await need_role(ctx, grid, ADMIN)
    words = ctx.tokens
    if rank is None and len(words) >= 2 and words[-1].isdigit() and int(words[-1]) <= 6:
        rank, words = int(words[-1]), words[:-1]
    if not words or rank is None:
        raise ctx.fail("Формат: «Сетка дк {команда} {ранг}», «Сетка +дк {команда}», «Сетка -дк {команда}».")
    found = ctx.app.registry.lookup(" ".join(words))
    if found is None:
        raise ctx.fail("Не нашёл такую команду или раздел.")
    key = found.key
    if isinstance(found, Command) and found.section.key == "доступ команд":
        raise ctx.fail("Команды управления доступом ограничить нельзя.")

    async def apply(chat_id: int) -> None:
        old = await ctx.db.get(chat_id, f"дк:{key}")
        await ctx.db.put(chat_id, f"дк:{key}", rank)
        await ctx.db.execute(
            "INSERT INTO access_log(chat_id, key, by_id, old_rank, new_rank, at) VALUES(?,?,?,?,?,?)",
            (chat_id, key, ctx.user.id, old, rank, now()),
        )

    done, total = await everywhere(ctx, grid["grid_id"], apply)
    await ctx.done(f"«{esc(key)}»: ранг {rank}, {_score(done, total)}.")


@router.cmd("сетка +дк", key="глобальный дк", scope="group")
async def grid_dk_on(ctx: Ctx):
    await _grid_access(ctx, 0)


@router.cmd("сетка -дк", key="глобальный дк", scope="group")
async def grid_dk_off(ctx: Ctx):
    await _grid_access(ctx, 6)


@router.cmd("сетка дк", key="глобальный дк", scope="group")
async def grid_dk_set(ctx: Ctx):
    await _grid_access(ctx, None)


# telegram-администраторы
@router.cmd("сетка +тг админ", key="глобальные тг админы", scope="group")
async def grid_tg_admin(ctx: Ctx):
    grid = await grid_of(ctx)
    await need_role(ctx, grid, ADMIN)
    person, rest = await targets.need(ctx)
    title = " ".join(rest).strip() or None
    done, total = await everywhere(ctx, grid["grid_id"], lambda chat: make_tg_admin(ctx.app, chat, person.id, title))
    await ctx.done(f"{await ctx.display(person.id)} назначен администратором, {_score(done, total)}.")


@router.cmd("сетка -тг админ", key="глобальные тг админы", scope="group")
async def grid_tg_admin_drop(ctx: Ctx):
    grid = await grid_of(ctx)
    await need_role(ctx, grid, ADMIN)
    person, _ = await targets.need(ctx)
    done, total = await everywhere(ctx, grid["grid_id"], lambda chat: drop_tg_admin(ctx.app, chat, person.id))
    await ctx.done(f"С {await ctx.display(person.id)} снят статус администратора, {_score(done, total)}.")


# права создателя сетки
@router.cmd("сетка снимаю полномочия", key="права сетки", scope="group")
async def grid_resign(ctx: Ctx):
    grid = await grid_of(ctx)
    if grid["owner_id"] != ctx.user.id:
        raise ctx.fail("Вы не создатель этой сетки.")
    await ctx.db.execute("UPDATE grids SET owner_id=0 WHERE grid_id=?", (grid["grid_id"],))
    await ctx.db.execute("INSERT OR REPLACE INTO grid_roles(grid_id, user_id, role) VALUES(?,?,'бывший')", (grid["grid_id"], ctx.user.id))
    await ctx.done("Полномочия в сетке сняты. Вернуть: «Сетка восстановить создателя».")


@router.cmd("сетка восстановить создателя", key="права сетки", scope="group")
async def grid_restore(ctx: Ctx):
    grid = await grid_of(ctx)
    former = await ctx.db.one("SELECT 1 FROM grid_roles WHERE grid_id=? AND user_id=? AND role='бывший'", (grid["grid_id"], ctx.user.id))
    if not (former and grid["owner_id"] == 0):
        raise ctx.fail("Восстановить можно только полномочия, которые вы сами сняли.")
    await ctx.db.execute("UPDATE grids SET owner_id=? WHERE grid_id=?", (ctx.user.id, grid["grid_id"]))
    await ctx.db.execute("DELETE FROM grid_roles WHERE grid_id=? AND user_id=?", (grid["grid_id"], ctx.user.id))
    await ctx.done("Права создателя сетки возвращены.")


@router.cmd("сетка передать создателя", key="права сетки", scope="group")
async def grid_transfer(ctx: Ctx):
    grid = await grid_of(ctx)
    if grid["owner_id"] != ctx.user.id:
        raise ctx.fail("Передать сетку может только её создатель.")
    person, _ = await targets.need(ctx)
    if person.is_bot or person.id == ctx.user.id:
        raise ctx.fail("Выберите другого пользователя.")
    await ctx.db.execute("DELETE FROM grid_roles WHERE grid_id=? AND user_id=?", (grid["grid_id"], person.id))
    await ctx.db.execute("UPDATE grids SET owner_id=? WHERE grid_id=?", (person.id, grid["grid_id"]))
    await ctx.done(f"Сетка «{esc(grid['name'])}» передана: {await ctx.display(person.id)}.")
