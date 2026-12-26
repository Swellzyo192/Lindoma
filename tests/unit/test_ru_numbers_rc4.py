"""Russian number spelling: the exact words a listener hears."""

from __future__ import annotations

import time

import pytest

from lindoma.tts.ru_numbers import ExpandedLengthError, expand_ru_numbers


def spoken(text: str) -> str:
    return expand_ru_numbers(text, max_length=1000)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0", "ноль"),
        ("42", "сорок два"),
        ("1000 рублей", "тысяча рублей"),
        ("1 000 002", "один миллион два"),
        ("1001000", "один миллион одна тысяча"),
        ("2000", "две тысячи"),
        ("11000", "одиннадцать тысяч"),
        ("100000000000", "сто миллиардов"),
        ("1234567890123", "один два три четыре пять шесть семь восемь девять ноль один два три"),
        ("0123456789012", "ноль один два три четыре пять шесть семь восемь девять ноль один два"),
        ("№007", "номер ноль ноль семь"),
        ("−5 и +3", "минус пять и плюс три"),
        ("１２ и ٣", "двенадцать и три"),
        ("уже сорок два", "уже сорок два"),
    ],
)
def test_integers(text: str, expected: str) -> None:
    assert spoken(text) == expected
    assert spoken(expected) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2 минуты", "две минуты"),
        ("1 минуту", "одну минуту"),
        ("21 секунда", "двадцать одна секунда"),
        ("12 минут", "двенадцать минут"),
        ("2 рубля", "два рубля"),
        ("2 или 3", "два или три"),
        ("1 сообщение", "одно сообщение"),
        ("в 2 ночи", "в два ночи"),
    ],
)
def test_gender_follows_a_known_noun(text: str, expected: str) -> None:
    assert spoken(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("20%!", "двадцать процентов!"),
        ("21 %", "двадцать один процент"),
        ("111%", "сто одиннадцать процентов"),
        ("2-3%", "два-три процента"),
        ("−2,5%", "минус две целых пять десятых процента"),
        ("0,001", "ноль целых одна тысячная"),
        ("21.21", "двадцать одна целая двадцать одна сотая"),
        ("3.1415", "три точка один четыре один пять"),
        ("10,20,30", "десять, двадцать, тридцать"),
    ],
)
def test_fractions_and_percents(text: str, expected: str) -> None:
    assert spoken(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("23.12.2026", "двадцать третье декабря две тысячи двадцать шестого года"),
        ("2024-02-29", "двадцать девятое февраля две тысячи двадцать четвёртого года"),
        ("31.02.2024", "тридцать один точка ноль два точка две тысячи двадцать четыре"),
        ("9 мая", "девятое мая"),
        ("стрим 9 мая", "стрим девятого мая"),
        ("до 9 мая", "до девятого мая"),
        ("к 3 мая", "к третьему мая"),
        ("на 3 мая", "на третье мая"),
        ("5 мая 2024 года", "пятое мая две тысячи двадцать четвёртого года"),
        ("в 2024 году", "в две тысячи двадцать четвёртом году"),
        ("к 1990 году", "к тысяча девятьсот девяностому году"),
        ("2000 год", "двухтысячный год"),
        ("перед 2023 годом", "перед две тысячи двадцать третьим годом"),
        ("2024 рубля", "две тысячи двадцать четыре рубля"),
    ],
)
def test_dates_and_years(text: str, expected: str) -> None:
    assert spoken(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1-й", "первый"),
        ("2й раз", "второй раз"),
        ("3-я", "третья"),
        ("3-го", "третьего"),
        ("40-й", "сороковой"),
        ("90-е", "девяностые"),
        ("20-е место", "двадцатое место"),
        ("1990-х", "тысяча девятьсот девяностых"),
        ("2-х", "двух"),
        ("25-ти", "двадцати пяти"),
        ("1000000-й", "один миллион-й"),
        ("5м", "пять м"),
        ("5-ка", "пять-ка"),
    ],
)
def test_ordinal_suffixes(text: str, expected: str) -> None:
    assert spoken(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12:05", "двенадцать ноль пять"),
        ("счёт 3:2", "счёт три два"),
        ("20:00-22:00", "двадцать ноль ноль - двадцать два ноль ноль"),
        ("0.5.2", "ноль точка пять точка два"),
        ("v2.0", "v два точка ноль"),
        ("10.0.0.1", "десять точка ноль точка ноль точка один"),
        ("1/2", "один дробь два"),
        ("5-10", "пять-десять"),
        ("1 500-2 000", "тысяча пятьсот - две тысячи"),
        ("5−3", "пять минус три"),
        ("5+5", "пять плюс пять"),
        ("18+", "восемнадцать плюс"),
        ("covid-19", "covid-девятнадцать"),
        ("C++20", "C++двадцать"),
        ("abc12xyz", "abc двенадцать xyz"),
    ],
)
def test_codes_and_ranges(text: str, expected: str) -> None:
    assert spoken(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("500$", "пятьсот долларов"),
        ("$21", "двадцать один доллар"),
        ("2,5$", "две целых пять десятых доллара"),
        ("100 €", "сто евро"),
        ("1₽", "один рубль"),
        ("500 руб за 2 руб.", "пятьсот рублей за два рубля."),
        ("закинул 1 500р!", "закинул тысяча пятьсот рублей!"),
        ("5 раз", "пять раз"),
        ("10к зрителей", "десять тысяч зрителей"),
        ("2кк", "два миллиона"),
        ("1.5к руб", "тысяча пятьсот рублей"),
        ("5-10К", "пять - десять тысяч"),
        ("3k mmr", "три тысячи mmr"),
        ("5км", "пять км"),
        ("4к видео", "четыре ка видео"),
        ("взял 2K монитор", "взял два ка монитор"),
        ("8к разрешение", "восемь ка разрешение"),
        ("10к видео", "десять тысяч видео"),
        ("4к зрителей", "четыре тысячи зрителей"),
    ],
)
def test_money_and_thousands(text: str, expected: str) -> None:
    assert spoken(text) == expected
    assert spoken(expected) == expected


