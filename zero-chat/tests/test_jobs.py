from zerochat import jobs
from zerochat.core.db import now
from zerochat.modules import giveaways, love, notes


def texts(calls):
    return [c.text for c in calls if c.__api_method__ == "sendMessage"]


async def test_timer_runs_command_and_disappears(world):
    await world.say(1, "пинг")
    out = texts(await world.say(1, "таймер через 5 минут\nпинг"))
    assert any("Таймер сработает" in t for t in out)
    assert await world.app.db.scalar("SELECT COUNT(*) FROM timers") == 1
    await world.app.db.execute("UPDATE timers SET fire_at=?", (now() - 1,))
    before = len(world.session.calls)
    await notes.fire_due(world.app)
    assert await world.app.db.scalar("SELECT COUNT(*) FROM timers") == 0
    fired = [c for c in world.session.calls[before:] if c.__api_method__ == "sendMessage"]
    assert fired


async def test_timer_plain_text_is_posted(world):
    await world.say(1, "пинг")
    await world.say(1, "таймер через 2 минуты\nВсем привет")
    await world.app.db.execute("UPDATE timers SET fire_at=?", (now() - 1,))
    before = len(world.session.calls)
    await notes.fire_due(world.app)
    sent = [c.text for c in world.session.calls[before:] if c.__api_method__ == "sendMessage"]
    assert any("Всем привет" in t for t in sent)


async def test_timer_limit_and_rights(world):
    await world.say(1, "пинг")
    await world.say(10, "привет")
    await world.say(10, "таймер через 5 минут\nпинг")
    assert await world.app.db.scalar("SELECT COUNT(*) FROM timers") == 0
    for _ in range(6):
        await world.say(1, "таймер через 5 минут\nпинг")
    assert await world.app.db.scalar("SELECT COUNT(*) FROM timers") == notes.TIMERS_MAX


def test_timer_moment_parsing():
    assert notes.parse_moment(["25.12.30", "18:30"]) > now()
    assert notes.parse_moment(["12:00"]) > now()
    assert notes.parse_moment(["31.02.30"]) is None
    assert notes.parse_moment(["когда-нибудь"]) is None


async def test_giveaway_draw_pays_pot(world):
    await world.say(1, "пинг")
    await world.say(900, "!выдать ириски 100", reply_to=world.reply_target(10))
    await world.say(1, "+розыгрыш 2 билет 10\nПриз")
    gid = await world.app.db.scalar("SELECT id FROM giveaways")
    assert gid
    await world.app.db.execute("INSERT OR IGNORE INTO users(user_id, registered_at) VALUES(10, 1)")
    await world.app.db.execute("INSERT INTO giveaway_tickets(giveaway_id, user_id, tickets) VALUES(?,?,1)", (gid, 10))
    await giveaways.finish(world.app, gid)
    row = await world.app.db.one("SELECT status, result FROM giveaways")
    assert row["status"] == "done"
    assert "10" in row["result"]
    assert await world.balance(10) == 100 + 10


def test_giveaway_draw_is_deterministic_for_seed():
    pool = {1: 1, 2: 5, 3: 1}
    assert giveaways.draw(pool, 2, "abc") == giveaways.draw(pool, 2, "abc")
    assert len(set(giveaways.draw(pool, 5, "abc"))) == 3


async def test_rating_tax_shrinks_plus(world):
    await world.say(1, "пинг")
    await world.say(10, "привет")
    await world.app.db.execute("UPDATE chat_members SET plus=100 WHERE user_id=10")
    await world.app.db.execute("INSERT INTO meta(key, value) VALUES('tax_plus', ?)", (now() - 3 * 86400 - 5,))
    await jobs.rating_taxes(world.app)
    assert await world.app.db.scalar("SELECT plus FROM chat_members WHERE user_id=10") == 95


async def _couple(world):
    await world.say(1, "пинг")
    await world.say(10, "привет")
    await world.say(11, "привет")
    await world.say(10, "+отн", reply_to=world.reply_target(11))
    await world.say(11, "отн да")


async def test_relation_hp_decays_slowly_when_both_present(world):
    await _couple(world)
    await love.decay_hp(world.app)
    assert await world.app.db.scalar("SELECT hp FROM relations") == 95


async def test_relation_hp_decays_faster_when_partner_left(world):
    await _couple(world)
    await world.app.db.execute("UPDATE chat_members SET in_chat=0 WHERE user_id=11")
    await love.decay_hp(world.app)
    assert await world.app.db.scalar("SELECT hp FROM relations") == 90


async def test_silent_members_are_kicked_after_the_limit(world):
    await world.say(1, "пинг")
    await world.say(10, "привет")
    await world.say(1, "+автокик молчунов 1 час")
    await world.app.db.execute("INSERT OR IGNORE INTO users(user_id, registered_at) VALUES(77, 1)")
    await world.app.db.execute("INSERT INTO chat_members(chat_id, user_id, first_seen) VALUES(?,?,?)", (world.CHAT_ID, 77, now() - 7200))
    before = len(world.session.calls)
    await jobs.kick_silent(world.app)
    bans = [c for c in world.session.calls[before:] if c.__api_method__ == "banChatMember"]
    assert [c.user_id for c in bans] == [77]


async def test_expire_drops_old_awards_and_prefix_of_lapsed_premium(world):
    await world.say(1, "пинг")
    await world.app.db.put(world.CHAT_ID, "cmd_prefix", "сударь")
    await world.app.db.execute(
        "INSERT INTO awards(chat_id, user_id, by_id, degree, text, created_at, expires_at) VALUES(?,?,?,?,?,?,?)",
        (world.CHAT_ID, 10, 1, 1, "за старание", 1, 2),
    )
    await jobs.expire(world.app)
    assert await world.app.db.scalar("SELECT COUNT(*) FROM awards") == 0
    assert await world.app.db.get(world.CHAT_ID, "cmd_prefix") is None
