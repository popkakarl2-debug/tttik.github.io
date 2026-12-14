import pytest


def texts(calls):
    return [c.text for c in calls if c.__api_method__ == "sendMessage"]


@pytest.fixture
async def rich(world):
    """Создатель чата, две участницы и 500 ирисок у первой."""
    await world.say(1, "пинг")
    await world.say(10, "привет", name="Аня")
    await world.say(11, "привет", name="Боря")
    await world.say(900, "!выдать ириски 500", reply_to=world.reply_target(10))
    return world


async def test_owner_grant_and_bag(rich):
    assert await rich.balance(10) == 500
    out = texts(await rich.say(10, "мешок"))
    assert any("500" in t for t in out)


async def test_only_owner_can_grant(rich):
    await rich.say(10, "!выдать ириски 999", reply_to=rich.reply_target(10))
    assert await rich.balance(10) == 500


async def test_transfer_moves_candy(rich):
    out = texts(await rich.say(10, "!!передать 100", reply_to=rich.reply_target(11)))
    assert any("Переведено 100" in t for t in out)
    assert await rich.balance(10) == 400
    assert await rich.balance(11) == 100


async def test_transfer_needs_funds(rich):
    await rich.say(11, "!!передать 100", reply_to=rich.reply_target(10))
    assert await rich.balance(10) == 500
    assert await rich.balance(11) == 0


async def test_first_transfer_asks_confirmation(rich):
    out = texts(await rich.say(10, "передать 100", reply_to=rich.reply_target(11)))
    assert any("Первый перевод" in t for t in out)
    assert await rich.balance(11) == 0


async def test_check_roundtrip(rich):
    await rich.say(10, "создать чек 50")
    code = await rich.app.db.scalar("SELECT code FROM checks WHERE owner_id=10")
    assert await rich.balance(10) == 450
    await rich.say(11, f"активировать чек {code}")
    assert await rich.balance(11) == 50
    await rich.say(11, f"активировать чек {code}")
    assert await rich.balance(11) == 50


async def test_exchange_market_buy_fills_resting_order(rich):
    await rich.say(900, "!выдать голд 100", reply_to=rich.reply_target(10))
    await rich.say(900, "!выдать ириски 100", reply_to=rich.reply_target(11))
    await rich.say(10, "биржа продать 10 5")
    assert await rich.balance(10, "gold") == 90
    out = texts(await rich.say(11, "биржа купить по рынку 4"))
    assert any("Куплено 4" in t for t in out)
    assert await rich.balance(11, "gold") == 4
    assert await rich.balance(11) == 80
    assert await rich.balance(10) == 520
    book = texts(await rich.say(11, "биржа"))[0]
    assert "6" in book


async def test_exchange_cancel_returns_escrow(rich):
    await rich.say(900, "!выдать голд 20", reply_to=rich.reply_target(10))
    await rich.say(10, "биржа продать 20 7")
    assert await rich.balance(10, "gold") == 0
    await rich.say(10, "биржа отменить всё")
    assert await rich.balance(10, "gold") == 20


async def test_exchange_limit_buy_crosses_the_book(rich):
    await rich.say(900, "!выдать голд 10", reply_to=rich.reply_target(10))
    await rich.say(10, "биржа продать 10 3")
    await rich.say(900, "!выдать ириски 100", reply_to=rich.reply_target(11))
    await rich.say(11, "биржа купить 10 8")
    assert await rich.balance(11, "gold") == 10
    assert await rich.balance(11) == 70
    assert await rich.balance(10) == 530
    assert await rich.app.db.scalar("SELECT COUNT(*) FROM orders") == 0
