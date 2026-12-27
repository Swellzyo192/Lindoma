"""Offline folder round trips use fixture bytes and never launch a model."""
from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import Mock, patch
import venv

import pytest

from lindoma.tts import silero_assets as assets
from lindoma.tts.silero_offline_kit import OfflineKitError, RuntimeLock, WheelArtifact


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize("family,system,flat", [
    ("cis", "windows", True), ("ru", "linux", False),
    ("ru", "windows", False), ("cis", "linux", True),
])
def test_cli_save_and_install_without_network(
    family: str, system: str, flat: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(assets, "_install_target", lambda: system)
    monkeypatch.setattr(assets.platform, "machine", lambda: "x86_64")
    model_url = assets.CIS_URL if family == "cis" else assets.MODEL_URL
    content = {model_url: b"model-only", "py": b"fake interpreter archive"}
    wheels: list[WheelArtifact] = []
    for label in ("windows", "linux", "any"):
        url = "dep-" + label
        data = label.encode()
        wheels.append({"url": url, "sha256": _digest(data), "size": len(data), "platform": label,
                       "name": f"{url.replace('-', '_')}-1-py3-none-any.whl"})
        content[url] = data
    lock: RuntimeLock = {"schema_version": 1, "python": {"url": "py", "sha256": _digest(content["py"])}, "wheels": wheels}
    monkeypatch.setattr(assets, "_runtime_lock", lambda cis: lock)
    monkeypatch.setattr(assets, "CIS_BYTES", len(content[model_url]))
    monkeypatch.setattr(assets, "CIS_SHA256" if family == "cis" else "MODEL_SHA256", _digest(content[model_url]))

    def fetch(url: str, dest: Path, **kwargs: object) -> int:
        data = content[url]
        assert kwargs["expected_sha256"] == _digest(data)
        assert kwargs["pinned_runtime_transfer"] is True
        return dest.write_bytes(data)

    monkeypatch.setattr(assets, "stream_artifact", fetch)
    folder = tmp_path / "portable-inputs"
    common = ["--package", family, "--accept-license", "--portable", str(tmp_path / "test-portable")]
    assert assets.main([*common, "--save-to", str(folder), "--system", system]) == 0
    assert (folder / "python.tar.gz").exists() == (system == "windows")
    assert (folder / "LICENSE-CIS.txt").exists() == (family == "cis")
    assert {p.name for p in (folder / "wheels").iterdir()} == {w["name"] for w in wheels if w["platform"] in (system, "any")}
    if flat:
        for wheel in (folder / "wheels").iterdir():
            wheel.rename(folder / wheel.name)
        (folder / "wheels").rmdir()
    (folder / "ignore.py").write_text("raise RuntimeError('not a package component')")

    def make_exe(generation: Path) -> None:
        exe = assets._exe(generation)
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b"verified test executable")

    def unpack(archive: Path, generation: Path, check: object) -> None:
        assert archive.read_bytes() == content["py"] and folder not in archive.parents
        make_exe(generation)

    def create(builder: venv.EnvBuilder, generation: Path) -> None:
        make_exe(generation)

    monkeypatch.setattr(assets, "_unpack_python", unpack)
    monkeypatch.setattr(venv.EnvBuilder, "create", create)
    run = Mock()
    monkeypatch.setattr(assets, "_run", run)
    monkeypatch.setattr(assets, "stream_artifact", Mock(side_effect=AssertionError("offline install opened the network")))
    assert assets.main([*common, "--from-folder", str(folder)]) == 0
    pip_args, probe = [c.args[0] for c in run.call_args_list]
    assert "--no-index" in pip_args and "--require-hashes" in pip_args
    assert folder not in Path(pip_args[0]).parents and folder not in Path(probe[0]).parents
    assert ("--probe" in probe) == (family == "cis")

    run.reset_mock()
    next((folder if flat else folder / "wheels").glob("dep_any-*.whl")).write_bytes(b"bad")
    with pytest.raises(SystemExit, match="1"):
        assets.main([*common, "--from-folder", str(folder)])
    run.assert_not_called()


