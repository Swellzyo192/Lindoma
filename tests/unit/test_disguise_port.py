from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from stream_session import Session, wait_for

from lindoma.core.message_filters import (
    FilterSettings,
    MessageFilter,
    load_filter_settings,
    save_filter_settings,
)
from lindoma.core.settings_store import SettingsFormatError

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("rule", "marker", "extended", "strict"),
    [
        ("кот", "кoт", False, False),
        ("cat", "cаt", False, False),
        ("вор", "Bор", True, True),
        ("маяк", "м.а.я.к", False, False),
        ("маяк", "м.+а.я.к", False, False),
        ("маяк", "мaяк", False, False),
        ("COPE", "CОРE", False, False),
        ("маяк", "м а я к", True, False),
        ("marker", "m4rker", True, False),
        ("marker", "mar-ker", True, False),
        ("marker", "mar_ker", True, False),
        ("marker", "mar*ker", True, False),
        ("coffee", "cofffeee", True, False),
        ("test", "te$t", True, False),
        ("маяк", "м а\u200b я\u0301 к", True, False),
        ("COPE", "СОРЕ", True, True),
        ("тест", "t e c t", True, True),
        ("мёдок", "м.е\u0308.д.о.к", False, False),
    ],
)
def test_word_masks_are_opt_in(rule: str, marker: str, *, extended: bool, strict: bool) -> None:
    text = f"до ({marker}), после!"
    settings = FilterSettings(
        swear_words=[rule],
        match_disguised_words=True,
        match_extended_disguises=extended,
        match_whole_script_disguises=strict,
    )
    assert (
        MessageFilter(replace(settings, match_disguised_words=False)).check_content(text).text
        == text
    )
    assert MessageFilter(settings).check_content(text).reason_code == "blocked_word"
    replaced = replace(settings, swear_mode="replace", swear_replacement="скрыто")
    assert MessageFilter(replaced).check_content(text).text == "до (скрыто), после!"


@pytest.mark.parametrize(
    "text",
    [
        "m a r k e r x",
        "mar.ker",
        "m4rker_extra",
        "@mаrker",
        "СОРЕ",
        "maarker",
        "ordinary mixed привет",
    ],
)
def test_conservative_boundaries(text: str) -> None:
    checker = MessageFilter(
        FilterSettings(
            swear_words=["marker", "COPE"],
            match_disguised_words=True,
            match_extended_disguises=True,
        )
    )
    assert checker.check_content(text).text == text


def test_mask_replacement_retains_unrelated_text() -> None:
    settings = FilterSettings(
        swear_words=["маяк"],
        match_disguised_words=True,
        swear_mode="replace",
        swear_replacement="скрыто",
    )
    assert (
        MessageFilter(settings).check_content("е\u0308лка (мaяк), e\u0301!").text
        == "е\u0308лка (скрыто), e\u0301!"
    )


def test_bad_replacement_and_bounds() -> None:
    settings = FilterSettings(
        swear_words=["маяк"],
        match_disguised_words=True,
        swear_mode="replace",
        swear_replacement="мaяк",
    )
    assert MessageFilter(settings).check_content("м.а.я.к").reason_code == "replacement_invalid"
    assert MessageFilter(settings).check_content("a" * 4097).reason_code == "input_length"


def test_modes_persist_and_corrupt_rules_fail(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    settings = FilterSettings(
        match_disguised_words=True, match_extended_disguises=True, match_whole_script_disguises=True
    )
    save_filter_settings(settings, path)
    assert load_filter_settings(path) == settings
    path.write_text('{"filters":{"match_disguised_words":"true"}}', encoding="utf-8")
    with pytest.raises(SettingsFormatError):
        load_filter_settings(path)


def test_short_terms_do_not_gain_the_experimental_masks() -> None:
    settings = FilterSettings(
        swear_words=["кот", "cat", "вор"],
        match_disguised_words=True,
        match_extended_disguises=True,
        match_whole_script_disguises=True,
    )
    text = "к.o.т, к o т, к_o_т, кoooт, c4t, bор, xкoт, @кoт!"
    assert MessageFilter(settings).check_content(text).text == text


@pytest.mark.parametrize("mode", ["skip", "replace"])
def test_short_mixed_words_never_reach_stream_synthesis(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    settings = FilterSettings(
        swear_words=["кот", "cat"],
        match_disguised_words=True,
        swear_mode=mode,
        swear_replacement="скрыто",
        cooldown_seconds=0.0,
    )
    with Session(monkeypatch, settings=settings) as session:
        session.push("кoт", "cаt", "чистый текст")
        assert wait_for(lambda: "чистый текст" in session.speakers.finished)
    expected = ["скрыто", "скрыто"] if mode == "replace" else []
    assert session.engine.spoken == [*expected, "чистый текст"]


def test_replacement_for_a_short_mask_cannot_introduce_a_link() -> None:
    settings = FilterSettings(
        swear_words=["кот"],
        match_disguised_words=True,
        swear_mode="replace",
        swear_replacement="test@example.com",
    )
    assert MessageFilter(settings).check_content("кoт").reason_code == "replacement_invalid"


@pytest.mark.parametrize(
    ("text", "redacted"),
    [
        ("кoт: да", "скрыто: да"),
        ("Пример: 'кoт'.", "Пример: 'скрыто'."),
    ],
)
def test_short_mask_at_sentence_punctuation(text: str, redacted: str) -> None:
    settings = FilterSettings(swear_words=["кот"], swear_replacement="скрыто")
    assert MessageFilter(settings).check_content(text).text == text
    enabled = replace(settings, match_disguised_words=True)
    assert MessageFilter(enabled).check_content(text).reason_code == "blocked_word"
    assert (
        MessageFilter(replace(enabled, swear_mode="replace")).check_content(text).text == redacted
    )


@pytest.mark.parametrize("text", ["кoт:port", "name:кoт", "name'кoт", "кoт's", "/кoт", "@кoт"])
def test_short_mask_inside_identifier_is_not_a_standalone_word(text: str) -> None:
    checker = MessageFilter(FilterSettings(swear_words=["кот"], match_disguised_words=True))
    assert checker.check_content(text).text == text
