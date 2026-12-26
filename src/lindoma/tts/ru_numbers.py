"""Spell numbers in Russian text as words, offline.

Case and gender are chosen only where the neighbouring word settles them;
ambiguous formats keep a literal reading, and codes keep every digit.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

_ONES = ("ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять")
_TEENS = (
    "десять",
    "одиннадцать",
    "двенадцать",
    "тринадцать",
    "четырнадцать",
    "пятнадцать",
    "шестнадцать",
    "семнадцать",
    "восемнадцать",
    "девятнадцать",
)
_TENS = (
    "",
    "",
    "двадцать",
    "тридцать",
    "сорок",
    "пятьдесят",
    "шестьдесят",
    "семьдесят",
    "восемьдесят",
    "девяносто",
)
_HUNDREDS = (
    "",
    "сто",
    "двести",
    "триста",
    "четыреста",
    "пятьсот",
    "шестьсот",
    "семьсот",
    "восемьсот",
    "девятьсот",
)
_SCALES = (
    ("", "", ""),
    ("тысяча", "тысячи", "тысяч"),
    ("миллион", "миллиона", "миллионов"),
    ("миллиард", "миллиарда", "миллиардов"),
)
# The entry point for Silero passes 1000 (the model's text/frame policy).
# A direct frontend caller may request another bounded budget, but cannot
# run regex passes on an unbounded input or request arbitrarily long output.
MAX_INPUT_LENGTH = 4096
MAX_OUTPUT_LENGTH = 4096
_MAX_CARDINAL_DIGITS = 12
_MIN_PHONE_DIGITS = 10
_THOUSAND = 1000

_ORDINAL_STEMS = {
    "ноль": "нулев",
    "один": "перв",
    "два": "втор",
    "три": "трет",
    "четыре": "четвёрт",
    "семь": "седьм",
    "восемь": "восьм",
    "сорок": "сороков",
    "девяносто": "девяност",
    "сто": "сот",
    "двести": "двухсот",
    "триста": "трёхсот",
    "четыреста": "четырёхсот",
    "пятьсот": "пятисот",
    "шестьсот": "шестисот",
    "семьсот": "семисот",
    "восемьсот": "восьмисот",
    "девятьсот": "девятисот",
    "пятьдесят": "пятидесят",
    "шестьдесят": "шестидесят",
    "семьдесят": "семидесят",
    "восемьдесят": "восьмидесят",
}
_ROUND_ORDINALS = {1000: "тысячн", 2000: "двухтысячн"}
_STRESSED_ENDING = frozenset({"нулев", "втор", "шест", "седьм", "восьм", "сороков"})
_THIRD_ENDINGS = {
    "ый": "ий",
    "ая": "ья",
    "ую": "ью",
    "ое": "ье",
    "ым": "ьим",
    "ые": "ьи",
    "ых": "ьих",
    "ого": "ьего",
    "ому": "ьему",
    "ом": "ьем",
}
_GENITIVES = {
    "один": "одного",
    "два": "двух",
    "три": "трёх",
    "четыре": "четырёх",
    "восемь": "восьми",
    "сорок": "сорока",
    "пятьдесят": "пятидесяти",
    "шестьдесят": "шестидесяти",
    "семьдесят": "семидесяти",
    "восемьдесят": "восьмидесяти",
    "девяносто": "девяноста",
}
# "5-й", "3-я", "90-х": the written tail names the ending of the ordinal.
_ORDINAL_SUFFIXES = {
    "й": "ый",
    "ий": "ый",
    "ой": "ый",
    "я": "ая",
    "ю": "ую",
    "е": "ое",
    "х": "ых",
    "го": "ого",
    "му": "ому",
    "м": "ом",
}
_GENITIVE_SUFFIXES = ("ти", "ми")
# Without a hyphen "5м" and "2х" are metres and a factor, so short tails need one.
_GLUED_SUFFIXES = ("й", "ый", "ий", "ой", "ая", "ую", "ое", "ые", "ых", "го", "ого", "му", "ому")

_ROUBLES = ("рубль", "рубля", "рублей")
_UNITS = {
    "%": ("процент", "процента", "процентов"),
    "$": ("доллар", "доллара", "долларов"),
    "€": ("евро", "евро", "евро"),
    "₽": _ROUBLES,
    "руб": _ROUBLES,
    "р": _ROUBLES,
}

_MONTHS = (
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)
_DAYS = range(1, 32)
_YEARS = range(1000, 3000)
_YEAR_ENDINGS = {"год": "ый", "года": "ого", "году": "ом", "годом": "ым"}
_DATIVE_PREPOSITIONS = frozenset({"к", "ко"})
_NAMED_DAY = frozenset({"", "на", "по", "это", "сегодня", "завтра", "послезавтра", "вчера"})
_NEUTER_AFTER_ORDINAL = frozenset({"место", "число", *_MONTHS})

# Common chat nouns without the last letter, which gives the case of "1".
_FEMININE_STEMS = frozenset(
    {
        "минут",
        "секунд",
        "недел",
        "тысяч",
        "игр",
        "катк",
        "смерт",
        "жизн",
        "копейк",
        "гривн",
        "подписк",
        "песн",
        "карт",
        "ошибк",
        "попытк",
        "побед",
        "звезд",
        "звёзд",
        "монет",
        "книг",
        "сери",
        "штук",
        "девушк",
    }
)
_FEMININE_ONE = {"а": "одна", "я": "одна", "ь": "одна", "у": "одну", "ю": "одну"}
_NEUTER = frozenset({"очко", "место", "слово", "сообщение", "видео", "задание", "число"})

_GROUPED = r"[1-9]\d{0,2}(?: \d{3}(?!\d))+"
_SUFFIX = "|".join(["-[йяюехм]", "-ом", *(f"-?{tail}" for tail in (*_GLUED_SUFFIXES, "ти", "ми"))])
# One token takes the whole dotted, slashed or timed run, so a version or an
# address is never read as a decimal fraction plus a remainder.
_TOKEN = re.compile(
    r"(?P<label>№\s*)?(?P<currency>[$€₽]\s?)?(?P<sign>(?<![\w+\-−])[-+−])?"
    rf"(?P<number>(?:{_GROUPED}|\d+)(?:[-–]{_GROUPED}|[.,:/\-–−]\d+)*)"
    rf"(?:\s*(?P<unit>[%$€₽]|(?i:руб|р)\b)|(?P<suffix>(?i:{_SUFFIX}))(?!\w))?"
    r"(?P<plus>\+)?"
)
# "+7 999 123-45-67" and "89991234567".
_PHONE = re.compile(
    r"(?<![\w+.,:/-])(\+7|8)[ -]?\(?(\d{3})\)?[ -]?(\d{3})[ -]?(\d{2})[ -]?(\d{2})(?![\w-])"
)
_THOUSANDS = re.compile(r"(?<![\w.,:/])(\d+)(?:[.,](\d{1,3}))?([кk]{1,2})(?!\w)", re.IGNORECASE)
_SEPARATOR = re.compile(r"([.,:/−])")
_SPOKEN_SEPARATORS = {
    ".": " точка ",
    ",": " запятая ",
    ":": " ",
    "/": " дробь ",
    "−": " минус ",
}
_SIGNS = {"+": "плюс ", "-": "минус ", "−": "минус "}
# Before these words "4к" is a picture size, not four thousand.
_SCREEN_SIZES = frozenset({"2", "4", "5", "8"})
_SCREEN_WORDS = ("видео", "разрешени", "качеств", "монитор", "экран", "дисплей", "телевизор")
_FRACTIONS = ("десят", "сот", "тысячн")
_CONTEXT = 40
_PUNCTUATION = '.,!?;:()"«»'


class ExpandedLengthError(ValueError):
    """The spelled-out text would not fit; nothing is cut."""


def _plural(number: int, one: str, few: str, many: str) -> str:
    if number % 100 in range(11, 15):
        return many
    if number % 10 == 1:
        return one
    return few if number % 10 in range(2, 5) else many


def _spell_digits(digits: str) -> str:
    return " ".join(_ONES[int(digit)] for digit in digits)


def _below_thousand(number: int, one: str, two: str) -> list[str]:
    ones = ("", one, two, *_ONES[3:])
    tens, unit = divmod(number % 100, 10)
    words = [_HUNDREDS[number // 100]]
    words += [_TEENS[unit]] if tens == 1 else [_TENS[tens], ones[unit]]
    return [word for word in words if word]


def _cardinal(digits: str, one: str = "один", two: str = "два") -> str:
    """Spell an integer; leading zeros and very long codes are read digit by digit."""
    if len(digits) > _MAX_CARDINAL_DIGITS or (len(digits) > 1 and digits[0] == "0"):
        return _spell_digits(digits)
    rest = int(digits)
    if not rest:
        return _ONES[0]
    groups: list[str] = []
    for level, scale in enumerate(_SCALES):
        rest, group = divmod(rest, _THOUSAND)
        if not group:
            continue
        if level == 0:
            words = _below_thousand(group, one, two)
        elif level == 1:
            # "тысяча пятьсот", but "один миллион одна тысяча".
            lone = group == 1 and not rest
            words = [] if lone else _below_thousand(group, "одна", "две")
        else:
            words = _below_thousand(group, "один", "два")
        groups.append(" ".join([*words, _plural(group, *scale)]).strip())
    return " ".join(reversed(groups))


def _genitive(number: int) -> str:
    words = _cardinal(str(number)).split()
    return " ".join(_GENITIVES.get(word, word.removesuffix("ь") + "и") for word in words)


def _ordinal(number: int, ending: str) -> str | None:
    """Spell an ordinal; None for round thousands other than 1000 and 2000."""
    if number in _ROUND_ORDINALS:
        return _ROUND_ORDINALS[number] + ending
    if number and number % _THOUSAND == 0:
        return None
    *head, last = _cardinal(str(number)).split()
    stem = _ORDINAL_STEMS.get(last, last.removesuffix("ь"))
    if stem == "трет":
        ending = _THIRD_ENDINGS[ending]
    elif ending == "ый" and stem in _STRESSED_ENDING:
        ending = "ой"
    return " ".join([*head, stem + ending])


def _suffixed(number: int, suffix: str, following: str) -> str | None:
    """Read "5-й", "90-х", "10-ти"; None when the tail does not fit the number."""
    few = suffix == "х" and number % 10 in {2, 3, 4}  # "2-х" is "двух"
    if few or suffix in _GENITIVE_SUFFIXES:
        return _genitive(number) if number in range(1, 100) else None
    if suffix == "е" and number and number % 10 == 0 and following not in _NEUTER_AFTER_ORDINAL:
        return _ordinal(number, "ые")  # "90-е", "2000-е"
    return _ordinal(number, _ORDINAL_SUFFIXES.get(suffix, suffix))


def _day(day: int, previous: str) -> str | None:
    if previous in _DATIVE_PREPOSITIONS:
        return _ordinal(day, "ому")
    return _ordinal(day, "ое" if previous in _NAMED_DAY else "ого")


def _parse_date(number: str) -> date | None:
    """Accept DD.MM.YYYY and YYYY-MM-DD."""
    # Do not reinterpret a range/code, e.g. 2026-01-1 or 5-6-2027,
    # as a calendar date. Accept only the documented exact formats.
    if not (re.fullmatch(r"[0-9]{1,2}\.[0-9]{1,2}\.[0-9]{4}", number)
            or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", number)):
        return None
    try:
        day, month, year = number.split(".") if "." in number else reversed(number.split("-"))
        parsed = date(int(year), int(month), int(day))
    except ValueError:
        return None
    return parsed if parsed.year in _YEARS else None


def _calendar_part(value: int, previous: str, following: str) -> str | None:
    """Read a day before a month name or a year next to "год" or a month name."""
    if following in _MONTHS and value in _DAYS:
        return _day(value, previous)
    if value not in _YEARS:
        return None
    if following == "году" and previous in _DATIVE_PREPOSITIONS:
        return _ordinal(value, "ому")
    if following in _YEAR_ENDINGS:
        return _ordinal(value, _YEAR_ENDINGS[following])
    return _ordinal(value, "ого") if previous in _MONTHS else None


def _integer(digits: str, previous: str, following: str) -> str:
    # Long identifiers and leading-zero codes are not quantities. Do not
    # feed them through int(), infer a date, or introduce a gender suffix.
    if len(digits) > _MAX_CARDINAL_DIGITS or (len(digits) > 1 and digits.startswith("0")):
        return _spell_digits(digits)
    calendar = _calendar_part(int(digits), previous, following)
    if calendar:
        return calendar
    if following in _NEUTER:
        return _cardinal(digits, one="одно")
    if following[:-1] in _FEMININE_STEMS:
        return _cardinal(digits, one=_FEMININE_ONE.get(following[-1], "одной"), two="две")
    return _cardinal(digits)


def _decimal(number: str) -> str:
    whole, separator, fraction = _SEPARATOR.split(number)
    if len(fraction) > len(_FRACTIONS):
        return _cardinal(whole) + _SPOKEN_SEPARATORS[separator] + _spell_digits(fraction)
    unit = _FRACTIONS[len(fraction) - 1]
    value = int(fraction)
    return " ".join(
        [
            _cardinal(whole, "одна", "две"),
            _plural(int(whole), "целая", "целых", "целых"),
            _cardinal(str(value), "одна", "две"),
            _plural(value, unit + "ая", unit + "ых", unit + "ых"),
        ]
    )


def _is_decimal(number: str) -> bool:
    whole, _, fraction = number.replace(",", ".").partition(".")
    if not (whole.isdecimal() and fraction.isdecimal()):
        return False
    return len(whole) <= _MAX_CARDINAL_DIGITS and (len(whole) == 1 or whole[0] != "0")


def _literal(number: str) -> str:
    """Read every part and separator of a version, time, address, range or list."""
    parts = number.split(",")
    if number.count(",") > 1 and all(part.isdecimal() for part in parts):
        return ", ".join(_cardinal(part) for part in parts)
    ranges = [
        "".join(_SPOKEN_SEPARATORS.get(part) or _cardinal(part) for part in _SEPARATOR.split(run))
        for run in number.replace("–", "-").split("-")
    ]
    return (" - " if " " in "".join(ranges) else "-").join(ranges)


def _number(number: str, previous: str, following: str) -> str:
    if number.isdecimal():
        return _integer(number, previous, following)
    parsed = _parse_date(number)
    if parsed:
        year = "" if following == "года" else " года"
        month = _MONTHS[parsed.month - 1]
        return f"{_day(parsed.day, previous)} {month} {_ordinal(parsed.year, 'ого')}{year}"
    if _is_decimal(number):
        return _decimal(number)
    return _literal(number)


def _with_unit(number: str, unit: str) -> str:
    one, few, many = _UNITS[unit]
    if _is_decimal(number):
        return f"{_decimal(number)} {few}"
    last_digits = int(number[-2:]) if number[-2:].isdecimal() else int(number[-1])
    return f"{_number(number, '', '')} {_plural(last_digits, one, few, many)}"


def _write_thousands(match: re.Match[str]) -> str:
    """Turn "10к" into "10000" and "2.5кк" into "2500000", but keep "4к видео"."""
    whole, fraction, letters = match.groups(default="")
    # "007к" and very long sequences stay literal codes rather than being
    # multiplied and stripped of their leading zeros.
    if (len(whole) > _MAX_CARDINAL_DIGITS
            or (len(whole) > 1 and whole.startswith("0"))
            or match.string[: match.start()].rstrip().endswith("№")):
        return match[0]
    screen = _next_word(match.string, match.end()).startswith(_SCREEN_WORDS)
    if screen and match[0][:-1] in _SCREEN_SIZES:
        return f"{whole} ка"
    return str(int(whole + fraction.ljust(3 * len(letters), "0")))


def _speak_phone(match: re.Match[str]) -> str:
    if match.string[: match.start()].rstrip().endswith("№"):
        # Explicit identifier, not a phone number.
        return match[0]
    country, *groups = match.groups()
    code = "плюс семь" if country == "+7" else "восемь"
    return ", ".join([code, *map(_cardinal, groups)])


def _previous_word(text: str, start: int) -> str:
    words = text[max(0, start - _CONTEXT) : start].split()
    return words[-1].strip(_PUNCTUATION).lower() if words else ""


def _next_word(text: str, end: int) -> str:
    if not text[end : end + 1].isspace():
        return ""
    words = text[end : end + _CONTEXT].split()
    return words[0].rstrip(_PUNCTUATION).lower() if words else ""


def _speak(match: re.Match[str], text: str) -> str:
    number = "".join(
        str(unicodedata.decimal(char)) if char.isdecimal() else char
        for char in match["number"].replace(" ", "")
    )
    previous, following = _previous_word(text, match.start()), _next_word(text, match.end())
    suffix = match["suffix"] or ""
    unit = match["unit"] or (match["currency"] or "").strip()
    if unit:
        spoken = _with_unit(number, unit.lower())
    elif suffix and number.isdecimal():
        tail = suffix.lower().removeprefix("-")
        if (len(number) > _MAX_CARDINAL_DIGITS
                or (len(number) > 1 and number.startswith("0"))):
            spoken = _spell_digits(number) + suffix
        else:
            spoken = _suffixed(int(number), tail, following) or _cardinal(number) + suffix
    elif match["sign"] == "+" and number.isdecimal() and len(number) >= _MIN_PHONE_DIGITS:
        spoken = _spell_digits(number)
    elif text[: match.start()][-1:].isalpha() and not number.isdecimal():
        spoken = _literal(number) + suffix  # "v2.0" is a version, "2.0" is a fraction
    else:
        spoken = _number(number, previous, following) + suffix
    label = "номер " if match["label"] else ""
    # A bare "+" would reach Silero as a stress mark.
    return label + _SIGNS.get(match["sign"], "") + spoken + (" плюс" if match["plus"] else "")


def _pieces(text: str) -> Iterator[str]:
    end = 0
    for match in _TOKEN.finditer(text):
        yield text[end : match.start()]
        if match.start() and text[match.start() - 1].isalnum():
            yield " "
        yield _speak(match, text)
        end = match.end()
        if text[end : end + 1].isalnum():
            yield " "
    yield text[end:]


def expand_ru_numbers(text: object, *, max_length: int) -> str:
    """Return ``text`` with numbers as words; ExpandedLengthError past ``max_length``."""
    if not isinstance(text, str):
        raise ValueError("input_type")
    if type(max_length) is not int or not 1 <= max_length <= MAX_OUTPUT_LENGTH:
        raise ValueError("input_length")
    if len(text) > MAX_INPUT_LENGTH:
        raise ValueError("input_length")
    result: list[str] = []
    total = 0
    # Canonicalize Unicode decimal digits once, including before the two
    # special-case substitutions, so leading zeros in any script survive.
    text = "".join(str(unicodedata.decimal(char)) if char.isdecimal() else char for char in text)
    text = _THOUSANDS.sub(_write_thousands, _PHONE.sub(_speak_phone, text))
    for piece in _pieces(text):
        total += len(piece)
        if total > max_length:
            raise ExpandedLengthError("expanded_length")
        result.append(piece)
    return "".join(result)
