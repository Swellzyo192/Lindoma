"""Silero from a folder that was filled on another computer."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")

from PyQt6.QtWidgets import QFileDialog, QMessageBox, QPushButton, QWidget

from lindoma.core.voice_pins import PinnedFile
from lindoma.tts import silero_assets
from lindoma.tts.silero_assets import SileroPackage, Transfer
from lindoma.tts.silero_errors import SileroError
from lindoma.ui.pack_question import ask_install
from lindoma.ui.voice_packs import KOKORO_PACK, SILERO_CIS_PACK, SILERO_PACK, VoicePack

if TYPE_CHECKING:
    from pathlib import Path


def _digest(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()


def _wheel(name: str, platform: str) -> dict[str, str]:
    url = f"https://files.pythonhosted.org/{name}"
    return {"name": name, "url": url, "sha256": _digest(name), "platform": platform}


LOCK = {
    "python": {"url": "https://github.com/python.tar.gz", "sha256": _digest("python.tar.gz")},
    "wheels": [_wheel("a-1-any.whl", "any"), _wheel("b-1+cpu-linux.whl", "linux")],
}
PACKAGE = SileroPackage(
    "Test",
    "MIT",
    "https://example.com/licence",
    PinnedFile("https://models.silero.ai/model.pt", 8, _digest("model.pt")),
)


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Every file contains its own name; the runtime is a folder without programs."""

    def download(_url: str, dest: Path, **_options: object) -> None:
        dest.write_text(dest.name)

    fetch = Mock(side_effect=download)
    monkeypatch.setattr(silero_assets, "stream_artifact", fetch)
    monkeypatch.setattr(silero_assets, "_runtime_lock", Mock(return_value=LOCK))
    monkeypatch.setattr(silero_assets, "_target_system", Mock(return_value="linux"))
    monkeypatch.setattr(silero_assets, "_run", Mock())
    monkeypatch.setattr("venv.EnvBuilder.create", Mock())
    return fetch


@pytest.fixture
def folder(tmp_path: Path, network: Mock) -> Path:
    folder = tmp_path / "Папка для Silero"
    silero_assets.save_files(folder, PACKAGE, "linux", accept_license=True)
    network.side_effect = AssertionError("the network was used")
    return folder


def test_saved_folder_installs_without_network(tmp_path: Path, folder: Path) -> None:
    assert {path.name for path in folder.iterdir()} == {
        "model.pt",
        "a-1-any.whl",
        "b-1+cpu-linux.whl",
        "Test LICENSE.txt",
    }
    cache = tmp_path / "cache"
    model = silero_assets.install(
        cache, PACKAGE, accept_license=True, transfer=Transfer(source=folder)
    )
    assert model.read_text() == "model.pt"
    assert silero_assets.python_path(cache).is_relative_to(cache)
    assert (folder / "model.pt").is_file()


@pytest.mark.parametrize("content", [None, "wrong", "model.pT"])
def test_incomplete_folder_installs_nothing(
    tmp_path: Path, folder: Path, content: str | None
) -> None:
    (folder / "model.pt").unlink()
    if content is not None:
        (folder / "model.pt").write_text(content)
    cache = tmp_path / "cache"
    with pytest.raises(SileroError) as error:
        silero_assets.install(cache, PACKAGE, accept_license=True, transfer=Transfer(source=folder))
    assert error.value.code == "folder_incomplete"
    assert not (cache / "active.txt").exists()
    assert not (cache / "model.pt").exists()


def test_wrong_sized_local_file_is_rejected_before_copy(tmp_path: Path, folder: Path) -> None:
    (folder / "model.pt").write_bytes(b"model.pt" * 2)
    report = Mock()
    with pytest.raises(SileroError) as error:
        silero_assets.install(
            tmp_path / "cache",
            PACKAGE,
            accept_license=True,
            transfer=Transfer(on_progress=report, source=folder),
        )
    assert error.value.code == "folder_incomplete"
    report.assert_not_called()


