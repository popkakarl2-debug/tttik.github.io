from ..emoji import e
from .context import Ctx
from .db import now
from .errors import CommandError
from .router import Command

DISABLED = 6


async def requirement(ctx: Ctx, command: Command) -> int:
    settings = await ctx.db.settings(ctx.chat_id)
    required = settings.get(f"дк:{command.key}", command.rank)
    section_limit = settings.get(f"дк:{command.section.key}")
    if section_limit is not None:
        if section_limit >= DISABLED:
            return DISABLED
        required = max(required, section_limit)
    return required


async def personal(ctx: Ctx, command: Command) -> bool | None:
    if not await ctx.db.get(ctx.chat_id, "has_ldk", False):
        return None
    for key in (command.key, command.section.key):
        row = await ctx.db.one(
            "SELECT allowed FROM personal_access WHERE chat_id=? AND user_id=? AND key=?",
            (ctx.chat_id, ctx.user.id, key),
        )
        if row is not None:
            return bool(row["allowed"])
    return None


async def check(ctx: Ctx, command: Command) -> None:
    if command.owner_only and not ctx.is_owner:
        raise CommandError("", silent=True)
    if command.scope == "any" and ctx._chat_id is None:
        return
    if ctx._chat_id is None:
        return
    required = await requirement(ctx, command)
    override = await personal(ctx, command)
    if override is True and required < DISABLED:
        return
    notices = await ctx.db.get(ctx.chat_id, "dk_notices", True)
    if required >= DISABLED:
        raise CommandError(f"{e('lock')} Команда отключена в этом чате." if notices else "", silent=not notices)
    if override is False:
        raise CommandError(f"{e('lock')} Для вас эта команда закрыта." if notices else "", silent=not notices)
    rank = await ctx.rank()
    if rank < required:
        if required <= 0:
            return
        raise CommandError(
            f"{e('lock')} Недостаточно прав: нужен ранг {required} или выше." if notices else "",
            silent=not notices,
        )


async def set_requirement(ctx: Ctx, key: str, rank: int | None) -> None:
    old = await ctx.db.get(ctx.chat_id, f"дк:{key}")
    if rank is None:
        await ctx.db.drop(ctx.chat_id, f"дк:{key}")
    else:
        await ctx.db.put(ctx.chat_id, f"дк:{key}", rank)
    await ctx.db.execute(
        "INSERT INTO access_log(chat_id, key, by_id, old_rank, new_rank, at) VALUES(?,?,?,?,?,?)",
        (ctx.chat_id, key, ctx.user.id, old, rank, now()),
    )
