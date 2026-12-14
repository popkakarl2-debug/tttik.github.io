"""Подстановка в текст ролевых команд: пол отправителя и падеж получателя."""

import re

from .names import decline

FORM = re.compile(r"\{([^{}/:]*)/([^{}/:]*)\}")
TARGET = re.compile(r"\{b(?::([вродт]))?\}")


def render(template: str, *, gender: str, target: str, wrap=lambda name: name) -> str:
    """Формы «{м/ж}» выбираются по полу, «{b:д}» склоняет имя получателя.

    wrap оформляет склонённое имя (например, превращает его в ссылку).
    """
    female = gender == "ж"

    def form(match: re.Match) -> str:
        male_form, female_form = match.groups()
        return female_form if female else male_form

    def person(match: re.Match) -> str:
        return wrap(decline(target, match.group(1) or "в"))

    text = FORM.sub(form, template)
    return TARGET.sub(person, text)