@pytest.mark.parametrize("redirect", ["model", "folder"])
def test_local_package_is_not_read_through_redirects(
    tmp_path: Path, folder: Path, redirect: str
) -> None:
    if redirect == "model":
        link = folder / "model.pt"
        target = tmp_path / "real.pt"
        link.rename(target)
    else:
        link = tmp_path / "link"
        target = folder
    try:
        link.symlink_to(target, target_is_directory=redirect == "folder")
    except OSError as exc:
        pytest.skip(str(exc))
    source = link if redirect == "folder" else folder
    cache = tmp_path / "cache"
    with pytest.raises(SileroError) as error:
        silero_assets.install(cache, PACKAGE, accept_license=True, transfer=Transfer(source=source))
    assert error.value.code == "folder_incomplete"
    assert not (cache / "active.txt").exists()


def test_too_long_path_stops_before_the_download(
    tmp_path: Path, network: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(silero_assets, "_LONGEST_TORCH_PATH", 300)
    with pytest.raises(SileroError, match="слишком длинный"):
        silero_assets.install(tmp_path, PACKAGE, accept_license=True)
    network.assert_not_called()
    assert not list(tmp_path.glob("runtime-*"))


def test_windows_files_are_saved_on_any_system(tmp_path: Path, network: Mock) -> None:
    silero_assets.save_files(tmp_path, PACKAGE, "windows", accept_license=True)
    names = {path.name for path in tmp_path.iterdir()}
    assert names == {"model.pt", "python.tar.gz", "a-1-any.whl", "Test LICENSE.txt"}
    network.reset_mock()
    (tmp_path / "a-1-any.whl").write_text("damaged")
    silero_assets.save_files(tmp_path, PACKAGE, "windows", accept_license=True)
    network.assert_called_once()
    assert (tmp_path / "a-1-any.whl").read_text() == "a-1-any.whl"


@pytest.mark.usefixtures("network")
def test_saving_needs_the_licence(tmp_path: Path) -> None:
    folder = tmp_path / "kit"
    with pytest.raises(ValueError, match="CC BY-NC-SA"):
        silero_assets.save_files(folder, silero_assets.RU, "windows")
    assert not folder.exists()


@pytest.fixture
def parent() -> QWidget:
    return QWidget()


def _answer(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    def click(box: QMessageBox) -> None:
        (button,) = [b for b in box.findChildren(QPushButton) if b.text().strip("&") == text]
        button.click()

    monkeypatch.setattr(QMessageBox, "exec", click)


@pytest.mark.parametrize("pack", [SILERO_PACK, SILERO_CIS_PACK])
def test_folder_is_asked_with_the_licence(
    parent: QWidget, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pack: VoicePack
) -> None:
    install = Mock()
    monkeypatch.setattr(silero_assets, "install", install)
    _answer(monkeypatch, "Из папки…")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", Mock(return_value=""))
    assert ask_install(parent, pack) is None
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", Mock(return_value=str(tmp_path)))
    chosen = ask_install(parent, pack)
    assert chosen is not None
    with pytest.raises(RuntimeError):
        chosen(tmp_path / "cache", Mock(), Mock())
    assert install.call_args.kwargs["transfer"].source == tmp_path


def test_package_without_a_folder_offers_none(
    parent: QWidget, monkeypatch: pytest.MonkeyPatch
) -> None:
    texts: list[str] = []

    def read(box: QMessageBox) -> None:
        texts.extend(button.text() for button in box.findChildren(QPushButton))

    monkeypatch.setattr(QMessageBox, "exec", read)
    assert ask_install(parent, KOKORO_PACK) is None
    assert len(texts) == 2


@pytest.mark.parametrize("answer", ["Yes", "No"])
def test_consent_is_needed(parent: QWidget, monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    def click(box: QMessageBox) -> None:
        assert "CC BY-NC-SA 4.0" in box.text()
        assert box.defaultButton() is box.button(QMessageBox.StandardButton.No)
        button = box.button(QMessageBox.StandardButton[answer])
        assert button is not None
        button.click()

    monkeypatch.setattr(QMessageBox, "exec", click)
    expected = SILERO_PACK.install if answer == "Yes" else None
    assert ask_install(parent, SILERO_PACK) is expected
