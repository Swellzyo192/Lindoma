"""Piper voices from Hugging Face repositories that the user adds."""

from __future__ import annotations

import hashlib
import io
import json
import time
from typing import TYPE_CHECKING, Any

import pytest
from piper_tts.voice import PiperVoice
from PyQt6.QtWidgets import QApplication

from lindoma.core import community_voices as cv
from lindoma.core import model_transport
from lindoma.core import voice_downloader as vd
from lindoma.core.model_transport import DownloadError
from lindoma.core.voice_options import find_engine_name, list_voice_options
from lindoma.tts.piper_engine import PiperEngine
from lindoma.ui import voice_catalog as vc
from lindoma.ui.community_dialog import CommunityDialog

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

REPOSITORY = "someone/voices"
COMMIT = "a" * 40
MODEL = b"onnx model"
CONFIG: dict[str, Any] = {
    "audio": {"sample_rate": 22050},
    "espeak": {"voice": "ru"},
    "phoneme_type": "espeak",
    "num_symbols": 4,
    "num_speakers": 1,
    "phoneme_id_map": {"_": [0], "a": [3]},
}


def _file(path: str, content: bytes, *, lfs: bool = False) -> dict[str, Any]:
    entry: dict[str, Any] = {"rfilename": path, "size": len(content)}
    if lfs:
        entry["lfs"] = {"sha256": hashlib.sha256(content).hexdigest()}
    return entry


class _Hub:
    """Answer the requests for one repository."""

    def __init__(self) -> None:
        self.model = MODEL
        self.config = json.dumps(CONFIG).encode()
        self.names = ["ru/ru_RU-irina-medium.onnx"]
        self.urls: list[str] = []

    def listing(self) -> dict[str, Any]:
        siblings = [_file("README.md", b"x")]
        for name in self.names:
            siblings += [_file(name, self.model, lfs=True), _file(f"{name}.json", self.config)]
        return {"sha": COMMIT, "siblings": siblings}

    def open(self, url: str, origins: frozenset[str]) -> io.BytesIO:
        assert "huggingface.co" in origins
        self.urls.append(url)
        if url == f"https://huggingface.co/api/models/{REPOSITORY}?blobs=true":
            return io.BytesIO(json.dumps(self.listing()).encode())
        assert url.startswith(f"https://huggingface.co/{REPOSITORY}/resolve/{COMMIT}/")
        return io.BytesIO(self.config if url.endswith(".json") else self.model)


class _Input:
    def __init__(self, name: str) -> None:
        self.name = name


class _Voice:
    """Stand in for a loaded PiperVoice."""

    inputs = ("input", "input_lengths", "scales")

    @property
    def session(self) -> _Voice:
        return self

    def get_inputs(self) -> list[_Input]:
        return [_Input(name) for name in self.inputs]


@pytest.fixture
def hub(monkeypatch: pytest.MonkeyPatch) -> _Hub:
    hub = _Hub()
    monkeypatch.setattr(model_transport, "open_trusted", hub.open)

    def load(model: Path, _config: Path) -> _Voice:
        assert [path.name for path in model.parent.iterdir()] == ["model.onnx"]
        return _Voice()

    monkeypatch.setattr(PiperVoice, "load", staticmethod(load))
    return hub


def _only(directory: Path) -> cv.CommunityVoice:
    (voice,) = cv.community_voices(directory).values()
    return voice


@pytest.mark.parametrize(
    "text",
    [
        REPOSITORY,
        f"https://huggingface.co/{REPOSITORY}",
        f" https://huggingface.co/{REPOSITORY}/tree/main ",
    ],
)
def test_repository_link(text: str) -> None:
    assert cv.parse_repository(text) == REPOSITORY


@pytest.mark.parametrize(
    "text",
    [
        "",
        "voices",
        "http://huggingface.co/a/b",
        "https://example.com/a/b",
        "https://huggingface.co.example.com/a/b",
        "../b",
        "a/..",
        "a/b?x=1",
        "a/b#c",
        "a@b/c",
    ],
)
def test_other_links_are_refused_without_a_request(text: str, hub: _Hub, tmp_path: Path) -> None:
    with pytest.raises(DownloadError):
        cv.add_repository(text, tmp_path)
    assert hub.urls == []


def test_unusable_files_are_not_listed(hub: _Hub, tmp_path: Path) -> None:
    hub.names += ["../up.onnx", "a b.onnx", "x/.hidden.onnx", "/root.onnx", "a?b.onnx"]
    assert cv.add_repository(REPOSITORY, tmp_path) == 1
    assert _only(tmp_path).name == "ru_RU-irina-medium"


