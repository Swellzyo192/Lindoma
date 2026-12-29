from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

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
