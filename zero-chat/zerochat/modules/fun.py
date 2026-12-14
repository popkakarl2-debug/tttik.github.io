"""Мелкие развлекательные команды: погода, шипперинг, случайные ответы."""

import ast
import hashlib
import operator
import random
import re
import time
from datetime import datetime

import aiohttp

from ..core import pager, targets
from ..core.context import Ctx
from ..core.router import Router
from ..core.util import esc, mention, norm
from ..emoji import e

router = Router("развлечения", "Развлечения", "фан")

GEOCODE = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST = "https://api.open-meteo.com/v1/forecast"
HTTP_TIMEOUT = aiohttp.ClientTimeout(total=8)
WEATHER_CODES = {
    0: "☀️ ясно",
    1: "🌤 малооблачно",
    2: "⛅️ облачно",
    3: "☁️ пасмурно",
    45: "🌫 туман",
    48: "🌫 изморозь",
    51: "🌦 морось",
    53: "🌦 морось",
    55: "🌧 сильная морось",
    61: "🌧 небольшой дождь",
    63: "🌧 дождь",
    65: "🌧 ливень",
    71: "🌨 небольшой снег",
    73: "🌨 снег",
    75: "❄️ снегопад",
    80: "🌦 ливни",
    81: "🌧 сильные ливни",
    82: "⛈ грозовые ливни",
    95: "⛈ гроза",
    96: "⛈ гроза с градом",
    99: "⛈ сильная гроза с градом",
}
YES_NO = ("Да", "Нет", "Неопределённо", "Скорее да", "Скорее нет", "Определённо да", "Определённо нет")
WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")


# погода
async def _get(session: aiohttp.ClientSession, url: str, params: dict) -> dict | None:
    try:
        async with session.get(url, params=params) as response:
            return await response.json() if response.status == 200 else None
    except (aiohttp.ClientError, TimeoutError):
        return None


async def weather_report(city: str) -> str:
    """Текст прогноза на пять дней. Бросает LookupError с понятным пользователю текстом."""
    async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
        found = await _get(session, GEOCODE, {"name": city, "count": 1, "language": "ru"})
        places = (found or {}).get("results") or []
        if not places:
            raise LookupError(f"Не нашёл город «{esc(city)}». Проверьте название.")
        place = places[0]
        data = await _get(
            session,
            FORECAST,
            {
                "latitude": place["latitude"],
                "longitude": place["longitude"],
                "timezone": "auto",
                "forecast_days": 5,
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,wind_speed_10m_max",
            },
        )
    if not data or "daily" not in data:
        raise LookupError("Сервис погоды сейчас недоступен. Попробуйте позже.")
    daily = data["daily"]
    lines = []
    for i, day in enumerate(daily["time"]):
        date = datetime.strptime(day, "%Y-%m-%d")
        sky = WEATHER_CODES.get(daily["weather_code"][i], "🌡")
        lines.append(
            f"<b>{date:%d.%m} {WEEKDAYS[date.weekday()]}</b> {sky}\n"
            f"   {daily['temperature_2m_min'][i]:+.0f}…{daily['temperature_2m_max'][i]:+.0f}° · "
            f"ветер {daily['wind_speed_10m_max'][i]:.0f} км/ч · осадки {daily['precipitation_sum'][i]:.1f} мм"
        )
    where = ", ".join(p for p in (place["name"], place.get("admin1"), place.get("country")) if p)
    return f"{e('weather')} <b>{esc(where)}</b>\n\n" + "\n".join(lines)


@router.cmd("погода", "!погода", key="погода", need_prefix=True)
async def weather(ctx: Ctx):
    city = ctx.raw.strip()
    if not city:
        city = await ctx.db.scalar("SELECT city FROM users WHERE user_id=?", (ctx.user.id,), "")
    if not city:
        raise ctx.fail("Укажите город: «!Погода Москва» или задайте его в анкете: «+Мой город Москва».")
    try:
        await ctx.reply(await weather_report(city))
    except LookupError as exc:
        raise ctx.fail(str(exc)) from None


