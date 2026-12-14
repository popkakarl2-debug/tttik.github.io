"""Настройка доступа к командам (ДК, ЛДК)."""

from ..core import access, pager, targets
from ..core.context import Ctx, rank_of
from ..core.db import now
from ..core.router import Command, Router
from ..core.util import esc, fmt_dt
from ..emoji import e

router = Router("доступ команд", "Управление доступом команд", "доступ", "дк")


def _resolve(ctx: Ctx, word: str):
    found = ctx.app.registry.lookup(word)
    if found is None:
        raise ctx.fail(f"Не нашёл команду или раздел «{esc(word)}». Список: «Доступ команд».")
    return found


def _key_of(found) -> str:
    return found.key


def _split_rank(tokens: list[str]) -> tuple[str, int | None]:
    if len(tokens) >= 2 and tokens[-1].isdigit() and 0 <= int(tokens[-1]) <= 6:
        return " ".join(tokens[:-1]), int(tokens[-1])
    return " ".join(tokens), None


async def _guard_pm(ctx: Ctx) -> None:
    if ctx.is_private and await ctx.db.get(ctx.chat_id, "dk_pm_until", 0) < now():
        raise ctx.fail("Настройка доступа через личные сообщения закрыта. Создатель включает её командой «+Дк в лс» (на час).")


async def _apply(ctx: Ctx, word: str, rank: int | None) -> None:
    found = _resolve(ctx, word)
    if isinstance(found, Command) and found.section is router and rank is not None and rank > 0:
        raise ctx.fail("Нельзя ограничить команды управления доступом.")
    key = _key_of(found)
    await access.set_requirement(ctx, key, rank)
    title = found.title or key if isinstance(found, Router) else key
    label = "по умолчанию" if rank is None else ("отключена" if rank >= 6 else ("доступна всем" if rank == 0 else f"ранг {rank}+"))
    await ctx.done(f"«{esc(title)}»: {label}.")


@router.cmd("дк", key="управление доступом", rank=4, scope="chat")
async def dk(ctx: Ctx):
    if not ctx.tokens:
        await dk_list(ctx)
        return
    name, rank = _split_rank(ctx.tokens)
    if name.isdigit() and len(ctx.tokens) == 1 and ctx.tokens[0].isdigit() and int(ctx.tokens[0]) < 7:
        await dk_list(ctx)
        return
    if rank is None:
        found = _resolve(ctx, name)
        key = _key_of(found)
        current = await ctx.db.get(ctx.chat_id, f"дк:{key}")
        default = getattr(found, "rank", 0)
        await ctx.reply(
            f"{e('settings')} «{esc(key)}»: ранг {current if current is not None else default}"
            f"{'' if current is not None else ' (по умолчанию)'}."
        )
        return
    await _guard_pm(ctx)
    await _apply(ctx, name, rank)


@router.cmd("+дк", key="управление доступом", rank=4, scope="chat")
async def dk_open(ctx: Ctx):
    await _guard_pm(ctx)
    if not ctx.args:
        raise ctx.fail("Укажите команду: «+дк пинг».")
    await _apply(ctx, ctx.args, 0)


@router.cmd("-дк", key="управление доступом", rank=4, scope="chat")
async def dk_close(ctx: Ctx):
    await _guard_pm(ctx)
    if not ctx.args:
        raise ctx.fail("Укажите команду: «-дк пинг».")
    await _apply(ctx, ctx.args, 6)


def _icon(value: int) -> str:
    return e("no") if value >= 6 else e("ok")


@router.cmd("доступ команд", key="вызов дк", rank=1, scope="chat")
async def dk_list(ctx: Ctx):
    page, _ = pager.parse_page(ctx.tokens)
    sections = ctx.app.registry.routers
    page = max(1, min(page, len(sections)))
    section = sections[page - 1]
    settings = await ctx.db.settings(ctx.chat_id)
    sec_rank = settings.get(f"дк:{section.key}")
    head = f"{e('settings')} <b>{esc(section.title)}</b> · раздел {section.number}"
    if sec_rank is not None:
        head += f" · {_icon(sec_rank)} ранг {sec_rank}"
    lines = [head, ""]
    seen = set()
    for command in section.commands:
        if command.key in seen or command.pattern is not None and not command.names:
            continue
        seen.add(command.key)
        rank = settings.get(f"дк:{command.key}", command.rank)
        lines.append(f"{_icon(rank)} {esc(command.key)} <code>({command.number})</code> — ранг {rank}")
    lines.append(f"\n{e('info')} Изменить: «дк команда ранг», «+дк команда», «-дк команда»")
    await ctx.reply("\n".join(lines), pager.keyboard("доступ команд", page, len(sections)))


