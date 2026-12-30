"""Tests for ``lindoma.ui.voice_catalog``.

Covers the catalog model helpers, the per-voice card (badges, preview caching,
download state transitions) and the filterable grid window. Engines and the
audio player are injected as fakes so nothing touches the network or the sound
card, and the index copy seed is neutralised for hermeticity.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

Qt = pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")
from PyQt6.QtWidgets import QApplication

from lindoma.ui import voice_catalog as vc
from lindoma.ui.voice_catalog import (
    CatalogVoice,
    VoiceCatalogCard,
    VoiceCatalogWindow,
    catalog_signals,
    display_name,
    preview_text,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from lindoma.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication(sys.argv)
    yield app


def _cv(
    voice_id,
    engine="piper",
    language="ru",
    gender="female",
    quality="medium",
    size_mb=60.0,
    is_local=False,
    download_url=None,
    name=None,
):
    return CatalogVoice(
        id=voice_id,
        name=name if name is not None else voice_id,
        engine=engine,
        language=language,
        gender=gender,
        quality=quality,
        size_mb=size_mb,
        download_url=download_url,
        is_local=is_local,
    )


def _wav():
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(b"\0" * 64)
    return buf.getvalue()


class _FakeEngine:
    """Records speak() calls and returns canned WAV bytes."""

    def __init__(self, audio: bytes | None = None):
        self.calls = []
        self._audio = audio if audio is not None else _wav()

    def speak(self, text, voice_id):
        self.calls.append((text, voice_id))
        return self._audio


@pytest.fixture
def fake_index_copy(monkeypatch):
    """Neutralise the best-effort index seed so windows stay hermetic."""
    monkeypatch.setattr(vc.voice_downloader, "ensure_voice_index_copy", lambda: None)


class TestPreviewText:
    def test_russian(self):
        assert preview_text("ru_RU") == "Привет, это тест голоса"

    def test_russian_lowercase(self):
        assert preview_text("ru") == "Привет, это тест голоса"

    def test_english(self):
        assert preview_text("en_US") == "Hello, this is a voice test"

    def test_empty_defaults_english(self):
        assert preview_text("") == "Hello, this is a voice test"


class TestDisplayName:
    def test_piper_title(self):
        assert display_name("ru_RU-irina-medium", "piper") == "Irina"

    def test_edge_strips_neural_suffix(self):
        assert display_name("ru-RU-SvetlanaNeural", "edge") == "Svetlana"

    def test_edge_strips_multilingual(self):
        assert display_name("en-US-JennyMultilingualNeural", "edge") == "Jenny"


class TestCatalogVoiceFromMetadata:
    def test_maps_fields(self):
        meta = MagicMock()
        meta.engine = "piper"
        meta.voice_id = "ru_RU-irina-medium"
        meta.language = "ru"
        meta.gender = "female"
        meta.quality = "medium"
        meta.download_size_mb = 61.5
        meta.download_url = "https://x/y.onnx"
        meta.tags = ["a"]
        entry = vc.catalog_voice_from_metadata(meta)
        assert entry.id == "ru_RU-irina-medium"
        assert entry.engine == "piper"
        assert entry.size_mb == 61.5
        assert entry.is_local is False
        assert entry.name == "Irina"


class TestVoiceCatalogCard:
    def test_edge_card_hides_download_shows_cloud(self, qapp):
        card = VoiceCatalogCard(_cv("ru-RU-SvetlanaNeural", engine="edge"))
        assert card._download_btn.isHidden()
        assert not card._cloud_badge.isHidden()

    def test_piper_card_shows_download_hides_cloud(self, qapp):
        card = VoiceCatalogCard(_cv("ru_RU-irina-medium", engine="piper"))
        assert not card._download_btn.isHidden()
        assert card._cloud_badge.isHidden()

    def test_installed_piper_shows_check_and_hides_download(self, qapp):
        card = VoiceCatalogCard(_cv("ru_RU-irina-medium", engine="piper", is_local=True))
        assert card._installed_label.text() == "✅"
        assert card._download_btn.isHidden()

    def test_not_installed_piper_has_no_check(self, qapp):
        card = VoiceCatalogCard(_cv("ru_RU-irina-medium", engine="piper", is_local=False))
        assert card._installed_label.text() == ""

    def test_size_label_shown_for_piper(self, qapp):
        card = VoiceCatalogCard(_cv("ru_RU-irina-medium", engine="piper", size_mb=61.5))
        assert "61.5" in card._size_label.text()

    def test_size_label_hidden_for_edge(self, qapp):
        card = VoiceCatalogCard(_cv("ru-RU-SvetlanaNeural", engine="edge", size_mb=0))
        assert card._size_label.isHidden()

    def test_preview_plays_and_caches(self, qapp, tmp_path):
        engine = _FakeEngine(_wav())
        previews = tmp_path / "previews"
        card = VoiceCatalogCard(
            _cv("ru_RU-irina-medium", engine="piper", is_local=True),
            piper_engine=engine,
            previews_dir=previews,
            player=lambda audio: None,
        )
        card._on_preview()
        _wait_for(qapp, card._preview_btn.isEnabled)
        assert engine.calls == [("Привет, это тест голоса", "ru_RU-irina-medium")]
        cache = previews / "ru_RU-irina-medium.wav"
        assert cache.is_file()
        assert cache.read_bytes() == _wav()

    def test_preview_uses_cache_on_second_call(self, qapp, tmp_path):
        engine = _FakeEngine(_wav())
        previews = tmp_path / "previews"
        card = VoiceCatalogCard(
            _cv("ru_RU-irina-medium", engine="piper", is_local=True),
            piper_engine=engine,
            previews_dir=previews,
            player=lambda audio: None,
        )
        card._on_preview()
        _wait_for(qapp, card._preview_btn.isEnabled)
        card._on_preview()
        _wait_for(qapp, card._preview_btn.isEnabled)
        assert len(engine.calls) == 1

    def test_preview_player_receives_audio(self, qapp, tmp_path):
        played = []
        engine = _FakeEngine(_wav())
        card = VoiceCatalogCard(
            _cv("ru-RU-SvetlanaNeural", engine="edge"),
            edge_engine=engine,
            previews_dir=tmp_path / "previews",
            player=lambda audio: played.append(audio),
        )
        card._on_preview()
        _wait_for(qapp, card._preview_btn.isEnabled)
        assert played == [_wav()]
        assert engine.calls == [("Привет, это тест голоса", "ru-RU-SvetlanaNeural")]

    @pytest.mark.usefixtures("qapp")
    def test_on_downloaded_marks_installed_and_notifies(self) -> None:
        notified: list[str] = []
        card = VoiceCatalogCard(_cv("ru_RU-irina-medium", engine="piper", is_local=False))
        card.voice_installed.connect(notified.append)
        card._on_downloaded()
        assert card._voice.is_local is True
        assert card._installed_label.text() == "✅"
        assert card._download_btn.isHidden()
        assert notified == ["ru_RU-irina-medium"]

    def test_on_progress_updates_status(self, qapp):
        card = VoiceCatalogCard(_cv("ru_RU-irina-medium", engine="piper"))
        card._on_progress(50.0, 30.0, 60.0)
        assert card._progress.value() == 50
        assert "50%" in card._status_label.text()

    def test_on_download_failed_reenables_button(self, qapp):
        card = VoiceCatalogCard(_cv("ru_RU-irina-medium", engine="piper"))
        card._download_btn.setEnabled(False)
        card._on_download_failed("boom")
        assert card._download_btn.isEnabled()
        assert "ошибка" in card._status_label.text()

    def test_edge_card_has_visible_selected_button(self, qapp):
        card = VoiceCatalogCard(_cv("ru-RU-SvetlanaNeural", engine="edge"))
        assert not card._select_btn.isHidden()
        assert card._select_btn.text() == "Выбрать"

    def test_installed_piper_card_has_visible_selected_button(self, qapp):
        card = VoiceCatalogCard(_cv("ru_RU-irina-medium", engine="piper", is_local=True))
        assert not card._select_btn.isHidden()

    def test_not_installed_piper_card_hides_selected_button(self, qapp):
        card = VoiceCatalogCard(_cv("ru_RU-irina-medium", engine="piper", is_local=False))
        assert card._select_btn.isHidden()

    def test_select_button_emits_voice_selected(self, qapp):
        card = VoiceCatalogCard(_cv("ru-RU-SvetlanaNeural", engine="edge"))
        received = []
        card.voice_selected.connect(received.append)
        card._on_select()
        assert received == ["ru-RU-SvetlanaNeural"]

    def test_on_downloaded_shows_selected_button(self, qapp):
        card = VoiceCatalogCard(_cv("ru_RU-irina-medium", engine="piper", is_local=False))
        assert card._select_btn.isHidden()
        card._on_downloaded()
        assert not card._select_btn.isHidden()


@pytest.fixture
def window(qapp, fake_index_copy, tmp_path):
    """Window over a fixed, fully-determined entry set."""
    entries = [
        _cv("p-ru-fem", engine="piper", language="ru", gender="female", quality="medium"),
        _cv("p-en-mal", engine="piper", language="en", gender="male", quality="high"),
        _cv("e-ru-fem", engine="edge", language="ru", gender="female", quality="high"),
        _cv("e-en-mal", engine="edge", language="en", gender="male", quality="medium"),
    ]
    return VoiceCatalogWindow(
        entries=entries,
        piper_engine=_FakeEngine(),
        edge_engine=_FakeEngine(),
        player=lambda audio: None,
        cache_dir=tmp_path / "cache",
        previews_dir=tmp_path / "previews",
    )


class TestVoiceCatalogWindow:
    def test_shows_all_entries(self, window):
        assert window.card_count() == 4

    def test_count_label(self, window: VoiceCatalogWindow) -> None:
        assert window._count_label.text() == "Найдено голосов: 4"

    def test_search_filters(self, window):
        window._search.setText("p-ru")
        assert window.card_count() == 1
        assert window.cards()[0].voice.id == "p-ru-fem"

    def test_search_no_match(self, window):
        window._search.setText("zzz-nope")
        assert window.card_count() == 0

    def test_engine_filter_piper(self, window: VoiceCatalogWindow) -> None:
        window._engine_combo.setCurrentIndex(window._engine_combo.findData("piper"))
        assert window.card_count() == 2
        assert all(c.voice.engine == "piper" for c in window.cards())

    def test_engine_filter_edge(self, window: VoiceCatalogWindow) -> None:
        window._engine_combo.setCurrentIndex(window._engine_combo.findData("edge"))
        assert window.card_count() == 2
        assert all(c.voice.engine == "edge" for c in window.cards())

    def test_language_filter(self, window):
        idx = window._language_combo.findData("ru")
        window._language_combo.setCurrentIndex(idx)
        assert window.card_count() == 2
        assert all(c.voice.language == "ru" for c in window.cards())

    def test_gender_filter(self, window):
        idx = window._gender_combo.findData("female")
        window._gender_combo.setCurrentIndex(idx)
        assert window.card_count() == 2
        assert all(c.voice.gender == "female" for c in window.cards())

    def test_quality_filter(self, window):
        idx = window._quality_combo.findData("high")
        window._quality_combo.setCurrentIndex(idx)
        assert window.card_count() == 2
        assert all(c.voice.quality == "high" for c in window.cards())

    def test_combined_filters(self, window: VoiceCatalogWindow) -> None:
        window._engine_combo.setCurrentIndex(window._engine_combo.findData("piper"))
        idx = window._gender_combo.findData("female")
        window._gender_combo.setCurrentIndex(idx)
        assert window.card_count() == 1
        assert window.cards()[0].voice.id == "p-ru-fem"

    def test_reset_filter_restores_all(self, window: VoiceCatalogWindow) -> None:
        window._engine_combo.setCurrentIndex(window._engine_combo.findData("piper"))
        assert window.card_count() == 2
        window._engine_combo.setCurrentIndex(0)
        assert window.card_count() == 4


class TestInstalledSignal:
    def test_on_voice_installed_emits_and_marks_local(self, window):
        received = []
        catalog_signals.voice_installed.connect(received.append)
        try:
            window._on_voice_installed("p-ru-fem")
            assert received == ["p-ru-fem"]
            entry = next(e for e in window._entries if e.id == "p-ru-fem")
            assert entry.is_local is True
        finally:
            catalog_signals.voice_installed.disconnect(received.append)


class TestSelectedSignal:
    def test_on_voice_selected_emits_window_and_module_signals(self, window):
        win_received = []
        mod_received = []
        window.voice_selected.connect(win_received.append)
        catalog_signals.voice_selected.connect(mod_received.append)
        try:
            window._on_voice_selected("e-ru-fem")
            assert win_received == ["e-ru-fem"]
            assert mod_received == ["e-ru-fem"]
        finally:
            window.voice_selected.disconnect(win_received.append)
            catalog_signals.voice_selected.disconnect(mod_received.append)

    def test_card_select_re_emits_through_window(self, window):
        received = []
        window.voice_selected.connect(received.append)
        card = next(c for c in window.cards() if c.voice.engine == "edge")
        card._on_select()
        assert received == [card.voice.id]


class TestMainWindowButton:
    def test_catalog_button_of_the_session_opens_the_catalog_page(
        self, main_window: MainWindow
    ) -> None:
        main_window._open_simple_mode()
        main_window._session().voice.catalog_button.click()
        assert main_window.tabs.currentWidget() is main_window.catalog_page
        assert main_window.catalog_page.widget() is main_window._catalog_window


def _dropdown_ids(list_widget):
    """Voice ids currently shown in a simple-mode dropdown (UserRole payload)."""
    from PyQt6.QtCore import Qt

    return [list_widget.item(i).data(Qt.ItemDataRole.UserRole) for i in range(list_widget.count())]


@pytest.fixture
def main_window(qapp, monkeypatch):
    """Return a MainWindow with audio devices neutralised."""
    from lindoma.core import audio_devices
    from lindoma.ui.main_window import MainWindow

    monkeypatch.setattr(audio_devices, "load_output_device", lambda path=None: "")
    monkeypatch.setattr(audio_devices, "list_output_devices", lambda *a, **k: [])
    monkeypatch.setattr(audio_devices, "save_output_device", lambda name, path=None: None)
    registry = MagicMock()
    registry.list_voices.return_value = []
    return MainWindow(registry)


class TestCatalogCardSignal:
    def test_card_emits_voice_installed_on_download(self, qapp):
        card = VoiceCatalogCard(_cv("ru_RU-irina-medium", engine="piper"))
        received = []
        card.voice_installed.connect(received.append)
        card._on_downloaded()
        assert received == ["ru_RU-irina-medium"]

    def test_card_signal_drives_window_handler(self, qapp, fake_index_copy, tmp_path):
        """A card download completion re-emits through the window signal."""
        entries = [_cv("ru_RU-irina-medium", engine="piper")]
        window = VoiceCatalogWindow(
            entries=entries,
            piper_engine=_FakeEngine(),
            edge_engine=_FakeEngine(),
            player=lambda audio: None,
            cache_dir=tmp_path / "cache",
            previews_dir=tmp_path / "previews",
        )
        received = []
        window.voice_installed.connect(received.append)
        card = window.cards()[0]
        card._on_downloaded()
        assert received == ["ru_RU-irina-medium"]
        assert entries[0].is_local is True


class TestMainWindowSimpleMode:
    def test_session_opens_on_the_stream_page(
        self, main_window: MainWindow, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from lindoma.ui import simple_mode as sm

        state: dict[str, object] = {"drop_counts": {}, "sound_delay_s": None}
        monkeypatch.setattr(sm, "SimpleModeController", type("FakeCtrl", (MagicMock,), state))
        main_window._open_simple_mode()
        assert main_window.tabs.currentWidget() is main_window.workspace
        assert main_window._simple_window is not None
        main_window._simple_window.close()

    def test_open_simple_mode_binds_controller_to_queue_panel(
        self, main_window: MainWindow, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Opening simple mode wires its controller into the queue panel."""
        from lindoma.ui import simple_mode as sm

        monkeypatch.setattr(sm, "SimpleModeController", type("FakeCtrl", (MagicMock,), {}))
        recorder = MagicMock()
        main_window.queue_panel = recorder
        main_window._open_simple_mode()
        recorder.set_controller.assert_called_once_with(main_window._session().controller)
        main_window._session().close()

    def test_open_voice_catalog_creates_window(self, main_window, monkeypatch):
        from lindoma.ui import voice_catalog as catalog_module

        tiny = [_cv("p-ru-fem", engine="piper")]
        monkeypatch.setattr(
            catalog_module,
            "VoiceCatalogWindow",
            lambda parent=None: VoiceCatalogWindow(
                entries=list(tiny),
                parent=parent,
                piper_engine=_FakeEngine(),
                edge_engine=_FakeEngine(),
                player=lambda audio: None,
            ),
        )
        main_window._open_voice_catalog()
        assert main_window._catalog_window is not None
        assert main_window._catalog_window.card_count() == 1