# случайные ответы
@router.cmd("рандом", key="рандом")
async def rand(ctx: Ctx):
    numbers = [int(t) for t in ctx.tokens[:2] if re.fullmatch(r"-?\d{1,15}", t)]
    if not numbers:
        raise ctx.fail("Формат: «Рандом 10» или «Рандом 5 20».")
    low, high = (0, numbers[0]) if len(numbers) == 1 else (numbers[0], numbers[1])
    if low > high:
        low, high = high, low
    await ctx.reply(f"{e('dice')} Выпало: <b>{random.randint(low, high)}</b>")


@router.cmd("!инфа", "!вероятность", key="инфа", need_prefix=True)
async def chance(ctx: Ctx):
    if not ctx.raw:
        raise ctx.fail("Спросите что-нибудь: «!Инфа завтра будет дождь».")
    await ctx.reply(f"{e('magic')} Вероятность того, что {esc(ctx.raw)} — <b>{random.randint(0, 100)}%</b>")


OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
MAX_POWER = 1000
MAX_BITS = 20_000


def calculate(expression: str):
    """Считает арифметику без eval: числа, скобки, + - * / // % ** и унарный минус."""

    def walk(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            value = walk(node.operand)
            return -value if isinstance(node.op, ast.USub) else value
        if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
            left, right = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Pow) and (
                abs(right) > MAX_POWER or (isinstance(left, int) and abs(left).bit_length() * abs(right) > MAX_BITS)
            ):
                raise ValueError("слишком большая степень")
            return OPERATORS[type(node.op)](left, right)
        raise ValueError("не арифметика")

    text = expression.replace("^", "**").replace("×", "*").replace("÷", "/").replace(",", ".")
    return walk(ast.parse(text.strip(), mode="eval").body)


@router.cmd("!реши", "!калькулятор", "!calc", "!solve", key="реши", need_prefix=True)
async def solve(ctx: Ctx):
    if not ctx.raw:
        raise ctx.fail("Напишите пример: «!Реши 2+2*2».")
    try:
        result = calculate(ctx.raw)
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError, RecursionError):
        raise ctx.fail("Не смог посчитать. Поддерживаются числа, скобки и + − × ÷ % ** .") from None
    shown = f"{result:.10g}" if isinstance(result, float) else str(result)
    await ctx.reply(f"{e('magic')} {esc(ctx.raw)} = <b>{shown}</b>")


@router.cmd("!выбери", key="выбери", need_prefix=True)
async def choose(ctx: Ctx):
    options = [o.strip() for o in re.split(r"\s+или\s+", ctx.raw, flags=re.I) if o.strip()]
    if len(options) < 2:
        raise ctx.fail("Нужно два варианта через «или»: «!Выбери чай или кофе».")
    await ctx.reply(f"{e('magic')} Выбираю: <b>{esc(random.choice(options))}</b>")


@router.cmd("!данет", key="данет", need_prefix=True)
async def yes_no(ctx: Ctx):
    if not ctx.raw:
        raise ctx.fail("Задайте вопрос: «!Данет это сработает».")
    await ctx.reply(f"{e('magic')} {random.choice(YES_NO)}")


@router.cmd("!жребий", key="выбери", need_prefix=True)
async def lot(ctx: Ctx):
    people: list[targets.Person] = []
    for token in ctx.tokens:
        person = await targets.from_token(ctx, token)
        if person:
            people.append(person)
    people += [p for p in targets.entity_users(ctx) if p.id not in {x.id for x in people}]
    if len(people) < 2:
        raise ctx.fail("Укажите двух и более участников: «!Жребий @a @b».")
    pick = random.choice(people)
    await ctx.reply(f"{e('dice')} Жребий пал на {mention(pick.id, pick.name)}")


@router.cmd("!кто", key="кто", need_prefix=True, scope="group")
async def who(ctx: Ctx):
    if not ctx.raw:
        raise ctx.fail("Продолжите фразу: «!Кто сегодня красавчик».")
    rows = await ctx.db.all(
        "SELECT m.user_id FROM chat_members m JOIN users u ON u.user_id=m.user_id WHERE m.chat_id=? AND m.in_chat=1 AND u.is_bot=0",
        (ctx.chat_id,),
    )
    if not rows:
        raise ctx.fail("В чате пока некого выбирать.")
    pick = random.choice(rows)["user_id"]
    await ctx.reply(f"{e('magic')} Кто {esc(ctx.raw)}? Конечно, {await ctx.display(pick)}")