PHONE = "девятьсот девяносто девять, сто двадцать три, сорок пять, ноль семь"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("+79991234507", f"плюс семь, {PHONE}"),
        ("+7 (999) 123-45-07", f"плюс семь, {PHONE}"),
        ("звони 8 999 123 45 07!", f"звони восемь, {PHONE}!"),
        ("+380501234567", "плюс три восемь ноль пять ноль один два три четыре пять шесть семь"),
        ("8 999 рублей", "восемь тысяч девятьсот девяносто девять рублей"),
    ],
)
def test_phone_numbers(text: str, expected: str) -> None:
    assert spoken(text) == expected


def test_length_bound_is_exact_and_never_truncates() -> None:
    assert expand_ru_numbers("42", max_length=9) == "сорок два"
    with pytest.raises(ExpandedLengthError):
        expand_ru_numbers("42", max_length=8)
    with pytest.raises(ExpandedLengthError):
        expand_ru_numbers("42 ab", max_length=11)


@pytest.mark.parametrize(
    "unit",
    ["7", "1 ", "1 000", "1 111 1", "1-", "a1", "12.12.2024 ", "№", "8 999 123 45 67 ", "9к", "$"],
)
def test_long_input_stays_linear(unit: str) -> None:
    text = (unit * 4096)[:4096]
    started = time.process_time()
    try:
        expand_ru_numbers(text, max_length=1000)
    except ExpandedLengthError:
        pass
    assert time.process_time() - started < 1.0


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("№00012-й", "номер ноль ноль ноль один два-й"),
        ("００１-й", "ноль ноль один-й"),
        ("007к", "ноль ноль семь к"),
        ("００７к", "ноль ноль семь к"),
        ("№007к", "номер ноль ноль семь к"),
        ("1234567890123456-й",
         "один два три четыре пять шесть семь восемь девять ноль один два три четыре пять шесть-й"),
        ("2026-01-1", "две тысячи двадцать шесть - ноль один - один"),
        ("2024-02-29", "двадцать девятое февраля две тысячи двадцать четвёртого года"),
        ("١٢к", "двенадцать тысяч"),
        ("5кг", "пять кг"),
        ("1,5кк", "один миллион пятьсот тысяч"),
    ],
)
def test_preserve_codes_and_exact_dates(text: str, expected: str) -> None:
    assert spoken(text) == expected
    assert spoken(expected) == expected


def test_reject_invalid_bounds_before_work() -> None:
    with pytest.raises(ValueError, match="input_length"):
        expand_ru_numbers("1" * 4097, max_length=1000)
    with pytest.raises(ValueError, match="input_length"):
        expand_ru_numbers("42", max_length=4097)
    with pytest.raises(ValueError, match="input_length"):
        expand_ru_numbers("42", max_length=True)
    with pytest.raises(ValueError, match="input_type"):
        expand_ru_numbers(None, max_length=1000)
    with pytest.raises(ExpandedLengthError, match="expanded_length"):
        expand_ru_numbers("0" * 500, max_length=1000)
