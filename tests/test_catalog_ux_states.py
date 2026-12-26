"""Public Qt controls for empty results, library retries, sources and RVC bookmarks."""
import time

import pytest

pytest.importorskip("PyQt6.QtWidgets")
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication


def until(predicate):
    deadline = time.monotonic() + 4
    while not predicate() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)
    assert predicate()


@pytest.mark.parametrize("language", ["ru", "en"])
def test_failed_catalog_scan_can_retry_and_filter_its_results(language, monkeypatch, tmp_path):
    from lindoma.ui import i18n
    from lindoma.ui.voice_picker import VoicePicker
    from lindoma.voices.model import Voice, VoiceSource, VoiceQuality
    from lindoma.voices.registry import VoiceRegistry

    monkeypatch.setattr(i18n, "_active", language)
    voice = Voice("local", "Test", VoiceSource.PIPER, "ru", "Russian", VoiceQuality.HIGH, is_local=True)
    attempts = []

    def scan(self, _filters):
        attempts.append(1)
        if len(attempts) != 2:
            raise OSError("private-local-path")
        return [voice]

    monkeypatch.setattr(VoiceRegistry, "filter_voices", scan)
    monkeypatch.setattr(VoiceRegistry, "is_favorite", lambda self, vid: False)
    picker = VoicePicker(VoiceRegistry(cache_dir=tmp_path))
    picker.show()
    try:
        until(lambda: picker._retry_scan.isVisible())
        assert len(attempts) == 1 and not picker.preview_btn.isEnabled()
        assert "private-local-path" not in picker._page_caption.text()
        picker._retry_scan.click()
        until(lambda: not picker._scan_busy)
        assert not picker._retry_scan.isVisible()
        picker._list_widget.setCurrentRow(0)
        assert picker._current_voice_id == "local" and picker.preview_btn.isEnabled()
        picker.refresh_voices()
        until(lambda: picker._retry_scan.isVisible())
        # Keep a usable last known result when a refresh fails.
        assert picker._current_voice_id == "local" and picker.preview_btn.isEnabled()
        picker._search_edit.setText("zzz")
        row = picker._list_widget.item(0)
        assert row.flags() == Qt.ItemFlag.NoItemFlags
        assert row.data(Qt.ItemDataRole.AccessibleTextRole)
        assert not picker.preview_btn.isEnabled()
    finally:
        picker.close()


@pytest.mark.parametrize("language", ["ru", "en"])
def test_catalog_filtered_package_keeps_full_size(language, monkeypatch, tmp_path):
    from lindoma.ui import i18n, voice_catalog as vc

    monkeypatch.setattr(i18n, "_active", language)
    monkeypatch.setattr(vc.voice_downloader, "ensure_voice_index_copy", lambda: None)
    voices = [vc.CatalogVoice("silero_ru_"+v, v, "silero", "ru", "", "high") for v in ("aidar", "baya")]
    window = vc.VoiceCatalogWindow(entries=voices, cache_dir=tmp_path)
    try:
        window.show()
        window._search.setText("baya")
        card, = window.cards()
        assert card.toggle.text() == ("Голоса: 1 из 2" if language == "ru" else "Voices: 1 of 2")
        card.toggle.click()
        assert card.selector.count() == 1
        assert card.selector.currentData() == "silero_ru_baya"
    finally:
        window.close()


def test_sources_hide_empty_list_and_explain_cancel(tmp_path):
    from lindoma.ui.community_catalog import CommunityDialog
    from threading import Event

    dialog = CommunityDialog(tmp_path)
    dialog.show()
    entered, finish = Event(), Event()
    def worker(check):
        entered.set()
        finish.wait(3)
        check()
        return [], ""

    try:
        assert dialog.sources.isHidden() and dialog.remove.isHidden()
        assert dialog.source_summary.isVisible()
        dialog._run(worker)
        assert entered.wait(.5) and dialog.cancel.isEnabled()
        dialog.cancel.click()
        assert not dialog.cancel.isEnabled()
        finish.set()
        until(lambda: not dialog._busy)
        assert dialog.cancel.isHidden()
        assert dialog.message.text()
    finally:
        finish.set()
        dialog.close()


def test_empty_rvc_discovery_does_not_offer_to_select_missing_model(monkeypatch):
    from lindoma.plugins.audio import AudioPluginSettings
    from lindoma.ui import rvc_voice_library as rvc

    monkeypatch.setattr(rvc, "read_plugin_settings", lambda: AudioPluginSettings(enabled=True))
    monkeypatch.setattr(rvc, "list_profiles", lambda: [])
    monkeypatch.setattr(rvc, "_discover_models", lambda *args: [])
    widget = rvc.RvcVoiceLibrary()
    widget.refresh()
    widget.show()
    try:
        assert widget.listing.isHidden() and widget.bookmarks_caption.isVisible()
        assert not widget.save_button.isEnabled()
        widget.name.setText("Модель")
        assert widget.save_button.isEnabled()
        widget.discover.click()
        until(lambda: widget.discover.isEnabled())
        assert widget.discovered.isHidden() and widget.fill_discovered.isHidden()
        assert "ID вручную" in widget.status.text()
        assert "Выберите" not in widget.status.text()
    finally:
        widget.close()
