"""Tests for voice_picker module: VoiceCard and VoicePicker."""

import sys
import pytest
from unittest.mock import patch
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
        assert card.height() == 56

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
        assert "0078d4" in card._select_icon.styleSheet()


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
        assert "Рейтинг" in texts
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
        picker._current_voice_id = None
        emitted = []
        picker.selectionChanged = type('Sig', (), {'emit': lambda s, v: emitted.append(v)})()
        mock_item = type('M', (), {'data': lambda s, r: "vid", 'widget': lambda s: True})()
        picker._select_voice(mock_item)
        assert picker._current_voice_id == "vid"

    def test_select_voice_emits_signal(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        picker = VoicePicker(mock_registry)
        emitted = []
        picker.selectionChanged = type('Sig', (), {'emit': lambda s, v: emitted.append(v)})()
        mock_item = type('M', (), {'data': lambda s, r: "vid-123", 'widget': lambda s: True})()
        picker._select_voice(mock_item)
        assert len(emitted) == 1
        assert emitted[0] == "vid-123"

    def test_current_voice_id_starts_none(self, mock_registry):
        from lindoma.ui.voice_picker import VoicePicker
        assert VoicePicker(mock_registry)._current_voice_id is None


class TestPreviewQThread:
    """M5: voice preview in QThread — the GUI thread is not blocked on a slow network."""

    def test_preview_does_not_block_gui_thread(self, mock_registry):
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

        picker._preview_worker.wait(3000)
        QApplication.processEvents()
        assert picker.preview_btn.isEnabled(), "кнопка не восстановлена"
        assert slow_engine.used, "превью не синтезировалось в воркере"
