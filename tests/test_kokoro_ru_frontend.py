"""Regression tests for the conservative Kokoro-RU IPA adaptation."""
from __future__ import annotations

import pytest

from lindoma.tts import kokoro_ru as ru


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ɭˈuk, stˈoɭ, mʌɭʌkˈo", "lˈuk, stˈol, mʌlʌkˈo"),
        ("t^s t^ʃʲ d^z d^ʒ", "ʦ ʧ ʣ ʤ"),
        ("jˈɵɭka", "jˈolka"),
        ("ɕ ɕː", "ɕː ɕː"),
        ("k v s ?", "k v s ?"),
        ("zˈamok zamˈok", "zˈamok zamˈok"),
    ],
)
def test_safe_maps_preserve_lexical_stress(raw: str, expected: str) -> None:
    assert ru.to_model_phonemes(raw) == expected
    assert ru.to_model_phonemes(expected) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ʌknˈo", "ɐknˈo"),
        ("ɡʌɭʌvˈɑ", "ɡəlɐvˈɑ"),
        ("ut^ʃʲˈit^sˌʌ", "uʧˈiʦə"),
        ("dʲˈeɭa", "dʲˈelə"),
        ("jʌvlʲˈatʲ", "jɪvlʲˈatʲ"),
        ("bˈorɕ", "bˈorɕː"),
        ("k v s ?", "k v s ?"),
    ],
)
def test_experimental_reduction_has_no_vowelless_crash(raw: str, expected: str) -> None:
    assert ru.to_model_phonemes(raw, reduce_vowels=True) == expected


@pytest.fixture
def actual_frontend():
    pytest.importorskip("phonemizer")
    pytest.importorskip("espeakng_loader")
    return ru._frontend()


@pytest.mark.parametrize(
    "text",
    [
        "К нам пришли гости.",
        "В Москве снег.",
        "С вами снова чат!",
        "Что ?",
        "Эй !",
        "лук, стол, молоко",
        "Съешь же ещё этих мягких французских булок, да выпей чаю! "
        "Цыплёнок учится (джаз)… Шестьдесят борщей, чувство, объезд; что-то: «ёлка»?",
    ],
)
def test_actual_espeak_maps_supported_phonemes(actual_frontend, text: str) -> None:
    from kokoro_onnx.config import DEFAULT_VOCAB
    raw = actual_frontend.phonemize([text.translate(ru._PUNCTUATION)], strip=True)[0]
    mapped = ru.to_model_phonemes(raw)
    assert mapped
    assert set(mapped) <= set(DEFAULT_VOCAB)
    assert "ɭ" not in mapped
    assert all(ru.chunks(mapped, DEFAULT_VOCAB))


def test_real_espeak_hard_l_and_manual_stress(actual_frontend) -> None:
    raw = actual_frontend.phonemize(["лук, стол, молоко"], strip=True)[0]
    assert raw.count("ɭ") == 3
    assert ru.to_model_phonemes(raw) == "lˈuk, stˈol, mʌlʌkˈo"
    for first, second in (("з+амок", "зам+ок"), ("м+ука", "мук+а")):
        a = ru.to_model_phonemes(ru.marked_ipa(first, actual_frontend))
        b = ru.to_model_phonemes(ru.marked_ipa(second, actual_frontend))
        assert a != b
        assert a.index("ˈ") < b.index("ˈ")
