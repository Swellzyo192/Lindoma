"""eSpeak on Windows gets an ASCII path or the user gets a reason."""

from __future__ import annotations

import os
import platform
from unittest.mock import Mock

import espeakng_loader
import pytest
from phonemizer.backend.espeak.wrapper import EspeakWrapper

from lindoma.tts import espeak_data

CYRILLIC = r"C:\Users\Иван\espeak-ng-data"
VARIABLE = "ESPEAK_DATA_PATH"


@pytest.fixture(autouse=True)
def windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(VARIABLE, "")
    monkeypatch.setattr(EspeakWrapper, "_ESPEAK_DATA_PATH", "old")
    monkeypatch.setattr(platform, "system", Mock(return_value="Windows"))
    monkeypatch.setattr(espeakng_loader, "get_data_path", Mock(return_value=CYRILLIC))


def test_cyrillic_path_is_shortened(monkeypatch: pytest.MonkeyPatch) -> None:
    short = r"C:\Users\A082~1\ESPEAK~1"
    monkeypatch.setattr(espeak_data, "_short_path", Mock(return_value=short))
    espeak_data.set_data_path()
    assert os.environ[VARIABLE] == short
    assert EspeakWrapper._ESPEAK_DATA_PATH == ""


@pytest.mark.parametrize("short", ["", CYRILLIC])
def test_disk_without_short_names_is_an_error(monkeypatch: pytest.MonkeyPatch, short: str) -> None:
    monkeypatch.setattr(espeak_data, "_short_path", Mock(return_value=short))
    with pytest.raises(RuntimeError, match="Переместите Lindoma"):
        espeak_data.set_data_path()


def test_other_systems_keep_the_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(platform, "system", Mock(return_value="Linux"))
    espeak_data.set_data_path()
    assert EspeakWrapper._ESPEAK_DATA_PATH == CYRILLIC