class TestCatalogSimpleModeIntegration:
    def test_install_via_catalog_refreshes_simple_dropdown(self, main_window):
        """End-to-end: catalog install → MainWindow → simple dropdown update."""
        from lindoma.core.runtime import VoiceOption
        from lindoma.ui.simple_mode import SimpleModeWindow

        edge = VoiceOption("ru-RU-SvetlanaNeural", "Светлана (Edge, RU, облако)", "edge")
        piper = VoiceOption("ru_RU-irina-medium", "Ирина (Piper, RU, локально)", "piper")

        controller = MagicMock()
        controller.running = False
        controller.list_voices.return_value = [edge]
        simple = SimpleModeWindow(controller=controller)
        main_window._simple_window = simple

        assert _dropdown_ids(simple._voice_list) == ["ru-RU-SvetlanaNeural"]

        main_window._open_voice_catalog()
        catalog = main_window._catalog_window
        assert catalog is not None

        controller.list_voices.return_value = [edge, piper]
        catalog._on_voice_installed("ru_RU-irina-medium")

        assert "ru_RU-irina-medium" in _dropdown_ids(simple._voice_list)
        simple.close()

    def test_handler_is_noop_when_simple_window_absent(self, main_window):
        """Installing a voice before opening simple mode must not raise."""
        main_window._simple_window = None
        main_window._on_catalog_voice_installed("ru_RU-irina-medium")  # no raise

    def test_select_voice_chooses_matching_row(self, main_window):
        from PyQt6.QtCore import Qt

        from lindoma.core.runtime import VoiceOption
        from lindoma.ui.simple_mode import SimpleModeWindow

        edge = VoiceOption("ru-RU-SvetlanaNeural", "Светлана (Edge, RU, облако)", "edge")
        piper = VoiceOption("ru_RU-irina-medium", "Ирина (Piper, RU, локально)", "piper")
        controller = MagicMock()
        controller.running = False
        controller.list_voices.return_value = [edge, piper]
        simple = SimpleModeWindow(controller=controller)
        try:
            simple.select_voice("ru_RU-irina-medium")
            current = simple._voice_list.currentItem()
            assert current is not None
            assert current.data(Qt.ItemDataRole.UserRole) == "ru_RU-irina-medium"
        finally:
            simple.close()

    def test_select_voice_unknown_id_is_noop(self, main_window):
        from lindoma.core.runtime import VoiceOption
        from lindoma.ui.simple_mode import SimpleModeWindow

        edge = VoiceOption("ru-RU-SvetlanaNeural", "Светлана (Edge, RU, облако)", "edge")
        controller = MagicMock()
        controller.running = False
        controller.list_voices.return_value = [edge]
        simple = SimpleModeWindow(controller=controller)
        try:
            before = simple._voice_list.currentRow()
            simple.select_voice("does-not-exist")
            assert simple._voice_list.currentRow() == before
        finally:
            simple.close()

    def test_catalog_select_updates_simple_dropdown(self, main_window, monkeypatch):
        """End-to-end: catalog Selected button → MainWindow → simple dropdown selection."""
        from PyQt6.QtCore import Qt

        from lindoma.core.runtime import VoiceOption
        from lindoma.ui import voice_catalog as catalog_module
        from lindoma.ui.simple_mode import SimpleModeWindow

        tiny = [
            _cv("ru-RU-SvetlanaNeural", engine="edge"),
            _cv("ru_RU-irina-medium", engine="piper", is_local=True),
        ]
        monkeypatch.setattr(
            catalog_module,
            "VoiceCatalogWindow",
            lambda parent=None: VoiceCatalogWindow(
                entries=list(tiny),
                parent=parent,
                piper_engine=_FakeEngine(),
                edge_engine=_FakeEngine(),
                player=lambda audio: None,
            ),
        )

        edge = VoiceOption("ru-RU-SvetlanaNeural", "Светлана (Edge, RU, облако)", "edge")
        piper = VoiceOption("ru_RU-irina-medium", "Ирина (Piper, RU, локально)", "piper")
        controller = MagicMock()
        controller.running = False
        controller.list_voices.return_value = [edge, piper]
        simple = SimpleModeWindow(controller=controller)
        main_window._simple_window = simple
        try:
            main_window._open_voice_catalog()
            catalog = main_window._catalog_window
            assert catalog is not None
            card = next(c for c in catalog.cards() if c.voice.id == "ru-RU-SvetlanaNeural")
            card._on_select()
            current = simple._voice_list.currentItem()
            assert current.data(Qt.ItemDataRole.UserRole) == "ru-RU-SvetlanaNeural"
        finally:
            simple.close()


