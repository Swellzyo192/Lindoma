"""Opt-in masking checks use invented marker terms, never a real chat."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from lindoma.core.message_filters import (
    FilterSettings,
    FilterSettingsError,
    MessageFilter,
    load_filter_settings,
    save_filter_settings,
)

if TYPE_CHECKING:
    from pathlib import Path

    from lindoma.core.message_queue import QueueItem


@pytest.mark.parametrize(
    "marker", ["м.а.я.к", "М.A.Я.К", "мaяк", "М.а\u200b.я\u0301.К", "м.+а.я.к"]
)
def test_selected_term_is_recognized_and_the_original_span_replaced(marker: str) -> None:
    settings = FilterSettings(swear_words=["маяк"], match_disguised_words=True)
    text = f"е\u0308лка ({marker}), e\u0301!"
    assert MessageFilter(settings).check("viewer", text).reason_code == "blocked_word"
    settings.swear_mode = "replace"
    settings.swear_replacement = r"\1 скрыто"
    assert MessageFilter(settings).check_content(text).text == "е\u0308лка (\\1 скрыто), e\u0301!"


@pytest.mark.parametrize("text", ["м.а.я.к", "мaяк"])
def test_the_opt_in_does_not_change_existing_rules(text: str) -> None:
    assert MessageFilter(FilterSettings(swear_words=["маяк"])).check_content(text).text == text


@pytest.mark.parametrize(
    "text",
    [
        "м.а.я.к.e",
        "дом.м.а.я.к.нет",
        "м.а.я.ка",
        "м.аяк",
        "тест.ма",
        "ASCII МАY",
        "м а я к",
        "mаy",
        "МАЯ",
        "maяк_test",
        "маяk2",
        "с++",
    ],
)
def test_no_unrelated_word_expansion(text: str) -> None:
    settings = FilterSettings(swear_words=["маяк"], match_disguised_words=True)
    assert MessageFilter(settings).check_content(text).text == text


@pytest.mark.parametrize(("term", "marker"), [("кот", "кoт"), ("cat", "cаt")])
def test_short_mixed_word_requires_opt_in_and_whole_token(term: str, marker: str) -> None:
    settings = FilterSettings(swear_words=[term])
    for control in (marker, f"{marker}:", f"'{marker}'."):
        assert MessageFilter(settings).check_content(control).text == control
    settings.match_disguised_words = True
    for control in (
        f"{marker}x",
        f"x{marker}",
        f"word:{marker}",
        f"{marker}'s",
        f"@{marker}",
        f"{marker}_2",
        ".".join(term),
        "mix ТТS",
    ):
        assert MessageFilter(settings).check_content(control).text == control


def test_masked_replacement_must_not_introduce_a_link() -> None:
    settings = FilterSettings(
        swear_words=["кот"],
        swear_mode="replace",
        swear_replacement="test@example.com",
        match_disguised_words=True,
    )
    assert MessageFilter(settings).check_content("кoт").reason_code == "replacement_invalid"


def test_manual_yo_in_masked_words_stays_distinct() -> None:
    settings = FilterSettings(swear_words=["мёдок"], match_disguised_words=True)
    assert MessageFilter(settings).check_content("м.е.д.о.к").text == "м.е.д.о.к"
    assert MessageFilter(settings).check_content("м.е\u0308.д.о.к").reason_code == "blocked_word"


def test_masked_replacement_cannot_recreate_the_marked_term() -> None:
    settings = FilterSettings(
        swear_words=["маяк"],
        match_disguised_words=True,
        swear_mode="replace",
        swear_replacement="мaяк",
    )
    assert MessageFilter(settings).check_content("м.а.я.к").reason_code == "replacement_invalid"


def test_option_is_persisted_and_replacement_is_validated(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    settings = FilterSettings(swear_words=["маяк"], match_disguised_words=True)
    save_filter_settings(settings, path)
    assert load_filter_settings(path).match_disguised_words is True
    settings.swear_mode = "replace"
    settings.swear_replacement = "мaяк"
    with pytest.raises(FilterSettingsError):
        save_filter_settings(settings, path)
    assert load_filter_settings(path).swear_mode == "skip"


@pytest.mark.parametrize("marker", ["mаrker", "m.a.r.k.e.r"])
def test_english_word_is_recognized_without_converting_ordinary_text(marker: str) -> None:
    settings = FilterSettings(swear_words=["marker"], match_disguised_words=True)
    assert MessageFilter(settings).check_content(marker).reason_code == "blocked_word"
    assert MessageFilter(settings).check_content("маркер a test").text == "маркер a test"


def test_link_policy_still_governs_the_masked_url() -> None:
    settings = FilterSettings(swear_words=["маяк"], match_disguised_words=True, link_mode="replace")
    text = "https://m.а.я.к.invalid/example"
    assert MessageFilter(settings).check_content(text).text == "ссылка"


def test_unreadable_option_is_not_silently_disabled(tmp_path: Path) -> None:
    from lindoma.core.settings_store import SettingsFormatError

    path = tmp_path / "settings.json"
    path.write_text('{"filters":{"match_disguised_words":"true"}}', encoding="utf-8")
    with pytest.raises(SettingsFormatError):
        load_filter_settings(path)


def test_input_bound_and_large_dictionary() -> None:
    from lindoma.core.message_filters import MAX_SWEAR_WORDS

    words = ["маяк", *(f"marker{number}" for number in range(MAX_SWEAR_WORDS - 1))]
    filt = MessageFilter(FilterSettings(swear_words=words, match_disguised_words=True))
    normal = ("m.a.y.a " * 600)[:4096]
    assert filt.check_content(normal).text == normal
    assert filt.check_content(normal + "x").reason_code == "input_length"


@pytest.mark.parametrize("mode", ["skip", "replace"])
@pytest.mark.parametrize(("term", "marker"), [("маяк", "м.а.я.к"), ("кот", "кoт"), ("cat", "cаt")])
@pytest.mark.parametrize("punctuation", ["{}", "{}:", "'{}'."])
def test_live_handler_uses_masked_filter_within_limit(
    mode: str, term: str, marker: str, punctuation: str
) -> None:
    import asyncio
    from datetime import UTC, datetime

    from lindoma.chat.listeners import ChatMessage
    from lindoma.core.runtime import SimpleModeController

    settings = FilterSettings(
        swear_words=[term],
        match_disguised_words=True,
        swear_mode=mode,
        swear_replacement="скрыто",
        stream_text_limit=100,
        cooldown_seconds=0.0,
    )
    controller = SimpleModeController(filter_settings=settings)
    queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
    callback = controller._make_handler(queue)
    callback(
        ChatMessage(
            user="viewer",
            message=f"до {punctuation.format(marker)} после",
            timestamp=datetime.now(UTC),
            platform="twitch",
        )
    )
    if mode == "replace":
        item = queue.get_nowait()
        assert item is not None
        assert item[1] == f"до {punctuation.format('скрыто')} после"
    assert queue.empty()


def test_only_active_platform_preset_matches_disguises(monkeypatch: pytest.MonkeyPatch) -> None:
    from lindoma.core import message_filters
    from lindoma.core.filter_presets import FilterPreset

    synthetic = FilterPreset("twitch_profanity", "twitch", "Marker", "Marker", ("мёдок",))
    monkeypatch.setattr(message_filters, "PRESETS", (synthetic,))
    settings = FilterSettings(match_disguised_words=True)
    assert MessageFilter(settings, platform="twitch").check_content("м.е.д.о.к").action == "keep"
    settings.preset_ids = [synthetic.id]
    assert (
        MessageFilter(settings, platform="twitch").check_content("м.е.д.о.к").reason_code
        == "blocked_preset"
    )
    assert MessageFilter(settings, platform="youtube").check_content("м.е.д.о.к").action == "keep"


def test_exact_and_disguised_occurrences_both_use_the_custom_phrase() -> None:
    settings = FilterSettings(
        swear_words=["маяк"],
        match_disguised_words=True,
        swear_mode="replace",
        swear_replacement="скрыто",
    )
    assert MessageFilter(settings).check_content("маяк и м.a.я.к").text == "скрыто и скрыто"


def test_neighbours_and_replacement_cannot_create_another_blocked_phrase() -> None:
    settings = FilterSettings(
        swear_words=["маяк", "до скрыто"],
        match_disguised_words=True,
        swear_mode="replace",
        swear_replacement="скрыто",
    )
    decision = MessageFilter(settings).check_content("до м.а.я.к")
    assert decision.reason_code == "replacement_invalid"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("+А+е +Ё", "Ае Ё"),
        ("C++ ++а", "C++ +а"),
        ("м.+А.я\u0301.к", "м.А.я.к"),
        ("+A+a +б", "+A+a +б"),
        ("+\u200bе\u0308", "ё"),
        ("плюс+", "плюс+"),
    ],
)
def test_stress_processing_removes_only_plus_before_cyrillic_vowels(
    raw: str, expected: str
) -> None:
    from lindoma.core.disguise_matching import _plain

    assert _plain(raw) == expected


@pytest.mark.parametrize("marker", ["маяк", "м.а.я.к"])
def test_replacement_checks_the_full_suffix_before_truncating(marker: str) -> None:
    settings = FilterSettings(
        swear_words=["маяк", "после скрыто"],
        match_disguised_words=True,
        swear_mode="replace",
        swear_replacement="скрыто",
    )
    tail = "x " * 600 + "после " + marker
    assert MessageFilter(settings).check_content(tail).reason_code == "replacement_invalid"


def test_entire_replacement_is_checked_again_at_the_output_boundary() -> None:
    settings = FilterSettings(
        swear_words=["маяк"],
        match_disguised_words=True,
        swear_mode="replace",
        swear_replacement="скрыто",
    )
    prefix = "скрыто " + "x " * 494 + " "
    assert len(prefix) == 996
    # Neither spelling is blocked in the complete token, but the cut makes a masked word.
    text = "маяк " + "x " * 494 + " " + "мaяkа"
    assert MessageFilter(settings).check_content(text).reason_code == "replacement_invalid"


def test_replacement_cannot_overflow_the_raw_matching_budget() -> None:
    settings = FilterSettings(
        swear_words=["маяк"],
        match_disguised_words=True,
        swear_mode="replace",
        swear_replacement="x" * 80,
    )
    assert (
        MessageFilter(settings).check_content("м.а.я.к " * 100).reason_code == "replacement_invalid"
    )
