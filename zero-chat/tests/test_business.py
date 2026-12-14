def sent(calls):
    return [c for c in calls if c.__api_method__ == "sendMessage"]


async def test_owner_command_is_answered_through_the_connection(world):
    await world.connect_business(10)
    calls = await world.business_say(10, 10, "!реши 2+2*2")
    messages = sent(calls)
    assert messages and "= <b>6</b>" in messages[0].text
    assert messages[0].business_connection_id == "bc1"


async def test_commands_without_bang_are_ignored(world):
    await world.connect_business(10)
    assert sent(await world.business_say(10, 10, "пинг")) == []


async def test_peer_commands_are_ignored(world):
    await world.connect_business(10)
    answers = sent(await world.business_say(10, 20, "!реши 1+1"))
    assert not [m for m in answers if "= <b>2</b>" in m.text]


async def test_first_message_from_scam_account_is_flagged_once(world):
    await world.connect_business(10)
    await world.app.db.execute("INSERT INTO users(user_id, registered_at, is_scam) VALUES(20, 1, 1)")
    first = sent(await world.business_say(10, 20, "привет"))
    assert first and "SCAM" in first[0].text
    assert sent(await world.business_say(10, 20, "ещё раз")) == []


async def test_clean_old_account_is_not_flagged(world):
    await world.connect_business(10)
    await world.app.db.execute("INSERT INTO users(user_id, registered_at) VALUES(20, 1)")
    await world.app.db.execute("INSERT INTO msg_daily(chat_id, user_id, day, cnt) VALUES(1, 20, 99999999, 500)")
    assert sent(await world.business_say(10, 20, "привет")) == []


async def test_panel_toggles_flags(world):
    await world.connect_business(10)
    calls = await world.business_say(10, 10, "!бизнес бот")
    assert [c for c in sent(calls) if c.chat_id == 10]
    await world.press(10, "biz|none")
    assert await world.app.db.scalar("SELECT flags FROM business") == ""
    await world.press(10, "biz|spam")
    assert await world.app.db.scalar("SELECT flags FROM business") == "spam"
