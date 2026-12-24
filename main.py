"""Lindoma — Multi-Engine Chat TTS Application Entry Point."""

import sys
from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import Qt


# Add src to path
sys.path.insert(0, str(__package__.replace(".", "/") if __package__ else "."))


def main():
    # High DPI
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    # Test registry with mock data
    from lindoma.voices.model import Voice, VoiceSource, VoiceQuality
    from lindoma.voices.registry import VoiceRegistry

    class MockEngine:
        preview = lambda self, vid, text: type("R", (), {"voice_id": vid, "audio_data": b""})()

    class TestRegistry(VoiceRegistry):
        def __init__(self):
            self._voices: list[Voice] = []
            self.engines: dict = {}
            self.available_sources: list = []

            # Add some test voices
            test_voices = [
                Voice("Елена", VoiceSource.EDGE, VoiceQuality.HIGH, "ru", "ru-RU-ElenaNeural"),
                Voice("Дмитрий", VoiceSource.EDGE, VoiceQuality.HIGH, "ru", "ru-RU-DmitryNeural"),
                Voice(
                    "Samantha", VoiceSource.EDGE, VoiceQuality.HIGH, "en", "en-US-SamanthaNeural"
                ),
                Voice("Guy", VoiceSource.EDGE, VoiceQuality.HIGH, "en", "en-US-GuyNeural"),
                Voice("test-rus", VoiceSource.PIKER, VoiceQuality.MEDIUM, "ru"),
                Voice("test-en", VoiceSource.PIKER, VoiceQuality.MEDIUM, "en"),
                Voice("af", VoiceSource.KOKORO, VoiceQuality.HIGH, "en"),
                Voice("am", VoiceSource.KOKORO, VoiceQuality.HIGH, "am"),
            ]
            self._voices.extend(test_voices)

            for src in VoiceSource:
                self.engines[src.value] = MockEngine()
                self.available_sources.append(src)

        @property
        def languages(self) -> list[str]:
            return sorted(set(v.language for v in self._voices))

        def filter_voices(self, filter_):
            voices = self._voices
            if filter_.language:
                voices = [v for v in voices if v.language == filter_.language]
            if filter_.source:
                voices = [v for v in voices if v.source.value == filter_.source]
            if filter_.query:
                q = filter_.query.lower()
                voices = [v for v in voices if q in v.name.lower()]
            if filter_.sort == "popularity":
                return sorted(voices, key=lambda v: v.popularity, reverse=True)
            elif filter_.sort == "rating":
                return sorted(voices, key=lambda v: v.rating, reverse=True)
            return sorted(voices, key=lambda v: v.name)

        def get_voice_by_id(self, voice_id):
            for v in self._voices:
                if v.id == voice_id:
                    return v
            return None

        def favorites(self) -> list[str]:
            return []

        def recent(self) -> list[str]:
            return []

        def get_voice_by_id(self, voice_id):
            for v in self._voices:
                if v.id == voice_id:
                    return v
            return None

    registry = TestRegistry()

    # Main window
    from lindoma.ui.main_window import MainWindow

    window = MainWindow(registry)
    window.show()

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