@router.cmd("мой доступ команд", "мдк", "мой дк", key="мдк", rank=0, scope="chat")
async def my_access(ctx: Ctx):
    rank = await ctx.rank()
    settings = await ctx.db.settings(ctx.chat_id)
    lines = [f"{e('settings')} <b>Ваш доступ</b> · ранг {rank}"]
    for section in ctx.app.registry.routers:
        closed = []
        total = 0
        seen = set()
        for command in section.commands:
            if command.key in seen or command.owner_only:
                continue
            seen.add(command.key)
            total += 1
            need = max(settings.get(f"дк:{command.key}", command.rank), settings.get(f"дк:{section.key}", 0))
            if need > rank:
                closed.append(command.key)
        if total:
            line = f"{e('dot')}{esc(section.title)}: {total - len(closed)}/{total}"
            if closed and len(closed) <= 6:
                line += " · закрыто: " + ", ".join(esc(c) for c in closed)
            lines.append(line)
    await ctx.reply("\n".join(lines))


@router.cmd("импорт команд из", key="управление доступом", rank=5, scope="chat")
async def import_access(ctx: Ctx):
    code = ctx.args.strip().lower()
    row = await ctx.db.one("SELECT chat_id FROM chats WHERE code=?", (code,))
    if not row:
        raise ctx.fail("Чат с таким кодом не найден.")
    if await rank_of(ctx.app, row["chat_id"], ctx.user.id) < 5:
        raise ctx.fail("Нужен 5 ранг в обоих чатах.")
    await ctx.db.drop_prefix(ctx.chat_id, "дк:")
    source = await ctx.db.settings(row["chat_id"])
    copied = 0
    for key, value in source.items():
        if key.startswith("дк:"):
            await ctx.db.put(ctx.chat_id, key, value)
            copied += 1
    await ctx.done(f"Импортировано настроек доступа: {copied}.")


@router.cmd("сброс команд", key="управление доступом", rank=5, scope="chat", need_prefix=True)
async def reset_all(ctx: Ctx):
    await ctx.db.drop_prefix(ctx.chat_id, "дк:")
    await ctx.done("Все настройки доступа команд сброшены.")


@router.cmd("сброс дк", key="управление доступом", rank=5, scope="chat", need_prefix=True)
async def reset_one(ctx: Ctx):
    found = _resolve(ctx, ctx.args)
    if isinstance(found, Router):
        for command in found.commands:
            await ctx.db.drop(ctx.chat_id, f"дк:{command.key}")
        await ctx.db.drop(ctx.chat_id, f"дк:{found.key}")
    else:
        await ctx.db.drop(ctx.chat_id, f"дк:{found.key}")
    await ctx.done("Настройки сброшены.")


@router.cmd("-команды", key="управление доступом", rank=4, scope="chat")
async def notices_off(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "dk_notices", False)
    await ctx.done("Уведомления о недоступности команд выключены.")


@router.cmd("+команды", key="управление доступом", rank=4, scope="chat")
async def notices_on(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "dk_notices", True)
    await ctx.done("Уведомления о недоступности команд включены.")


@router.cmd("+дк в лс", key="управление доступом", rank=5, scope="chat")
async def pm_on(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "dk_pm_until", now() + 3600)
    await ctx.done("Настройка доступа через личные сообщения открыта на час.")


@router.cmd("-дк в лс", key="управление доступом", rank=5, scope="chat")
async def pm_off(ctx: Ctx):
    await ctx.db.put(ctx.chat_id, "dk_pm_until", 0)
    await ctx.done("Настройка доступа через личные сообщения закрыта.")


# личный доступ
async def _ldk_set(ctx: Ctx, allowed: bool) -> None:
    person, rest = await targets.need(ctx)
    if not rest:
        raise ctx.fail("Укажите команду: «+лдк бан @user».")
    found = _resolve(ctx, " ".join(rest))
    section = found if isinstance(found, Router) else found.section
    if section is router:
        raise ctx.fail("Для раздела управления доступом исключения не ставятся.")
    await ctx.db.execute(
        "INSERT OR REPLACE INTO personal_access(chat_id, user_id, key, allowed) VALUES(?,?,?,?)",
        (ctx.chat_id, person.id, found.key, int(allowed)),
    )
    await ctx.db.put(ctx.chat_id, "has_ldk", True)
    await ctx.done(f"Для {await ctx.display(person.id)} «{esc(found.key)}»: {'открыто' if allowed else 'закрыто'}.")


