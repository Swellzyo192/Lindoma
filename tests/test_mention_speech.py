"""Mention rendering contracts with synthetic handles and offline dispatch."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from lindoma.core import mention_speech as m
from lindoma.core.message_filters import FilteredSynthesis, FilterSettings, MessageFilter
from lindoma.core.runtime import SimpleModeController
from lindoma.core.stream_buffer import SpeechBuffer


MODES = ("for", "addressed", "name", "legacy", "custom")


def _checker(**kwargs):
    return MessageFilter(FilterSettings(cooldown_seconds=0, **kwargs))


@pytest.mark.parametrize(("mode", "russian", "expected"), [
    ("for", True, "Для Alex: привет!"),
    ("for", False, "For Alex: привет!"),
    ("addressed", True, "Обращение к Alex: привет!"),
    ("addressed", False, "Addressed to Alex: привет!"),
    ("name", True, "Alex привет!"),
    ("name", False, "Alex привет!"),
    ("legacy", True, "Собака Alex привет!"),
    ("legacy", False, "At Alex привет!"),
    ("custom", True, "Внимание Alex: привет!"),
    ("custom", False, "Внимание Alex: привет!"),
])
def test_leading_modes_and_language(mode, russian, expected):
    settings = m.MentionSettings(mode=mode, prefix="Внимание" if mode == "custom" else "")
    assert m.render("@Alex привет!", settings, russian=russian, platform="twitch").casefold() == expected.casefold()


@pytest.mark.parametrize("platform", ["twitch", "youtube", "test_chat"])
@pytest.mark.parametrize("russian", [True, False])
def test_leading_group_has_one_prefix_and_natural_pause(platform, russian):
    text = "@Alex @Mira, привет!"
    result = m.render(text, m.MentionSettings(), russian=russian, platform=platform)
    expected = "Для Alex и Mira: привет!" if russian else "For Alex and Mira: привет!"
    assert result == expected


@pytest.mark.parametrize("mode", ["for", "addressed", "name", "custom"])
def test_inner_mentions_do_not_repeat_prefix(mode):
    settings = m.MentionSettings(mode, "Внимание" if mode == "custom" else "")
    assert m.render("Привет, @Alex! Где @Mira?", settings, russian=True, platform="twitch") == "Привет, Alex! Где Mira?"


@pytest.mark.parametrize("text", ["2 @ 5", "@", "A@B", "@@Alex", "viewer@example.test",
                                  "mailto:viewer@example.test", "https://example.test/@Alex",
                                  "prefix@Alex", "@" + "a" * 1001])
def test_literal_email_url_and_malformed_boundaries_not_mentions(text):
    assert not m.mention_spans(text, platform="twitch")
    assert m.render(text, m.MentionSettings(), russian=True, platform="twitch") == text


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("address", ["viewer+tag@example.test", "посылка@пример.тест",
                                     "mailto:viewer@example.test", "viewer@[192.0.2.1]",
                                     "https://example.test/@Guest"])
def test_no_mode_can_speak_a_raw_address_or_url(mode, address):
    # Check both policies through the actual intake path as well as the
    # composition helper, rather than mistaking a parser test for end to end.
    settings = m.MentionSettings(mode, "Внимание" if mode == "custom" else "")
    text = f"@Alex до ({address}), после"
    keep = _checker(link_mode="replace")
    approved = keep.check_content(text, platform="twitch").text
    assert address not in approved
    spoken, _ = m.checked_speech(approved, settings, keep, russian=True, platform="twitch")
    assert "Alex" in spoken and "после" in spoken and "до" in spoken
    assert "ссылка" in spoken
    assert address not in spoken
    assert "example" not in spoken and "viewer" not in spoken
    with pytest.raises(FilteredSynthesis):
        m.checked_speech(text, settings, _checker(link_mode="skip"), russian=True, platform="twitch")


def test_final_spoken_prefix_rechecked_for_skip_and_replacement():
    settings = m.MentionSettings(mode="custom", prefix="fixtureblock")
    with pytest.raises(FilteredSynthesis):
        m.checked_speech("@Alex hi", settings, _checker(swear_words=["fixtureblock"]),
                         russian=False, platform="twitch")
    checker = _checker(swear_words=["fixtureblock"], swear_mode="replace", swear_replacement="redacted")
    spoken, replaced = m.checked_speech("@Alex hi", settings, checker, russian=False, platform="twitch")
    assert replaced
    assert "fixtureblock" not in spoken.casefold()
    assert "redacted" in spoken


def test_cutoff_does_not_invent_shorter_mention():
    text = "привет @Alex"
    assert "@Al" not in m.safe_prefix(text, len("привет @Al"))
    assert m.safe_prefix(text, len(text)) == text


def test_profile_default_and_save_preserves_other_fields(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"unrelated": {"value": 17}}), encoding="utf-8")
    assert m.load(path).mode == "for"
    settings = m.MentionSettings("custom", "Внимание")
    m.save(settings, path)
    assert m.load(path) == settings
    assert json.loads(path.read_text(encoding="utf-8"))["unrelated"] == {"value": 17}


def _controller(mode="for", **kwargs):
    ctrl = SimpleModeController(platform="twitch",
                                filter_settings=FilterSettings(cooldown_seconds=0, **kwargs))
    ctrl._mentions = m.MentionSettings(mode, "Внимание" if mode == "custom" else "")
    ctrl._log = Mock()
    ctrl._render_stream = Mock(return_value=(b"mock audio", False))
    return ctrl


@pytest.mark.parametrize("mode", MODES)
def test_handler_display_and_engine_speech_are_distinct(mode):
    controller = _controller(mode, link_mode="replace", stream_text_limit=300)
    queue = asyncio.Queue()
    text = "@Alex @Mira, привет! viewer@example.test"
    controller._make_handler(queue)(SimpleNamespace(user="guest", message=text))
    user, approved, mid, received = queue.get_nowait()
    assert approved == "@Alex @Mira, привет! ссылка"
    assert controller.pending_messages[0].message == approved
    async def render():
        return await SpeechBuffer(controller).render(mid, approved, "silero_ru_baya", received)
    result, _, _ = asyncio.run(render())
    assert result == (b"mock audio", False)
    spoken, voice = controller._render_stream.call_args.args
    assert voice == "silero_ru_baya" and "example.test" not in spoken and "viewer" not in spoken
    assert "привет" in spoken and "ссылка" in spoken
    assert spoken != approved and "Alex" in spoken and "Mira" in spoken
    assert controller.pending_messages[0].message == approved
    assert text not in str(controller._log.mock_calls)


def test_handler_checks_full_input_before_cutoff_and_never_dispatches_rejected_prefix():
    controller = _controller(link_mode="skip", stream_text_limit=7)
    queue = asyncio.Queue()
    controller._make_handler(queue)(SimpleNamespace(user="guest", message="@Alex привет viewer@example.test"))
    assert queue.empty() and controller.drop_counts == {"link": 1}

    controller = _controller("custom", swear_words=["Внимание"])
    queue = asyncio.Queue()
    controller._make_handler(queue)(SimpleNamespace(user="guest", message="@Alex привет"))
    _, approved, mid, received = queue.get_nowait()
    async def render():
        return await SpeechBuffer(controller).render(mid, approved, "silero_ru_baya", received)
    result, _, _ = asyncio.run(render())
    assert isinstance(result, FilteredSynthesis)
    controller._render_stream.assert_not_called()


def test_engine_voice_switch_recomposes_same_approved_message():
    controller = _controller()
    queue = asyncio.Queue()
    controller._make_handler(queue)(SimpleNamespace(user="guest", message="@Alex привет"))
    _, approved, mid, received = queue.get_nowait()
    async def render_twice():
        buffer = SpeechBuffer(controller)
        for voice in ("silero_ru_baya", "en-US-AriaNeural", "ru_RU-irina-medium", "af_heart"):
            result, _, _ = await buffer.render(mid, approved, voice, received)
            assert result == (b"mock audio", False)
    asyncio.run(render_twice())
    assert [c.args[0].split(" ")[0] for c in controller._render_stream.call_args_list] == [
        "Для", "For", "Для", "For"]
    assert controller.pending_messages[0].message == approved



def test_trusted_twitch_fragment_source_and_identity():
    text = "@Alex привет @Mira!"
    fragments = [
        SimpleNamespace(type="mention", text="@Alex", mention=SimpleNamespace(name="alex")),
        SimpleNamespace(type="text", text=" привет "),
        SimpleNamespace(type="mention", text="@Mira", mention=SimpleNamespace(name="mira")),
        SimpleNamespace(type="text", text="!"),
    ]
    trusted = m.trusted_twitch_spans(text, fragments)
    assert trusted == m.mention_spans(text, platform="twitch") == ((0, 5), (13, 18))
    settings = m.MentionSettings()
    assert m.render(text, settings, russian=True, platform="twitch", trusted=trusted) == m.render(
        text, settings, russian=True, platform="twitch")
    assert m.trusted_twitch_spans("!" + text, fragments) == ()
    assert m.trusted_twitch_spans(text, fragments[:-1]) == ()
    fragments[0].mention.name = "different"
    assert m.trusted_twitch_spans(text, fragments) == ((13, 18),)
    assert m.trusted_twitch_spans("@" + "a" * 10_000, fragments) == ()


def test_metadata_invalidated_if_original_text_modified():
    controller = _controller(link_mode="replace")
    q = asyncio.Queue()
    controller._make_handler(q)(SimpleNamespace(user="x", message="@Alex привет", mention_spans=((0, 5),)))
    assert controller.pending_messages[0].mention_spans == ((0, 5),)
    controller._make_handler(q)(SimpleNamespace(user="y", message="@Alex  привет", mention_spans=((0, 5),)))
    assert controller.pending_messages[-1].mention_spans == ()
    controller._make_handler(q)(SimpleNamespace(user="z", message="@Alex hello viewer@example.test", mention_spans=((0, 5),)))
    assert controller.pending_messages[-1].mention_spans == ()
    assert "viewer" not in controller.pending_messages[-1].message


@pytest.mark.parametrize("prefix", ["", " ", "@Alex", "viewer@example.test", "a" * 1000, "  prefix\nmessage"])
def test_invalid_custom_prefix_rejected_on_save_and_not_rendered(tmp_path, prefix):
    path = tmp_path / "settings.json"
    settings = m.MentionSettings("custom", prefix)
    with pytest.raises(ValueError):
        m.save(settings, path)
    assert m.render("@Alex привет", settings, russian=True, platform="twitch") == "Для Alex: привет"


def test_unsafe_custom_prefix_rejected_at_save_and_malformed_profile_defaults(tmp_path):
    path = tmp_path / "settings.json"
    from lindoma.core.message_filters import save_filter_settings
    save_filter_settings(FilterSettings(swear_words=["fixtureblock"]), path)
    with pytest.raises(ValueError):
        m.save(m.MentionSettings("custom", "fixtureblock"), path)
    path.write_text(json.dumps({"mention_mode": "custom", "mention_prefix": "@Unsafe"}), encoding="utf-8")
    assert m.load(path) == m.MentionSettings()


def test_final_composed_text_cannot_exceed_worker_limit():
    from lindoma.core.text_limits import MAX_TEXT_LIMIT
    text = "@Alex " + "a" * (MAX_TEXT_LIMIT - len("@Alex "))
    with pytest.raises(FilteredSynthesis):
        m.checked_speech(text, m.MentionSettings("custom", "Внимание"), _checker(),
                         russian=True, platform="twitch")


def test_international_youtube_handles_and_legacy_inner_pause():
    settings = m.MentionSettings()
    assert m.render("@Мира привет!", settings, russian=True, platform="youtube") == "Для Мира: привет!"
    assert m.render("@Мира привет!", settings, russian=True, platform="twitch") == "@Мира привет!"
    assert m.render("Привет @Alex!", m.MentionSettings("legacy"), russian=True, platform="youtube") == "Привет Собака Alex!"


def test_worker_history_keeps_approved_source_and_one_utterance_per_message():
    from lindoma.core.stream_buffer import StreamOptions
    controller = SimpleModeController(engines={"piper": Mock()}, platform="twitch",
                                      filter_settings=FilterSettings(cooldown_seconds=0, link_mode="replace"))
    controller._engine_name = "piper"
    controller._voice_id = "ru_RU-irina-medium"
    controller._mentions = m.MentionSettings()
    controller.options = StreamOptions(depth=0)
    controller._log = Mock()
    controller._render_stream = Mock(return_value=(b"mock audio", False))
    controller._play_current = Mock()
    async def play():
        queue = asyncio.Queue()
        feed = controller._make_handler(queue)
        feed(SimpleNamespace(user="a", message="@Alex привет"))
        feed(SimpleNamespace(user="b", message="до @Mira! viewer@example.test"))
        queue.put_nowait(None)
        return await controller._worker(queue, controller._voice_id, asyncio.Event())
    assert asyncio.run(play()) == 2
    assert [c.args[0] for c in controller._render_stream.call_args_list] == [
        "Для Alex: привет", "до Mira! ссылка"]
    assert controller._play_current.call_count == 2
    assert [item.message for item in controller.played_history] == [
        "@Alex привет", "до @Mira! ссылка"]
    assert not controller.pending_messages
