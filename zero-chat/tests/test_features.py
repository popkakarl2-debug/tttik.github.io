from zerochat.core.db import now


def texts(calls):
    return [c.text for c in calls if c.__api_method__ == "sendMessage"]


async def test_premium_prefix_makes_commands_require_it(world):
    await world.say(1, "пинг")
    await world.say(900, "!выдать ириски 100", reply_to=world.reply_target(1))
    await world.say(1, "купить премиум")
    assert await world.app.db.scalar("SELECT premium_until FROM chats") > now()
    await world.say(1, "+префикс сударь")
    assert texts(await world.say(1, "пинг")) == []
    assert texts(await world.say(1, "сударь пинг"))
    assert texts(await world.say(1, "!пинг"))
    await world.say(1, "!-префикс")
    assert texts(await world.say(1, "пинг"))


async def test_prefix_needs_premium_chat(world):
    await world.say(1, "пинг")
    await world.say(1, "+префикс сударь")
    assert texts(await world.say(1, "пинг"))


async def test_report_reaches_the_chat_and_can_be_listed(world):
    await world.say(1, "пинг")
    await world.say(10, "привет")
    out = texts(await world.say(10, "!репорт\nспам", reply_to=world.reply_target(11)))
    assert any("Жалоба №1" in t for t in out)
    out = texts(await world.say(1, "репортлист"))
    assert any("№1" in t for t in out)
    await world.say(1, "!сброс репортов")
    out = texts(await world.say(1, "репортлист"))
    assert any("Жалоб нет" in t for t in out)


async def test_catalog_needs_coins_then_owner_approves(world):
    await world.say(1, "пинг")
    out = texts(await world.say(1, "каталог добавить\nУютный чат"))
    assert any("коинов" in t for t in out)
    await world.app.db.execute("UPDATE chats SET coins=40000")
    await world.say(1, "каталог добавить\nУютный чат")
    code = await world.app.db.scalar("SELECT code FROM chats")
    await world.say(900, f"!каталог одобрить {code}")
    assert await world.app.db.scalar("SELECT status FROM catalog") == "approved"


async def test_duel_with_stake_conserves_money(world):
    await world.say(1, "пинг")
    await world.say(10, "привет")
    await world.say(11, "привет")
    for user in (10, 11):
        await world.say(900, "!выдать голд 100", reply_to=world.reply_target(user))
    await world.say(10, "дуэль 20", reply_to=world.reply_target(11))
    await world.say(11, "дуэль да")
    for turn in range(40):
        await world.say(10 if turn % 2 == 0 else 11, "выстрел")
        if await world.app.db.scalar("SELECT state FROM duels") == "done":
            break
    assert await world.app.db.scalar("SELECT state FROM duels") == "done"
    gold = [await world.balance(10, "gold"), await world.balance(11, "gold")]
    assert sum(gold) == 200
    assert sorted(gold) in ([100, 100], [80, 120])


async def test_grid_create_attach_and_list(world):
    await world.say(1, "пинг")
    out = texts(await world.say(1, "создать сетку Тестовая", private=True))
    assert any("создана" in t for t in out)
    await world.say(1, "установить сетку Тестовая")
    assert await world.app.db.scalar("SELECT COUNT(*) FROM grid_chats") == 1
    out = texts(await world.say(1, "чаты"))
    assert any("Тест" in t for t in out)


async def test_inline_transfer_offer_and_claim(world):
    await world.say(900, "!выдать ириски 100", reply_to=world.reply_target(10))
    calls = await world.inline(10, "передать 30")
    answer = [c for c in calls if c.__api_method__ == "answerInlineQuery"][0]
    button = answer.results[0].reply_markup.inline_keyboard[0][0]
    assert button.callback_data.startswith("ic|")
    await world.press(10, button.callback_data)
    assert await world.balance(10) == 100
    await world.press(11, button.callback_data)
    assert await world.balance(11) == 30
    assert await world.balance(10) == 70
    await world.press(12, button.callback_data)
    assert await world.balance(12) == 0


async def test_inline_exchange_and_help(world):
    calls = await world.inline(10, "биржа")
    answer = [c for c in calls if c.__api_method__ == "answerInlineQuery"][0]
    assert "Ирис-биржа" in answer.results[0].input_message_content.message_text
    calls = await world.inline(10, "что-то непонятное")
    answer = [c for c in calls if c.__api_method__ == "answerInlineQuery"][0]
    assert "В инлайне доступны" in answer.results[0].input_message_content.message_text


async def test_bonus_price_setting_follows_its_access_key(world):
    await world.say(1, "пинг")
    assert any("Цена VIP" in t or "VIP" in t for t in texts(await world.say(1, "вип 100")))
    await world.say(1, "дк установка бонусов 6")
    out = texts(await world.say(1, "вип 200"))
    assert any("отключена" in t for t in out)


async def test_nick_and_description_have_separate_views(world):
    await world.say(1, "пинг")
    await world.say(1, "+ник Зеро")
    assert any("Зеро" in t for t in texts(await world.say(1, "мой ник")))
    assert any("Зеро" in t for t in texts(await world.say(1, "ник")))
    await world.say(1, "о себе\nпривет, я здесь")
    assert any("привет, я здесь" in t for t in texts(await world.say(1, "описание")))