def _wait_for(qapp, condition, timeout=3.0):
    import time

    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.005)
    assert condition()


def test_download_survives_filter_and_window_destruction(
    qapp, monkeypatch, tmp_path, fake_index_copy
):
    import threading

    from PyQt6 import sip
    from PyQt6.QtCore import QCoreApplication, QEvent

    started = threading.Event()
    release = threading.Event()
    calls = []

    def download(voice_id, target, _url, *, on_progress, check_cancelled):
        check_cancelled()
        calls.append(voice_id)
        on_progress(40, 4, 10)
        started.set()
        if not release.wait(3):
            raise TimeoutError("test did not release download")
        target.mkdir(parents=True, exist_ok=True)
        for ending in (".onnx", ".onnx.json"):
            (target / (voice_id + ending)).write_bytes(b"test")

    monkeypatch.setattr(vc.voice_downloader, "download_voice", download)
    voice_id = "en_US-catalogfixture-medium"
    window = VoiceCatalogWindow(entries=[_cv(voice_id)], cache_dir=tmp_path)
    window.show()
    old_card = window.cards()[0]
    key = window._downloads.key(tmp_path, voice_id)
    try:
        old_card._on_download()
        _wait_for(qapp, started.is_set)
        _wait_for(qapp, lambda: old_card._progress.value() == 40)
        window._search.setText("non-matching")
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert sip.isdeleted(old_card)
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert sip.isdeleted(window)

        reopened = VoiceCatalogWindow(entries=[_cv(voice_id)], cache_dir=tmp_path)
        installed = []
        reopened.voice_installed.connect(installed.append)
        card = reopened.cards()[0]
        assert card._progress.value() == 40
        assert not card._download_btn.isEnabled()
        card._on_download()
        release.set()
        _wait_for(qapp, lambda: installed == [voice_id])
        assert calls == [voice_id]
        assert card.voice.is_local
        assert card._download_btn.isHidden()
        assert reopened._downloads.snapshot(key) is None
        reopened.close()
    finally:
        release.set()
        _wait_for(qapp, lambda: vc._catalog_downloads().snapshot(key) is None)


