from tests.harness import CHAT_ID


async def last_text(world, calls):
    return [c.text for c in calls if c.__api_method__ == "sendMessage"]


async def test_creator_gets_rank_and_can_ban(world):
    # создатель подтягивается из getChatAdministrators при первом сообщении
    calls = await world.say(1, "!бан\nспам", reply_to=world.reply_target(50))
    texts = await last_text(world, calls)
    assert any("заблокирован" in t for t in texts), texts
    bans = [c for c in calls if c.__api_method__ == "banChatMember"]
    assert bans and bans[0].user_id == 50


async def test_user_without_rank_cannot_ban(world):
    await world.say(1, "пинг")
    calls = await world.say(77, "бан @nobody", reply_to=world.reply_target(50))
    assert not [c for c in calls if c.__api_method__ == "banChatMember"]


async def test_promote_and_hierarchy(world):
    await world.say(1, "пинг")
    calls = await world.say(1, "+модер 2", reply_to=world.reply_target(20))
    texts = await last_text(world, calls)
    assert any("старший модератор" in t for t in texts), texts
    # модератор 2 не может забанить создателя
    calls = await world.say(
        20,
        "бан",
        reply_to={
            "message_id": 4,
            "date": 1,
            "chat": {"id": CHAT_ID, "type": "supergroup"},
            "from": {"id": 1, "is_bot": False, "first_name": "К"},
            "text": "x",
        },
    )
    assert not [c for c in calls if c.__api_method__ == "banChatMember"]


async def test_warn_limit_kicks(world):
    await world.say(1, "пинг")
    for _ in range(3):
        calls = await world.say(1, "варн", reply_to=world.reply_target(60))
    assert [c for c in calls if c.__api_method__ == "banChatMember"], "после 3 варнов должен быть кик"


async def test_dk_disable(world):
    await world.say(1, "пинг")
    await world.say(1, "дк бан 6")
    calls = await world.say(1, "бан", reply_to=world.reply_target(50))
    assert not [c for c in calls if c.__api_method__ == "banChatMember"]
