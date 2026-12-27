"""Conservative opt-in detection on mapped text using neutral synthetic markers."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from lindoma.core import filter_presets
from lindoma.core.message_filters import (
    FilteredSynthesis,
    FilterPolicyError,
    FilterSettings,
    MessageFilter,
    load_filter_settings,
    save_filter_settings,
)
from lindoma.core.runtime import SimpleModeController


@pytest.mark.parametrize("marker", ["м.а.я.к", "М.A.Я.К", "мaяк", "М.а\u200b.я\u0301.К", "м.+а.я.к"])
def test_selected_term_original_span_replaced(marker: str) -> None:
    settings = FilterSettings(swear_words=["маяк"], match_disguised_words=True)
    text = f"е\u0308лка ({marker}), e\u0301!"
    assert MessageFilter(settings).check_content(text).reason_code == "blocked_word"
    replacement = replace(settings, swear_mode="replace", swear_replacement=r"\1 скрыто")
    result = MessageFilter(replacement).check_content(text)
    assert result.action == "keep"
    assert result.text == "е\u0308лка (\\1 скрыто), e\u0301!"


@pytest.mark.parametrize("text", ["м.а.я.к", "мaяк", "mаrker", "m.a.r.k.e.r"])
def test_opt_in_does_not_change_legacy_filter(text: str) -> None:
    settings = FilterSettings(swear_words=["маяк", "marker"])
    assert MessageFilter(settings).check_content(text).text == text
    assert MessageFilter(settings).check_content("маяк").reason_code == "blocked_word"
    assert MessageFilter(replace(settings, match_disguised_words=True)).check_content(text).action == "skip"


@pytest.mark.parametrize("text", [
    "м.а.я.к.e", "дом.м.а.я.к.нет", "м.а.я.ка", "м.аяк", "тест.ма", "ASCII МАY",
    "м а я к", "mаy", "МАЯ", "maяк_test", "маяk2", "с++", "@мaяк", "СОРЕ",
])
def test_conservative_mode_preserves_unrelated_tokens(text: str) -> None:
    settings = FilterSettings(swear_words=["маяк", "COPE"], match_disguised_words=True)
    assert MessageFilter(settings).check_content(text).text == text


def test_manual_yo_distinct_and_mixed_latin_marker() -> None:
    settings = FilterSettings(swear_words=["мёдок", "COPE"], match_disguised_words=True)
    checker = MessageFilter(settings)
    assert checker.check_content("м.е.д.о.к").action == "keep"
    assert checker.check_content("м.е\u0308.д.о.к").reason_code == "blocked_word"
    assert checker.check_content("CОРE").reason_code == "blocked_word"
    assert checker.check_content("СОРЕ").action == "keep"


def test_marked_replacement_must_not_recreate_marker() -> None:
    settings = FilterSettings(swear_words=["маяк"], match_disguised_words=True,
                              swear_mode="replace", swear_replacement="мaяк")
    assert MessageFilter(settings).check_content("м.а.я.к").reason_code == "replacement_invalid"


def test_option_persists_and_invalid_values_cannot_disable_it(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    settings = FilterSettings(swear_words=["маяк"], match_disguised_words=True)
    save_filter_settings(settings, path)
    assert load_filter_settings(path, strict=True).match_disguised_words is True
    with pytest.raises(ValueError):
        save_filter_settings(replace(settings, swear_mode="replace", swear_replacement="мaяк"), path)
    assert load_filter_settings(path, strict=True) == settings
    path.write_text('{"filters":{"match_disguised_words":"true"}}', encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(FilterPolicyError):
        load_filter_settings(path, strict=True)
    assert MessageFilter(path=path).check_content("привет").reason_code == "invalid_policy"
    with pytest.raises(FilterPolicyError):
        save_filter_settings(settings, path)
    assert path.read_bytes() == before


def test_only_enabled_platform_terms_and_test_scope_are_matched() -> None:
    key = "twitch_insults"
    fake = replace(filter_presets._BY_ID[key], terms=("мёдок",))
    filter_presets._terms.cache_clear()
    try:
        with patch.dict(filter_presets._BY_ID, {key: fake}):
            settings = FilterSettings(preset_ids=[key], match_disguised_words=True)
            checker = MessageFilter(settings)
            assert checker.check_content("м.е.д.о.к", platform="twitch").reason_code == "blocked_preset"
            assert checker.check_content("м.е.д.о.к", platform="youtube").action == "keep"
            assert checker.check_content("м.е.д.о.к", platform=filter_presets.TEST_CHAT_SCOPE).reason_code == "blocked_preset"
            assert MessageFilter(replace(settings, preset_ids=[])).check_content("м.е.д.о.к", platform="twitch").action == "keep"
    finally:
        filter_presets._terms.cache_clear()


def test_link_and_exact_hits_still_apply() -> None:
    settings = FilterSettings(swear_words=["маяк"], match_disguised_words=True,
                              link_mode="replace", swear_mode="replace", swear_replacement="скрыто")
    checker = MessageFilter(settings)
    assert checker.check_content("https://m.а.я.к.invalid/example").text == "ссылка"
    assert checker.check_content("маяк и м.a.я.к").text == "скрыто и скрыто"
    conflict = replace(settings, swear_words=["маяк", "до скрыто"])
    assert MessageFilter(conflict).check_content("до м.а.я.к").reason_code == "replacement_invalid"


def test_bounds_and_replacement_suffix_are_checked() -> None:
    words = ["маяк", *("marker" + chr(97+i//26) + chr(97+i%26) for i in range(676)),
             *("term" + chr(97+i//26) + chr(97+i%26) for i in range(323))]
    checker = MessageFilter(FilterSettings(swear_words=words, match_disguised_words=True))
    text = ("m.a.y.a " * 600)[:4096]
    assert checker.check_content(text).text == text
    assert checker.check_content(text + "x").reason_code == "input_too_long"
    settings = FilterSettings(swear_words=["маяк", "после скрыто"], match_disguised_words=True,
                              swear_mode="replace", swear_replacement="скрыто")
    assert MessageFilter(settings).check_content("x " * 600 + "после м.а.я.к").reason_code == "replacement_invalid"
    overflow = replace(settings, swear_words=["маяк"], swear_replacement="x" * 80)
    assert MessageFilter(overflow).check_content("м.а.я.к " * 100).reason_code == "replacement_invalid"


@pytest.mark.parametrize("platform", ["twitch", "youtube"])
@pytest.mark.parametrize("mode", ["skip", "replace"])
def test_actual_live_handler_preserves_policy(platform: str, mode: str) -> None:
    settings = FilterSettings(swear_words=["маяк"], match_disguised_words=True, swear_mode=mode,
                              swear_replacement="скрыто", stream_text_limit=30, cooldown_seconds=0)
    controller = SimpleModeController(platform=platform, filter_settings=settings)
    controller._log = Mock()
    queue = asyncio.Queue()
    handler = controller._make_handler(queue)
    handler(SimpleNamespace(user="viewer", message="до м.а.я.к после"))
    if mode == "replace":
        assert queue.get_nowait()[1] == "до скрыто после"
    assert queue.empty()
    assert "м.а.я.к" not in str(controller._log.mock_calls)


def test_full_message_before_cap_and_exposed_prefix_checked() -> None:
    settings = FilterSettings(swear_words=["маяк"], match_disguised_words=True,
                              stream_text_limit=7, cooldown_seconds=0)
    controller = SimpleModeController(filter_settings=settings)
    controller._log = Mock()
    queue = asyncio.Queue()
    handler = controller._make_handler(queue)
    for text in ("нормальный текст м.а.я.к", "м.a.я.kа"):
        handler(SimpleNamespace(user="viewer", message=text))
        assert queue.empty()
    assert sum(controller.drop_counts.values()) == 2


def test_silero_content_check_uses_same_policy() -> None:
    checker = MessageFilter(FilterSettings(swear_words=["маяк"], match_disguised_words=True))
    with pytest.raises(FilteredSynthesis):
        checker.checked_silero_text("до м.+а.я.к", "silero_ru_baya", platform="twitch")
