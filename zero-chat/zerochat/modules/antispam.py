"""Базы антиспама и SCAM."""

from ..core import targets
from ..core.context import Ctx
from ..core.router import Router
from ..core.util import esc
from ..emoji import e
from .common import is_on

router = Router("антиспам", "База антиспама и SCAM", "scam", "скам")

BASES = {"spam": ("is_spam", "антиспама"), "scam": ("is_scam", "SCAM")}


async def scam_note(ctx: Ctx, user_id: int) -> str:
    """Предупреждение для денежных операций и повышений: пусто, если пользователь чист."""
    flagged = await ctx.db.scalar("SELECT is_scam FROM users WHERE user_id=?", (user_id,), 0)
    if not flagged:
        return ""
    return f"\n\n{e('scam')} <b>Внимание:</b> пользователь числится в базе SCAM. Будьте осторожны."


@router.cmd(
    "+ирис антиспам",
    "-ирис антиспам",
    "+ирис спам",
    "-ирис спам",
    "+зеро антиспам",
    "-зеро антиспам",
    key="унб",
    rank=4,
    scope="group",
    title="Антиспам",
)
async def toggle(ctx: Ctx):
    on = is_on(ctx)
    await ctx.db.put(ctx.chat_id, "antispam", on)
    await ctx.done("Фильтр антиспама включён: пользователей из базы не пустят в чат." if on else "Фильтр антиспама выключен.")


async def _mark(ctx: Ctx, base: str, value: bool) -> None:
    column, title = BASES[base]
    person, _ = await targets.need(ctx)
    await ctx.db.execute("INSERT OR IGNORE INTO users(user_id, registered_at) VALUES(?, strftime('%s','now'))", (person.id,))
    await ctx.db.execute(f"UPDATE users SET {column}=? WHERE user_id=?", (int(value), person.id))
    verb = "занесён в базу" if value else "удалён из базы"
    await ctx.done(f"{esc(person.name)} {verb} {title}.")


@router.cmd("+в спам", key="база спама", owner_only=True, need_prefix=True)
async def spam_add(ctx: Ctx):
    await _mark(ctx, "spam", True)


@router.cmd("-из спама", key="база спама", owner_only=True, need_prefix=True)
async def spam_drop(ctx: Ctx):
    await _mark(ctx, "spam", False)


@router.cmd("+в скам", key="база скама", owner_only=True, need_prefix=True)
async def scam_add(ctx: Ctx):
    await _mark(ctx, "scam", True)


@router.cmd("-из скама", key="база скама", owner_only=True, need_prefix=True)
async def scam_drop(ctx: Ctx):
    await _mark(ctx, "scam", False)


@router.cmd("скам список", key="база скама", owner_only=True, need_prefix=True)
async def scam_list(ctx: Ctx):
    rows = await ctx.db.all("SELECT user_id, first_name FROM users WHERE is_scam=1 LIMIT 100")
    if not rows:
        await ctx.reply(f"{e('scam')} База SCAM пуста.")
        return
    lines = [f"{e('dot')}<code>{r['user_id']}</code> {esc(r['first_name'])}" for r in rows]
    await ctx.reply(f"{e('scam')} <b>SCAM-база</b> · {len(rows)}\n\n" + "\n".join(lines))