def test_failed_download_is_retryable_and_not_installed(
    qapp, monkeypatch, tmp_path, fake_index_copy
):
    def download(*_args, **_kwargs):
        raise OSError("connection lost")

    monkeypatch.setattr(vc.voice_downloader, "download_voice", download)
    voice_id = "ru_RU-irina-medium"
    window = VoiceCatalogWindow(entries=[_cv(voice_id)], cache_dir=tmp_path)
    installed = []
    window.voice_installed.connect(installed.append)
    card = window.cards()[0]
    card._on_download()
    _wait_for(qapp, card._download_btn.isEnabled)
    assert "connection lost" in card._status_label.text()
    assert not card.voice.is_local
    assert installed == []


def test_kokoro_preview_routes_locally_off_ui_thread(qapp, fake_index_copy, tmp_path):
    import threading

    from PyQt6 import sip
    from PyQt6.QtCore import QCoreApplication, QEvent

    calls = []
    release = threading.Event()
    started = threading.Event()

    class SlowLocalEngine:
        def speak(self, text, voice_id):
            calls.append((voice_id, threading.current_thread()))
            started.set()
            if not release.wait(3):
                raise TimeoutError("test did not release preview")
            return _wav()

    edge = _FakeEngine()
    played = []
    window = VoiceCatalogWindow(
        entries=[_cv("af_heart", engine="kokoro", is_local=True)],
        kokoro_engine=SlowLocalEngine(),
        edge_engine=edge,
        previews_dir=tmp_path,
        player=played.append,
    )
    window._engine_combo.setCurrentIndex(window._engine_combo.findData("kokoro"))
    old = window.cards()[0]
    assert old._download_btn.isHidden()
    assert old._cloud_badge.isHidden()
    assert not old._select_btn.isHidden()
    try:
        old._on_preview()
        _wait_for(qapp, started.is_set)
        assert not old._preview_btn.isEnabled()
        assert calls[0][1] is not threading.current_thread()
        window._search.setText("non-matching")
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert sip.isdeleted(old)
        window._search.clear()
        recreated = window.cards()[0]
        assert not recreated._preview_btn.isEnabled()
        release.set()
        _wait_for(qapp, recreated._preview_btn.isEnabled)
        assert played == [_wav()]
        assert edge.calls == []
    finally:
        release.set()
        _wait_for(qapp, lambda: vc._catalog_previews().active is None)


