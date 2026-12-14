import pytest


def texts(calls):
    return [c.text for c in calls if c.__api_method__ == "sendMessage"]


@pytest.fixture
async def chat(world):
    await world.say(1, "пинг")
    await world.say(10, "привет", name="Аня")
    await world.say(11, "привет", name="Боря")
    return world


async def test_marriage_by_text_answer(chat):
    out = texts(await chat.say(10, "брак", reply_to=chat.reply_target(11)))
    assert any("делает предложение" in t for t in out)
    out = texts(await chat.say(11, "брак да"))
    assert any("теперь в браке" in t for t in out)
    out = texts(await chat.say(10, "мой брак"))
    assert any("Зарегистрирован" in t for t in out)


async def test_marriage_answer_by_button(chat):
    await chat.say(10, "брак", reply_to=chat.reply_target(11))
    calls = await chat.press(10, "prop|marriage|y|10|11")
    assert not [c for c in calls if c.__api_method__ == "editMessageText"]
    calls = await chat.press(11, "prop|marriage|y|10|11")
    assert [c for c in calls if c.__api_method__ == "editMessageText"]
    assert await chat.app.db.scalar("SELECT COUNT(*) FROM marriages WHERE active=1") == 1


async def test_divorce_and_restore(chat):
    await chat.say(10, "брак", reply_to=chat.reply_target(11))
    await chat.say(11, "брак да")
    await chat.say(10, "!развод")
    assert await chat.app.db.scalar("SELECT COUNT(*) FROM marriages WHERE active=1") == 0
    await chat.say(10, "брак", reply_to=chat.reply_target(11))
    out = texts(await chat.say(11, "брак да"))
    assert any("восстановлен" in t for t in out)


async def test_marriage_needs_both_in_chat(chat):
    out = texts(await chat.say(10, "брак", reply_to=chat.reply_target(77)))
    assert any("присутствие" in t for t in out)


async def test_relation_levels_up_with_actions(chat):
    await chat.say(10, "+отн", reply_to=chat.reply_target(11))
    await chat.say(11, "отн да")
    for action in ("обнять", "поцеловать", "свидание"):
        await chat.say(10, f"отн {action}")
    row = await chat.app.db.one("SELECT xp, hp FROM relations")
    assert row["xp"] == 5 + 8 + 20


async def test_relation_action_cooldown(chat):
    await chat.say(10, "+отн", reply_to=chat.reply_target(11))
    await chat.say(11, "отн да")
    await chat.say(10, "отн обнять")
    out = texts(await chat.say(10, "отн обнять"))
    assert any("Откат" in t for t in out)


async def test_reputation_plus_and_rating(chat):
    await chat.say(10, "+", reply_to=chat.reply_target(11))
    assert await chat.app.db.scalar("SELECT plus FROM chat_members WHERE user_id=11") == 1
    out = texts(await chat.say(10, "рейтинг"))
    assert any("Репутация" in t for t in out)


async def test_cannot_plus_yourself(chat):
    await chat.say(10, "+", reply_to=chat.reply_target(10))
    assert await chat.app.db.scalar("SELECT plus FROM chat_members WHERE user_id=10") == 0


async def test_rp_without_target_is_silent(chat):
    assert texts(await chat.say(10, "обнять")) == []
    out = texts(await chat.say(10, "обнять", reply_to=chat.reply_target(11)))
    assert out and "обнял" in out[0]


async def test_notes_cycle(chat):
    await chat.say(1, "+заметка Правила\nНе флудить")
    out = texts(await chat.say(10, "заметка Правила"))
    assert any("Не флудить" in t for t in out)
    await chat.say(10, "+заметка Мусор\nтекст")
    assert not await chat.app.db.scalar("SELECT 1 FROM notes WHERE title='Мусор'")
    await chat.say(1, "-заметка 1")
    assert await chat.app.db.scalar("SELECT COUNT(*) FROM notes") == 0


async def test_bookmarks_and_chatbook(chat):
    await chat.say(10, "+закладка Разговор про футбол", reply_to=chat.reply_target(11))
    out = texts(await chat.say(11, "чатбук"))
    assert any("Разговор про футбол" in t for t in out)
    await chat.say(1, "-кладмен", reply_to=chat.reply_target(10))
    out = texts(await chat.say(11, "чатбук"))
    assert not any("Разговор про футбол" in t for t in out)
    await chat.say(10, "-закладка 1")
    assert await chat.app.db.scalar("SELECT COUNT(*) FROM bookmarks") == 0
