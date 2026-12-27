"""Readability, moderation and numeric boundaries at public host entry points."""
import pytest

from lindoma.core.message_filters import (
    TEST_CHAT_SCOPE,
    FilteredSynthesis,
    FilterSettings,
    MessageFilter,
)
from lindoma.tts.silero_text import SileroInputError, normalize_silero_text, prepare_silero_speech


@pytest.mark.parametrize(("raw", "clean"), [
    ("жду **", "жду"),
    ("сло^**во", "слово"),
    ("**Привет**, GG ^_^", "Привет, GG _"),
    ("2**3, 2^345", "2, 3, 2, 345"),
    ("2*\u200b^3", "2, 3"),
    ("за\u00adмок", "замок"),
    ("м\u202eо\u200bл\u200dоко", "молоко"),
    ("**зам+ок**", "зам+ок"),
    ("е**\u0308лка", "ёлка"),
])
def test_model_markup_and_unicode_boundaries(raw: str, clean: str) -> None:
    assert normalize_silero_text(raw) == normalize_silero_text(clean) == clean


@pytest.mark.parametrize("voice", ["silero_ru_aidar", "silero_cis_ru_aigul"])
def test_mixed_chat_and_digits_remain_readable(voice: str) -> None:
    for text in ("GG, привет", "да", "+ёлка", "Эй", "ё", "Ё"):
        assert prepare_silero_speech(text, voice) == text
    assert prepare_silero_speech("2^345", voice) == "два, триста сорок пять"
    for latin in ("GG!", "PogChamp", "xD"):
        if voice == "silero_cis_ru_aigul":
            assert prepare_silero_speech(latin, voice) == latin
        else:
            with pytest.raises(SileroInputError) as caught:
                prepare_silero_speech(latin, voice)
            assert caught.value.code == "unreadable"
    assert prepare_silero_speech("Salam", "silero_cis_aze_gamat") == "Salam"


@pytest.mark.parametrize("scope", ["twitch", "youtube", TEST_CHAT_SCOPE])
@pytest.mark.parametrize("text", ["за**мок", "за\u200bмок", "за^мок", "за\u202eмок"])
def test_final_spelling_obeys_active_word_policy(text: str, scope: str) -> None:
    settings = FilterSettings(swear_words=["замок"])
    policy = MessageFilter(settings)
    with pytest.raises(FilteredSynthesis):
        policy.checked_silero_text(text, "silero_ru_baya", platform=scope)
    settings.swear_mode, settings.swear_replacement = "replace", "скрыто"
    assert policy.checked_silero_text(text, "silero_ru_baya", platform=scope)[0] == "скрыто"


@pytest.mark.asyncio
async def test_rejected_text_leaves_headless_instance_available(monkeypatch: pytest.MonkeyPatch) -> None:
    from lindoma.tts.instance import InstanceConfig, TTSInstance
    from lindoma.tts.silero_engine import SileroEngine, SileroTextError
    from lindoma.voices.model import VoiceSource

    def require_no_worker(*args: object, **kwargs: object) -> None:
        pytest.fail("Unreadable input reached worker startup")

    monkeypatch.setattr(SileroEngine, "is_ready", lambda *args: True)
    monkeypatch.setattr(SileroEngine, "_command", require_no_worker)
    instance = TTSInstance(InstanceConfig("local", "silero_ru_aidar", VoiceSource.SILERO))
    for text in ("LUL", "PogChamp", "♫"):
        with pytest.raises(SileroTextError) as caught:
            await instance.speak(text)
        assert caught.value.stage_code == "normalization"
        assert instance.can_speak
