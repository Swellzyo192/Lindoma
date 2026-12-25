"""Filter settings on disk: limits, old files and values out of range."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from lindoma.core.message_filters import (
    FilterSettings,
    FilterSettingsError,
    load_filter_settings,
    save_filter_settings,
)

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