@pytest.mark.usefixtures("qapp")
def test_silero_pack_requires_explicit_consent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    voice = _cv("silero_ru_baya", "silero")
    card = VoiceCatalogCard(voice, previews_dir=tmp_path)
    assert not card._preview_btn.isEnabled()
    assert card._select_btn.isHidden()
    start = MagicMock()
    monkeypatch.setattr(card._downloads, "start", start)
    pack = vc.PACKS["@silero-v5.6-ru"]
    ask = MagicMock(return_value=None)
    monkeypatch.setattr(vc, "ask_install", ask)
    card._on_download()
    ask.assert_called_once_with(card, pack)
    start.assert_not_called()
    ask.return_value = pack.install
    card._on_download()
    start.assert_called_once_with(vc._pack_key(pack), None, pack.install)
    card.deleteLater()


@pytest.mark.usefixtures("qapp", "fake_index_copy")
def test_voices_of_one_package_share_a_card(tmp_path: Path) -> None:
    voices = [_cv("silero_ru_baya", "silero"), _cv("silero_ru_xenia", "silero")]
    win = VoiceCatalogWindow(entries=[*voices, _cv("ru_RU-irina-medium")], cache_dir=tmp_path)
    selected: list[str] = []
    win.voice_selected.connect(selected.append)
    assert win.card_count() == 2
    assert win._count_label.text() == "Найдено голосов: 3"
    win._search.setText("irina")
    win._on_catalog_download_completed(vc._pack_key(vc.PACKS["@silero-v5.6-ru"]), None)
    win._search.setText("silero")
    (card,) = win.cards()
    assert [card._voice_box.itemText(row) for row in range(2)] == [
        "silero_ru_baya · Русский · Женский",
        "silero_ru_xenia · Русский · Женский",
    ]
    assert card._preview_btn.isEnabled()
    card._voice_box.setCurrentIndex(1)
    card._select_btn.click()
    assert selected == ["silero_ru_xenia"]
    win.close()