@router.cmd("!скажи", key="скажи", need_prefix=True)
async def say(ctx: Ctx):
    html = ctx.message.html_text or ""
    text = re.sub(r"^\W*скажи\s*", "", html, count=1, flags=re.I).strip()
    if not text:
        raise ctx.fail("Что сказать? «!Скажи привет».")
    await ctx.bot.send_message(
        ctx.message.chat.id, text, message_thread_id=ctx.message.message_thread_id if ctx.message.is_topic_message else None
    )


@router.regex(r"(пинг|кинг|пиу|бот)[!.?…]*", key="пинг", scope="any")
async def ping(ctx: Ctx):
    word = norm(ctx.match.group(1))
    answer = {"пинг": "Понг", "кинг": "Конг", "пиу": "Пау", "бот": "На месте"}[word]
    delay = max(0.0, time.time() - ctx.message.date.timestamp())
    await ctx.reply(f"{e('ping')} {answer}! {delay * 1000:.0f} мс" if word != "бот" else f"{e('bot')} {answer}!")


# шипперинг
VOWELS = "аеёиоуыэюя"


def ship_name(first: str, second: str) -> str:
    first, second = first.strip() or "?", second.strip() or "?"
    cut = len(first) // 2 + 1
    tail = second[len(second) // 2 :]
    if tail and first[:cut][-1].lower() in VOWELS and tail[0].lower() in VOWELS:
        tail = tail[1:] or tail
    return (first[:cut] + tail).capitalize()


def compatibility(a: int, b: int) -> int:
    digest = hashlib.md5(f"{min(a, b)}:{max(a, b)}".encode()).hexdigest()
    return int(digest[:4], 16) % 101


async def _optout(ctx: Ctx, user_id: int) -> bool:
    return bool(await ctx.db.one("SELECT 1 FROM ship_optout WHERE user_id=?", (user_id,)))


@router.cmd("шипперим", key="шипперим", scope="group")
async def ship(ctx: Ctx):
    people: list[int] = []
    tokens = ctx.tokens
    while len(people) < 2:
        person, tokens = await targets.take(ctx, tokens, required=False)
        if person is None:
            break
        people.append(person.id)
    if len(people) < 2:
        rows = await ctx.db.all(
            "SELECT m.user_id FROM chat_members m JOIN users u ON u.user_id=m.user_id "
            "WHERE m.chat_id=? AND m.in_chat=1 AND u.is_bot=0 AND m.user_id NOT IN (SELECT user_id FROM ship_optout)",
            (ctx.chat_id,),
        )
        pool = [r["user_id"] for r in rows if r["user_id"] not in people]
        if len(pool) < 2 - len(people):
            raise ctx.fail("Мало участников для шиппинга.")
        people += random.sample(pool, 2 - len(people))
    a, b = sorted(people)
    if a == b:
        raise ctx.fail("Нужны два разных участника.")
    if await _optout(ctx, a) or await _optout(ctx, b):
        raise ctx.fail("Один из участников запретил себя шипперить.")
    weight = 1 + (await ctx.db.scalar("SELECT star_rep FROM users WHERE user_id=?", (ctx.user.id,), 0)) // 10
    await ctx.db.execute(
        "INSERT INTO ships(chat_id, maker_id, a_id, b_id, votes) VALUES(?,?,?,?,?) "
        "ON CONFLICT(chat_id, maker_id, a_id, b_id) DO UPDATE SET votes=excluded.votes",
        (ctx.chat_id, ctx.user.id, a, b, weight),
    )
    name_a, name_b = await ctx.app.name_of(a), await ctx.app.name_of(b)
    await ctx.reply(
        f"{e('ship')} <b>{esc(ship_name(name_a, name_b))}</b>\n"
        f"{await ctx.display(a)} + {await ctx.display(b)}\n"
        f"{e('heart')} Совместимость: {compatibility(a, b)}%"
    )


@router.cmd("+шип меня", "-шип меня", key="шипперим")
async def ship_toggle(ctx: Ctx):
    if ctx.phrase.startswith("+"):
        await ctx.db.execute("DELETE FROM ship_optout WHERE user_id=?", (ctx.user.id,))
        await ctx.done("Теперь вас можно шипперить.")
    else:
        await ctx.db.execute("INSERT OR IGNORE INTO ship_optout(user_id) VALUES(?)", (ctx.user.id,))
        await ctx.done("Вас больше не будут шипперить.")


async def _pairs(ctx: Ctx, command: str, title: str, where: str, params: tuple) -> None:
    rows = await ctx.db.all(f"SELECT a_id, b_id, SUM(votes) AS v FROM ships WHERE {where} GROUP BY a_id, b_id ORDER BY v DESC", params)
    page, _ = pager.parse_page(ctx.tokens)
    chunk_rows, page, pages = pager.slice_page(rows, page)
    if not chunk_rows:
        await ctx.reply(f"{e('ship')} {title}: пока пусто.")
        return
    lines = []
    for r in chunk_rows:
        name_a, name_b = await ctx.app.name_of(r["a_id"]), await ctx.app.name_of(r["b_id"])
        lines.append(
            f"{e('heart')} {mention(r['a_id'], name_a)} + {mention(r['b_id'], name_b)} — «{esc(ship_name(name_a, name_b))}» · {r['v']}"
        )
    await ctx.reply(f"{e('ship')} <b>{title}</b>\n\n" + "\n".join(lines), pager.keyboard(command, page, pages))


@router.cmd("пейринг", key="шипперим", scope="group")
async def pairing(ctx: Ctx):
    await _pairs(ctx, "пейринг", "Пейринг чата", "chat_id=?", (ctx.chat_id,))


@router.cmd("общий пейринг", "тотал пейринг", key="шипперим")
async def pairing_total(ctx: Ctx):
    await _pairs(ctx, "общий пейринг", "Общий пейринг", "1=1", ())


@router.cmd("мои пары", key="шипперим")
async def my_pairs(ctx: Ctx):
    rows = await ctx.db.all(
        "SELECT a_id, b_id, SUM(votes) AS v FROM ships WHERE a_id=? OR b_id=? GROUP BY a_id, b_id ORDER BY v DESC LIMIT 20",
        (ctx.user.id, ctx.user.id),
    )
    lines = []
    for r in rows:
        partner = r["b_id"] if r["a_id"] == ctx.user.id else r["a_id"]
        lines.append(f"{e('heart')} {await ctx.app.mention_of(partner)} · {r['v']}")
    await ctx.reply(f"{e('ship')} <b>Ваши пары</b>\n\n" + ("\n".join(lines) or "Вас пока не шипперили."))


@router.cmd("мой шипперинг", key="шипперим", scope="group")
async def my_shipping(ctx: Ctx):
    rows = await ctx.db.all("SELECT a_id, b_id FROM ships WHERE chat_id=? AND maker_id=? ORDER BY rowid", (ctx.chat_id, ctx.user.id))
    lines = [f"{i}. {await ctx.app.mention_of(r['a_id'])} + {await ctx.app.mention_of(r['b_id'])}" for i, r in enumerate(rows, 1)]
    await ctx.reply(f"{e('ship')} <b>Ваш шипперинг</b>\n\n" + ("\n".join(lines) or "Вы никого не шипперили."))


@router.cmd("-шипперим", key="шипперим", scope="group")
async def unship(ctx: Ctx):
    if not ctx.tokens or not ctx.tokens[0].isdigit():
        raise ctx.fail("Укажите номер пары из «Мой шипперинг».")
    rows = await ctx.db.all("SELECT rowid AS id FROM ships WHERE chat_id=? AND maker_id=? ORDER BY rowid", (ctx.chat_id, ctx.user.id))
    index = int(ctx.tokens[0])
    if not 1 <= index <= len(rows):
        raise ctx.fail("Нет пары с таким номером.")
    await ctx.db.execute("DELETE FROM ships WHERE rowid=?", (rows[index - 1]["id"],))
    await ctx.done("Пара удалена.")


@router.cmd("сбросить пейринг", key="шипперим", need_prefix=True)
async def reset_pairing(ctx: Ctx):
    count = await ctx.db.count("DELETE FROM ships WHERE maker_id=?", (ctx.user.id,))
    await ctx.done(f"Удалено пар: {count}.")
