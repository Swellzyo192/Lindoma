from __future__ import annotations

import pytest

from lindoma.core.message_filters import FilterSettings, MessageFilter, protected_link_spans


@pytest.mark.parametrize(
    "address",
    [
        "Viewer+tag@example.test",
        "viewer@пример。тест",
        "viewer@пример．тест",
        "viewer@пример｡тест",
        "viewer@example\u2024test",
        '"viewer team"@example\u2024test',
        "viewer@exam+ple.test",
        "viewer@example.t+est",
        "viewer@examp\u0301le.test",
        "viewer＠пример.test",
        '"viewer,team"@example.test',
        '"viewer team"@example.test',
        "a\u200blex@example.test",
        "O'Neil%tag@Example.test",
        "mailto:viewer@example.test",
        "viewer@[127.0.0.1]",
    ],
)
def test_complete_email(address: str) -> None:
    message = f"до ({address}), после"
    assert protected_link_spans(message) == ((4, 4 + len(address)),)
    assert MessageFilter(FilterSettings()).check_content(message).reason_code == "link"
    assert (
        MessageFilter(FilterSettings(link_mode="replace")).check_content(message).text
        == "до (ссылка), после"
    )


@pytest.mark.parametrize(
    "address",
    [
        "https://example.test/contact?recipient=alex@example.test&view=details",
        "HTTP://example.test/users/alex@example.test/profile",
        "https://alex@example.test:8080/profile",
        "https\u200b://example.test/профиль/имя＠пример。тест/после",
        "www.example.test/users/alex@example.test/profile",
        "example.com/users/alex@example.test/profile",
        "example.bond/users/alex@example.test/profile",
    ],
)
def test_email_inside_url_covers_the_whole_url(address: str) -> None:
    text = f"до ({address}), после"
    assert protected_link_spans(text) == ((4, 4 + len(address)),)
    assert MessageFilter(FilterSettings()).check_content(text).reason_code == "link"
    assert MessageFilter(FilterSettings(link_mode="replace")).check_content(text).text == (
        "до (ссылка), после"
    )


@pytest.mark.parametrize(
    "address",
    [
        "viewer@example.test",
        "viewer@www.example.test",
        '"https://viewer"@example.test',
        "viewer@example\u2024test",
    ],
)
def test_email_is_not_whitespace_token(address: str) -> None:
    message = f"контакт:{address};после"
    assert (
        MessageFilter(FilterSettings(link_mode="replace")).check_content(message).text
        == "контакт:ссылка;после"
    )


def test_not_an_address() -> None:
    checker = MessageFilter(FilterSettings())
    for message in ("@viewer.name", "@viewer。name", "5@5", "a @ b.c", "@viewer"):
        assert checker.check_content(message).text == message


@pytest.mark.parametrize("address", ["viewer@example.test", "viewer@example\u2024test"])
def test_new_email_from_word_replacement_is_rejected(address: str) -> None:
    checker = MessageFilter(
        FilterSettings(swear_words=["marker"], swear_mode="replace", swear_replacement=address)
    )
    assert checker.check_content("marker").reason_code == "replacement_invalid"


def test_replacement_checked_before_cutoff() -> None:
    checker = MessageFilter(
        FilterSettings(
            swear_words=["marker"], swear_mode="replace", swear_replacement="viewer@example.test"
        )
    )
    assert checker.check_content("x" * 987 + " marker").reason_code == "replacement_invalid"


def test_invisible_characters_in_urls_are_hidden() -> None:
    checker = MessageFilter(FilterSettings(link_mode="replace"))
    assert checker.check_content("до https\u200b://example.test после").text == "до ссылка после"
