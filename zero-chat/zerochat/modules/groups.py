"""Кланы (одно членство) и кружки (несколько) внутри чата."""

from dataclasses import dataclass

from ..core import pager, targets, wallet
from ..core.context import Ctx
from ..core.router import Router
from ..core.util import esc, mention
from ..emoji import e

router = Router("кланы", "Кланы и кружки", "кружки", "кружок")

NAME_LIMIT = 40
DESC_LIMIT = 300
MENTION_CAP = 100


@dataclass(frozen=True)
class Kind:
    key: str  # clan | club
    table: str
    members: str
    bans: str
    fk: str
    title: str  # «клан»
    plural: str  # «Кланы»
    emoji: str
    single: bool  # можно состоять только в одном


CLAN = Kind("clan", "clans", "clan_members", "clan_bans", "clan_id", "клан", "Кланы", "clan", True)
CLUB = Kind("club", "clubs", "club_members", "club_bans", "club_id", "кружок", "Кружки", "club", False)


# общие операции
async def get(ctx: Ctx, kind: Kind, number: str | int):
    if not str(number).isdigit():
        raise ctx.fail(f"Укажите номер: «{kind.title.capitalize()} … {{номер}}».")
    row = await ctx.db.one(f"SELECT * FROM {kind.table} WHERE id=? AND chat_id=?", (int(number), ctx.chat_id))
    if row is None:
        raise ctx.fail(f"Такого {'клана' if kind.single else 'кружка'} в этом чате нет.")
    return row


async def mine(ctx: Ctx, kind: Kind):
    order = "" if kind.single else " ORDER BY m.main DESC, t.id"
    return await ctx.db.all(
        f"SELECT t.* FROM {kind.table} t JOIN {kind.members} m ON m.{kind.fk}=t.id WHERE t.chat_id=? AND m.user_id=?{order}",
        (ctx.chat_id, ctx.user.id),
    )


def _title_text(ctx: Ctx) -> tuple[str, str]:
    name = ctx.args.strip()
    return name[:NAME_LIMIT], ctx.extra.strip()[:DESC_LIMIT]


def _own(ctx: Ctx, row) -> None:
    if row["owner_id"] != ctx.user.id:
        raise ctx.fail("Это может сделать только создатель.")


async def create(ctx: Ctx, kind: Kind, name: str, description: str) -> None:
    if not name:
        raise ctx.fail(f"Укажите название: «Создать {kind.title} {{название}}».")
    if kind.single and await ctx.db.one(f"SELECT 1 FROM {kind.table} WHERE chat_id=? AND owner_id=?", (ctx.chat_id, ctx.user.id)):
        raise ctx.fail("Вы уже создали клан. Один пользователь — один клан.")
    if await ctx.db.one(f"SELECT 1 FROM {kind.table} WHERE chat_id=? AND name=? COLLATE NOCASE", (ctx.chat_id, name)):
        raise ctx.fail("Название занято.")
    row_id = await ctx.db.execute(
        f"INSERT INTO {kind.table}(chat_id, owner_id, name, description) VALUES(?,?,?,?)",
        (ctx.chat_id, ctx.user.id, name, description or None),
    )
    await join(ctx, kind, row_id, force=True, silent=True)
    await ctx.reply(f"{e(kind.emoji)} {kind.title.capitalize()} «{esc(name)}» создан, номер <code>{row_id}</code>.")


async def join(ctx: Ctx, kind: Kind, number: int | str, *, force: bool = False, silent: bool = False) -> None:
    row = await get(ctx, kind, number)
    if await ctx.db.one(f"SELECT 1 FROM {kind.bans} WHERE {kind.fk}=? AND user_id=?", (row["id"], ctx.user.id)):
        raise ctx.fail("Создатель закрыл вам вход.")
    invited = await ctx.db.one("SELECT 1 FROM invitations WHERE kind=? AND target_id=? AND user_id=?", (kind.key, row["id"], ctx.user.id))
    if row["closed"] and not invited and not force:
        raise ctx.fail("Вход закрыт: нужно приглашение создателя.")
    if kind.single:
        await ctx.db.execute(
            f"DELETE FROM {kind.members} WHERE user_id=? AND {kind.fk} IN (SELECT id FROM {kind.table} WHERE chat_id=?)",
            (ctx.user.id, ctx.chat_id),
        )
    await ctx.db.execute(f"INSERT OR IGNORE INTO {kind.members}({kind.fk}, user_id) VALUES(?,?)", (row["id"], ctx.user.id))
    await ctx.db.execute("DELETE FROM invitations WHERE kind=? AND target_id=? AND user_id=?", (kind.key, row["id"], ctx.user.id))
    if not silent:
        await ctx.done(f"Вы в составе: «{esc(row['name'])}».")


