"""Piper voices from files of the user. onnxruntime loads the small models for real."""

from __future__ import annotations

import json
import os
import pathlib
import time
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest
from onnx_models import onnx_model

pytest.importorskip("PyQt6.QtWidgets")
from PyQt6.QtWidgets import QApplication, QLabel

from lindoma.core import community_voices as cv
from lindoma.core import voice_downloader as vd
from lindoma.core.model_transport import DownloadError
from lindoma.core.voice_options import list_voice_options
from lindoma.tts.piper_engine import PiperEngine
from lindoma.ui import i18n
from lindoma.ui import voice_catalog as vc
from lindoma.ui.community_dialog import CommunityDialog

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

CONFIG = {
    "audio": {"sample_rate": 22050},
    "espeak": {"voice": "ru"},
    "phoneme_type": "espeak",
    "num_symbols": 4,
    "num_speakers": 1,
    "phoneme_id_map": {"_": [0], "a": [3]},
}


@pytest.fixture
def cache(tmp_path: Path) -> Path:
    path = tmp_path / "cache"
    path.mkdir()
    return path


@pytest.fixture
def source(tmp_path: Path) -> Path:
    path = tmp_path / "my_voice.onnx"
    path.write_bytes(onnx_model())
    (tmp_path / "my_voice.onnx.json").write_text(json.dumps(CONFIG))
    return path


def _import(source: Path, cache: Path) -> str:
    return cv.import_voice(source, cache, Mock())


def test_imported_voice_is_listed_until_it_is_removed(
    source: Path, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(vd, "PIPER_CACHE_DIR", cache)
    voice_id = _import(source, cache)
    assert vd.is_voice_intact(voice_id)
    options = {option.id: option.label for option in list_voice_options({}, lambda _engine: False)}
    assert options[voice_id] == "my_voice (Piper, локально)"
    listed = {voice.id: voice.language for voice in PiperEngine(cache).list_voices()}
    assert listed[voice_id] == "ru"

    cv.remove_local_voice(voice_id, cache)
    assert cv.community_voices(cache) == {}
    assert list(cache.glob("custom-*")) == []
    assert source.is_file()


def test_same_file_is_imported_once_and_another_config_is_another_voice(
    source: Path, cache: Path
) -> None:
    first = _import(source, cache)
    assert _import(source, cache) == first
    source.with_name("my_voice.onnx.json").write_text(json.dumps(CONFIG | {"num_speakers": 2}))
    assert _import(source, cache) != first
    assert len(cv.community_voices(cache)) == 2


def test_replaced_copy_is_not_loaded(source: Path, cache: Path) -> None:
    voice_id = _import(source, cache)
    path = vd.model_path(voice_id, cache)
    path.write_bytes(path.read_bytes()[::-1])
    assert not vd.is_voice_intact(voice_id, cache)


@pytest.mark.parametrize(
    "model",
    [
        b"not a model",
        onnx_model(weights_file="private.bin"),
        onnx_model(weights_file="../../private.bin"),
        onnx_model(domain="my.operators"),
    ],
    ids=["garbage", "external-data", "external-data-outside", "custom-operator"],
)
def test_unsafe_model_leaves_nothing(source: Path, cache: Path, model: bytes) -> None:
    for folder in (source.parent, cache):
        (folder / "private.bin").write_bytes(bytes(8))
    source.write_bytes(model)
    with pytest.raises(DownloadError, match="не загружается"):
        _import(source, cache)
    assert [path.name for path in cache.iterdir()] == ["private.bin"]


def test_wrong_files_are_named(source: Path, cache: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(DownloadError, match="латинские"):
        _import(source.with_name("мой голос.onnx"), cache)
    with pytest.raises(DownloadError, match=r"нет файла other\.onnx\.json"):
        _import(source.with_name("other.onnx"), cache)
    monkeypatch.setattr(cv, "MAX_MODEL_BYTES", 10)
    with pytest.raises(DownloadError, match=r"my_voice\.onnx больше"):
        _import(source, cache)
    assert list(cache.iterdir()) == []


def test_stopped_or_failed_import_leaves_nothing(
    source: Path, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(InterruptedError):
        cv.import_voice(source, cache, Mock(side_effect=[None, None, InterruptedError]))
    assert list(cache.iterdir()) == []
    monkeypatch.setattr(cv, "update_settings", Mock(side_effect=PermissionError))
    with pytest.raises(PermissionError):
        _import(source, cache)
    assert list(cache.iterdir()) == []


def test_import_that_cannot_publish_leaves_no_record(
    source: Path, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cv, "publish_pair", Mock(side_effect=PermissionError))
    with pytest.raises(PermissionError):
        _import(source, cache)
    assert cv.community_voices(cache) == {}
    assert list(cache.glob("*voice-*")) == []


def test_folder_of_a_killed_import_is_deleted_by_the_next_one(source: Path, cache: Path) -> None:
    abandoned, running = cache / ".voice-import-old", cache / ".voice-import-new"
    for folder in (abandoned, running):
        folder.mkdir()
        (folder / "model.onnx").write_bytes(b"part")
    os.utime(abandoned, (0, 0))
    _import(source, cache)
    assert not abandoned.exists()
    assert running.exists()


def _wait(done: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5
    while not done() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)
    assert done()


def test_voice_in_use_is_removed_neither_from_the_disk_nor_from_the_list(
    source: Path, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    voice_id = _import(source, cache)
    dialog = CommunityDialog(cache)
    dialog._repositories.setCurrentRow(0)
    unlink = pathlib.Path.unlink

    def locked(path: Path, **options: bool) -> None:
        if path.suffix == ".onnx":
            raise PermissionError
        unlink(path, **options)

    with monkeypatch.context() as patch:
        patch.setattr(pathlib.Path, "unlink", locked)
        dialog._remove.click()
    assert "голос сейчас используется" in dialog._status.text()
    assert vd.is_voice_intact(voice_id, cache)
    assert dialog._repositories.count() == 1
    dialog.close()


@pytest.mark.parametrize("name", ["ru", "en"])
def test_smallest_window_shows_every_line(
    name: str, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(i18n, "system_language", lambda: name)
    dialog = CommunityDialog(cache)
    dialog.show()
    dialog._show_status("a long explanation " * 12)
    dialog.resize(dialog.minimumSize())
    QApplication.processEvents()
    for label in dialog.findChildren(QLabel):
        assert label.height() >= label.heightForWidth(label.width())
    dialog.close()


def test_window_imports_and_removes_files(source: Path, cache: Path) -> None:
    window = vc.VoiceCatalogWindow(entries=[], cache_dir=cache)
    changed = Mock()
    window.voices_changed.connect(changed)
    dialog = CommunityDialog(cache, window)
    dialog.changed.connect(window._reload_community)

    dialog.import_files([source, source.with_name("other.onnx")])
    _wait(dialog._import.isEnabled)
    assert "каталог голосов: 1" in dialog._status.text()
    assert "other.onnx: нет файла" in dialog._status.text()
    [card] = window.cards()
    assert (card.voice.name, card.voice.is_local) == ("my_voice", True)
    assert card._status_label.text() == "Файл с этого компьютера"
    assert not card._download_btn.isVisibleTo(card)
    changed.assert_called_once()

    dialog._repositories.setCurrentRow(0)
    dialog._remove.click()
    assert window.cards() == []
    assert cv.community_voices(cache) == {}
    dialog.close()
    window.close()
