"""Все эмодзи бота лежат здесь.

Каждая запись: имя -> (обычный символ, id премиум-эмодзи).
Чтобы подключить премиум-эмодзи, впишите id вторым значением и включите
PREMIUM_EMOJI=1 в .env. Пустой id означает, что используется обычный символ.

id кастомного эмодзи можно получить, переслав сообщение с ним боту
@getidsbot или прочитав custom_emoji_id из entities сообщения.
"""

import os

PREMIUM_ENABLED = os.environ.get("PREMIUM_EMOJI", "0") == "1"

EMOJI: dict[str, tuple[str, str]] = {
    # статусы
    "ok": ("✅", ""),
    "no": ("❌", ""),
    "warn": ("⚠️", ""),
    "info": ("ℹ️", ""),
    "question": ("❓", ""),
    "wait": ("⏳", ""),
    "new": ("🆕", ""),
    # наказания
    "ban": ("⛔", ""),
    "mute": ("🔇", ""),
    "unmute": ("🔊", ""),
    "kick": ("👢", ""),
    "warning": ("📛", ""),
    "hammer": ("🔨", ""),
    "amnesty": ("🕊", ""),
    "trash": ("🗑", ""),
    "broom": ("🧹", ""),
    # люди и роли
    "user": ("👤", ""),
    "users": ("👥", ""),
    "crown": ("👑", ""),
    "star": ("⭐️", ""),
    "stars": ("✨", ""),
    "mod": ("🛡", ""),
    "hat": ("🎩", ""),
    "ghost": ("👻", ""),
    "dog": ("🐕", ""),
    "online": ("🟢", ""),
    "offline": ("⚪️", ""),
    "left": ("➖", ""),
    "house": ("🏡", ""),
    "id": ("🆔", ""),
    # валюты
    "candy": ("🍬", ""),
    "coins": ("☢️", ""),
    "donut": ("🥯", ""),
    "gold": ("🌕", ""),
    "vip": ("💎", ""),
    "bag": ("🎒", ""),
    "check": ("🧾", ""),
    "farm": ("🌾", ""),
    "gift": ("🎁", ""),
    "buy": ("🔵", ""),
    "sell": ("🔴", ""),
    "exchange": ("💹", ""),
    # игры
    "dice": ("🎲", ""),
    "duel": ("🔫", ""),
    "aim": ("🎯", ""),
    "roulette": ("🎰", ""),
    "ship": ("💞", ""),
    "trophy": ("🏆", ""),
    "medal": ("🏅", ""),
    "vote": ("🗳", ""),
    "giveaway": ("🎉", ""),
    "rp": ("🎭", ""),
    "weather": ("🌦", ""),
    "ping": ("🏓", ""),
    "magic": ("🔮", ""),
    # социальное
    "heart": ("❤️", ""),
    "ring": ("💍", ""),
    "broken": ("💔", ""),
    "clan": ("🛡", ""),
    "club": ("👥", ""),
    "bookmark": ("🔖", ""),
    "note": ("📝", ""),
    "timer": ("⏱", ""),
    "bell": ("🔔", ""),
    "mail": ("✉️", ""),
    "anon": ("🤫", ""),
    "plus": ("➕", ""),
    "minus": ("➖", ""),
    "fire": ("🔥", ""),
    # чат и настройки
    "chat": ("💬", ""),
    "link": ("🔗", ""),
    "rules": ("📜", ""),
    "hello": ("👋", ""),
    "pin": ("📌", ""),
    "grid": ("🕸", ""),
    "settings": ("⚙️", ""),
    "lock": ("🔒", ""),
    "unlock": ("🔓", ""),
    "shield": ("🛡", ""),
    "spam": ("📛", ""),
    "scam": ("🆘", ""),
    "stat": ("📊", ""),
    "chart": ("📈", ""),
    "search": ("🔎", ""),
    "list": ("📋", ""),
    "catalog": ("🗂", ""),
    "report": ("🚨", ""),
    "tag": ("🏷", ""),
    "calendar": ("📆", ""),
    "globe": ("🌐", ""),
    "pencil": ("✏️", ""),
    "bot": ("🤖", ""),
    "bomb": ("💣", ""),
    "up": ("⬆️", ""),
    "down": ("⬇️", ""),
    # оформление
    "dot": ("・", ""),
    "arrow": ("➤", ""),
    "prev": ("◀️", ""),
    "next": ("▶️", ""),
    "back": ("↩️", ""),
}


def char(name: str) -> str:
    return EMOJI[name][0]


def e(name: str) -> str:
    """Эмодзи для текста сообщения (HTML)."""
    symbol, premium_id = EMOJI[name]
    if PREMIUM_ENABLED and premium_id:
        return f'<tg-emoji emoji-id="{premium_id}">{symbol}</tg-emoji>'
    return symbol


def icon(name: str) -> dict[str, str]:
    """Аргументы для InlineKeyboardButton: иконка кнопки."""
    if PREMIUM_ENABLED and EMOJI[name][1]:
        return {"icon_custom_emoji_id": EMOJI[name][1]}
    return {}


def label(name: str, text: str) -> str:
    """Текст кнопки: с обычным эмодзи, если премиум-иконка не задана."""
    if PREMIUM_ENABLED and EMOJI[name][1]:
        return text
    return f"{EMOJI[name][0]} {text}"