async def leave(ctx: Ctx, kind: Kind, number: str | None) -> None:
    if kind.single:
        rows = await mine(ctx, kind)
        if not rows:
            raise ctx.fail("Вы не состоите в клане.")
        row = rows[0]
    else:
        row = await get(ctx, kind, number or "")
    removed = await ctx.db.count(f"DELETE FROM {kind.members} WHERE {kind.fk}=? AND user_id=?", (row["id"], ctx.user.id))
    if not removed:
        raise ctx.fail("Вы там не состоите.")
    await ctx.done(f"Вы вышли: «{esc(row['name'])}».")


async def delete(ctx: Ctx, kind: Kind, row, *, by_mod: bool) -> None:
    for table in (kind.members, kind.bans):
        await ctx.db.execute(f"DELETE FROM {table} WHERE {kind.fk}=?", (row["id"],))
    await ctx.db.execute(f"DELETE FROM {kind.table} WHERE id=?", (row["id"],))
    await ctx.db.execute("DELETE FROM invitations WHERE kind=? AND target_id=?", (kind.key, row["id"]))
    await ctx.done(f"{kind.title.capitalize()} «{esc(row['name'])}» удалён" + (" модератором." if by_mod else "."))


async def listing(ctx: Ctx, kind: Kind) -> None:
    page, _ = pager.parse_page(ctx.tokens)
    rows = await ctx.db.all(
        f"SELECT t.*, (SELECT COUNT(*) FROM {kind.members} m WHERE m.{kind.fk}=t.id) AS n FROM {kind.table} t "
        "WHERE t.chat_id=? ORDER BY t.coins DESC, n DESC, t.id",
        (ctx.chat_id,),
    )
    part, page, pages = pager.slice_page(rows, page)
    if not part:
        await ctx.reply(f"{e(kind.emoji)} {kind.plural} пока нет. Создать: «Создать {kind.title} {{название}}».")
        return
    lines = []
    for r in part:
        lock = f" {e('lock')}" if r["closed"] else ""
        lines.append(f"<code>{r['id']}</code> · <b>{esc(r['name'])}</b>{lock} — {r['n']} уч. · {wallet.fmt('coins', r['coins'])}")
    await ctx.reply(f"{e(kind.emoji)} <b>{kind.plural} чата</b>\n\n" + "\n".join(lines), pager.keyboard(kind.plural.lower(), page, pages))


async def roster(ctx: Ctx, kind: Kind, number: str) -> None:
    row = await get(ctx, kind, number)
    ids = [r["user_id"] for r in await ctx.db.all(f"SELECT user_id FROM {kind.members} WHERE {kind.fk}=?", (row["id"],))]
    lines = [f"{e('dot')}{await ctx.display(i)}" + (" · создатель" if i == row["owner_id"] else "") for i in ids[:60]]
    await ctx.reply(f"{e(kind.emoji)} <b>{esc(row['name'])}</b> · {len(ids)} уч.\n\n" + "\n".join(lines))


async def card(ctx: Ctx, kind: Kind, row) -> None:
    count = await ctx.db.scalar(f"SELECT COUNT(*) FROM {kind.members} WHERE {kind.fk}=?", (row["id"],), 0)
    kind_text = "закрытый" if row["closed"] else "открытый"
    await ctx.reply(
        f"{e(kind.emoji)} <b>{esc(row['name'])}</b> <code>{row['id']}</code>\n"
        + (f"<i>{esc(row['description'])}</i>\n" if row["description"] else "")
        + f"{e('crown')} Создатель: {await ctx.display(row['owner_id'])}\n"
        f"{e('users')} Участников: {count} · {kind_text}\n"
        f"{e('coins')} Репутация: {wallet.fmt('coins', row['coins'])}"
    )