@pytest.mark.usefixtures("fake_index_copy")
@pytest.mark.parametrize("language", ["ru", "en"])
@pytest.mark.parametrize("wide_filter", [False, True], ids=["default", "wide-filter"])
def test_catalog_fits_a_narrow_window(
    qapp: QApplication, tmp_path: Path, language: str, *, wide_filter: bool
) -> None:
    from lindoma.core.language import use_language
    from lindoma.ui.theme import WINUI_STYLESHEET

    use_language(language)
    entries = [
        _cv("ru_RU-irina-medium"),
        _cv("ru-RU-SvetlanaNeural", "edge"),
        _cv("silero_ru_baya", "silero", is_local=True),
        _cv("silero_ru_xenia", "silero", is_local=True),
        _cv("af_heart", "kokoro"),
        _cv("af_bella", "kokoro"),
    ]
    win = VoiceCatalogWindow(entries=entries, cache_dir=tmp_path)
    win.setStyleSheet(WINUI_STYLESHEET)
    if wide_filter:
        win._language_combo.setMinimumWidth(180)
    win.show()
    win.resize(600, 600)
    qapp.processEvents()
    win.resize(440, 600)
    qapp.processEvents()
    assert win.width() == 440
    bar = win._scroll.horizontalScrollBar()
    assert bar is not None
    assert bar.maximum() == 0
    win.close()