@pytest.mark.parametrize(
    "change",
    [
        {"size": 0},
        {"size": model_transport.MAX_MODEL_BYTES + 1},
        {"size": "10"},
        {"lfs": {"sha256": "A" * 64}},
        {"lfs": None},
    ],
)
def test_model_without_a_valid_size_and_digest_is_refused(
    change: dict[str, Any], hub: _Hub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    listing = hub.listing()
    listing["siblings"][1].update(change)
    monkeypatch.setattr(hub, "listing", lambda: listing)
    with pytest.raises(DownloadError, match="нет голосов"):
        cv.add_repository(REPOSITORY, tmp_path)
    assert cv.community_voices(tmp_path) == {}


@pytest.mark.usefixtures("hub")
def test_installed_voice_is_offered_and_does_not_replace_the_pinned_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(vd, "PIPER_CACHE_DIR", tmp_path)
    cv.add_repository(REPOSITORY, tmp_path)
    voice = _only(tmp_path)
    assert voice.id not in vd.PINNED_VOICES
    assert not vd.is_voice_installed(voice.id)
    cv.install_community_voice(voice, tmp_path)

    assert vd.is_voice_intact(voice.id)
    assert not vd.is_voice_installed("ru_RU-irina-medium")
    assert find_engine_name(voice.id) == "piper"
    options = list_voice_options({}, lambda _engine: False)
    assert [option.label for option in options if option.id == voice.id] == [
        "ru_RU-irina-medium (Piper, локально)"
    ]
    listed = {item.id: item for item in PiperEngine(tmp_path).list_voices()}
    assert (listed[voice.id].language, listed[voice.id].is_local) == ("ru", True)


@pytest.mark.usefixtures("hub")
def test_changed_model_is_not_intact(tmp_path: Path) -> None:
    cv.add_repository(REPOSITORY, tmp_path)
    voice = _only(tmp_path)
    cv.install_community_voice(voice, tmp_path)
    vd.model_path(voice.id, tmp_path).write_bytes(MODEL[::-1])
    assert not vd.is_voice_intact(voice.id, tmp_path)


@pytest.mark.parametrize(
    "change",
    [
        {"phoneme_type": "japanese"},
        {"phoneme_type": ["espeak"]},
        {"espeak": {"voice": "../ru"}},
        {"audio": {"sample_rate": True}},
        {"num_symbols": 3},
        {"phoneme_id_map": {}},
        {"phoneme_id_map": {"a": [-1]}},
        {"num_speakers": None},
    ],
)
def test_other_configs_are_refused_before_the_model(
    change: dict[str, Any], hub: _Hub, tmp_path: Path
) -> None:
    hub.config = json.dumps(CONFIG | change).encode()
    cv.add_repository(REPOSITORY, tmp_path)
    with pytest.raises(DownloadError):
        cv.install_community_voice(_only(tmp_path), tmp_path)
    assert not any(url.endswith(".onnx") for url in hub.urls)
    assert [path.name for path in tmp_path.glob("*.onnx*")] == []


def test_model_that_is_not_piper_is_refused(
    hub: _Hub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cv.add_repository(REPOSITORY, tmp_path)
    monkeypatch.setattr(_Voice, "inputs", ("image",))
    with pytest.raises(DownloadError, match="не загружается"):
        cv.install_community_voice(_only(tmp_path), tmp_path)
    monkeypatch.undo()
    monkeypatch.setattr(model_transport, "open_trusted", hub.open)
    with pytest.raises(DownloadError, match="не загружается"):
        cv.install_community_voice(_only(tmp_path), tmp_path)
    assert not vd.is_voice_installed(_only(tmp_path).id, tmp_path)


def test_removed_repository_keeps_installed_voices(hub: _Hub, tmp_path: Path) -> None:
    hub.names.append("en/en_US-other-low.onnx")
    cv.add_repository(REPOSITORY, tmp_path)
    voice = next(v for v in cv.community_voices(tmp_path).values() if v.language == "ru")
    cv.install_community_voice(voice, tmp_path)
    cv.add_repository(REPOSITORY, tmp_path)
    assert len(cv.community_voices(tmp_path)) == 2
    cv.remove_repository(REPOSITORY, tmp_path)
    assert _only(tmp_path).id == voice.id
    assert vd.is_voice_intact(voice.id, tmp_path)


@pytest.mark.parametrize("content", [b"{", b"[]", b'{"voices": 1}', b'{"voices": [1, {}]}'])
def test_damaged_list_is_empty(content: bytes, tmp_path: Path) -> None:
    (tmp_path / "community_voices.json").write_bytes(content)
    assert cv.community_voices(tmp_path) == {}


@pytest.fixture
def qapp() -> QApplication:
    app = QApplication.instance()
    return app if isinstance(app, QApplication) else QApplication([])


def _wait(app: QApplication, done: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5
    while not done() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    assert done()


@pytest.mark.usefixtures("hub")
def test_added_voice_is_installed_from_the_catalog(qapp: QApplication, tmp_path: Path) -> None:
    entries = [vc.CatalogVoice("ru-RU-SvetlanaNeural", "Svetlana", "edge", "ru", "female", "")]
    window = vc.VoiceCatalogWindow(entries=entries, cache_dir=tmp_path)
    dialog = CommunityDialog(tmp_path, window)
    dialog.changed.connect(window._reload_community)
    dialog._url.setText("nonsense")
    dialog._add.click()
    _wait(qapp, dialog._add.isEnabled)
    assert "huggingface.co" in dialog._status.text()
    dialog._url.setText(REPOSITORY)
    dialog._add.click()
    _wait(qapp, dialog._add.isEnabled)
    assert dialog._repositories.count() == 1

    card = window.cards()[0]
    assert card.voice.name == "ru_RU-irina-medium"
    assert card._status_label.text() == f"huggingface.co/{REPOSITORY}"
    card._download_btn.click()
    _wait(qapp, lambda: card.voice.is_local)
    assert vd.is_voice_intact(card.voice.id, tmp_path)

    dialog._repositories.setCurrentRow(0)
    dialog._remove.click()
    assert window.cards()[0].voice.is_local
    dialog.close()
    window.close()