async def edit(ctx: Ctx, kind: Kind, row, name: str, description: str) -> None:
    _own(ctx, row)
    if not name:
        raise ctx.fail("Укажите новое название.")
    await ctx.db.execute(
        f"UPDATE {kind.table} SET name=?, description=COALESCE(?, description) WHERE id=?", (name, description or None, row["id"])
    )
    await ctx.done("Данные обновлены.")


async def contribute(ctx: Ctx, kind: Kind, row, amount: str) -> None:
    if not amount.isdigit() or int(amount) <= 0:
        raise ctx.fail("Укажите число коинов.")
    value = int(amount)
    if not await wallet.change(ctx.db, ctx.user.id, "coins", -value, f"репутация: {row['name']}"):
        raise ctx.fail("Не хватает коинов.")
    await ctx.db.execute(f"UPDATE {kind.table} SET coins=coins+? WHERE id=?", (value, row["id"]))
    await ctx.done(f"«{esc(row['name'])}»: +{wallet.fmt('coins', value)} к репутации.")


async def set_closed(ctx: Ctx, kind: Kind, row, closed: bool) -> None:
    _own(ctx, row)
    await ctx.db.execute(f"UPDATE {kind.table} SET closed=? WHERE id=?", (int(closed), row["id"]))
    await ctx.done("Вход закрыт, вступить можно по приглашению." if closed else "Вход открыт для всех.")


async def call_all(ctx: Ctx, kind: Kind, row) -> None:
    is_member = await ctx.db.one(f"SELECT 1 FROM {kind.members} WHERE {kind.fk}=? AND user_id=?", (row["id"], ctx.user.id))
    allowed = row["owner_id"] == ctx.user.id or bool(is_member) or (not kind.single and row["open_call"])
    if not allowed:
        raise ctx.fail("Созывать могут только участники, а у этого кружка созыв закрыт.")
    ids = [r["user_id"] for r in await ctx.db.all(f"SELECT user_id FROM {kind.members} WHERE {kind.fk}=?", (row["id"],))]
    names = [mention(i, await ctx.app.name_of(i)) for i in ids[:MENTION_CAP] if i != ctx.user.id]
    if not names:
        raise ctx.fail("Звать некого.")
    await ctx.send(f"{e('bell')} {esc(row['name'])}: общий сбор от {await ctx.display(ctx.user.id)}\n\n" + " ".join(names))


async def invite(ctx: Ctx, kind: Kind, row, tokens: list[str]) -> None:
    _own(ctx, row)
    person, _ = await targets.need(ctx, tokens)
    await ctx.db.execute("INSERT OR IGNORE INTO invitations(kind, target_id, user_id) VALUES(?,?,?)", (kind.key, row["id"], person.id))
    await ctx.reply(
        f"{e('mail')} {await ctx.display(person.id)}, вас приглашают в «{esc(row['name'])}». "
        f"Принять: «{kind.title.capitalize()} вступить {row['id']}»."
    )


async def kick(ctx: Ctx, kind: Kind, row, tokens: list[str], *, ban: bool) -> None:
    _own(ctx, row)
    person, _ = await targets.need(ctx, tokens)
    if person.id == row["owner_id"]:
        raise ctx.fail("Создателя исключить нельзя.")
    await ctx.db.execute(f"DELETE FROM {kind.members} WHERE {kind.fk}=? AND user_id=?", (row["id"], person.id))
    if ban:
        await ctx.db.execute(f"INSERT OR IGNORE INTO {kind.bans}({kind.fk}, user_id) VALUES(?,?)", (row["id"], person.id))
    await ctx.done(f"{await ctx.display(person.id)} {'в чёрном списке' if ban else 'исключён'}: «{esc(row['name'])}».")


# кланы
async def _my_clan(ctx: Ctx):
    rows = await mine(ctx, CLAN)
    if not rows:
        raise ctx.fail("Вы не состоите в клане. Список: «Кланы».")
    return rows[0]


async def _owned_clan(ctx: Ctx):
    row = await ctx.db.one("SELECT * FROM clans WHERE chat_id=? AND owner_id=?", (ctx.chat_id, ctx.user.id))
    if row is None:
        raise ctx.fail("У вас нет своего клана.")
    return row


