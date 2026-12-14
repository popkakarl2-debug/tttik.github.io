"""Ролевые команды: каталог, возрастные уровни, личные и глобальные РП."""

from pathlib import Path

from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

from ..core import dispatch, targets
from ..core import router as core_router
from ..core.context import App, Ctx
from ..core.db import now
from ..core.errors import CommandError
from ..core.names import decline
from ..core.router import Router
from ..core.rpformat import render
from ..core.util import esc, mention, norm
from ..emoji import e
from .bonuses import anon_check
from .common import is_on

router = Router("рп", "Ролевые команды", "ролевые")

DATA = Path(__file__).resolve().parent.parent / "data" / "rp.txt"
DEFAULT_LEVELS = [0, 13]
LEVELS = (0, 13, 18)
PERSONAL_LIMIT = 50
GLOBAL_BASE = 3
CASES = "вродт"


def load_catalog() -> list[dict]:
    items = []
    for line in DATA.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, emoji, text, level, vip = line.split("|")
        items.append({"name": name, "emoji": emoji, "text": text, "level": int(level), "vip": vip == "1"})
    return items


CATALOG = load_catalog()


# выполнение
async def _vip_here(ctx: Ctx, user_id: int, chat_id: int | None = None) -> bool:
    until = await ctx.db.scalar("SELECT vip_until FROM chat_members WHERE chat_id=? AND user_id=?", (chat_id or ctx.chat_id, user_id), 0)
    return until > now()


async def _gender(ctx: Ctx, user_id: int) -> str:
    return await ctx.db.scalar("SELECT gender FROM users WHERE user_id=?", (user_id,), "м")


async def _target_link(ctx: Ctx, person: targets.Person):
    """Оформление получателя: ссылка, если он не отключил уведомления от РП."""
    notify = await ctx.db.scalar("SELECT rp_notify FROM users WHERE user_id=?", (person.id,), 1)
    return (lambda name: mention(person.id, name)) if notify else (lambda name: esc(name))


async def _deliver(ctx: Ctx, text: str, chat_id: int, anonymous: bool) -> None:
    if anonymous:
        await ctx.bot.send_message(chat_id, text)
        await ctx.done("Отправлено анонимно.")
    else:
        await ctx.reply(text)


async def perform(ctx: Ctx, item: dict) -> None:
    person, rest = await targets.take(ctx, ctx.tokens, required=False)
    if person is None:
        raise CommandError("", silent=True)
    chat_id = ctx.chat_id
    anonymous = ctx.is_private
    if not await ctx.db.get(chat_id, "rp_enabled", True):
        raise ctx.fail("РП-команды в этом чате выключены.")
    levels = await ctx.db.get(chat_id, "rp_levels", DEFAULT_LEVELS)
    if item["level"] not in levels:
        raise ctx.fail(f"Команды категории {item['level']}+ в этом чате закрыты. Открывает старший модератор: «+Рп {item['level']}».")
    if item["vip"] and not await _vip_here(ctx, ctx.user.id, chat_id):
        raise ctx.fail("Эта РП-команда доступна только VIP-пользователям.")
    if anonymous:
        await anon_check(ctx, chat_id, "anon_rp")
    gender = "др" if anonymous else await _gender(ctx, ctx.user.id)
    body = render(item["text"], gender=gender, target=person.name, wrap=await _target_link(ctx, person))
    who = "Кто-то" if anonymous else await ctx.display(ctx.user.id)
    note = " ".join(rest).strip()
    text = f"{item['emoji']} {who} {body}" + (f"\n{e('note')} {esc(note[:200])}" if note else "")
    await _deliver(ctx, text, chat_id, anonymous)


def _register(item: dict) -> None:
    async def handler(ctx: Ctx):
        await perform(ctx, item)

    handler.__name__ = "rp_" + item["name"].replace(" ", "_")
    router.cmd(item["name"], key="рп", title="РП-команды")(handler)


for _item in CATALOG:
    _register(_item)


# настройки
@router.cmd("+рп", "-рп", key="рп", rank=3, scope="group")
async def rp_toggle(ctx: Ctx):
    level = ctx.tokens[0].rstrip("+") if ctx.tokens else ""
    on = is_on(ctx)
    if not level:
        await ctx.db.put(ctx.chat_id, "rp_enabled", on)
        await ctx.done("РП-команды включены." if on else "РП-команды выключены.")
        return
    if not level.isdigit() or int(level) not in LEVELS:
        raise ctx.fail("Уровни: 0, 13 и 18.")
    value = int(level)
    levels = set(await ctx.setting("rp_levels", DEFAULT_LEVELS))
    if on and value == 0:
        levels = {0}
    elif on:
        levels |= {0, value}
    elif value > 0:
        levels.discard(value)
    await ctx.db.put(ctx.chat_id, "rp_levels", sorted(levels))
    await ctx.done("Доступные категории РП: " + ", ".join(f"{x}+" for x in sorted(levels)) + ".")