def _settle_catalog(qapp: QApplication) -> None:
    for _ in range(8):
        qapp.processEvents()


def _assert_catalog_keeps_cards_on_resize(
    qapp: QApplication, main_window: MainWindow, catalog: VoiceCatalogWindow
) -> None:
    cards = catalog.cards()
    page = catalog._page_label.text()
    choices = [card._voice_box.currentIndex() for card in cards]
    overflows: list[tuple[int, int]] = []
    bar = catalog._scroll.horizontalScrollBar()
    outer_bar = main_window.catalog_page.horizontalScrollBar()
    assert bar is not None
    assert outer_bar is not None
    focus = cards[0]._select_btn
    main_window.activateWindow()
    focus.setFocus()
    _settle_catalog(qapp)
    assert focus.hasFocus()
    for width in (960, 852, 860, 880, 1432, 1700, 960):
        main_window.resize(width, 720)
        _settle_catalog(qapp)
        if bar.maximum() or outer_bar.maximum():
            overflows.append((width, max(bar.maximum(), outer_bar.maximum())))
        assert catalog.cards() == cards
        assert catalog._page_label.text() == page
        assert [card._voice_box.currentIndex() for card in cards] == choices
        assert focus.hasFocus()
    assert not overflows


@pytest.mark.usefixtures("fake_index_copy")
@pytest.mark.parametrize("installed", [False, True])
@pytest.mark.parametrize("language", ["ru", "en"])
def test_real_catalog_fits_large_text_at_column_threshold(
    qapp: QApplication,
    main_window: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
    *,
    installed: bool,
) -> None:
    from PyQt6.QtCore import QThreadPool

    from lindoma.core.language import use_language
    from lindoma.ui.theme import WINUI_STYLESHEET

    def installed_voices(entries: list[CatalogVoice], _path: Path | None) -> set[str]:
        return {entry.id for entry in entries if installed and entry.engine != "edge"}

    monkeypatch.setattr(vc, "_installed_entries", installed_voices)
    previous = qapp.styleSheet()
    use_language(language)
    qapp.setStyleSheet(WINUI_STYLESHEET.replace("font-size: 13px", "font-size: 13pt"))
    main_window.show()
    try:
        main_window.resize(960, 720)
        _settle_catalog(qapp)
        main_window._open_simple_mode()
        main_window._session().voice.catalog_button.click()
        catalog = main_window._catalog_window
        assert catalog is not None
        assert catalog.windowTitle() == (
            "Lindoma — каталог голосов" if language == "ru" else "Lindoma — voice catalog"
        )
        pool = QThreadPool.globalInstance()
        assert pool is not None
        assert pool.waitForDone(10000)
        _settle_catalog(qapp)
        while catalog._next.isEnabled():
            catalog._next.click()
            _settle_catalog(qapp)

        _assert_catalog_keeps_cards_on_resize(qapp, main_window, catalog)
    finally:
        main_window.close()
        qapp.setStyleSheet(previous)


@pytest.mark.usefixtures("fake_index_copy")
def test_catalog_refits_when_card_minimum_changes_at_same_width(
    qapp: QApplication, tmp_path: Path
) -> None:
    from PyQt6.QtCore import Qt as QtCore

    from lindoma.ui.theme import WINUI_STYLESHEET

    entries = vc.build_catalog_entries(check_installed=False)
    win = VoiceCatalogWindow(entries=entries, cache_dir=tmp_path)
    win.setStyleSheet(WINUI_STYLESHEET)
    win.show()
    try:
        win.resize(960, 720)
        _settle_catalog(qapp)
        cards = win.cards()
        assert len(cards) >= 2
        assert win._grid_columns == 2
        viewport = win._scroll.viewport()
        bar = win._scroll.horizontalScrollBar()
        assert viewport is not None
        assert bar is not None
        min_width = viewport.width() // 2 + 20
        for card in cards[:2]:
            card.setMinimumWidth(min_width)
        _settle_catalog(qapp)
        assert win.width() == 960
        assert win._grid_columns == 1
        assert bar.maximum() == 0
        assert win._scroll.horizontalScrollBarPolicy() == QtCore.ScrollBarPolicy.ScrollBarAsNeeded
        assert win.cards() == cards
        for card in cards[:2]:
            card.setMinimumWidth(0)
        _settle_catalog(qapp)
        assert win._grid_columns == 2
        assert bar.maximum() == 0
        assert win.cards() == cards
    finally:
        win.close()


def test_silero_preview_uses_local_engine_and_closes(qapp, tmp_path):
    voice = _cv("silero_ru_xenia", "silero", is_local=True)
    engine = MagicMock()
    engine.speak.return_value = _wav()
    card = VoiceCatalogCard(voice, silero_engine=engine, previews_dir=tmp_path)
    assert card.ensure_preview_audio() == _wav()
    engine.speak.assert_called_once_with("Привет, это тест голоса", "silero_ru_xenia")
    engine.close.assert_called_once_with()
    card.deleteLater()


