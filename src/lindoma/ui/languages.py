"""Russian language names for the voice filters."""

from __future__ import annotations

from typing import TYPE_CHECKING

from lindoma.voices.model import FIRST_LANGUAGES

if TYPE_CHECKING:
    from collections.abc import Iterable

NAMES = {
    "af": "Африкаанс",
    "am": "Амхарский",
    "ar": "Арабский",
    "az": "Азербайджанский",
    "bg": "Болгарский",
    "bn": "Бенгальский",
    "bs": "Боснийский",
    "ca": "Каталанский",
    "cs": "Чешский",
    "cy": "Валлийский",
    "da": "Датский",
    "de": "Немецкий",
    "el": "Греческий",
    "en": "Английский",
    "es": "Испанский",
    "et": "Эстонский",
    "eu": "Баскский",
    "fa": "Персидский",
    "fi": "Финский",
    "fil": "Филиппинский",
    "fr": "Французский",
    "ga": "Ирландский",
    "gl": "Галисийский",
    "gu": "Гуджарати",
    "he": "Иврит",
    "hi": "Хинди",
    "hr": "Хорватский",
    "hu": "Венгерский",
    "hy": "Армянский",
    "id": "Индонезийский",
    "is": "Исландский",
    "it": "Итальянский",
    "iu": "Инуктитут",
    "ja": "Японский",
    "jv": "Яванский",
    "ka": "Грузинский",
    "kk": "Казахский",
    "km": "Кхмерский",
    "kn": "Каннада",
    "ko": "Корейский",
    "lb": "Люксембургский",
    "lo": "Лаосский",
    "lt": "Литовский",
    "lv": "Латышский",
    "mk": "Македонский",
    "ml": "Малаялам",
    "mn": "Монгольский",
    "mr": "Маратхи",
    "ms": "Малайский",
    "mt": "Мальтийский",
    "my": "Бирманский",
    "nb": "Норвежский (букмол)",
    "ne": "Непальский",
    "nl": "Нидерландский",
    "no": "Норвежский",
    "pl": "Польский",
    "ps": "Пушту",
    "pt": "Португальский",
    "ro": "Румынский",
    "ru": "Русский",
    "si": "Сингальский",
    "sk": "Словацкий",
    "sl": "Словенский",
    "so": "Сомалийский",
    "sq": "Албанский",
    "sr": "Сербский",
    "su": "Сунданский",
    "sv": "Шведский",
    "sw": "Суахили",
    "ta": "Тамильский",
    "te": "Телугу",
    "th": "Тайский",
    "tr": "Турецкий",
    "uk": "Украинский",
    "ur": "Урду",
    "uz": "Узбекский",
    "vi": "Вьетнамский",
    "zh": "Китайский",
    "zu": "Зулу",
}


def language_label(code: str) -> str:
    """Return the Russian name, or the code of an unlisted language."""
    return NAMES.get(code, code)


def language_options(codes: Iterable[str]) -> list[tuple[str, str]]:
    """Return (name, code) pairs: Russian and English first, then by name."""
    options = [(language_label(code), code) for code in codes]
    options.sort()
    first = [option for code in FIRST_LANGUAGES for option in options if option[1] == code]
    return first + [option for option in options if option[1] not in FIRST_LANGUAGES]
