"""Темы модераторов, иконка списка модераторов, темы графиков."""

import re

from ..core import ranks
from ..core.context import Ctx
from ..core.router import Router
from ..core.util import esc, norm
from ..emoji import e
from .common import is_on
from .ranks_mod import is_premium_chat

router = Router("темы", "Темы модераторов", "темы модераторов")

FORM_RE = re.compile(r"(и|р|д|т|мн)\s*=\s*([^;]+)")
LINE_RE = re.compile(r"^\s*([0-5])\s+(.+)$")
HOLIDAY_ICONS = {"хэллоуин": "💀", "хеллоуин": "💀", "новый год": "🎄", "пасха": "🐣"}

# Оформление графиков: (заполнено, пусто)
CHART_THEMES: dict[str, tuple[str, str]] = {
    "классика": ("▰", "▱"),
    "блоки": ("█", "░"),
    "точки": ("●", "○"),
    "квадраты": ("🟩", "⬜"),
    "огонь": ("🔥", "▫️"),
    "сердца": ("💚", "🤍"),
}


async def glyphs(ctx: Ctx) -> tuple[str, str]:
    name = await ctx.setting("chart_theme", "классика")
    return CHART_THEMES.get(name, CHART_THEMES["классика"])


def _theme_by_arg(arg: str) -> str | None:
    names = list(ranks.THEMES)
    if arg.isdigit() and 1 <= int(arg) <= len(names):
        return names[int(arg) - 1]
    return norm(arg) if norm(arg) in ranks.THEMES else None


def _parse_forms(line: str) -> dict[str, str] | None:
    forms = {m.group(1): m.group(2).strip() for m in FORM_RE.finditer(line)}
    return forms if set(forms) == set(ranks.CASES) else None


async def _show_names(ctx: Ctx) -> None:
    table = await ranks.names(ctx.db, ctx.chat_id)
    lines = [f"{e('mod')} <b>Названия рангов</b>\n"]
    for rank in range(6):
        f = table[rank]
        lines.append(f"<b>{rank}</b> · {esc(f['и'])} / {esc(f['р'])} / {esc(f['д'])} / {esc(f['т'])} / {esc(f['мн'])}")
    lines.append(
        "\nСвои названия задаются так (по строке на ранг):\n"
        "<code>Модераторы названия\n"
        "1 и=помощник;р=помощника;д=помощнику;т=помощником;мн=помощники</code>"
    )
    await ctx.reply("\n".join(lines))


@router.cmd("модераторы названия", "модер названия", key="темы", title="Названия модераторов")
async def custom_names(ctx: Ctx):
    if not ctx.extra and not ctx.args:
        await _show_names(ctx)
        return
    await ctx.need_rank(4)
    current = {int(k): v for k, v in (await ctx.setting("rank_names", {})).items()}
    updated = 0
    for line in (ctx.args + "\n" + ctx.extra).splitlines():
        m = LINE_RE.match(line)
        if not m:
            continue
        forms = _parse_forms(m.group(2))
        if forms is None:
            raise ctx.fail(f"Строка «{esc(line.strip())}»: нужны все падежи — и, р, д, т, мн.")
        current[int(m.group(1))] = forms
        updated += 1
    if not updated:
        raise ctx.fail("Не нашёл ни одной строки вида «1 и=…;р=…;д=…;т=…;мн=…».")
    await ctx.db.put(ctx.chat_id, "rank_names", current)
    await ctx.done(f"Обновлено названий: {updated}.")


@router.cmd("темы", "темы модераторов", key="темы", need_prefix=True, scope="group")
async def themes(ctx: Ctx):
    if not ctx.args:
        active = await ctx.setting("rank_theme", ranks.DEFAULT_THEME)
        lines = []
        for i, (name, table) in enumerate(ranks.THEMES.items(), 1):
            mark = " ✔" if name == active and not await ctx.setting("rank_names") else ""
            lines.append(f"{i}. <b>{name}</b>{mark} — {table[0]['и']} → {table[5]['и']}")
        await ctx.reply(f"{e('hat')} <b>Темы модераторов</b>\n\n" + "\n".join(lines) + "\n\nУстановить: «!Темы {номер}»")
        return
    await ctx.need_rank(4)
    name = _theme_by_arg(ctx.args)
    if name is None:
        raise ctx.fail("Такой темы нет. Список: «!Темы».")
    await ctx.db.put(ctx.chat_id, "rank_theme", name)
    await ctx.db.drop(ctx.chat_id, "rank_names")
    await ctx.done(f"Тема модераторов: «{name}».")


@router.cmd("+иконка модераторов", "-иконка модераторов", "+админ иконка", "-админ иконка", key="темы", rank=4, scope="group")
async def mod_icon(ctx: Ctx):
    if not is_on(ctx):
        await ctx.db.drop(ctx.chat_id, "mod_icon")
        await ctx.done("Иконка модераторов сброшена.")
        return
    if not await is_premium_chat(ctx):
        raise ctx.fail("Своя иконка доступна чатам с Premium-статусом.")
    icon = ctx.args.strip()
    if not icon or len(icon) > 12:
        raise ctx.fail("Укажите один эмодзи: «+Иконка модераторов 🔥».")
    await ctx.db.put(ctx.chat_id, "mod_icon", icon)
    await ctx.done(f"Иконка модераторов: {icon}")


@router.cmd("+иконка", key="темы", rank=4, scope="group")
async def holiday_icon(ctx: Ctx):
    name = norm(ctx.args)
    if name not in HOLIDAY_ICONS:
        raise ctx.fail("Доступны праздничные иконки: " + ", ".join(sorted(set(HOLIDAY_ICONS))) + ".")
    await ctx.db.put(ctx.chat_id, "mod_icon", HOLIDAY_ICONS[name])
    await ctx.done(f"Иконка модераторов: {HOLIDAY_ICONS[name]}")


@router.cmd("темы графиков", key="темы", need_prefix=True, scope="group")
async def chart_themes(ctx: Ctx):
    active = await ctx.setting("chart_theme", "классика")
    lines = []
    for i, (name, (full, empty)) in enumerate(CHART_THEMES.items(), 1):
        mark = " ✔" if name == active else ""
        lines.append(f"{i}. <b>{name}</b>{mark} {full * 4}{empty * 2}")
    await ctx.reply(f"{e('chart')} <b>Темы графиков</b>\n\n" + "\n".join(lines) + "\n\nУстановить: «+Тема графиков {номер}»")


@router.cmd("+тема графиков", key="темы", rank=4, scope="group")
async def set_chart_theme(ctx: Ctx):
    names = list(CHART_THEMES)
    arg = norm(ctx.args)
    name = names[int(arg) - 1] if arg.isdigit() and 1 <= int(arg) <= len(names) else (arg if arg in CHART_THEMES else None)
    if name is None:
        raise ctx.fail("Такой темы нет. Список: «!Темы графиков».")
    await ctx.db.put(ctx.chat_id, "chart_theme", name)
    await ctx.done(f"Тема графиков: «{name}».")
