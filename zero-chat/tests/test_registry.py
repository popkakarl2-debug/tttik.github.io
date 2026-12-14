import re
from collections import Counter
from pathlib import Path

from zerochat import emoji
from zerochat.app import build_registry
from zerochat.core import wallet
from zerochat.core.names import decline
from zerochat.core.rpformat import render
from zerochat.modules import groups

ROOT = Path(__file__).resolve().parent.parent / "zerochat"
CALL = re.compile(r"""\b(?:e|char|label)\(\s*(['"])([A-Za-z_]+)\1""")


def test_every_emoji_key_is_defined():
    used = {m.group(2) for path in ROOT.rglob("*.py") for m in CALL.finditer(path.read_text(encoding="utf-8"))}
    used |= {emoji_key for _, emoji_key, _ in wallet.CURRENCIES.values()}
    used |= {groups.CLAN.emoji, groups.CLUB.emoji}
    assert not used - set(emoji.EMOJI)


def test_no_duplicate_phrases():
    registry = build_registry()
    counts = Counter(name for command in registry.commands for name in command.names)
    assert [name for name, n in counts.items() if n > 1] == []


def test_every_command_key_is_numbered():
    registry = build_registry()
    assert {command.key for command in registry.commands} == set(registry.numbers.values())


def test_decline_names():
    assert decline("Иван", "д", "м") == "Ивану"
    assert decline("Мария", "т", "ж") == "Марией"
    assert decline("Саша", "т", "ж") == "Сашей"
    assert decline("Bob", "р", "м") == "Bob"


def test_rp_template_forms():
    text = "{обнял/обняла} {b:в}"
    assert render(text, gender="ж", target="Мария") == "обняла Марию"
    assert render(text, gender="м", target="Иван") == "обнял Ивана"


def test_documented_access_keys_exist():
    keys = {command.key for command in build_registry().commands}
    wanted = {
        "актив",
        "показать ник",
        "показать свой ник",
        "вызвать звание",
        "вызвать описание",
        "установка бонусов",
        "вызов участников кружка",
        "отн/-отн",
    }
    assert not wanted - keys
