"""Filter settings on disk: limits, old files and values out of range."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from lindoma.core.message_filters import (
    MAX_FILTER_SECONDS,
    MAX_SWEAR_WORDS,
    FilterSettings,
    FilterSettingsError,
    MessageFilter,
    load_filter_settings,
    save_filter_settings,
)
from lindoma.core.settings_store import SettingsFormatError

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    "saved",
    [
        {},
        {"stream_text_limit": True, "test_text_limit": 0},
        {"stream_text_limit": 1001, "test_text_limit": "15"},
    ],
)
def test_missing_or_invalid_limits_become_500(tmp_path: Path, saved: dict[str, object]) -> None:
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"filters": saved}), encoding="utf-8")
    settings = load_filter_settings(path)
    assert (settings.stream_text_limit, settings.test_text_limit) == (500, 500)


def test_limits_are_separate_and_unknown_keys_survive(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text('{"filters": {"later": 1}}', encoding="utf-8")
    settings = FilterSettings(stream_text_limit=1, test_text_limit=1000)
    save_filter_settings(settings, path)
    assert load_filter_settings(path) == settings
    assert json.loads(path.read_text(encoding="utf-8"))["filters"]["later"] == 1


@pytest.mark.parametrize("field", ["stream_text_limit", "test_text_limit"])
@pytest.mark.parametrize("value", [0, 1001, True])
def test_invalid_limit_is_not_saved(tmp_path: Path, field: str, value: int) -> None:
    path = tmp_path / "settings.json"
    settings = FilterSettings()
    setattr(settings, field, value)
    with pytest.raises(FilterSettingsError) as error:
        save_filter_settings(settings, path)
    assert error.value.field == field
    assert not path.exists()


def test_old_file_keeps_its_values(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    old = {"cooldown_seconds": 7200, "swear_words": ["крол", 228], "swear_mode": "replace"}
    path.write_text(json.dumps({"filters": old}), encoding="utf-8")
    settings = load_filter_settings(path)
    assert settings.cooldown_seconds == MAX_FILTER_SECONDS
    assert settings.swear_words == ["крол", "228"]
    assert MessageFilter(settings).check("viewer", "крол").text == "***"
    save_filter_settings(settings, path)
    assert load_filter_settings(path) == settings


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        ({}, 2.0),
        ({"cooldown_seconds": 5}, 5.0),
        ({"cooldown_seconds": 0}, 0.0),
        ({"cooldown_seconds": 7.5}, 7.5),
    ],
)
def test_viewer_pause_defaults_without_changing_saved_profiles(
    tmp_path: Path, filters: dict[str, float], expected: float
) -> None:
    path = tmp_path / "settings.json"
    original = json.dumps({"filters": filters, "theme": "dark"}).encode("utf-8")
    path.write_bytes(original)
    assert load_filter_settings(path).cooldown_seconds == expected
    assert path.read_bytes() == original


@pytest.mark.parametrize("value", ["Infinity", "NaN", -1, None, [], "нет"])
def test_unusable_seconds_become_the_default(tmp_path: Path, value: object) -> None:
    path = tmp_path / "settings.json"
    saved = {"cooldown_seconds": value, "max_message_age_s": value}
    path.write_text(json.dumps({"filters": saved}), encoding="utf-8")
    settings = load_filter_settings(path)
    assert (settings.cooldown_seconds, settings.max_message_age_s) == (2.0, 20.0)


@pytest.mark.parametrize(
    "saved",
    [
        "{broken",
        "[]",
        '{"filters": null}',
        '{"filters": {"swear_words": "крол"}}',
        '{"filters": {"preset_ids": "twitch_insults"}}',
    ],
)
def test_unreadable_rules_are_not_an_empty_list(tmp_path: Path, saved: str) -> None:
    path = tmp_path / "settings.json"
    path.write_text(saved, encoding="utf-8")
    with pytest.raises(SettingsFormatError):
        load_filter_settings(path)


def test_words_over_the_limits_still_block(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    words = [f"слово{number}" for number in range(MAX_SWEAR_WORDS)] + ["я" * 101]
    path.write_text(json.dumps({"filters": {"swear_words": words}}), encoding="utf-8")
    message_filter = MessageFilter(load_filter_settings(path))
    assert message_filter.check("viewer", words[-1]).reason_code == "blocked_word"


def test_unknown_presets_and_broken_phrase_do_not_enable_speech(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    saved: dict[str, object] = {
        "preset_ids": ["youtube_insults", "unknown", {}, 1],
        "swear_words": ["крол"],
        "swear_mode": "replace",
        "swear_replacement": True,
    }
    path.write_text(json.dumps({"filters": saved}), encoding="utf-8")
    settings = load_filter_settings(path)
    assert settings.preset_ids == ["youtube_insults"]
    assert MessageFilter(settings).check("viewer", "крол").reason_code == "replacement_invalid"


@pytest.mark.parametrize(
    ("field", "settings"),
    [
        ("cooldown_seconds", FilterSettings(cooldown_seconds=float("nan"))),
        ("max_message_age_s", FilterSettings(max_message_age_s=3601)),
        ("swear_words", FilterSettings(swear_words=["а"] * (MAX_SWEAR_WORDS + 1))),
        ("swear_words", FilterSettings(swear_words=["а" * 101])),
        ("swear_words", FilterSettings(swear_words=[" "])),
        ("preset_ids", FilterSettings(preset_ids=["unknown"])),
        ("swear_replacement", FilterSettings(swear_replacement="а" * 81)),
        ("swear_replacement", FilterSettings(swear_replacement="а\nб")),
        (
            "swear_replacement",
            FilterSettings(
                preset_ids=["youtube_profanity"], swear_mode="replace", swear_replacement="Fuck"
            ),
        ),
    ],
)
def test_out_of_range_value_names_its_field(
    tmp_path: Path, field: str, settings: FilterSettings
) -> None:
    path = tmp_path / "settings.json"
    with pytest.raises(FilterSettingsError) as error:
        save_filter_settings(settings, path)
    assert error.value.field == field
    assert not path.exists()


@pytest.mark.parametrize("address", ["ivan.petrov+tv@mail.ru", "ivan@example.dev", "иван@почта.рф"])
def test_mail_address_is_a_link(address: str) -> None:
    text = f"пиши на {address}, ок"
    assert MessageFilter(FilterSettings()).check("u", text).reason_code == "link"
    replaced = MessageFilter(FilterSettings(link_mode="replace")).check("u", text)
    assert replaced.text == "пиши на ссылка, ок"


@pytest.mark.parametrize("text", ["@Alex привет", "5@5", "a @ b.c", "@" * 4000, "a." * 2000])
def test_mention_is_not_a_mail_address(text: str) -> None:
    assert MessageFilter(FilterSettings()).check("u", text).reason_code != "link"
