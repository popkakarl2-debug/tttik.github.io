from ..core.context import Ctx
from ..core.db import now
from ..core.punish import can_punish
from ..core.targets import Person
from ..core.track import touch_member
from ..emoji import e


def reason(ctx: Ctx, limit: int = 300) -> str | None:
    text = ctx.extra.strip()
    return text[:limit] if text else None


async def guard(ctx: Ctx, person: Person, *, allow_self: bool = False) -> None:
    """Проверяет, что на пользователя можно воздействовать."""
    if person.id == ctx.app.bot_id:
        raise ctx.fail("Со мной так нельзя.")
    if person.id == ctx.user.id and not allow_self:
        raise ctx.fail("Нельзя применить это к себе.")
    if person.is_bot and not allow_self:
        raise ctx.fail("Это бот — управляйте им через настройки Telegram.")
    if not await can_punish(ctx.app, ctx.chat_id, ctx.user.id, person.id):
        raise ctx.fail("Ранг этого пользователя не ниже вашего.")


async def ensure_member(ctx: Ctx, user_id: int) -> None:
    await touch_member(ctx.app, ctx.chat_id, user_id)


async def member(ctx: Ctx, user_id: int):
    return await ctx.db.one("SELECT * FROM chat_members WHERE chat_id=? AND user_id=?", (ctx.chat_id, user_id))


async def mod_suffix(ctx: Ctx) -> str:
    if await ctx.setting("mod_tags", False):
        return f"\n{e('dot')}ID модератора: <code>{ctx.user.id}</code>"
    return ""


async def is_vip(ctx: Ctx, user_id: int | None = None) -> bool:
    until = await ctx.db.scalar(
        "SELECT vip_until FROM chat_members WHERE chat_id=? AND user_id=?", (ctx.chat_id, user_id or ctx.user.id), 0
    )
    return until > now()


def is_on(ctx: Ctx) -> bool:
    return ctx.phrase.startswith("+")
