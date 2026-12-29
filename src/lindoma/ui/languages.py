"""Language names for the voice filters."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PyQt6.QtCore import QLocale

from lindoma.ui.i18n import language
from lindoma.voices.model import language_rank

if TYPE_CHECKING:
    from collections.abc import Iterable

NAMES = {
    "af": "Африкаанс",
    "am": "Амхарский",
    "ar": "Арабский",
    "az": "Азербайджанский",
    "ba": "Башкирский",
    "be": "Белорусский",
    "bg": "Болгарский",
    "bn": "Бенгальский",
    "bs": "Боснийский",
    "ca": "Каталанский",
    "cs": "Чешский",
    "cv": "Чувашский",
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
    "kbd": "Кабардино-черкесский",
    "kjh": "Хакасский",
    "km": "Кхмерский",
    "kn": "Каннада",
    "ko": "Корейский",
    "ky": "Киргизский",
    "lb": "Люксембургский",
    "lo": "Лаосский",
    "lt": "Литовский",
    "lv": "Латышский",
    "mdf": "Мокшанский",
    "mk": "Македонский",
    "ml": "Малаялам",
    "mn": "Монгольский",
    "mr": "Маратхи",
    "ms": "Малайский",
    "mt": "Мальтийский",
    "my": "Бирманский",
    "myv": "Эрзянский",
    "nb": "Норвежский (букмол)",
    "ne": "Непальский",
    "nl": "Нидерландский",
    "no": "Норвежский",
    "pl": "Польский",
    "ps": "Пушту",
    "pt": "Португальский",
    "ro": "Румынский",
    "ru": "Русский",
    "sah": "Якутский",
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
    "tg": "Таджикский",
    "th": "Тайский",
    "tr": "Турецкий",
    "tt": "Татарский",
    "udm": "Удмуртский",
    "uk": "Украинский",
    "ur": "Урду",
    "uz": "Узбекский",
    "vi": "Вьетнамский",
    "xal": "Калмыцкий",
    "zh": "Китайский",
    "zu": "Зулу",
}


_ENGLISH_FALLBACKS = {"kbd": "Kabardian", "kjh": "Khakas", "udm": "Udmurt", "xal": "Kalmyk"}


def language_code(tag: str) -> str:
    """Reduce "ru-RU" or "ru_RU" to "ru"."""
    return tag.strip().lower().replace("_", "-").split("-")[0]


def language_label(code: str) -> str:
    """Return the name in the interface language, or the code of an unlisted language."""
    if language() == "ru" or code not in NAMES:
        return NAMES.get(code, code)
    qt_language = QLocale.codeToLanguage(code)
    if qt_language == QLocale.Language.AnyLanguage:
        return _ENGLISH_FALLBACKS.get(code, code)
    return QLocale.languageToString(qt_language)


def language_options(codes: Iterable[str]) -> list[tuple[str, str]]:
    """Return (name, code) pairs: Russian and English first, then by name."""
    options = [(language_label(code), code) for code in codes]
    return sorted(options, key=lambda option: (language_rank(option[1]), option[0]))