@router.cmd("+лдк", key="управление доступом", rank=4, scope="chat")
async def ldk_open(ctx: Ctx):
    await _ldk_set(ctx, True)


@router.cmd("-лдк", key="управление доступом", rank=4, scope="chat")
async def ldk_close(ctx: Ctx):
    await _ldk_set(ctx, False)


@router.cmd("лдк", key="управление доступом", rank=4, scope="chat")
async def ldk_view(ctx: Ctx):
    person, rest = await targets.take(ctx, ctx.tokens, required=False)
    if person is not None:
        rows = await ctx.db.all("SELECT key, allowed FROM personal_access WHERE chat_id=? AND user_id=?", (ctx.chat_id, person.id))
        if not rows:
            await ctx.reply(f"{e('info')} У {await ctx.display(person.id)} нет исключений.")
            return
        lines = [f"{e('dot')}{esc(r['key'])} — {'открыто' if r['allowed'] else 'закрыто'}" for r in rows]
        await ctx.reply(f"{e('settings')} Исключения {await ctx.display(person.id)}:\n" + "\n".join(lines))
        return
    if not rest:
        raise ctx.fail("Укажите пользователя или команду.")
    found = _resolve(ctx, " ".join(rest))
    rows = await ctx.db.all("SELECT user_id, allowed FROM personal_access WHERE chat_id=? AND key=?", (ctx.chat_id, found.key))
    if not rows:
        await ctx.reply(f"{e('info')} Исключений для «{esc(found.key)}» нет.")
        return
    lines = [f"{e('dot')}{await ctx.app.mention_of(r['user_id'])} — {'открыто' if r['allowed'] else 'закрыто'}" for r in rows]
    await ctx.reply(f"{e('settings')} «{esc(found.key)}»:\n" + "\n".join(lines))


@router.cmd("все лдк", key="управление доступом", rank=4, scope="chat")
async def ldk_all(ctx: Ctx):
    rows = await ctx.db.all("SELECT user_id, COUNT(*) c FROM personal_access WHERE chat_id=? GROUP BY user_id", (ctx.chat_id,))
    if not rows:
        await ctx.reply(f"{e('info')} Личных исключений нет.")
        return
    lines = [f"{e('dot')}{await ctx.app.mention_of(r['user_id'])} — {r['c']}" for r in rows]
    await ctx.reply(f"{e('settings')} Пользователи с исключениями:\n" + "\n".join(lines))


@router.cmd("сброс всех лдк", key="управление доступом", rank=5, scope="chat", need_prefix=True)
async def ldk_reset_all(ctx: Ctx):
    await ctx.db.execute("DELETE FROM personal_access WHERE chat_id=?", (ctx.chat_id,))
    await ctx.db.put(ctx.chat_id, "has_ldk", False)
    await ctx.done("Все личные исключения сброшены.")


@router.cmd("сброс лдк", key="управление доступом", rank=5, scope="chat", need_prefix=True)
async def ldk_reset_user(ctx: Ctx):
    person, _ = await targets.need(ctx)
    await ctx.db.execute("DELETE FROM personal_access WHERE chat_id=? AND user_id=?", (ctx.chat_id, person.id))
    await ctx.done(f"Исключения {await ctx.display(person.id)} сброшены.")


# лог
async def _log(ctx: Ctx, where: str, params: tuple) -> None:
    rows = await ctx.db.all(f"SELECT * FROM access_log WHERE chat_id=? {where} ORDER BY id DESC LIMIT 15", (ctx.chat_id, *params))
    if not rows:
        await ctx.reply(f"{e('list')} Записей нет.")
        return
    lines = [f"{e('list')} <b>Лог доступа</b>"]
    for r in rows:
        lines.append(
            f"{e('dot')}{fmt_dt(r['at'])} · {await ctx.app.mention_of(r['by_id'])}: «{esc(r['key'])}» "
            f"{'—' if r['old_rank'] is None else r['old_rank']} → {'сброс' if r['new_rank'] is None else r['new_rank']}"
        )
    await ctx.reply("\n".join(lines))


@router.cmd("лог дк", key="управление доступом", rank=3, scope="chat")
async def dk_log(ctx: Ctx):
    if ctx.args:
        await _log(ctx, "AND key=?", (_resolve(ctx, ctx.args).key,))
        return
    await _log(ctx, "", ())


@router.cmd("лог дк от", key="управление доступом", rank=3, scope="chat")
async def dk_log_by(ctx: Ctx):
    person, _ = await targets.need(ctx)
    await _log(ctx, "AND by_id=?", (person.id,))
