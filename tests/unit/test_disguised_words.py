"""SP-3 checks use invented words and run through the ordinary moderation settings."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from lindoma.chat.listeners import ChatMessage
from lindoma.core.filter_presets import PRESETS
from lindoma.core.message_filters import (
    FilterSettings,
    FilterSettingsError,
    MessageFilter,
    load_filter_settings,
    save_filter_settings,
)
from lindoma.core.runtime import SimpleModeController

if TYPE_CHECKING:
    from pathlib import Path

    from lindoma.core.message_queue import QueueItem


@pytest.mark.parametrize("mode", ["skip", "replace"])
@pytest.mark.parametrize(("term", "marker"), [("кот", "кoт"), ("cat", "cаt"), ("cope", "СОpЕ")])
def test_stream_blocks_mixed_letters_without_an_extra_setting(
    mode: str, term: str, marker: str
) -> None:
    settings = FilterSettings(swear_words=[term], swear_mode=mode, swear_replacement="скрыто")
    queue: asyncio.Queue[QueueItem | None] = asyncio.Queue()
    handler = SimpleModeController(filter_settings=settings)._make_handler(queue)
    handler(ChatMessage("viewer", f"Обзор: '{marker}' и Nеws.", datetime.now(UTC), "twitch"))
    if mode == "replace":
        item = queue.get_nowait()
        assert item is not None
        assert item[1] == "Обзор: 'скрыто' и Nеws."
    assert queue.empty()


def test_other_words_and_punctuation_are_not_transliterated() -> None:
    filt = MessageFilter(FilterSettings(swear_words=["сор", "кот", "cat"]))
    text = "cop, к.о.т., c.a.t., user_123, @streamer, asp.net, main.py, Nеws!"
    assert filt.check_content(text).text == text


def test_all_occurrences_are_replaced_without_changing_the_rest() -> None:
    filt = MessageFilter(FilterSettings(swear_words=["кот", "cat"], swear_mode="replace"))
    assert filt.check_content("кoт КОТ cаt cat, Nеws").text == "*** *** *** ***, Nеws"


def test_replacement_cannot_introduce_a_disguised_word(tmp_path: Path) -> None:
    settings = FilterSettings(swear_words=["кот"], swear_mode="replace", swear_replacement="кoт")
    with pytest.raises(FilterSettingsError):
        save_filter_settings(settings, tmp_path / "settings.json")
    assert MessageFilter(settings).check_content("кот").reason_code == "replacement_invalid"


def test_existing_profile_needs_no_new_option(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({"filters": {"swear_words": ["кот"], "match_disguised_words": False}})
    )
    assert (
        MessageFilter(load_filter_settings(path)).check_content("кoт").reason_code == "blocked_word"
    )


def test_lookalikes_reuse_the_active_platform_preset_and_its_boundaries() -> None:
    preset = PRESETS[0]
    term = next(word for word in preset.terms if "а" in word)
    mixed = term.replace("а", "a", 1)
    settings = FilterSettings(preset_ids=[preset.id], swear_mode="replace")
    filt = MessageFilter(settings, platform=preset.platform)
    assert filt.check_content(f"сказал: '{mixed}'.").text == "сказал: '***'."
    assert filt.check_content(f"строка_{mixed}").text == f"строка_{mixed}"
    assert MessageFilter(settings, platform="youtube").check_content(mixed).text == mixed