@router.cmd("создать клан", key="создание кланов", scope="group")
async def clan_create(ctx: Ctx):
    await create(ctx, CLAN, *_title_text(ctx))


@router.cmd("клан изменить", key="создание кланов", scope="group")
async def clan_edit(ctx: Ctx):
    await edit(ctx, CLAN, await _owned_clan(ctx), *_title_text(ctx))


@router.cmd("мой клан", key="кланы", scope="group")
async def clan_mine(ctx: Ctx):
    await card(ctx, CLAN, await _my_clan(ctx))


@router.cmd("удалить клан", key="удаление модератором клана", scope="group")
async def clan_delete(ctx: Ctx):
    if ctx.tokens and ctx.tokens[0].isdigit():
        await ctx.need_rank(2)
        await delete(ctx, CLAN, await get(ctx, CLAN, ctx.tokens[0]), by_mod=True)
        return
    await delete(ctx, CLAN, await _owned_clan(ctx), by_mod=False)


@router.cmd("клан вступить", "+клан", key="вступление в кланы", scope="group")
async def clan_join(ctx: Ctx):
    await join(ctx, CLAN, ctx.tokens[0] if ctx.tokens else "")


@router.cmd("выйти из клана", "-клан", key="вступление в кланы", scope="group")
async def clan_leave(ctx: Ctx):
    await leave(ctx, CLAN, None)


@router.cmd("кланы", key="вызов списка кланов", scope="group")
async def clan_list(ctx: Ctx):
    await listing(ctx, CLAN)


@router.cmd("участники клана", key="список участников клана", scope="group")
async def clan_roster(ctx: Ctx):
    await roster(ctx, CLAN, ctx.tokens[0] if ctx.tokens else "")


@router.cmd("клан коины", key="кланы", scope="group")
async def clan_coins(ctx: Ctx):
    await contribute(ctx, CLAN, await _my_clan(ctx), ctx.tokens[0] if ctx.tokens else "")


@router.cmd("клан тип", key="создание кланов", scope="group")
async def clan_type(ctx: Ctx):
    word = (ctx.tokens[0] if ctx.tokens else "").lower()
    if word not in ("открытый", "закрытый"):
        raise ctx.fail("Формат: «Клан тип открытый» или «Клан тип закрытый».")
    await set_closed(ctx, CLAN, await _owned_clan(ctx), word == "закрытый")


@router.cmd("клан созвать всех", key="вызов участников клана", scope="group")
async def clan_call(ctx: Ctx):
    await call_all(ctx, CLAN, await _my_clan(ctx))


@router.cmd("клан пригласить", key="создание кланов", scope="group")
async def clan_invite(ctx: Ctx):
    await invite(ctx, CLAN, await _owned_clan(ctx), ctx.tokens)


@router.cmd("клан исключить", key="создание кланов", scope="group")
async def clan_kick(ctx: Ctx):
    await kick(ctx, CLAN, await _owned_clan(ctx), ctx.tokens, ban=False)


@router.cmd("клан запретить", key="создание кланов", scope="group")
async def clan_ban(ctx: Ctx):
    await kick(ctx, CLAN, await _owned_clan(ctx), ctx.tokens, ban=True)


# кружки
@router.cmd("создать кружок", key="создание кружков", scope="group")
async def club_create(ctx: Ctx):
    await create(ctx, CLUB, *_title_text(ctx))


@router.cmd("кружки", key="вызов списка кружков", scope="group")
async def club_list(ctx: Ctx):
    await listing(ctx, CLUB)


@router.cmd("мои кружки", key="вызов списка кружков", scope="group")
async def club_mine(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT t.id, t.name, m.main FROM clubs t JOIN club_members m ON m.club_id=t.id "
        "WHERE t.chat_id=? AND m.user_id=? ORDER BY m.main DESC, t.id",
        (ctx.chat_id, ctx.user.id),
    )
    lines = [f"<code>{r['id']}</code> · {esc(r['name'])}" + (" *" if r["main"] else "") for r in rows]
    await ctx.reply(f"{e('club')} <b>Ваши кружки</b>\n\n" + ("\n".join(lines) or "Вы пока нигде не состоите."))


