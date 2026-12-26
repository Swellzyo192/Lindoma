"""Moderate supported authored pronunciation, without changing speech or raw rules."""
import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from lindoma.core import filter_presets
from lindoma.core.message_filters import FilterSettings, MessageFilter, save_filter_settings
from lindoma.core.runtime import SimpleModeController

MARK = "проверка"
MARKED = "пров+ерка"
SIGNAL = "скрыто"


@pytest.mark.parametrize("text", [MARK, MARKED, "пр+оверка", "ПРОВ+ЕРКА", "(пров+ерка)!", "прове\u0301рка", "пров\u200b+ерка"])
@pytest.mark.parametrize("scope", ["twitch", "youtube", filter_presets.TEST_CHAT_SCOPE])
def test_spelling_and_authored_stress_are_checked_before_speech(text, scope):
    checker = MessageFilter(FilterSettings(swear_words=[MARK]))
    result = checker.check_content(text, platform=scope)
    assert (result.action, result.text, result.reason_code) == ("skip", "", "blocked_word")


def test_replacement_maps_to_original_spans_and_keeps_unrelated_stress():
    checker = MessageFilter(FilterSettings(swear_words=[MARK, "окно"], swear_mode="replace", swear_replacement=SIGNAL))
    text = "до (+окно), пров+ерка; C++ 2+3 сл+ово и про\u200bв+ерка!"
    expected = "до (скрыто), скрыто; C++ 2+3 сл+ово и скрыто!"
    result = checker.check_content(text, platform="twitch")
    assert (result.action, result.text) == ("keep", expected)
    # A matched suffix that starts at the stressed vowel must remove its mark too.
    checker = MessageFilter(FilterSettings(swear_words=["ерка"], swear_mode="replace", swear_replacement=SIGNAL))
    assert checker.check_content(MARKED).text == "провскрыто"


def test_original_literal_rules_are_preserved():
    # Existing plus, number, and Latin rules remain literal. We do not apply
    # an arbitrary punctuation-removal or mixed-script confusables heuristic.
    for rule in ("+", "2+3", "C++", "пров+ерка", "а+б"):
        assert MessageFilter(FilterSettings(swear_words=[rule])).check_content(rule).action == "skip"
    checker = MessageFilter(FilterSettings(swear_words=[MARK]))
    for text in ("2+3 C++", "пр+ов", "пров+Xерка", "пров+ерка42", "xпров+ерка", "пров++ерка"):
        assert checker.check_content(text).text == text
    assert checker.check_content("сл+ово, проверяем").text == "сл+ово, проверяем"
    # Preserve pre-existing literal rule semantics (a marked rule is literal).
    assert MessageFilter(FilterSettings(swear_words=[MARKED])).check_content(MARK).action == "keep"


def test_preset_rechecks_word_boundaries_and_original_replacement():
    key = "twitch_insults"
    fake = replace(filter_presets._BY_ID[key], terms=(MARK, "пример фразы"))
    filter_presets._terms.cache_clear()
    try:
        with patch.dict(filter_presets._BY_ID, {key: fake}):
            config = FilterSettings(preset_ids=[key], swear_mode="replace", swear_replacement=SIGNAL)
            checker = MessageFilter(config)
            assert checker.check_content(f"до {MARKED}, прим+ер фр+азы!", platform="twitch").text == "до скрыто, скрыто!"
            assert checker.check_content("самопров+ерка", platform="twitch").text == "самопров+ерка"
            assert checker.check_content(MARKED, platform="youtube").text == MARKED
            assert checker.check_content(MARKED, platform=filter_presets.TEST_CHAT_SCOPE).text == SIGNAL
    finally:
        filter_presets._terms.cache_clear()


def test_user_replacement_cannot_introduce_marked_prohibited_word(tmp_path):
    path = tmp_path / "settings.json"
    config = FilterSettings(swear_words=[MARK], swear_mode="replace", swear_replacement=MARKED)
    with pytest.raises(ValueError):
        save_filter_settings(config, path)
    assert not path.exists()
    assert MessageFilter(config).check_content(MARK).action == "skip"


@pytest.mark.parametrize("platform", ["twitch", "youtube"])
@pytest.mark.parametrize("engine,voice", [("silero", "silero_ru_baya"), ("silero", "silero_cis_ru_aigul"), ("kokoro", "kokoro_ru_sveta")])
def test_stream_handler_passes_only_safe_exact_text_to_engine(platform, engine, voice):
    policy = FilterSettings(swear_words=[MARK], cooldown_seconds=0)
    controller = SimpleModeController(platform=platform, filter_settings=policy)
    controller._log = Mock()
    controller._engine_name, controller._voice_id = engine, voice
    synth = Mock(return_value=(b"fixture", False))
    controller._synthesize = synth
    queue = asyncio.Queue()
    handler = controller._make_handler(queue)
    handler(SimpleNamespace(message=f"до {MARKED}", user="viewer"))
    assert queue.empty()
    synth.assert_not_called()
    policy.swear_mode, policy.swear_replacement = "replace", SIGNAL
    handler(SimpleNamespace(message=f"до {MARKED}, сл+ово!", user="viewer"))
    user, text, *_ = queue.get_nowait()
    assert text == "до скрыто, сл+ово!"
    # Run the same rendering dispatch used by a streamed message, including
    # Silero's second moderation check, through a fake synthesis sink.
    controller._render_stream(text, voice)
    synth.assert_called_once_with("до скрыто, сл+ово!", voice)
