"""Kokoro voices from files of the user."""

from __future__ import annotations

import hashlib
import io
import sys
import time
import zipfile
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import numpy as np
import pytest
from onnx_models import KOKORO_INPUTS, onnx_model

pytest.importorskip("PyQt6.QtWidgets")
from PyQt6.QtWidgets import QApplication, QInputDialog

from lindoma.core import community_voices as cv
from lindoma.core import own_kokoro
from lindoma.core import voice_downloader as vd
from lindoma.core.model_transport import DownloadError
from lindoma.core.voice_options import find_engine_name, list_voice_options
from lindoma.core.voice_pins import PinnedFile
from lindoma.tts import kokoro_engine
from lindoma.tts.kokoro_engine import KokoroEngine, KokoroModelNotReady
from lindoma.ui import community_dialog
from lindoma.ui import voice_catalog as vc
from lindoma.ui.community_dialog import CommunityDialog

if TYPE_CHECKING:
    from pathlib import Path

    from numpy.typing import NDArray

STYLE = np.arange(510 * 256, dtype=np.float32).reshape(510, 1, 256)
MODEL = b"model"
OFFICIAL = PinnedFile("host/model", len(MODEL), hashlib.sha256(MODEL).hexdigest())
STYLES = PinnedFile("host/styles", len(MODEL), OFFICIAL.sha256)


class _Kokoro:
    """Stand in for ``kokoro_onnx.Kokoro``."""

    calls: list[tuple[object, str]]
    loaded: list[str]

    def __init__(self, model: str, _voices: str) -> None:
        self.loaded.append(model)

    def create(
        self, _text: str, voice: object, speed: float, lang: str
    ) -> tuple[NDArray[Any], int]:
        assert speed == 1.0
        self.calls.append((voice, lang))
        return np.zeros(240, np.float32), 24000


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[object, str]]:
    monkeypatch.setattr(_Kokoro, "calls", [], raising=False)
    monkeypatch.setattr(_Kokoro, "loaded", [], raising=False)
    monkeypatch.setitem(sys.modules, "kokoro_onnx", SimpleNamespace(Kokoro=_Kokoro))
    return _Kokoro.calls


