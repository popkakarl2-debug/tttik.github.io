import asyncio
import importlib
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BusinessConnection, CallbackQuery, ChatJoinRequest, ChatMemberUpdated, InlineQuery, Message

from . import jobs
from .config import Config, load_config
from .core import confirm, dispatch, router
from .core.context import App
from .core.db import Database
from .core.track import track
from .modules import automod, business, events, inline, rp

log = logging.getLogger("zero")

# Порядок важен: в этом же порядке нумеруются разделы в «Доступ команд».
MODULES = [
    "ranks_mod",
    "punishments",
    "triggers",
    "access_cmds",
    "cleanup",
    "automod",
    "chatsettings",
    "profile",
    "stats",
    "themes",
    "grid",
    "votes",
    "antispam",
    "economy",
    "bonuses",
    "games",
    "fun",
    "rp",
    "groups",
    "reputation",
    "love",
    "notes",
    "exchange",
    "misc",
    "giveaways",
    "business",
]

CALLBACKS: list[tuple[str, str]] = [
    ("ranks_mod", "will_callback"),
    ("ranks_mod", "delete_callback"),
    ("chatsettings", "perm_callback"),
    ("chatsettings", "rights_callback"),
    ("votes", "vote_callback"),
    ("economy", "safe_callback"),
    ("games", "game_callback"),
    ("love", "love_callback"),
    ("misc", "report_callback"),
    ("giveaways", "giveaway_callback"),
    ("business", "panel_callback"),
    ("inline", "callback"),
]


def build_registry() -> router.Registry:
    registry = router.Registry()
    for name in MODULES:
        module = importlib.import_module(f"{__package__}.modules.{name}")
        registry.add(module.router)
    registry.finish()
    return registry


def build_dispatcher(app: App) -> Dispatcher:
    dp = Dispatcher()
    callbacks = []
    for module_name, func in CALLBACKS:
        module = importlib.import_module(f"{__package__}.modules.{module_name}")
        callbacks.append(getattr(module, func))

    @dp.message()
    async def on_message(message: Message):
        if message.from_user is None or message.chat.type == "channel":
            return
        await track(app, message)
        if message.chat.type in ("group", "supergroup") and await automod.inspect(app, message):
            return
        if not await dispatch.handle_message(app, message):
            await rp.custom_rp(app, message)

    @dp.callback_query()
    async def on_callback(query: CallbackQuery):
        if query.data == "noop":
            await query.answer()
            return
        if await dispatch.handle_callback(app, query):
            return
        if await confirm.callback(app, query):
            return
        for handler in callbacks:
            if await handler(app, query):
                return
        await query.answer()

    @dp.business_connection()
    async def on_business_connection(connection: BusinessConnection):
        await business.on_connection(app, connection)

    @dp.business_message()
    async def on_business_message(message: Message):
        await business.on_message(app, message)

    @dp.inline_query()
    async def on_inline_query(query: InlineQuery):
        await inline.on_inline(app, query)

    @dp.chat_member()
    async def on_chat_member(update: ChatMemberUpdated):
        await events.on_member_update(app, update)

    @dp.my_chat_member()
    async def on_my_member(update: ChatMemberUpdated):
        await events.on_bot_status(app, update)

    @dp.chat_join_request()
    async def on_request(request: ChatJoinRequest):
        await events.on_join_request(app, request)

    return dp


async def create_app(cfg: Config, bot: Bot | None = None) -> App:
    bot = bot or Bot(cfg.token, default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True))
    db = Database(cfg.db_path)
    await db.connect()
    router.compile_call_words(cfg.call_words)
    app = App(bot=bot, db=db, cfg=cfg, registry=build_registry())
    me = await bot.get_me()
    app.username = me.username or ""
    app.bot_id = me.id
    return app


async def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config()
    app = await create_app(cfg)
    dp = build_dispatcher(app)
    log.info("%s запущен как @%s", cfg.name, app.username)
    worker = asyncio.create_task(jobs.run_forever(app))
    try:
        await dp.start_polling(app.bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        worker.cancel()
        await app.db.close()
        await app.bot.session.close()


def main() -> None:
    asyncio.run(run())