@router.cmd("рп доступ к", key="рп", rank=3, scope="group")
async def rp_access(ctx: Ctx):
    token = ctx.tokens[0].rstrip("+") if ctx.tokens else ""
    if not token.isdigit() or int(token) not in LEVELS:
        raise ctx.fail("Формат: «рп доступ к 18+». Уровни: 0+, 13+, 18+.")
    level = int(token)
    await ctx.db.put(ctx.chat_id, "rp_levels", [x for x in LEVELS if x <= level])
    await ctx.done(f"Открыты категории РП до {level}+ включительно.")


@router.cmd("+уведы", "-уведы", key="рп")
async def rp_notify(ctx: Ctx):
    on = is_on(ctx)
    await ctx.db.execute("UPDATE users SET rp_notify=? WHERE user_id=?", (int(on), ctx.user.id))
    await ctx.done("Упоминания в РП-командах включены." if on else "Вас больше не будут упоминать в РП-командах.")


@router.cmd("рп список", key="рп", scope="group")
async def rp_list(ctx: Ctx):
    levels = await ctx.setting("rp_levels", DEFAULT_LEVELS)
    names = [i["name"] for i in CATALOG if i["level"] in levels and not i["vip"]]
    vip = [i["name"] for i in CATALOG if i["level"] in levels and i["vip"]]
    text = f"{e('rp')} <b>РП-команды</b> (категории: {', '.join(f'{x}+' for x in levels)})\n\n" + ", ".join(names)
    if vip:
        text += f"\n\n{e('vip')} <b>Только VIP:</b> " + ", ".join(vip)
    await ctx.reply(text + "\n\nФормат: «Обнять @ник» или ответом на сообщение.")


# личные и глобальные РП
def _parse_custom(text: str, marker: str) -> list[tuple[str, str, str, str]]:
    found = []
    for line in text.splitlines():
        body = line.strip().lstrip("!./")
        if not body.lower().startswith(marker):
            continue
        parts = [p.strip() for p in body[len(marker) :].split("/")]
        if len(parts) >= 3 and all(parts[:3]):
            case = parts[3].lower() if len(parts) > 3 and parts[3].lower() in CASES else "в"
            found.append((parts[0][:30], parts[1][:8], parts[2][:100], case))
    return found


