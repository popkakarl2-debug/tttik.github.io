"""Грубое склонение русских имён для ролевых команд.

Падежи: в — винительный, р — родительный, д — дательный, т — творительный, и — именительный.
Имена не на кириллице и необычные окончания остаются без изменений.
"""

import re

CYRILLIC = re.compile(r"^[А-Яа-яЁё\-]+$")

# окончание -> (в, р, д, т) для замены окончания
FEMALE_A = {"в": "у", "р": "ы", "д": "е", "т": "ой"}
FEMALE_YA = {"в": "ю", "р": "и", "д": "е", "т": "ей"}
MALE_HARD = {"в": "а", "р": "а", "д": "у", "т": "ом"}
MALE_SOFT = {"в": "я", "р": "я", "д": "ю", "т": "ем"}
HISSING = "жчшщц"


def _ends(word: str, letters: str) -> bool:
    return word[-1].lower() in letters


def decline(name: str, case: str, gender: str = "м") -> str:
    word = (name or "").strip().split(" ")[0]
    if case == "и" or not word or not CYRILLIC.match(word):
        return word or name
    low = word.lower()
    if low.endswith("ия"):
        return word[:-1] + {"в": "ю", "р": "и", "д": "и", "т": "ей"}[case]
    if _ends(word, "а"):
        before = low[-2:-1]
        if before and before in HISSING:
            return word[:-1] + {"в": "у", "р": "и", "д": "е", "т": "ей"}[case]
        if before and before in "гкх":
            return word[:-1] + {"в": "у", "р": "и", "д": "е", "т": "ой"}[case]
        return word[:-1] + FEMALE_A[case]
    if _ends(word, "я"):
        return word[:-1] + FEMALE_YA[case]
    if gender == "ж":
        if _ends(word, "ь"):
            return word[:-1] + {"в": "ь", "р": "и", "д": "и", "т": "ью"}[case]
        return word
    if _ends(word, "й") or _ends(word, "ь"):
        return word[:-1] + MALE_SOFT[case]
    if _ends(word, "бвгджзклмнпрстфхцчшщ"):
        suffix = MALE_HARD[case]
        if case == "т" and low[-1] in HISSING:
            suffix = "ем"
        return word + suffix
    return word
