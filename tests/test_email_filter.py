"""Address redaction checks use only synthetic reserved-domain addresses."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from lindoma.core.message_filters import (
    FilterSettings, MessageFilter, FilteredSynthesis, validate_replacement,
)
from lindoma.core.runtime import SimpleModeController


@pytest.mark.parametrize("platform", ["twitch", "youtube"])
@pytest.mark.parametrize("mode", ["skip", "replace"])
@pytest.mark.parametrize("address", ["viewer@example.com", "viewer+tag@example.test"])
def test_email_live_uses_whole_address_span(platform: str, mode: str, address: str) -> None:
    controller = SimpleModeController(platform=platform, filter_settings=FilterSettings(
        link_mode=mode, cooldown_seconds=0, stream_text_limit=100))
    controller._log = Mock()
    q = asyncio.Queue()
    controller._make_handler(q)(SimpleNamespace(user="fixture", message=f"до ({address}), после"))
    if mode == "replace":
        assert q.get_nowait()[1] == "до (ссылка), после"
        assert controller.pending_messages[0].message == "до (ссылка), после"
    assert q.empty()
    assert address not in str(controller._log.mock_calls)


@pytest.mark.parametrize("address", [
    "viewer+tag@EXAMPLE.TEST", "first.last@example.com", "письмо+метка@пример.тест",
    "viewer@example。test", "viewer＠example.test", "狐🦊@example.test", "viewer@[192.0.2.1]",
    '"viewer alias"@example.test', "viewer@@example.test", "viewer@.example.test",
    "viewer@localhost", "viewer@ example.test", "viewer @ example.test",
    "@viewer@example.test", "mailto:viewer@example.test?subject=hello",
    "MAILTO:viewer%40example.test", "view\u200ber@example.test",
])
def test_common_and_address_like_forms_are_replaced_as_whole_spans(address: str) -> None:
    text = f"до ({address}), после"
    assert MessageFilter(FilterSettings(link_mode="skip")).check_content(text).reason_code == "link"
    assert MessageFilter(FilterSettings(link_mode="replace")).check_content(text).text == "до (ссылка), после"


@pytest.mark.parametrize("text", ["@Alex привет!", "до @Мира!", "2 @ 5", "@", "@Alex @Mira, привет", "foo @bar", "@@Alex"])
def test_mentions_and_literal_at_are_not_email(text: str) -> None:
    checker = MessageFilter(FilterSettings(link_mode="replace"))
    result = checker.check_content(text, platform="test_chat")
    assert result.action == "keep"
    assert result.text == text


def test_one_redaction_for_overlapping_url_and_address() -> None:
    checker = MessageFilter(FilterSettings(link_mode="replace"))
    assert checker.check_content("до https://viewer@example.com/path после").text == "до ссылка после"
    assert checker.check_content("до viewer@example.test, после").text == "до ссылка, после"
    assert checker.check_content("viewer@example.test. @Alex привет").text == "ссылка. @Alex привет"


def test_email_outside_speech_cutoff_is_checked_before_truncation() -> None:
    controller = SimpleModeController(filter_settings=FilterSettings(
        stream_text_limit=5, cooldown_seconds=0, link_mode="skip"))
    controller._log = Mock()
    q = asyncio.Queue()
    controller._make_handler(q)(SimpleNamespace(user="fixture", message="привет viewer@example.test"))
    assert q.empty()
    assert controller.drop_counts == {"link": 1}
    controller = SimpleModeController(filter_settings=FilterSettings(
        stream_text_limit=30, cooldown_seconds=0, link_mode="replace"))
    controller._log = Mock()
    q = asyncio.Queue()
    controller._make_handler(q)(SimpleNamespace(user="fixture", message="до viewer@example.test после"))
    assert q.get_nowait()[1] == "до ссылка после"


def test_skipped_address_does_not_consume_viewer_cooldown() -> None:
    controller = SimpleModeController(filter_settings=FilterSettings(
        cooldown_seconds=100, link_mode="skip"))
    controller._log = Mock()
    q = asyncio.Queue()
    feed = controller._make_handler(q)
    feed(SimpleNamespace(user="fixture", message="viewer@example.test"))
    feed(SimpleNamespace(user="fixture", message="привет"))
    assert q.get_nowait()[1] == "привет"
    assert q.empty()


def test_approved_replacement_cannot_contain_an_address() -> None:
    with pytest.raises(ValueError):
        validate_replacement(FilterSettings(swear_mode="replace", swear_replacement="viewer@example.test"))


def test_silero_preparation_and_retry_reject_raw_address() -> None:
    checker = MessageFilter(FilterSettings(link_mode="skip"))
    with pytest.raises(FilteredSynthesis):
        checker.checked_silero_text("до viewer@example.test", "silero_ru_baya", platform="twitch")
    assert not checker.allows_silero_retry("до “viewer@example.test”", "silero_ru_baya", platform="twitch")


def test_silero_direct_preparation_can_replace_whole_address() -> None:
    checker = MessageFilter(FilterSettings(link_mode="replace"))
    text, replaced = checker.checked_silero_text("до viewer@example.test после", "silero_ru_baya", platform="twitch")
    assert replaced and text == "до ссылка после"


def test_replacement_cannot_form_an_address_across_word_boundaries() -> None:
    checker = MessageFilter(FilterSettings(swear_words=["fixture"], swear_mode="replace",
                                          swear_replacement="@", link_mode="replace"))
    assert checker.check_content("viewer fixture example.test").reason_code == "replacement_invalid"