def test_catalog_pages_filter_reset_and_selection_button(qapp, fake_index_copy):
    win = VoiceCatalogWindow(
        entries=[_cv(f"voice{i}", "edge") for i in range(vc.PAGE_SIZE * 2 + 1)]
    )
    assert win.card_count() == vc.PAGE_SIZE and not win._previous.isEnabled()
    win._next.click()
    assert win.cards()[0].voice.id == f"voice{vc.PAGE_SIZE}"
    win._next.click()
    assert win.card_count() == 1 and not win._next.isEnabled()
    win._search.setText("absent")
    assert win.card_count() == 0
    win._reset.click()
    assert win.card_count() == vc.PAGE_SIZE and not win._previous.isEnabled()
    selected = []
    win.voice_selected.connect(selected.append)
    win.cards()[0]._select_btn.click()
    assert selected == ["voice0"]
    win.close()


def test_shared_downloader_can_be_cancelled_from_card(qapp, monkeypatch):
    card = VoiceCatalogCard(_cv("ru_RU-irina-medium"))
    monkeypatch.setattr(card._downloads, "snapshot", lambda key: (25.0, 1.0, 4.0))
    cancel = MagicMock(return_value=True)
    monkeypatch.setattr(card._downloads, "cancel", cancel)
    card._restore_download()
    assert not card._cancel_btn.isHidden()
    card._cancel_btn.click()
    cancel.assert_called_once_with(card._download_key())
    card.close()


def test_catalog_follows_live_appearance(qapp, fake_index_copy):
    from PyQt6.QtGui import QPalette

    from lindoma.ui.theme import ACCENTS, Appearance, palette_for, theme_manager

    manager = theme_manager()
    previous = manager.active
    win = VoiceCatalogWindow(entries=[_cv("edge-example", "edge")])
    win.show()
    card = win.cards()[0]
    try:
        for mode in ("light", "dark"):
            for accent in ACCENTS:
                choice = Appearance(mode, accent)
                manager.apply(choice)
                qapp.processEvents()
                t = palette_for(choice)
                assert win.cards()[0] is card
                assert (
                    card._select_btn.palette().color(QPalette.ColorRole.Button).name()
                    == t.ACCENT.lower()
                )
                assert (
                    card._name_label.palette().color(QPalette.ColorRole.WindowText).name()
                    == t.FG_PRIMARY.lower()
                )
                assert (
                    card._status_label.palette().color(QPalette.ColorRole.WindowText).name()
                    == t.FG_SECONDARY.lower()
                )
    finally:
        win.close()
        manager.apply(previous)


def test_bad_cache_is_repaired_once_and_bounded(qapp, tmp_path):
    voice = _cv("example", "edge")
    cache = tmp_path / "example.wav"
    engine = _FakeEngine()
    for data in (b"bad", _wav()[:-1], None):
        if data is None:
            with cache.open("wb") as stream:
                stream.truncate(vc._MAX_PREVIEW_BYTES + 1)
        else:
            cache.write_bytes(data)
        before = len(engine.calls)
        assert vc._preview_audio(voice, tmp_path, lambda: engine) == _wav()
        assert vc._preview_audio(voice, tmp_path, lambda: engine) == _wav()
        assert len(engine.calls) == before + 1
        assert cache.read_bytes() == _wav()


def test_catalog_close_stops_its_preview_but_unrelated_close_does_not(
    qapp, tmp_path, fake_index_copy
):
    from threading import Event

    started, release = Event(), Event()

    def wait_player(_):
        started.set()
        release.wait(5)

    params = dict(
        entries=[_cv("voice", "edge")],
        edge_engine=_FakeEngine(),
        player=wait_player,
        previews_dir=tmp_path,
    )
    first, second = VoiceCatalogWindow(**params), VoiceCatalogWindow(**params)
    try:
        first.show()
        second.show()
        first.cards()[0]._preview_btn.click()
        _wait_for(qapp, started.is_set)
        previews = vc._catalog_previews()
        second.close()
        assert not previews._cancel.is_set()
        first.close()
        assert previews._cancel.is_set()
    finally:
        release.set()
        _wait_for(qapp, lambda: not vc._catalog_previews().output.busy)


def test_progress_of_a_download_is_reported_a_few_times_per_second(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    chunks = 2000

    def download(
        *_: object, on_progress: Callable[[float, float, float], None], **__: object
    ) -> None:
        for number in range(chunks):
            on_progress(100 * number / chunks, number, chunks)
        message = "stopped"
        raise OSError(message)

    monkeypatch.setattr(vc.voice_downloader, "download_voice", download)
    thread = vc._DownloadThread((tmp_path, "en_US-fixture-medium"), None, qapp)
    reports: list[float] = []

    def collect(_key: object, percent: float, _downloaded: float, _total: float) -> None:
        reports.append(percent)

    thread.progress.connect(collect)
    thread.run()
    assert reports[0] == 0
    assert len(reports) < 5
    assert thread.error == "stopped"
