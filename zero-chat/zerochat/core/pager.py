from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from ..emoji import char

PER_PAGE = 10


def slice_page(items: list, page: int, per_page: int = PER_PAGE) -> tuple[list, int, int]:
    pages = max(1, -(-len(items) // per_page))
    page = max(1, min(page, pages))
    start = (page - 1) * per_page
    return items[start : start + per_page], page, pages


def parse_page(args: list[str]) -> tuple[int, list[str]]:
    """Достаёт номер страницы из конца аргументов."""
    if args and args[-1].isdigit() and len(args[-1]) < 4:
        return int(args[-1]), args[:-1]
    return 1, args


def keyboard(command: str, page: int, pages: int, extra: str = "") -> InlineKeyboardMarkup | None:
    if pages <= 1:
        return None
    base = command.replace(" ", "_")
    row = []
    if page > 1:
        row.append(InlineKeyboardButton(text=char("prev"), callback_data=f"pg|{base}|{page - 1}|{extra}"))
    row.append(InlineKeyboardButton(text=f"{page}/{pages}", callback_data="noop"))
    if page < pages:
        row.append(InlineKeyboardButton(text=char("next"), callback_data=f"pg|{base}|{page + 1}|{extra}"))
    return InlineKeyboardMarkup(inline_keyboard=[row])
