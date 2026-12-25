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


def test_length_bound_is_exact_and_never_truncates() -> None:
    assert expand_ru_numbers("42", max_length=9) == "сорок два"
    with pytest.raises(ExpandedLengthError):
        expand_ru_numbers("42", max_length=8)
    with pytest.raises(ExpandedLengthError):
        expand_ru_numbers("42 ab", max_length=11)


@pytest.mark.parametrize("unit", ["7", "1 ", "1 000", "1 111 1", "1-", "a1", "12.12.2024 ", "№"])
def test_long_input_stays_linear(unit: str) -> None:
    text = (unit * 4096)[:4096]
    started = time.process_time()
    expand_ru_numbers(text, max_length=100_000)
    assert time.process_time() - started < 0.5
