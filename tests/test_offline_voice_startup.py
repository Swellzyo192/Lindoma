"""The cold catalog and startup do not require a live Edge connection."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import Mock

from lindoma.tts.edge_engine import EdgeTTSEngine
from lindoma.user_paths import UserDataPaths
from lindoma.voices.model import VoiceSource
from lindoma.voices.registry import VoiceRegistry

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_empty_cache_has_edge_seed_and_local_engines_without_network(tmp_path, monkeypatch):
    def unexpected_request(*args):
        raise AssertionError("offline registry unexpectedly tried to reach Edge")

    monkeypatch.setattr(EdgeTTSEngine, "_fetch_raw_voices", unexpected_request)
    voices = VoiceRegistry(user_paths=UserDataPaths(root=tmp_path, portable=True))
    assert set(voices.available_sources) == {
        VoiceSource.PIPER,
        VoiceSource.KOKORO,
        VoiceSource.KOKORO_RU,
        VoiceSource.EDGE,
        VoiceSource.SILERO,
        VoiceSource.SILERO_CIS,
    }
    assert voices.get_voices_by_source(VoiceSource.EDGE)
    assert voices.get_voices_by_source(VoiceSource.PIPER)
    assert voices.get_voices_by_source(VoiceSource.KOKORO)


def test_refresh_is_background_caches_result_and_runs_once(tmp_path, monkeypatch):
    requested = threading.Event()
    release = threading.Event()
    calls = []

    def paused_request(engine):
        calls.append(threading.current_thread())
        requested.set()
        if not release.wait(5):
            raise TimeoutError("test did not release network fake")
        return [{"ShortName": "en-US-TestNeural", "Gender": "Male"}]

    monkeypatch.setattr(EdgeTTSEngine, "_fetch_raw_voices", paused_request)
    paths = UserDataPaths(root=tmp_path, portable=True)
    voices = VoiceRegistry(user_paths=paths)
    completion = voices.start_edge_refresh()
    try:
        assert requested.wait(5)
        assert not completion.is_set()
        assert voices.start_edge_refresh() is completion
        # While the fake transport is blocked, the UI can still read the snapshot.
        assert voices.get_voices_by_source(VoiceSource.EDGE)
        assert voices.get_voice_by_id("en-US-TestNeural") is None
    finally:
        release.set()
    assert completion.wait(5)
    assert calls and calls == [calls[0]] and calls[0] is not threading.current_thread()
    assert voices.edge_catalog_refreshed
    assert voices.get_voice_by_id("en-US-TestNeural") is not None
    assert VoiceRegistry(user_paths=paths).get_voice_by_id("en-US-TestNeural") is not None


def test_failed_refresh_leaves_seed_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unavailable = Mock(side_effect=ConnectionError("controlled offline failure"))
    monkeypatch.setattr(EdgeTTSEngine, "_fetch_raw_voices", unavailable)
    voices = VoiceRegistry(user_paths=UserDataPaths(root=tmp_path, portable=True))
    before = [v.id for v in voices.get_voices_by_source(VoiceSource.EDGE)]
    assert voices.start_edge_refresh().wait(5)
    assert before
    assert [v.id for v in voices.get_voices_by_source(VoiceSource.EDGE)] == before
    assert not voices.edge_catalog_refreshed

    voice = {"ShortName": "en-US-TestNeural"}
    monkeypatch.setattr(EdgeTTSEngine, "_fetch_raw_voices", Mock(return_value=[voice]))
    assert voices.start_edge_refresh().wait(5)
    assert voices.edge_catalog_refreshed


def test_windows_do_not_contact_edge_by_themselves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PyQt6.QtWidgets import QApplication

    from lindoma.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    refresh = Mock()
    monkeypatch.setattr(EdgeTTSEngine, "refresh_voices", refresh)
    window = MainWindow(VoiceRegistry(user_paths=UserDataPaths(root=tmp_path, portable=True)))
    try:
        window.show()
        window.tabs.setCurrentWidget(window.library_page)
        app.processEvents()
        assert window.voice_picker is not None
        refresh.assert_not_called()
    finally:
        window.close()
        app.processEvents()


def test_portable_entry_point_opens_offline_on_cold_start(tmp_path):
    root = tmp_path / "cold portable root"
    root.mkdir()
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
        "PYTHONPATH": str(ROOT / "src"),
        "QT_QPA_PLATFORM": "offscreen",
        "LINDOMA_GUI_SMOKE": "1",
    }
    # Forbid the foreground network call rather than trusting the machine
    # to be offline. Use the same CLI and window path as the portable launcher.
    command = (
        "import sys; import lindoma.core; "
        "from lindoma.tts.edge_engine import EdgeTTSEngine; "
        "EdgeTTSEngine._fetch_raw_voices = "
        "lambda *args: (_ for _ in ()).throw(ConnectionError('offline')); "
        "from lindoma.cli import main; "
        "sys.argv = ['lindoma', '--gui', '--portable', sys.argv[1]]; main()"
    )
    result = subprocess.run(
        [sys.executable, "-c", command, str(root)],
        env=env,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "GUI_READY window=LindomaApp visible=True" in result.stdout


def test_picker_background_update_preserves_filter(tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QApplication

    from lindoma.ui.voice_picker import VoicePicker

    monkeypatch.setattr(
        EdgeTTSEngine,
        "_fetch_raw_voices",
        lambda engine: [{"ShortName": "en-US-TestNeural", "Gender": "Male"}],
    )
    app = QApplication.instance() or QApplication([])
    voices = VoiceRegistry(user_paths=UserDataPaths(root=tmp_path, portable=True))
    picker = VoicePicker(voices)
    try:
        assert picker._edge_button.isHidden()
        picker.source_combo.setCurrentText("edge")
        assert not picker._edge_button.isHidden()
        picker._edge_button.click()
        picker.source_combo.setCurrentText("piper")
        assert picker._edge_refresh_done.wait(5)
        picker._apply_edge_refresh()
        assert picker.source_combo.currentText() == "piper"
        assert not picker._catalog_timer.isActive()
        assert voices.get_voice_by_id("en-US-TestNeural") is not None
    finally:
        picker.close()
        app.processEvents()