def test_cli_requires_consent_new_destination_and_valid_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(assets, "stream_artifact", Mock(side_effect=AssertionError("no downloads permitted")))
    folder = tmp_path / "folder"
    with pytest.raises(SystemExit, match="1"):
        assets.main(["--save-to", str(folder)])
    assert not folder.exists()
    folder.mkdir()
    sentinel = folder / "keep"
    sentinel.write_text("untouched")
    with pytest.raises(SystemExit, match="1"):
        assets.main(["--save-to", str(folder), "--accept-license"])
    assert sentinel.read_text() == "untouched"
    with pytest.raises(SystemExit, match="2"):
        assets.main(["--from-folder", str(folder), "--save-to", str(folder)])
    with pytest.raises(OfflineKitError):
        assets.install(tmp_path, from_folder=folder, accept_license=True, _device="cuda")
    with pytest.raises(OfflineKitError):
        assets.install(tmp_path, from_folder=folder, accept_license=True, offline_kit=folder)


@pytest.mark.parametrize("language,voice,label", [
    ("ru", "silero_ru_aidar", "Установить из папки без сети…"),
    ("en", "silero_cis_ru_aigul", "Install offline from folder…"),
])
def test_catalog_click_selects_local_job_only(
    language: str, voice: str, label: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("PyQt6.QtWidgets")
    from PyQt6.QtWidgets import QFileDialog, QMessageBox
    from lindoma.ui import i18n, voice_catalog as gui

    monkeypatch.setattr(i18n, "_active", language)
    entry = gui.CatalogVoice(voice, "Test", "silero", "ru", "neutral", "high")
    monkeypatch.setattr(assets, "bundled_v56_kit", lambda: None)
    card = gui.VoicePackageCard([entry], cache_dir=tmp_path, previews_dir=tmp_path)
    try:
        assert card.folder_button.text() == label and card.folder_button.accessibleName() == label
        with patch.object(card._downloads, "start", return_value=True) as start, patch.object(QFileDialog, "getExistingDirectory") as chooser:
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
                card.folder_button.click()
                chooser.assert_not_called()
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                chooser.return_value = ""
                card.folder_button.click()
                start.assert_not_called()
                chooser.return_value = str(tmp_path)
                card.folder_button.click()
                start.assert_called_once_with(card._transfer_key, None, from_folder=tmp_path)
    finally:
        card.close()


def test_catalog_manager_routes_folder_to_worker_once(tmp_path: Path) -> None:
    pytest.importorskip("PyQt6.QtWidgets")
    from PyQt6.QtWidgets import QApplication
    from lindoma.ui import voice_catalog as gui
    from lindoma.tts.silero_engine import CIS_VOICE_IDS, SileroEngine

    app = QApplication.instance()
    assert isinstance(app, QApplication)
    manager = gui._CatalogDownloads(app)
    key = (tmp_path, gui._CIS_PACK)
    with patch.object(gui._DownloadThread, "start"), patch.object(assets, "install") as install, patch.object(SileroEngine, "is_ready", return_value=True):
        assert not manager.start(key, None, local_model=tmp_path, from_folder=tmp_path)
        assert not manager.start(key, "https://example.invalid", from_folder=tmp_path)
        assert manager.start(key, None, from_folder=tmp_path)
        assert not manager.start(key, None, from_folder=tmp_path)
        manager._jobs[key].run()
        install.assert_called_once()
        assert install.call_args.args == (tmp_path,)
        kwargs = install.call_args.kwargs
        assert kwargs["voice_id"] in CIS_VOICE_IDS and kwargs["accept_license"] is True
        assert kwargs["from_folder"] == tmp_path and "offline_kit" not in kwargs and "local_model" not in kwargs
    manager._jobs.clear()
    manager._timer.stop()
    manager.deleteLater()
