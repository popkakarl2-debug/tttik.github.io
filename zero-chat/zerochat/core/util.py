import html
import random
import re
import string
import time
from datetime import datetime, timedelta, timezone

MSK = timezone(timedelta(hours=3))

UNITS = {
    "с": 1,
    "сек": 1,
    "секунда": 1,
    "секунд": 1,
    "секунду": 1,
    "секунды": 1,
    "м": 60,
    "мин": 60,
    "минута": 60,
    "минуту": 60,
    "минуты": 60,
    "минут": 60,
    "ч": 3600,
    "час": 3600,
    "часа": 3600,
    "часов": 3600,
    "д": 86400,
    "день": 86400,
    "дня": 86400,
    "дней": 86400,
    "сутки": 86400,
    "суток": 86400,
    "н": 604800,
    "нед": 604800,
    "неделя": 604800,
    "неделю": 604800,
    "недели": 604800,
    "недель": 604800,
    "мес": 2592000,
    "месяц": 2592000,
    "месяца": 2592000,
    "месяцев": 2592000,
    "г": 31536000,
    "год": 31536000,
    "года": 31536000,
    "лет": 31536000,
}
FOREVER = {"навсегда", "перм", "вечно", "forever"}
QUICK = {"остыть": 600}


def esc(text: object) -> str:
    return html.escape(str(text), quote=False)


def mention(user_id: int, name: str) -> str:
    name = (name or "").strip() or str(user_id)
    return f'<a href="tg://user?id={user_id}">{esc(name)}</a>'


def full_name(first: str | None, last: str | None = None) -> str:
    return " ".join(p for p in (first, last) if p).strip()


def parse_period(tokens: list[str], default: int | None = None) -> tuple[int | None, int]:
    """Разбор срока из начала списка токенов.

    Возвращает (секунды | None для «навсегда», сколько токенов использовано).
    Если срока нет — (default, 0).
    """
    if not tokens:
        return default, 0
    first = tokens[0].lower()
    if first in FOREVER:
        return None, 1
    if first in QUICK:
        return QUICK[first], 1
    if first in UNITS:
        return UNITS[first], 1
    m = re.fullmatch(r"(\d+)([а-яa-z]*)", first)
    if not m:
        return default, 0
    number, unit = int(m.group(1)), m.group(2)
    if unit:
        if unit in UNITS:
            return number * UNITS[unit], 1
        return default, 0
    if len(tokens) > 1 and tokens[1].lower() in UNITS:
        return number * UNITS[tokens[1].lower()], 2
    return default, 0


def human_period(seconds: int | None) -> str:
    if seconds is None:
        return "навсегда"
    seconds = int(seconds)
    for size, one, few, many in (
        (31536000, "год", "года", "лет"),
        (2592000, "месяц", "месяца", "месяцев"),
        (604800, "неделя", "недели", "недель"),
        (86400, "сутки", "суток", "суток"),
        (3600, "час", "часа", "часов"),
        (60, "минута", "минуты", "минут"),
    ):
        if seconds >= size and seconds % size == 0:
            n = seconds // size
            return f"{n} {plural(n, one, few, many)}"
    if seconds >= 60:
        return f"{seconds // 60} мин"
    return f"{seconds} сек"


def plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(n)
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def msk(ts: int | float | None = None) -> datetime:
    return datetime.fromtimestamp(ts if ts is not None else time.time(), MSK)


def fmt_date(ts: int | float | None) -> str:
    if not ts:
        return "—"
    return msk(ts).strftime("%d.%m.%Y")


def fmt_dt(ts: int | float | None) -> str:
    if not ts:
        return "—"
    return msk(ts).strftime("%d.%m.%Y %H:%M")


def day_number(ts: int | float | None = None) -> int:
    return int(msk(ts).replace(hour=0, minute=0, second=0, microsecond=0).timestamp() // 86400)


def ago(seconds: int) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "только что"
    for size, one, few, many in (
        (86400, "день", "дня", "дней"),
        (3600, "час", "часа", "часов"),
        (60, "минуту", "минуты", "минут"),
    ):
        if seconds >= size:
            n = seconds // size
            return f"{n} {plural(n, one, few, many)} назад"
    return "только что"


def random_code(n: int = 6) -> str:
    alphabet = string.ascii_lowercase + string.digits
    return "".join(random.choice(alphabet) for _ in range(n))


def short_number(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def chunk(items: list, size: int) -> list[list]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def norm(text: str) -> str:
    return text.lower().replace("ё", "е")


BARS = "▁▂▃▄▅▆▇█"


def spark(values: list[int]) -> str:
    top = max(values, default=0)
    if top <= 0:
        return BARS[0] * len(values)
    return "".join(BARS[min(7, int(v / top * 7 + 0.5))] for v in values)


def bar(value: int, top: int, width: int = 10, glyphs: tuple[str, str] = ("▰", "▱")) -> str:
    filled = 0 if top <= 0 else round(value / top * width)
    return glyphs[0] * filled + glyphs[1] * (width - filled)
