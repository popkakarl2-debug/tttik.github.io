def sent(calls):
    return [c for c in calls if c.__api_method__ == "sendMessage"]


async def test_vote_runs_command_when_threshold_is_reached(world):
    await world.say(1, "пинг")
    await world.say(10, "привет")
    await world.say(11, "привет")
    await world.say(1, "+гк 2 пинг")
    vote_id = await world.app.db.scalar("SELECT id FROM votes")
    assert vote_id
    first = await world.press(10, f"vote|{vote_id}|1")
    assert not [c for c in sent(first) if "Понг" in (c.text or "")]
    await world.press(11, f"vote|{vote_id}|1")
    assert await world.app.db.scalar("SELECT status FROM votes") != "open"


async def test_same_user_cannot_vote_twice(world):
    await world.say(1, "пинг")
    await world.say(1, "+гк 3 пинг")
    vote_id = await world.app.db.scalar("SELECT id FROM votes")
    await world.press(10, f"vote|{vote_id}|1")
    await world.press(10, f"vote|{vote_id}|1")
    assert await world.app.db.scalar("SELECT COUNT(*) FROM vote_ballots") == 1