@router.cmd("участники кружка", key="список участников кружка", scope="group")
async def club_roster(ctx: Ctx):
    await roster(ctx, CLUB, ctx.tokens[0] if ctx.tokens else "")


@router.cmd("удалить кружок", key="удаление модератором кружка", scope="group")
async def club_delete(ctx: Ctx):
    row = await get(ctx, CLUB, ctx.tokens[0] if ctx.tokens else "")
    if row["owner_id"] != ctx.user.id:
        await ctx.need_rank(2)
    await delete(ctx, CLUB, row, by_mod=row["owner_id"] != ctx.user.id)


@router.cmd("кружок вступить", "+кружок", key="вступление в кружки", scope="group")
async def club_join(ctx: Ctx):
    await join(ctx, CLUB, ctx.tokens[0] if ctx.tokens else "")


@router.cmd("выйти из кружка", "-кружок", key="вступление в кружки", scope="group")
async def club_leave(ctx: Ctx):
    await leave(ctx, CLUB, ctx.tokens[0] if ctx.tokens else None)


@router.cmd("кружок основа", key="вступление в кружки", scope="group")
async def club_main(ctx: Ctx):
    row = await get(ctx, CLUB, ctx.tokens[0] if ctx.tokens else "")
    if not await ctx.db.one("SELECT 1 FROM club_members WHERE club_id=? AND user_id=?", (row["id"], ctx.user.id)):
        raise ctx.fail("Сначала вступите в кружок.")
    await ctx.db.execute(
        "UPDATE club_members SET main=0 WHERE user_id=? AND club_id IN (SELECT id FROM clubs WHERE chat_id=?)",
        (ctx.user.id, ctx.chat_id),
    )
    await ctx.db.execute("UPDATE club_members SET main=1 WHERE club_id=? AND user_id=?", (row["id"], ctx.user.id))
    await ctx.done(f"Основной кружок: «{esc(row['name'])}».")


@router.cmd("кружок исключить", key="создание кружков", scope="group")
async def club_kick(ctx: Ctx):
    person, _ = await targets.need(ctx)
    owned = await ctx.db.all("SELECT id FROM clubs WHERE chat_id=? AND owner_id=?", (ctx.chat_id, ctx.user.id))
    if not owned:
        raise ctx.fail("У вас нет своих кружков.")
    for row in owned:
        await ctx.db.execute("DELETE FROM club_members WHERE club_id=? AND user_id=? AND user_id!=?", (row["id"], person.id, ctx.user.id))
    await ctx.done(f"{await ctx.display(person.id)} исключён из ваших кружков.")


@router.regex(r"кружок\s+(\d+)\s+(созвать всех)", key="вызов участников кружка", scope="group")
async def club_call(ctx: Ctx):
    await call_all(ctx, CLUB, await get(ctx, CLUB, ctx.match.group(1)))


@router.regex(
    r"кружок\s+(\d+)\s+(изменить|коины|тип|открытый созыв|закрытый созыв|пригласить|запретить)(?:\s+(.*))?",
    key="создание кружков",
    scope="group",
)
async def club_numbered(ctx: Ctx):
    number, action, tail = ctx.match.group(1), ctx.match.group(2), (ctx.match.group(3) or "").strip()
    row = await get(ctx, CLUB, number)
    if action == "изменить":
        ctx.args = tail
        await edit(ctx, CLUB, row, *_title_text(ctx))
    elif action == "коины":
        await contribute(ctx, CLUB, row, tail.split()[0] if tail else "")
    elif action == "тип":
        if tail.lower() not in ("открытый", "закрытый"):
            raise ctx.fail("Формат: «Кружок 3 тип закрытый».")
        await set_closed(ctx, CLUB, row, tail.lower() == "закрытый")
    elif action.endswith("созыв"):
        _own(ctx, row)
        await ctx.db.execute("UPDATE clubs SET open_call=? WHERE id=?", (int(action.startswith("открытый")), row["id"]))
        await ctx.done("Созыв открыт всем." if action.startswith("открытый") else "Созыв только для участников.")
    elif action == "пригласить":
        await invite(ctx, CLUB, row, tail.split())
    else:
        await kick(ctx, CLUB, row, tail.split(), ban=True)