async def _add_custom(ctx: Ctx, is_global: bool) -> None:
    if not await _vip_here(ctx, ctx.user.id):
        raise ctx.fail("Свои РП-команды доступны только с активным VIP-статусом.")
    items = _parse_custom(ctx.message.text or "", "+гмрп" if is_global else "+мрп")
    if not items:
        raise ctx.fail("Формат: «+Мрп название / эмодзи / текст [/ падеж]». Падеж: в, р, д, т.")
    have = await ctx.db.scalar("SELECT COUNT(*) FROM rp_custom WHERE user_id=? AND is_global=?", (ctx.user.id, int(is_global)), 0)
    limit = PERSONAL_LIMIT
    if is_global:
        stars = await ctx.db.scalar("SELECT star_rep FROM users WHERE user_id=?", (ctx.user.id,), 0)
        limit = min(PERSONAL_LIMIT, GLOBAL_BASE + stars // 10)
    added = 0
    for name, emoji, text, case in items:
        if have + added >= limit:
            break
        await ctx.db.execute(
            "DELETE FROM rp_custom WHERE user_id=? AND is_global=? AND name=? COLLATE NOCASE", (ctx.user.id, int(is_global), name)
        )
        await ctx.db.execute(
            "INSERT INTO rp_custom(user_id, is_global, name, emoji, text, grammar_case) VALUES(?,?,?,?,?,?)",
            (ctx.user.id, int(is_global), name, emoji, text, case),
        )
        added += 1
    if not added:
        raise ctx.fail(f"Лимит исчерпан: {limit}.")
    await ctx.done(f"Добавлено РП-команд: {added}.")


@router.cmd("+мрп", key="рп", scope="group")
async def mrp_add(ctx: Ctx):
    await _add_custom(ctx, False)


@router.cmd("+гмрп", key="рп", scope="group")
async def gmrp_add(ctx: Ctx):
    await _add_custom(ctx, True)


async def _send_list(ctx: Ctx, is_global: bool, export: bool = False) -> None:
    rows = await ctx.db.all("SELECT * FROM rp_custom WHERE user_id=? AND is_global=? ORDER BY id", (ctx.user.id, int(is_global)))
    marker = "+гмрп" if is_global else "+мрп"
    if export:
        body = "\n".join(f"{marker} {r['name']} / {r['emoji']} / {r['text']} / {r['grammar_case']}" for r in rows)
        text = f"<code>{esc(body)}</code>" if rows else "Пока пусто."
    else:
        text = "\n".join(f"{i}. {r['emoji']} <b>{esc(r['name'])}</b> — {esc(r['text'])}" for i, r in enumerate(rows, 1)) or "Пока пусто."
    title = "Глобальные РП" if is_global else "Личные РП"
    try:
        await ctx.bot.send_message(ctx.user.id, f"{e('rp')} <b>{title}</b>\n\n{text}")
    except TelegramAPIError:
        await ctx.reply(f"{e('rp')} <b>{title}</b>\n\n{text}")
        return
    if not ctx.is_private:
        await ctx.done("Список отправлен в личные сообщения.")


@router.cmd("мрп", key="рп")
async def mrp_list(ctx: Ctx):
    await _send_list(ctx, False, export=bool(ctx.tokens and norm(ctx.tokens[0]) == "экспорт"))


@router.cmd("мрп экспорт", key="рп")
async def mrp_export(ctx: Ctx):
    await _send_list(ctx, False, export=True)


@router.cmd("!гмрп", key="рп", need_prefix=True)
async def gmrp_list(ctx: Ctx):
    await _send_list(ctx, True)


async def _drop_custom(ctx: Ctx, is_global: bool) -> None:
    ref = ctx.args.strip()
    if not ref:
        raise ctx.fail("Укажите номер или название.")
    rows = await ctx.db.all("SELECT id, name FROM rp_custom WHERE user_id=? AND is_global=? ORDER BY id", (ctx.user.id, int(is_global)))
    target = None
    if ref.isdigit() and 1 <= int(ref) <= len(rows):
        target = rows[int(ref) - 1]
    else:
        target = next((r for r in rows if norm(r["name"]) == norm(ref)), None)
    if target is None:
        raise ctx.fail("Такой РП-команды нет.")
    await ctx.db.execute("DELETE FROM rp_custom WHERE id=?", (target["id"],))
    await ctx.done(f"РП «{esc(target['name'])}» удалена.")


@router.cmd("-мрп", key="рп")
async def mrp_drop(ctx: Ctx):
    await _drop_custom(ctx, False)


@router.cmd("-гмрп", key="рп")
async def gmrp_drop(ctx: Ctx):
    await _drop_custom(ctx, True)


async def custom_rp(app: App, message: Message) -> bool:
    """Запускает личную или глобальную РП автора, если сообщение начинается с её названия."""
    text = message.text or ""
    user = message.from_user
    if not text or user is None or user.is_bot:
        return False
    parsed = core_router.parse(text, app.username)
    words = [norm(t[0]) for t in parsed.tokens[:3]]
    if not words:
        return False
    rows = await app.db.all("SELECT * FROM rp_custom WHERE user_id=?", (user.id,))
    chosen, used = None, 0
    for row in rows:
        name = norm(row["name"]).split()
        if words[: len(name)] == name and len(name) > used:
            chosen, used = row, len(name)
    if chosen is None:
        return False
    ctx = Ctx(app=app, message=message, user=user, prefixed=parsed.prefixed, bangs=parsed.bangs, parsed=parsed)
    await dispatch.bind_chat(ctx)
    if ctx._chat_id is None or (chosen["is_global"] == 0 and ctx.is_private):
        return False
    dispatch.fill_args(ctx, parsed, used)
    try:
        if ctx.message.chat.type != "private" and not await _vip_here(ctx, user.id):
            return False
        person, rest = await targets.take(ctx, ctx.tokens, required=False)
        if person is None:
            return False
        link = await _target_link(ctx, person)
        who = await ctx.display(user.id) if ctx._chat_id else mention(user.id, user.full_name)
        target_text = link(decline(person.name, chosen["grammar_case"] or "в"))
        note = " ".join(rest).strip()
        await ctx.reply(
            f"{chosen['emoji']} {who} {esc(chosen['text'])} {target_text}" + (f"\n{e('note')} {esc(note[:200])}" if note else "")
        )
    except CommandError as exc:
        if exc.text:
            await ctx.reply(exc.text)
    return True
