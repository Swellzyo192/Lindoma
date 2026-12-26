"""Tests for voice_picker module: VoiceCard and VoicePicker."""

import sys
import pytest
from unittest.mock import MagicMock, patch
Qt = pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")
from PyQt6.QtWidgets import QApplication
from PyQt6.QtWidgets import QWidget as QtWidget
from PyQt6.QtWidgets import QLineEdit

if not QApplication.instance():
    _qapp = QApplication(sys.argv)

from lindoma.voices.model import Voice, VoiceSource, VoiceQuality, VoiceGender


def _voice(**kw):
    return Voice(
        id=kw.get("id", "v1"),
        name=kw.get("name", "Test Voice"),
        source=kw.get("source", VoiceSource.EDGE),
        language=kw.get("language", "en"),
        language_name=kw.get("language_name", "English"),
        quality=kw.get("quality", VoiceQuality.NEURAL),
        gender=kw.get("gender", VoiceGender.FEMALE),
        accent=kw.get("accent"),
        is_local=kw.get("is_local", False),
        download_size_mb=kw.get("download_size_mb", 0.0),
        popularity=kw.get("popularity", 1.0),
        rating=kw.get("rating", 5.0),
        usage_count=kw.get("usage_count", 0),
        tags=kw.get("tags", ()),
        preview_path=kw.get("preview_path"),
    )


class TestVoiceCardCreation:
    def test_card_creation(self):
        from lindoma.ui.voice_picker import VoiceCard
        card = VoiceCard(_voice(id="v1", language="ru", language_name="Русский"))
        assert isinstance(card, QtWidget)
        assert card.minimumHeight() == 56
        card.adjustSize()
        assert card.height() >= 56

    def test_card_has_icon_label(self):
        from lindoma.ui.voice_picker import VoiceCard
        card = VoiceCard(_voice())
        assert hasattr(card, "_icon_label")

    def test_card_has_select_icon(self):
        from lindoma.ui.voice_picker import VoiceCard
        card = VoiceCard(_voice())
        assert hasattr(card, "_select_icon")

    def test_card_icon_color_edge(self):
        from lindoma.ui.voice_picker import VoiceCard
        card = VoiceCard(_voice())
        assert card._icon_color == "#0078d4"

    def test_card_icon_color_piper(self):
        from lindoma.ui.voice_picker import VoiceCard
        card = VoiceCard(_voice(source=VoiceSource.PIPER))
        assert card._icon_color == "#2ecc71"

    def test_card_icon_color_kokoro(self):
        from lindoma.ui.voice_picker import VoiceCard
        card = VoiceCard(_voice(source=VoiceSource.KOKORO))
        assert card._icon_color == "#e74c3c"

    def test_card_badge_color(self):
        from lindoma.ui.voice_picker import VoiceCard
        card = VoiceCard(_voice())
        assert card._badge_color == "#0078d4"

    def test_card_not_selected_default(self):
        from lindoma.ui.voice_picker import VoiceCard
        card = VoiceCard(_voice())
        assert card._selected is False

    def test_card_default_not_selected(self):
        from lindoma.ui.voice_picker import VoiceCard
        card = VoiceCard(_voice())
        assert card._select_icon.text() == "\u25c7"


class TestVoiceCardSelection:
    def test_set_selected_true(self):
        from lindoma.ui.voice_picker import VoiceCard
        card = VoiceCard(_voice())
        card.set_selected(True)
        assert card._selected is True
        assert card._select_icon.text() == "\u25c6"

    def test_set_selected_false(self):
        from lindoma.ui.voice_picker import VoiceCard
        card = VoiceCard(_voice())
        card.set_selected(True)
        card.set_selected(False)
        assert card._selected is False
        assert card._select_icon.text() == "\u25c7"

    def test_selected_changes_icon_color(self):
        from lindoma.ui.voice_picker import VoiceCard
        card = VoiceCard(_voice())
        card.set_selected(True)
        assert card.property("voiceSelected") is True