@pytest.fixture
def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Give the folder of own voices of a profile without the Kokoro package."""
    path = tmp_path / "piper"
    path.mkdir()
    monkeypatch.setattr(vd, "PIPER_CACHE_DIR", path)
    monkeypatch.setattr(kokoro_engine, "KOKORO_MODEL", OFFICIAL)
    monkeypatch.setattr(kokoro_engine, "KOKORO_STYLES", STYLES)
    return path


@pytest.fixture
def package(tmp_path: Path) -> Path:
    """Install the package."""
    path = tmp_path / "kokoro"
    path.mkdir()
    for name in ("model", "styles"):
        (path / name).write_bytes(MODEL)
    return path


@pytest.fixture
def source(tmp_path: Path) -> Path:
    path = tmp_path / "bf_mine.npy"
    path.write_bytes(_npy(STYLE))
    return path


def _npy(style: NDArray[Any]) -> bytes:
    content = io.BytesIO()
    np.lib.format.write_array(content, style)
    return content.getvalue()


def _npz(**styles: NDArray[Any]) -> bytes:
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, style in styles.items():
            archive.writestr(f"{name}.npy", _npy(style))
    return content.getvalue()


def _import(source: Path, cache: Path, language: str = "en-gb", model: Path | None = None) -> str:
    file = own_kokoro.StyleFile(source, language, model)
    return own_kokoro.import_style(file, cache, Mock(), package_installed=True)


def test_language_comes_from_a_kokoro_name() -> None:
    assert own_kokoro.language_by_name("bf_mine") == "en-gb"
    assert own_kokoro.language_by_name("mine") is None
    assert own_kokoro.language_by_name("rf_mine") is None


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("mine.npy", _npy(STYLE)),
        ("mine.npz", _npz(af_mine=STYLE)),
        ("mine.bin", STYLE.tobytes()),
        ("mine.bin", _npz(af_mine=STYLE)),
    ],
    ids=["npy", "npz", "raw", "npz-in-bin"],
)
def test_own_voice_speaks_with_its_style_and_language(
    name: str, content: bytes, cache: Path, package: Path, calls: list[tuple[NDArray[Any], str]]
) -> None:
    source = cache.parent / name
    source.write_bytes(content)
    voice_id = _import(source, cache, "pt-br")

    engine = KokoroEngine(package)
    engine.ensure_voice(voice_id)
    assert engine.speak("Olá", voice_id).startswith(b"RIFF")
    [(style, language)] = calls
    assert (style == STYLE).all()
    assert language == "pt-br"


def test_own_voice_is_listed_until_it_is_removed(source: Path, cache: Path, package: Path) -> None:
    voice_id = _import(source, cache)
    assert find_engine_name(voice_id) == "kokoro"
    options = {option.id: option.label for option in list_voice_options({}, lambda _engine: True)}
    assert options[voice_id] == "bf_mine (Kokoro, локально)"
    assert voice_id not in {option.id for option in list_voice_options({}, lambda _engine: False)}
    [listed] = [voice for voice in KokoroEngine(package).list_voices() if voice.id == voice_id]
    assert (listed.name, listed.language, listed.is_local) == ("bf_mine", "en", True)

    cv.remove_local_voice(voice_id, cache)
    assert cv.community_voices(cache) == {}
    assert list(cache.glob("custom-*")) == []
    assert source.is_file()


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"PK\x03\x04 broken",
        _npy(STYLE)[:-1],
        _npy(STYLE[:100]),
        _npy(STYLE.astype(np.float64)),
        _npy(np.full_like(STYLE, np.nan)),
        _npy(np.array([{"a": 1}], dtype=object)),
        _npz(af_one=STYLE, af_two=STYLE),
        _npz(af_mine=np.zeros(1 << 20, np.float32)),
        STYLE.tobytes()[:-1],
    ],
    ids=[
        "empty",
        "broken-zip",
        "cut",
        "shape",
        "float64",
        "nan",
        "pickle",
        "two-voices",
        "large-member",
        "cut-raw",
    ],
)
def test_other_files_leave_nothing(content: bytes, source: Path, cache: Path) -> None:
    source.write_bytes(content)
    with pytest.raises(DownloadError, match="одного голоса Kokoro"):
        _import(source, cache)
    assert list(cache.iterdir()) == []


def test_stopped_or_unpublished_import_leaves_nothing(
    source: Path, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(InterruptedError):
        own_kokoro.import_style(
            own_kokoro.StyleFile(source, "it"),
            cache,
            Mock(side_effect=[None, InterruptedError]),
            package_installed=True,
        )
    assert list(cache.iterdir()) == []
    monkeypatch.setattr(type(cache), "replace", Mock(side_effect=PermissionError))
    with pytest.raises(PermissionError):
        _import(source, cache)
    assert cv.community_voices(cache) == {}
    assert list(cache.glob("*custom-*")) == []


@pytest.mark.usefixtures("calls")
def test_changed_style_and_missing_package_are_not_used(
    source: Path, cache: Path, package: Path, tmp_path: Path
) -> None:
    voice_id = _import(source, cache)
    with pytest.raises(KokoroModelNotReady, match="общий пакет"):
        KokoroEngine(tmp_path / "empty").ensure_voice(voice_id)
    path = cv.style_path(voice_id, cache)
    path.write_bytes(path.read_bytes()[::-1])
    with pytest.raises(KokoroModelNotReady, match="повреждены"):
        KokoroEngine(package).speak("Hi", voice_id)


@pytest.fixture
def model(tmp_path: Path) -> Path:
    path = tmp_path / "other.onnx"
    path.write_bytes(onnx_model(inputs=KOKORO_INPUTS))
    return path


def test_own_model_is_shared_and_needs_no_package(
    source: Path, cache: Path, model: Path, tmp_path: Path
) -> None:
    first = _import(source, cache, model=model)
    second = _import(source.rename(source.with_name("af_two.npy")), cache, "en-us", model)
    options = {option.id for option in list_voice_options({}, lambda _engine: False)}
    assert {first, second} <= options
    assert len(list(cache.glob("kokoro-*.onnx"))) == 1

    cv.remove_local_voice(first, cache)
    KokoroEngine(tmp_path / "empty").ensure_voice(second)
    [copy] = cache.glob("kokoro-*.onnx")
    copy.write_bytes(copy.read_bytes()[::-1])
    with pytest.raises(KokoroModelNotReady, match="повреждены"):
        KokoroEngine(tmp_path / "empty").ensure_voice(second)
    cv.remove_local_voice(second, cache)
    assert [path.suffix for path in cache.iterdir() if path.suffix in {".onnx", ".npy"}] == []


@pytest.fixture
def other_voice(source: Path, cache: Path, model: Path) -> str:
    """Import a voice with its model before ``calls`` replaces kokoro_onnx."""
    return _import(source, cache, model=model)


def test_each_voice_speaks_through_its_model(
    other_voice: str, package: Path, calls: list[tuple[object, str]]
) -> None:
    engine = KokoroEngine(package)
    for voice_id in (other_voice, other_voice, "af_heart", other_voice):
        engine.speak("Hi", voice_id)
    assert [language for _style, language in calls] == ["en-gb", "en-gb", "en-us", "en-gb"]
    own, official, again = _Kokoro.loaded
    assert own == again
    assert official == str(package / "model")


@pytest.mark.parametrize(
    "content",
    [
        b"not a model",
        onnx_model(),
        onnx_model(inputs=KOKORO_INPUTS | {"style": (1, 128)}),
        onnx_model(inputs=KOKORO_INPUTS, weights_file="../../private.bin"),
        onnx_model(inputs=KOKORO_INPUTS, domain="my.operators"),
    ],
    ids=["garbage", "piper", "other-style-size", "external-data", "custom-operator"],
)
def test_other_models_leave_nothing(content: bytes, source: Path, cache: Path, model: Path) -> None:
    (cache / "private.bin").write_bytes(bytes(8))
    model.write_bytes(content)
    with pytest.raises(DownloadError, match="как модель Kokoro"):
        _import(source, cache, model=model)
    assert [path.name for path in cache.iterdir()] == ["private.bin"]


def _add(dialog: CommunityDialog, *files: Path) -> str:
    dialog.import_files(list(files))
    deadline = time.monotonic() + 5
    while not dialog._import.isEnabled() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)
    return dialog._status.text()


def test_window_asks_for_an_unknown_language(
    source: Path, cache: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = vc.VoiceCatalogWindow(entries=[], cache_dir=cache)
    dialog = CommunityDialog(cache, window)
    dialog.changed.connect(window._reload_community)
    ask = Mock(return_value=("", False))
    monkeypatch.setattr(QInputDialog, "getItem", ask)
    other = tmp_path / "mine.npy"
    source.rename(other)
    pack = Mock()
    pack.is_installed.return_value = False
    monkeypatch.setattr(community_dialog, "KOKORO_PACK", pack)

    _add(dialog, other)
    assert cv.community_voices(cache) == {}
    ask.return_value = ("Японский · ja", True)
    assert "сначала установите пакет" in _add(dialog, other)
    pack.is_installed.return_value = True
    assert "каталог голосов: 1" in _add(dialog, other)

    broken = [tmp_path / f"af_broken{number}.npy" for number in range(5)]
    for path in broken:
        path.write_bytes(b"")
    status = _add(dialog, *broken)
    assert "af_broken2" in status
    assert "af_broken3" not in status
    assert "и ещё файлов: 2" in status

    [card] = window.cards()
    assert (card.voice.engine, card.voice.language, card.voice.is_local) == ("kokoro", "ja", True)
    assert not card._download_btn.isVisibleTo(card)
    dialog._repositories.setCurrentRow(0)
    dialog._remove.click()
    assert window.cards() == []
    dialog.close()
    window.close()


def test_failed_espeak_check_is_repeated(
    package: Path, cache: Path, calls: list[tuple[object, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert cache.is_dir()
    engine = kokoro_engine.KokoroEngine(package)
    check = Mock(side_effect=[RuntimeError("path"), RuntimeError("path"), None])
    monkeypatch.setattr(kokoro_engine, "set_data_path", check)
    for _attempt in range(2):
        with pytest.raises(RuntimeError, match="path"):
            engine.speak("hello", "af_heart")
    assert not calls
    assert engine.speak("hello", "af_heart")
