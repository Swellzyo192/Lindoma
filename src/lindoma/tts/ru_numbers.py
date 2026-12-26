"""Small, offline Russian number frontend for speech, not a general inflector.

Work on bounded, already cleaned text. Preserve every decimal digit of codes,
choose a literal reading for ambiguous formats, never guess a noun's case.
"""

import re
import unicodedata
from datetime import date

_ONES = ["ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"]
_TEENS = [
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
]
_TENS = (
    "",
    "",
    *[
        "двадцать",
        "тридцать",
        "сорок",
        "пятьдесят",
        "шестьдесят",
        "семьдесят",
        "восемьдесят",
        "девяносто",
    ],
)
_HUNDREDS = (
    "",
    *[
        "сто",
        "двести",
        "триста",
        "четыреста",
        "пятьсот",
        "шестьсот",
        "семьсот",
        "восемьсот",
        "девятьсот",
    ],
)
_SCALES = (
    None,
    ("тысяча", "тысячи", "тысяч"),
    ("миллион", "миллиона", "миллионов"),
    ("миллиард", "миллиарда", "миллиардов"),
)
_ORD = dict(
    zip(
        [*_ONES[1:], *_TEENS, *_TENS[2:], *_HUNDREDS[1:]],
        [
            "перв",
            "втор",
            "треть",
            "четвёрт",
            "пят",
            "шест",
            "седьм",
            "восьм",
            "девят",
            "десят",
            "одиннадцат",
            "двенадцат",
            "тринадцат",
            "четырнадцат",
            "пятнадцат",
            "шестнадцат",
            "семнадцат",
            "восемнадцат",
            "девятнадцат",
            "двадцат",
            "тридцат",
            "сороков",
            "пятидесят",
            "шестидесят",
            "семидесят",
            "восьмидесят",
            "девяност",
            "сот",
            "двухсот",
            "трёхсот",
            "четырёхсот",
            "пятисот",
            "шестисот",
            "семисот",
            "восьмисот",
            "девятисот",
        ],
        strict=True,
    )
)
_MONTH = [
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
]
# Greedy runs keep dotted versions, IPv4, times and slash-separated identifiers
# together so a prefix is not accidentally pronounced as a decimal fraction.
_TOKEN = re.compile(
    r"(?P<label>№\s*)?(?P<sign>(?<![\w])[-+−])?"
    r"(?P<n>(?:[1-9]\d{0,2}(?: \d{3}(?!\d))+|\d+)(?:[.,:/\-–−]\d+)*)(?P<pct>\s*%)?"
)
_SEPS = {
    ".": "точка",
    ",": "запятая",
    ":": "двоеточие",
    "/": "дробь",
    "-": "тире",
    "–": "тире",
    "−": "минус",
}


def _form(n, forms):
    return forms[2 if 11 <= n % 100 <= 14 else 0 if n % 10 == 1 else 1 if 2 <= n % 10 <= 4 else 2]


def _integer(digits, female=False):
    if len(digits) > 12 or (len(digits) > 1 and digits[0] == "0"):
        return " ".join(_ONES[int(d)] for d in digits)
    n = int(digits)
    if not n:
        return _ONES[0]
    groups = []
    level = 0
    while n:
        n, g = divmod(n, 1000)
        if g:
            words = [_HUNDREDS[g // 100]]
            rest = g % 100
            if 10 <= rest < 20:
                words.append(_TEENS[rest - 10])
            else:
                words.append(_TENS[rest // 10])
                u = rest % 10
                if u:
                    words.append(
                        ("одна", "две")[u - 1]
                        if u <= 2 and (level == 1 or (female and not level))
                        else _ONES[u]
                    )
            if level:
                words.append(_form(g, _SCALES[level]))
            groups.append(" ".join(filter(None, words)))
        level += 1
    return " ".join(reversed(groups))


def _ordinal(n, *, genitive=False):
    if n in (1000, 2000):
        return "тысячного" if n == 1000 else "двухтысячного"
    words = _integer(str(n)).split()
    if words[-1] == "три":
        words[-1] = "третьего" if genitive else "третье"
    else:
        words[-1] = _ORD[words[-1]] + ("ого" if genitive else "ое")
    return " ".join(words)


def _date(s):
    if re.fullmatch(r"[0-9]{1,2}\.[0-9]{1,2}\.[0-9]{4}", s):
        d, m, y = map(int, s.split("."))
    elif re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", s):
        y, m, d = map(int, s.split("-"))
    else:
        return None
    if not 1000 <= y <= 2999:
        return None
    try:
        date(y, m, d)
    except ValueError:
        return None
    return f"{_ordinal(d)} {_MONTH[m - 1]} {_ordinal(y, genitive=True)} года"


def _value(s):
    if s.isdecimal():
        return _integer(s), False
    calendar = _date(s)
    if calendar:
        return calendar, False
    parts = re.split(r"([^0-9])", s)
    if len(parts) == 3:
        a, sep, b = parts
        if sep in (".", ",") and len(b) <= 3 and not (len(a) > 1 and a[0] == "0") and len(a) <= 12:
            fraction = int(b)
            denom = ("десят", "сот", "тысячн")[len(b) - 1]
            return " ".join(
                (
                    _integer(a, female=True),
                    _form(int(a), ("целая", "целых", "целых")),
                    _integer(str(fraction), female=True),
                    _form(fraction, (denom + "ая", denom + "ых", denom + "ых")),
                )
            ), True
        if sep == ":" and len(a) <= 2 and len(b) == 2 and int(a) < 24 and int(b) < 60:
            return f"{_integer(a)} {_integer(b)}", False
    return " ".join(
        _integer(part) if i % 2 == 0 else _SEPS[part] for i, part in enumerate(parts)
    ), False


def expand_ru_numbers(text, *, max_length):
    """Raise ValueError instead of truncating or synthesizing a partial number."""
    if len(text) > max_length or max_length > 4096:
        raise ValueError("input_length")
    result = []
    total = end = 0
    for m in _TOKEN.finditer(text):
        n = "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in m["n"] if c != " ")
        word, fractional = _value(n)
        if m["label"]:
            word = "номер " + word
        if m["sign"]:
            word = ("плюс " if m["sign"] == "+" else "минус ") + word
        if m["pct"]:
            unit = (
                _form(int(n[-2:]), ("процент", "процента", "процентов"))
                if n.isdecimal()
                else "процента"
                if fractional
                else "процентов"
            )
            word += " " + unit
        prefix = text[end : m.start()]
        if m.start() and text[m.start() - 1].isalnum():
            prefix += " "
        if m.end() < len(text) and text[m.end()].isalnum():
            word += " "
        total += len(prefix) + len(word)
        if total > max_length:
            raise ValueError("input_length")
        result.extend((prefix, word))
        end = m.end()
    if total + len(text) - end > max_length:
        raise ValueError("input_length")
    result.append(text[end:])
    return "".join(result)