@pytest.fixture
def mock_registry():
    from unittest.mock import MagicMock
    mock = MagicMock()
    mock.languages = ["English", "Русский"]
    mock.available_sources = [VoiceSource.EDGE, VoiceSource.PIPER]
    mock.engines = {VoiceSource.EDGE: MagicMock()}
    mock.filter_voices = MagicMock(return_value=[
        _voice(id="v1", language="en", language_name="English"),
    ])
    mock.get_voice_by_id = MagicMock(return_value=MagicMock(
        source=VoiceSource.EDGE, preview=MagicMock(return_value=MagicMock(audio_data=b""))
    ))
    return mock


class TestVoicePickerInit:
    def test_picker_creation(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        assert VoicePicker(mock_registry) is not None

    def test_picker_has_search_input(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        picker = VoicePicker(mock_registry)
        assert picker.findChild(QLineEdit, "search-input") is not None

    def test_search_placeholder_text(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        picker = VoicePicker(mock_registry)
        search = picker.findChild(QLineEdit, "search-input")
        assert "Поиск" in search.placeholderText()

    def test_picker_has_lang_combo(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        assert hasattr(VoicePicker(mock_registry), "lang_combo")

    def test_picker_has_source_combo(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        assert hasattr(VoicePicker(mock_registry), "source_combo")

    def test_lang_combo_has_all_option(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        picker = VoicePicker(mock_registry)
        assert picker.lang_combo.itemText(0) == "Все"

    def test_lang_combo_has_languages(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        picker = VoicePicker(mock_registry)
        assert picker.lang_combo.count() >= 2

    def test_source_combo_has_all(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        picker = VoicePicker(mock_registry)
        assert picker.source_combo.itemText(0) == "Все"

    def test_sort_combo_options(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        picker = VoicePicker(mock_registry)
        texts = [picker.sort_combo.itemText(i) for i in range(picker.sort_combo.count())]
        assert "Популярность" in texts
        assert "Рейтинг" not in texts
        assert "Имя" in texts

    def test_picker_has_list_widget(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        assert hasattr(VoicePicker(mock_registry), "_list_widget")

    def test_picker_has_preview_btn(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        assert hasattr(VoicePicker(mock_registry), "preview_btn")

    def test_picker_has_speed_spin(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        assert hasattr(VoicePicker(mock_registry), "preview_speed")

    def test_speed_spin_range(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        picker = VoicePicker(mock_registry)
        assert picker.preview_speed.minimum() == 0.5
        assert picker.preview_speed.maximum() == 2.0
        assert abs(picker.preview_speed.value() - 1.0) < 0.01


class TestVoicePickerFiltering:
    def test_filter_voices_calls_registry_filter(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        picker = VoicePicker(mock_registry)
        picker._filter_voices()
        mock_registry.filter_voices.assert_called()

    def test_filter_populates_list(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        picker = VoicePicker(mock_registry)
        picker._filter_voices()
        assert picker._list_widget.count() >= 1

    def test_empty_filter_shows_nothing(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        mock_registry.filter_voices.return_value = []
        picker = VoicePicker(mock_registry)
        picker._filter_voices()
        assert picker._list_widget.count() > 0


class TestVoicePickerSelection:
    def test_select_voice_sets_current(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        picker = VoicePicker(mock_registry)
        item = picker._list_widget.item(0)
        picker._select_voice(item)
        assert picker._current_voice_id == "v1"
        assert picker._list_widget.itemWidget(item)._selected is True

    def test_select_voice_emits_signal(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        picker = VoicePicker(mock_registry)
        emitted = []
        picker.selectionChanged.connect(emitted.append)
        picker._select_voice(picker._list_widget.item(0))
        assert emitted == ["v1"]

    def test_current_voice_id_starts_none(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        assert VoicePicker(mock_registry)._current_voice_id is None


class TestPreviewQThread:
    """M5: voice preview in QThread — the GUI thread is not blocked on a slow network."""

    def test_preview_does_not_block_gui_thread(self, mock_registry, monkeypatch):
        monkeypatch.setattr("lindoma.core.runtime.play_wav", lambda *a, **kw: None)
        import time

        from lindoma.ui.voice_picker import VoicePicker

        class _SlowEngine:
            used = False

            def speak(self, text, voice_id, **kwargs):
                self.used = True
                time.sleep(0.4)  # «медленная сеть»: синтез не завершён сразу
                return b"RIFFpreview"

        slow_engine = _SlowEngine()
        mock_registry.get_engine.return_value = slow_engine
        picker = VoicePicker(mock_registry)
        picker._current_voice_id = "v1"
        # engines key is the enum source itself (see voice_picker._play_preview).
        from lindoma.voices.model import VoiceSource

        mock_registry.engines = {VoiceSource.EDGE: slow_engine}

        t0 = time.perf_counter()
        picker._play_preview()
        elapsed = time.perf_counter() - t0
        # GUI flow returned instantly, without waiting for synthesis.
        assert elapsed < 0.1, f"GUI-поток заблокирован на {elapsed:.2f}s"
        assert not picker.preview_btn.isEnabled(), "кнопка не задизейблена"

        picker._preview_worker.join(timeout=3)
        QApplication.processEvents()
        assert picker.preview_btn.isEnabled(), "кнопка не восстановлена"
        assert slow_engine.used, "превью не синтезировалось в воркере"


def test_keyboard_selection_hidden_filter_and_favorites(mock_registry):
    from lindoma.ui.voice_picker import VoicePicker
    favorites = set()
    mock_registry.is_favorite.side_effect = lambda key: key in favorites
    mock_registry.favorite_voice.side_effect = favorites.add
    mock_registry.unfavorite_voice.side_effect = favorites.discard
    picker = VoicePicker(mock_registry)
    emitted = []
    picker.selectionChanged.connect(emitted.append)
    assert not picker.preview_btn.isEnabled()
    picker._list_widget.setCurrentRow(0)
    assert emitted == ['v1'] and picker.preview_btn.isEnabled()
    picker._favorite.click()
    assert favorites == {'v1'}
    picker._favorites_only.click()
    picker._favorite.click()
    assert not favorites and not picker.preview_btn.isEnabled()
    picker._favorites_only.click()
    picker._search_edit.setText('v1')
    picker._list_widget.setCurrentRow(0)
    assert picker.preview_btn.isEnabled()
    picker._search_edit.setText('unrelated')
    assert picker._current_voice_id is None and not picker.preview_btn.isEnabled()
    picker.close()


def test_uninstalled_silero_not_emitted_to_simple_mode(mock_registry):
    from lindoma.ui.voice_picker import VoicePicker
    cold = _voice(id='silero_ru_baya', source=VoiceSource.SILERO, is_local=False)
    mock_registry.filter_voices.return_value = [cold]
    mock_registry.get_voice_by_id.return_value = cold
    picker = VoicePicker(mock_registry)
    chosen = []
    picker.selectionChanged.connect(chosen.append)
    picker._list_widget.setCurrentRow(0)
    assert chosen == [] and not picker.preview_btn.isEnabled()
    assert 'установите' in picker._preview_status.text()
    picker.close()


def test_picker_bounds_rendered_cards_and_resets_page_on_search(mock_registry):
    from lindoma.ui.voice_picker import VoicePicker
    rows = [_voice(id=f'ru-{i}',name=f'Голос {i}') for i in range(391)]
    mock_registry.filter_voices.return_value = rows
    picker = VoicePicker(mock_registry)
    assert picker._list_widget.count() == 24 and not picker._previous.isEnabled()
    picker._next.click()
    assert picker._list_widget.count() == 24
    assert picker._page == 1
    picker._search_edit.setText('ru-390')
    assert picker._page == 0 and picker._list_widget.count() == 1
    picker.close()


def test_preview_output_master_gain_and_exclusive_session(mock_registry, monkeypatch):
    from threading import Event
    from lindoma.ui.preview_controller import PreviewController
    from lindoma.core import runtime, audio_devices
    out = PreviewController(QApplication.instance())
    owner = object()
    stop = out.begin(owner)
    assert stop is not None
    assert out.begin(object()) is None
    gains = []
    def sink(wav, volume, *, device, cancel, live_volume, strict_device):
        assert device is None and not strict_device
        gains.append(volume * live_volume())
        out.set_gain(0)
        gains.append(volume * live_volume())
    out.set_gain(0.0001)
    out.set_device(None)
    monkeypatch.setattr(runtime, "play_wav", sink)
    out.play(b"unused", stop)
    assert gains == [.0001, 0.]
    assert not out.set_streaming(True) and stop.is_set()
    out.finish(owner)
    assert out.begin(object()) is None
    out.set_streaming(False)
    out.set_device("missing user-selected USB device")
    monkeypatch.setattr(audio_devices, "list_output_devices", lambda: [])
    with pytest.raises(RuntimeError, match="аудиовыход недоступен"):
        out.play(b"unused", Event())


def test_favorite_failure_stays_on_screen_with_explanation(mock_registry):
    from lindoma.ui.voice_picker import VoicePicker
    picker = VoicePicker(mock_registry)
    picker._current_voice_id = "v1"
    mock_registry.is_favorite.return_value = False
    mock_registry.favorite_voice.side_effect = PermissionError("test")
    picker._toggle_favorite()
    assert "Не удалось сохранить" in picker._preview_status.text()


def test_real_picker_and_catalog_cannot_claim_output_together(mock_registry, monkeypatch, tmp_path):
    import threading
    from lindoma.ui.voice_picker import VoicePicker
    from lindoma.ui.voice_catalog import CatalogVoice, VoiceCatalogWindow
    from lindoma.ui.preview_controller import preview_controller
    from lindoma.core import runtime, audio_devices, voice_downloader
    app = QApplication.instance()
    started, release = threading.Event(), threading.Event()

    def hold(*args, **kwargs):
        started.set()
        release.wait(5)

    monkeypatch.setattr(runtime, "play_wav", hold)
    monkeypatch.setattr(audio_devices, "load_output_device", lambda: "")
    monkeypatch.setattr(voice_downloader, "ensure_voice_index_copy", lambda: None)
    output = preview_controller()
    output.set_device(None)
    output.set_streaming(False)
    engine = MagicMock()
    engine.speak.return_value = b"fake output"
    mock_registry.engines = {"edge": engine}
    picker = VoicePicker(mock_registry)
    picker._list_widget.setCurrentRow(0)
    catalog = VoiceCatalogWindow(entries=[CatalogVoice("other", "Other", "edge", "en", "", "")],
                                 edge_engine=MagicMock(), player=lambda _: pytest.fail("overlap"),
                                 cache_dir=tmp_path, previews_dir=tmp_path)
    try:
        picker.preview_btn.click()
        assert started.wait(2)
        card = catalog.cards()[0]
        card._preview_btn.click()
        assert "Другое превью" in card._status_label.text()
        assert card._previews.active is None
        picker.close()
        assert picker._jobs.preview[1].is_set()
    finally:
        release.set()
        picker._preview_worker.join(3)
        app.processEvents()
        catalog.close()
    assert not output.busy


def test_rate_buttons_are_explicit_keyboard_usable_and_reach_synthesis(mock_registry, monkeypatch):
    from PyQt6.QtCore import QEvent, Qt as CoreQt
    from PyQt6.QtGui import QKeyEvent
    from PyQt6.QtWidgets import QToolButton
    from lindoma.ui.voice_picker import VoicePicker

    def press_key(target, key):
        for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            QApplication.sendEvent(target, QKeyEvent(kind, key, CoreQt.KeyboardModifier.NoModifier))

    picker = VoicePicker(mock_registry)
    mock_registry.get_voice_by_id.return_value = _voice(id="v1")
    picker.show()
    picker._list_widget.setCurrentRow(0)
    slower = picker.findChild(QToolButton, "speed_slower")
    faster = picker.findChild(QToolButton, "speed_faster")
    try:
        assert slower.text() == "−" and faster.text() == "+"
        assert "медленнее" in slower.accessibleName() and "быстрее" in faster.accessibleName()
        for width in (960, 400):
            picker.resize(width, 600)
            QApplication.processEvents()
            for button in (slower, faster):
                assert button.isVisible()
                assert button.width() > button.fontMetrics().horizontalAdvance(button.text())
                assert picker.rect().contains(button.mapTo(picker, button.rect().center()))
        faster.click()
        assert picker.preview_speed.value() == 1.1
        press_key(slower, CoreQt.Key.Key_Space)
        assert picker.preview_speed.value() == 1.0
        picker.preview_speed.setValue(.5)
        assert not slower.isEnabled() and faster.isEnabled()
        picker.preview_speed.setValue(2.)
        assert not faster.isEnabled() and slower.isEnabled()
        press_key(picker.preview_speed, CoreQt.Key.Key_Down)
        assert picker.preview_speed.value() == 1.9
        assert faster.isEnabled() and "×" in picker.preview_speed.text()
        monkeypatch.setattr(picker._output, "play", lambda *args: None)
        picker.preview_btn.click()
        picker._preview_worker.join(2)
        assert not picker._preview_worker.is_alive()
        QApplication.processEvents()
        engine = mock_registry.engines[VoiceSource.EDGE]
        engine.speak.assert_called_once()
        assert engine.speak.call_args.kwargs["speed"] == 1.9
    finally:
        picker.close()
        QApplication.processEvents()


def test_scan_finishing_after_close_does_not_render_and_reopens_fresh(mock_registry):
    from threading import Event
    from time import monotonic, sleep
    from lindoma.ui.voice_picker import VoicePicker

    app = QApplication.instance()
    started, release = Event(), Event()
    picker = VoicePicker(mock_registry)
    picker.show()
    calls = []

    def scan(_filter):
        calls.append(None)
        if len(calls) == 1:
            started.set()
            assert release.wait(2)
            return [_voice(id='old')]
        return [_voice(id='fresh')]

    mock_registry.filter_voices.side_effect = scan
    try:
        picker.refresh_voices()
        assert started.wait(1)
        picker.close()
        release.set()
        deadline = monotonic() + 2
        while picker._scan_busy and monotonic() < deadline:
            app.processEvents()
            sleep(.005)
        assert not picker._scan_busy
        assert picker._snapshot is None
        picker.show()
        deadline = monotonic() + 2
        while not picker._snapshot and monotonic() < deadline:
            app.processEvents()
            sleep(.005)
        assert [row.id for row in picker._snapshot] == ['fresh']
    finally:
        release.set()
        picker.close()


def test_deleting_picker_during_preview_cancels_worker_and_releases_output(mock_registry):
    from threading import Event
    from PyQt6.QtCore import QEvent
    from lindoma.ui.voice_picker import VoicePicker
    from lindoma.ui.preview_controller import preview_controller

    app, output = QApplication.instance(), preview_controller()
    entered, finish = Event(), Event()
    voice = _voice(id='test-local', source=VoiceSource.SILERO, is_local=True)
    engine = MagicMock()
    def synthesize(*args, **kwargs):
        entered.set()
        assert finish.wait(3)
        return b'unused'

    engine.speak.side_effect = synthesize
    mock_registry.filter_voices.return_value = [voice]
    mock_registry.get_voice_by_id.return_value = voice
    mock_registry.engines = {'silero': engine}
    picker = VoicePicker(mock_registry)
    picker._list_widget.setCurrentRow(0)
    worker = None
    try:
        picker.preview_btn.click()
        worker = picker._preview_worker
        assert entered.wait(2)
        picker.deleteLater()
        app.sendPostedEvents(picker, QEvent.Type.DeferredDelete)
        assert engine.speak.call_args.kwargs['cancel_event'].is_set()
        engine.cancel.assert_called_once()
    finally:
        finish.set()
        if worker is not None:
            worker.join(2)
        app.processEvents()
    assert not worker.is_alive()
    assert not output.busy


def test_failed_lazy_scan_preserves_previous_snapshot(mock_registry):
    from time import monotonic, sleep
    from lindoma.ui.voice_picker import VoicePicker

    def partial_rows():
        yield _voice(id='partial')
        raise OSError('incomplete snapshot')

    picker = VoicePicker(mock_registry)
    picker._finish_scan([_voice(id='previous')])
    mock_registry.filter_voices.return_value = partial_rows()
    try:
        picker.refresh_voices()
        deadline = monotonic() + 2
        while picker._scan_busy and monotonic() < deadline:
            QApplication.processEvents()
            sleep(.005)
        assert not picker._scan_busy and picker._scan_failed
        assert not picker._retry_scan.isHidden()
        assert [row.id for row in picker._snapshot] == ['previous']
    finally:
        picker.close()
