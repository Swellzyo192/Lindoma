"""A bounded, in-memory speech scratchpad; never joins a chat platform."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, Protocol, NotRequired, TypedDict, cast
from PyQt6.QtCore import QSize

if TYPE_CHECKING:
    from lindoma.ui.preview_controller import PreviewController
    from lindoma.voices.registry import VoiceRegistry
    from lindoma.voices.model import Voice

from threading import Thread
from time import perf_counter
from contextlib import contextmanager

from lindoma.plugins.audio import PluginError, process_audio
from lindoma.hardware.performance import PerformanceUnavailable
from lindoma.ui.i18n import tr
from lindoma.tts.accent_config import AccentNotReadyError
from lindoma.tts.silero_engine import SileroEngine, SileroNotReadyError, SileroWorkerError, SILERO_VOICE_IDS, CIS_VOICE_IDS
from lindoma.ui.silero_status import silero_failure_message, log_silero_failure
from lindoma.tts.errors import KokoroModelNotReady
from lindoma.tts import mixed_ru_en

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractSpinBox, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QSlider, QVBoxLayout, QWidget,
)

from lindoma.ui.preview_controller import preview_controller
from lindoma.ui.safe_text import plain
from lindoma.ui.speed_control import SpeedControl

from lindoma.core import mention_speech
from lindoma.core.filter_presets import TEST_CHAT_SCOPE
from lindoma.core.message_filters import (FilteredSynthesis, MessageFilter, filter_settings_from_data,
                                          load_filter_settings)
from lindoma.core.settings_store import SettingsData, read_settings, update_settings
from lindoma.user_paths import current
from lindoma.core.text_limits import DEFAULT_TEXT_LIMIT, MAX_RAW_CHAT, text_limit

MAX_TEXT = DEFAULT_TEXT_LIMIT
MAX_HISTORY = 40
_ENGINES = {"piper", "kokoro", "silero", "edge"}
_MIXED_OPTION = "test_mixed_ru_en"


def _metric(engine: str, stage: str, started: float, outcome: str="ok", *, finished: float | None=None) -> None:
    try:
        from lindoma.core.logger import get_event_logger
        get_event_logger("manual_chat").log("manual_tts_stage", engine=engine, stage=stage,
                                          duration_ms=round(((perf_counter() if finished is None else finished) - started) * 1000), outcome=outcome)
    except Exception:
        pass


@contextmanager
def _timed(source: str, stage: str, event: Event) -> Iterator[None]:
    start = perf_counter()
    try:
        yield
    except Exception:
        _metric(source, stage, start, "cancelled" if event.is_set() else "error")
        raise
    else:
        _metric(source, stage, start, "cancelled" if event.is_set() else "ok")


class _PlaybackOptions(TypedDict):
    gain_scale: float
    on_first_write: Callable[[], None]
    device_name: NotRequired[str | None]


class _SpeechEngine(Protocol):
    def speak(self, text: str, voice_id: str, *, speed: float, **options: bool | Event) -> bytes: ...


class _CancellableSpeechEngine(_SpeechEngine, Protocol):
    def cancel(self) -> None: ...


@dataclass(frozen=True)
class _PreparedSpeech:
    spoken: str
    display: str
    replaced: bool
    allow_retry: bool


class _SpeechJob(QObject):
    """Cancel/finish one audition under the application's existing audio lease."""

    completed = pyqtSignal(str, bool, object)
    missing_output = pyqtSignal(str)
    playing = pyqtSignal()
    _result = pyqtSignal(str, bool, object)

    def __init__(self, output: PreviewController) -> None:
        super().__init__(output)
        self.output = output
        self.cancel_event: Event | None = None
        self._engine: _CancellableSpeechEngine | None = None
        self._disposed = False
        self._result.connect(self._finish)

    def start(self, engine_factory: Callable[[str], object], source: str, voice_id: str, text: str, speed: float, trim: float, device: str | None, *, allow_retry: bool=False,
              prepare: Callable[[], _PreparedSpeech] | None = None) -> bool:
        if self.cancel_event is not None:
            return False
        cancel = self.output.begin(self, self._interrupt)
        if cancel is None:
            return False
        self.cancel_event = cancel
        request_start = perf_counter()

        def run() -> None:
            played = False
            prepared: _PreparedSpeech | None = None
            spoken = text
            retry = allow_retry
            status = tr('Фраза озвучена.', 'Phrase played.')
            def fallback(_code: str) -> None:
                nonlocal status
                status = tr("Фраза озвучена исходным голосом: RVC недоступен.", "Phrase played with the original voice: RVC unavailable.")

            try:
                if not cancel.is_set():
                    if device:
                        from lindoma.core import audio_devices
                        try:
                            available = audio_devices.resolve_device_index(device, audio_devices.list_output_devices()) is not None
                        except Exception:
                            available = False
                        if not available:
                            self.missing_output.emit(device)
                            status = tr("Выбранный аудиовыход недоступен. Выберите другой выход.", "The selected audio output is unavailable. Choose another device.")
                            return
                    if prepare is not None:
                        with _timed(source, "mixed_prepare", cancel):
                            prepared = prepare()
                        spoken, retry = prepared.spoken, prepared.allow_retry
                        if cancel.is_set():
                            return
                    with _timed(source, "engine_ready", cancel):
                        engine = cast(_SpeechEngine, engine_factory(source))
                    # Piper.speak only accepts already-installed models. Never
                    # call Piper.ensure_voice or Kokoro.ensure_model here.
                    self._engine = cast(_CancellableSpeechEngine, engine) if source == "silero" else None
                    if not cancel.is_set():
                        opts: dict[str, bool | Event] = {"cancel_event": cancel} if source == "silero" else {}
                        # Only use a spelling already approved by this request’s policy.
                        if retry and source == "silero" and isinstance(engine, SileroEngine):
                            opts["allow_typographic_retry"] = True
                        with _timed(source, "synthesis", cancel):
                            audio = engine.speak(spoken, voice_id, speed=speed, **opts)
                        if not cancel.is_set():
                            with _timed(source, "plugin", cancel):
                                audio = process_audio(audio, scope="test", cancel=cancel, on_fallback=fallback)
                        if not cancel.is_set():
                            _metric(source, "request_to_play", request_start)
                            first_accepted = None
                            def first_write() -> None:
                                nonlocal first_accepted
                                first_accepted = perf_counter()
                                self.playing.emit()
                            try:
                                kw: _PlaybackOptions = {"gain_scale": trim, "on_first_write": first_write}
                                kw["device_name"] = device
                                with _timed(source, "playback_return", cancel):
                                    self.output.play(audio, cancel, **kw)
                                    played = True
                            except Exception:
                                status = tr('Не удалось воспроизвести звук. Проверьте выбранное устройство.', 'Could not play audio. Check the selected device.')
                            finally:
                                if first_accepted is not None:
                                    _metric(source, "first_write", request_start, finished=first_accepted)
            except FilteredSynthesis:
                status = tr("Фраза скрыта фильтром озвучки.", "Phrase blocked by the speech filter.")
            except mixed_ru_en.MixedInputError as exc:
                if exc.code in {"lexicon_invalid", "lexicon_unavailable"}:
                    status = tr("Словарь произношений отсутствует или повреждён. Переустановите приложение.",
                                "The pronunciation dictionary is missing or damaged. Reinstall the application.")
                elif exc.code in {"input_length", "expanded_length"}:
                    status = tr("Фраза после преобразования слишком длинная. Сократите текст.",
                                "The adapted phrase is too long. Shorten the text.")
                else:
                    status = tr("Фраза содержит непроверенный адрес или невидимые знаки. Озвучка отменена.",
                                "The phrase contains an unverified address or invisible characters. Nothing was sent.")
            except PerformanceUnavailable:
                status = tr("Выбранное вычислительное устройство недоступно. Проверьте Настройки → Производительность.",
                            "The selected compute device is unavailable. Check Settings → Performance.")
            except PluginError:
                status = tr("Ошибка обработки звука. Проверьте настройки плагина.", "Audio processing failed. Check plugin settings.")
            except (AccentNotReadyError, SileroNotReadyError, KokoroModelNotReady):
                status = tr("Модель или выбранный акцентор не готовы. Проверьте каталог и настройки ударений.", "Model or selected stress frontend is not ready. Check the catalog and stress settings.")
            except SileroWorkerError as exc:
                log_silero_failure(exc, "test")
                status = silero_failure_message(exc)
            except (FileNotFoundError, ImportError):
                status = tr('Движок или голос не установлен. Проверьте каталог голосов.', 'Engine or voice not installed. Check the voice catalog.')
            except Exception:
                # Exceptions from cloud SDKs may contain the user's input.
                status = tr('Синтез не удался. Проверьте модель или доступность выбранного сервиса.', 'Speech synthesis failed. Check the model or service availability.')
            finally:
                self._engine = None
                try:
                    stopped = cancel.is_set()
                    self._result.emit(tr('Остановлено.', 'Stopped.') if stopped else status, played and not stopped, prepared)
                except RuntimeError:
                    pass  # QApplication has already been destroyed.

        try:
            Thread(target=run, daemon=True, name="lindoma-manual-speech").start()
        except RuntimeError:
            self._finish(tr('Не удалось запустить синтез.', 'Could not start speech synthesis.'))
            return False
        return True

    def _interrupt(self) -> None:
        # Silero owns a cancellable child process. For other engines discard
        # any eventual result and never start playback after Stop.
        engine = self._engine
        if engine is not None:
            engine.cancel()

    def stop(self) -> None:
        self.output.cancel(self)

    def dispose(self) -> None:
        self._disposed = True
        if self.cancel_event is None:
            self.deleteLater()
        else:
            self.stop()

    def _finish(self, message: str, played: bool=False, prepared: _PreparedSpeech | None = None) -> None:
        self.cancel_event = None
        self.output.finish(self)
        self.completed.emit(message, played, prepared)
        if self._disposed:
            self.deleteLater()


class _History(QPlainTextEdit):
    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        hint.setHeight(90)
        return hint


def _warm_family(voice_id: str | None) -> str | None:
    """Silero voices in the same model share one verified worker."""
    if voice_id in SILERO_VOICE_IDS:
        return "v56"
    if voice_id in CIS_VOICE_IDS:
        return "cis"
    return None


class ManualChat(QWidget):
    """Test a typed phrase on the selected engine, not via a platform listener."""

    _scanned = pyqtSignal(object, object, object)
    _prepared = pyqtSignal(object, str, bool)
    open_catalog = pyqtSignal()

    def __init__(self, registry: VoiceRegistry, parent: QWidget | None=None, *, settings_path: Path | None=None) -> None:
        super().__init__(parent)
        self.registry = registry
        self.output = preview_controller()
        self.job = _SpeechJob(self.output)
        self.destroyed.connect(self.job.dispose)
        self.job.completed.connect(self._done)
        self.job.missing_output.connect(self._mark_unavailable)
        self.job.playing.connect(self._playing)
        self._wanted: str | None = None
        self._scanning = self._rescan = self._scan_failed = False
        self._active_tab = False
        self._available_devices: set[str] = set()
        self._saved_device: str | None = None
        self._submitted: tuple[str, str, str, bool] | None = None
        self._warm: tuple[object, Event, str] | None = None
        self._warm_suppressed = False
        self._prepared.connect(self._finish_prepare)
        self._settings_path = settings_path
        self._mixed_enabled = read_settings(settings_path or current().settings_file).get(_MIXED_OPTION) is True
        self._text_limit = load_filter_settings(settings_path).test_text_limit
        self._choices: dict[str, Voice] = {}
        self._build()
        self._scanned.connect(self._receive_scan)
        self.output.changed.connect(self._sync)

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        scroller = QScrollArea()
        scroller.setFrameShape(QScrollArea.Shape.NoFrame)
        scroller.setWidgetResizable(True)
        body = QWidget()
        body.setProperty("role", "surface")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(7)
        title = QLabel(tr('Тестовый чат', 'Test chat'))
        title.setProperty("role", "heading")
        layout.addWidget(title)
        intro = plain(QLabel(tr('Введите фразу и послушайте выбранный голос. Twitch и YouTube не нужны.', 'Type a phrase to hear the selected voice. No Twitch or YouTube connection needed.')))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.voice = QComboBox()
        self.voice.setObjectName("manual-voice")
        self.voice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.voice.setMinimumContentsLength(12)
        form.addRow(tr('&Голос:', '&Voice:'), self.voice)
        self.speed = SpeedControl(accessible_name=tr('Скорость речи в тестовом чате', 'Test chat speech speed'))
        form.addRow(tr('Скорость:', 'Speed:'), self.speed)
        self.volume = QDoubleSpinBox()
        self.volume.setObjectName("manual-gain")
        self.volume.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.volume.setRange(0, 100)
        self.volume.setDecimals(2)
        self.volume.setSingleStep(0.01)
        self.volume.setValue(100)
        self.volume.setSuffix(" %")
        self.volume.setToolTip(tr('Доля общей громкости приложения только для тестовой фразы.', 'Fraction of master volume used for the test phrase only.'))
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setObjectName("manual-gain-slider")
        self.volume_slider.setAccessibleName(tr("Громкость теста", "Test volume"))
        self.volume.setAccessibleName(tr("Точная громкость теста, %", "Exact test volume, %"))
        self.volume_slider.setToolTip(self.volume.toolTip())
        self.volume_slider.setRange(0, 10000)
        self.volume_slider.setSingleStep(1)
        self.volume_slider.setPageStep(1000)
        self.volume_slider.setValue(round(self.volume.value() * 100))
        self.volume_slider.valueChanged.connect(lambda value: self.volume.setValue(value / 100))
        self.volume.valueChanged.connect(lambda value: self.volume_slider.setValue(round(value * 100)))
        gain_row = QHBoxLayout()
        gain_row.addWidget(self.volume_slider, 1)
        gain_row.addWidget(self.volume)
        form.addRow(tr('Громкость теста:', 'Test volume:'), gain_row)
        self.device = QComboBox()
        self.device.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.device.setMinimumContentsLength(12)
        self.device.addItem(tr('Как в настройках озвучки', 'Use speech setup device'), None)
        form.addRow(tr('Аудиовыход:', 'Audio output:'), self.device)
        layout.addLayout(form)

        self.voice_hint = plain(QLabel(""))
        self.voice_hint.setWordWrap(True)
        layout.addWidget(self.voice_hint)
        self.cloud_ok = QCheckBox(tr('Разрешаю отправить введённый текст в Microsoft Edge TTS', 'Allow sending the entered text to Microsoft Edge TTS'))
        self.cloud_ok.setAccessibleName(tr('Разрешить отправку фразы в облачный Edge TTS', 'Allow sending this phrase to cloud Edge TTS'))
        self.cloud_ok.setVisible(False)
        layout.addWidget(self.cloud_ok)
        self.mixed_ok = QCheckBox(tr("Английские слова по-русски (тест)", "English with a Russian accent (test)"))
        self.mixed_ok.setObjectName("manual-mixed-ru-en")
        self.mixed_ok.setToolTip(tr("Только Silero v5.6 RU. Приближённое произношение, не перевод. Неизвестные короткие имена читаются по буквам; длинные или неподдерживаемые слова заменяются нейтральной фразой.",
                                    "Silero v5.6 RU only. Approximate pronunciation, not translation. Unknown short names are spelled out; long or unsupported words use a neutral phrase."))
        self.mixed_ok.setChecked(self._mixed_enabled)
        self.mixed_ok.setVisible(False)
        self.mixed_ok.toggled.connect(self._save_mixed)
        layout.addWidget(self.mixed_ok)
        self.catalog_button = QPushButton(tr('Установить голос из каталога…', 'Install a voice from the catalog…'))
        self.catalog_button.clicked.connect(lambda _checked=False: self.open_catalog.emit())
        self.catalog_button.setVisible(False)
        layout.addWidget(self.catalog_button)
        self.history = _History()
        self.history.setObjectName("manual-history")
        self.history.setAccessibleName(tr('История тестовых фраз', 'Test phrase history'))
        self.history.setReadOnly(True)
        self.history.setMaximumBlockCount(MAX_HISTORY)
        self.history.setPlaceholderText(tr('История фраз только для этой сессии', 'Phrase history for this session only'))
        layout.addWidget(self.history, 1)
        scroller.setWidget(body)
        outer.addWidget(scroller, 1)
        # Keep the composer & Stop visible; only the options/history scroll
        # on short screens and at higher Windows display scaling.
        self.input = QLineEdit()
        self.input.setObjectName("manual-text")
        self.input.setAccessibleName(tr('Текст тестовой фразы', 'Test phrase text'))
        # QLineEdit counts UTF-16 units. Apply the speech budget separately in
        # Unicode code points, without chopping emoji or deleting an existing draft.
        self.input.setMaxLength(2 * MAX_RAW_CHAT)
        self.input.setPlaceholderText(tr("Текст для озвучки (до {0} символов)", "Text for speech (up to {0} characters)").format(self._text_limit))
        self.length_label = QLabel()
        self.length_label.setWordWrap(True)
        self.length_label.setObjectName("manualTextLength")
        outer.addWidget(self.length_label)
        outer.addWidget(self.input)
        row = QHBoxLayout()
        self.send = QPushButton(tr('Озвучить', 'Speak'))
        self.send.setProperty("role", "accent")
        self.stop_button = QPushButton(tr('Стоп', 'Stop'))
        self.clear = QPushButton(tr('Очистить историю', 'Clear history'))
        for button in (self.send, self.stop_button, self.clear):
            row.addWidget(button)
        outer.addLayout(row)
        self.status = plain(QLabel(tr('Выберите голос и введите фразу.', 'Choose a voice and enter a phrase.')))
        self.status.setWordWrap(True)
        self.status.setAccessibleName(tr('Состояние тестовой озвучки', 'Test speech status'))
        outer.addWidget(self.status)
        self.retry_scan = QPushButton(tr("Повторить проверку голосов", "Retry voice check"))
        self.retry_scan.setObjectName("manual-retry-scan")
        self.retry_scan.clicked.connect(self.refresh)
        self.retry_scan.hide()
        outer.addWidget(self.retry_scan)
        self.send.clicked.connect(self.speak)
        self.input.returnPressed.connect(self.speak)
        self.input.textChanged.connect(self._sync)
        self.input.textEdited.connect(self._draft_edited)
        self.stop_button.clicked.connect(self.stop)
        self.clear.setEnabled(False)
        self.history.textChanged.connect(lambda: self.clear.setEnabled(not self.history.document().isEmpty()))
        self.clear.clicked.connect(self.history.clear)
        self.voice.currentIndexChanged.connect(self._voice_changed)
        self.voice.activated.connect(self._explicit_voice)
        self.cloud_ok.toggled.connect(self._sync)
        self.device.currentIndexChanged.connect(self._sync)
        self._sync()

    def activate(self, active: bool) -> None:
        self._active_tab = bool(active)
        if active:
            self._warm_suppressed = False
            self.refresh()
        else:
            self.stop()

    def refresh(self) -> None:
        """Hash/scan model readiness and enumerate devices off the GUI thread."""
        if not self._active_tab:
            return
        if self._scanning:
            self._rescan = True
            return
        self._scanning = True
        self._sync()

        def run() -> None:
            try:
                voices = [v for v in self.registry.get_all_voices() if str(v.source) in _ENGINES]
            except Exception:
                voices = None  # An unreadable registry is not an authoritative empty list.
            try:
                from lindoma.core.audio_devices import list_output_devices
                names = [d.name for d in list_output_devices()]
            except Exception:
                names = []
            try:
                from lindoma.core.audio_devices import load_output_device
                saved = load_output_device()
            except Exception:
                saved = None
            try:
                self._scanned.emit(voices, names, saved)
            except RuntimeError:
                pass

        Thread(target=run, daemon=True, name="lindoma-manual-catalog").start()

    def _receive_scan(self, voices: list[Voice] | None, devices: list[str], saved: str | None=None) -> None:
        self._scanning = False
        self._scan_failed = voices is None
        if voices is None:
            # Keep the draft and last known choices for context, not for speech.
            self._sync()
            if self._rescan:
                self._rescan = False
                self.refresh()
            return
        self._saved_device = saved
        previously_selected = self.voice.currentData()
        old_voice = self._wanted or previously_selected
        old_device = self.device.currentData()
        old_cloud_ok = self.cloud_ok.isChecked()
        self._choices = {v.id: v for v in voices}
        self.voice.blockSignals(True)
        self.voice.clear()
        # Prefer an installed Russian/local model, not an implicit cloud request.
        ordered = sorted(voices, key=lambda v: (
            not v.is_local, str(v.source) == "edge", v.language != "ru", str(v.source) != "silero",
            not v.id.startswith("kokoro_ru_"), v.id != "kokoro_ru_sveta", v.id.casefold()))
        for v in ordered:
            suffix = tr('облако', 'cloud') if str(v.source) == "edge" else (
                tr('установлен', 'installed') if v.is_local else tr('не установлен', 'not installed'))
            self.voice.addItem(f"{v.name} · {v.id} · {v.source} ({suffix})", v.id)
        index = self.voice.findData(old_voice) if old_voice else -1
        self.voice.setCurrentIndex(index if old_voice else (0 if ordered else -1))
        self.voice.blockSignals(False)
        self._wanted = None
        self._available_devices = set(devices)
        self.device.clear()
        self.device.addItem(tr('Как в настройках озвучки', 'Use speech setup device'), None)
        for name in devices:
            self.device.addItem(name, name)
        # Empty string selects the OS default explicitly. None follows speech setup.
        self.device.addItem(tr("Системный выход по умолчанию", "System default output"), "")
        if old_device is not None:
            index = self.device.findData(old_device)
            if index < 0:
                self.device.addItem(tr("Недоступен: {0}", "Unavailable: {0}").format(old_device), old_device)
                index = self.device.count() - 1
            self.device.setCurrentIndex(index)
        self._voice_changed()
        if old_voice and self.voice.currentIndex() < 0:
            self._wanted = old_voice
            self.voice_hint.setText(tr('Ранее выбранный голос недоступен. Выберите другой голос явно.', 'The previously selected voice is unavailable. Select another voice.'))
        if self.voice.currentData() == previously_selected and old_cloud_ok:
            self.cloud_ok.setChecked(True)
        if self._rescan:
            self._rescan = False
            self.refresh()

    def select_voice(self, voice_id: str) -> None:
        self._warm_suppressed = False
        self._wanted = voice_id
        index = self.voice.findData(voice_id)
        if index >= 0:
            self.voice.setCurrentIndex(index)
        else:
            self.voice.setCurrentIndex(-1)
            self._wanted = voice_id
            if self._active_tab:
                self.refresh()

    def _explicit_voice(self, *_: object) -> None:
        if self._warm_suppressed:
            self._warm_suppressed = False
            self._maybe_prepare()
            self._sync()

    def _voice_changed(self) -> None:
        self._wanted = self.voice.currentData()
        voice = self._choices.get(self.voice.currentData())
        cloud = voice is not None and str(voice.source) == "edge"
        self.cloud_ok.setChecked(False)
        self.cloud_ok.setVisible(cloud)
        self.mixed_ok.setVisible(bool(voice and str(voice.source) == "silero" and voice.id in mixed_ru_en.VOICES))
        self.catalog_button.setVisible(not (voice and (cloud or voice.is_local)))
        hint = (tr('Облачная озвучка: текст будет отправлен в Microsoft.', 'Cloud speech: your text will be sent to Microsoft.') if cloud else
                tr('Доверенный пакет Silero содержит исполняемый код с правами вашего пользователя.', 'Trusted Silero package contains executable code with your user permissions.') if voice and voice.id.startswith('silero_custom_') else
                tr('Локальный голос. Текст не отправляется в сеть.', 'Local voice. Your text stays on this device.') if voice and voice.is_local else
                tr('Голос не установлен. Скачайте или импортируйте модель в каталоге.', 'Voice not installed. Download or import the model in the catalog.') if voice else
                tr('Нет доступных голосов. Откройте каталог.', 'No voices available. Open the catalog.'))
        self.voice_hint.setText(hint)
        # Selection-specific completion/error messages from an earlier voice
        # cannot describe the newly selected voice.
        if self.job.cancel_event is None:
            self.status.setText(tr('Выберите голос и введите фразу.', 'Choose a voice and enter a phrase.'))
        if self._warm and (_warm_family(self._warm[2]) != _warm_family(self.voice.currentData()) or not voice or not voice.is_local):
            self._warm[1].set()
        self._maybe_prepare()
        self._sync()

    def cancel_prepare(self) -> None:
        self._warm_suppressed = True
        if self._warm:
            self._warm[1].set()

    def _maybe_prepare(self) -> None:
        voice = self._choices.get(self.voice.currentData())
        from lindoma.core.stream_buffer import StreamOptions
        if not StreamOptions.load().prewarm:
            return
        if (self._scan_failed or self._warm or self._warm_suppressed or not self._active_tab or not voice
                or not voice.is_local or str(voice.source) != "silero"
                or voice.id not in (*SILERO_VOICE_IDS, *CIS_VOICE_IDS)):
            return
        owner = object()
        event = self.output.begin(owner)
        if event is None:
            return
        vid = voice.id
        self._warm = (owner, event, vid)
        output = self.output
        def run() -> None:
            ok = False
            started = perf_counter()
            try:
                if not event.is_set():
                    ok = bool(cast(SileroEngine, self.registry._get_engine("silero")).prepare(vid, cancel_event=event))
            except Exception:
                pass  # No native messages, filenames or user text in the UI.
            finally:
                try:
                    _metric("silero", "prepare", started, "cancelled" if event.is_set() else ("ok" if ok else "error"))
                    output.released.emit(owner)
                    self._prepared.emit(owner, vid, ok)
                except RuntimeError:
                    pass  # Qt may already be shutting down.
        try:
            Thread(target=run, daemon=True, name="lindoma-manual-warm").start()
        except RuntimeError:
            output.finish(owner)
            self._finish_prepare(owner, vid, False)

    def _finish_prepare(self, owner: object, vid: str, ok: bool) -> None:
        if not self._warm or self._warm[0] is not owner:
            return
        cancelled = self._warm[1].is_set()
        self._warm = None
        if (self._active_tab and (self.voice.currentData() != vid)
                and (cancelled or _warm_family(self.voice.currentData()) != _warm_family(vid))):
            self.status.setText(tr('Выберите голос и введите фразу.', 'Choose a voice and enter a phrase.'))
            self._maybe_prepare()
        elif self._active_tab and not cancelled and self._choices.get(self.voice.currentData()) and self._choices[self.voice.currentData()].is_local:
            self.status.setText(tr('Silero готов к озвучке.', 'Silero is ready to speak.') if ok else
                                tr('Предварительная подготовка не завершена. Можно попробовать озвучить фразу.', 'Warm-up did not finish. You can try speaking the phrase.'))
        elif cancelled:
            self.status.setText(tr('Подготовка отменена.', 'Warm-up cancelled.'))
        self._sync()

    def _mark_unavailable(self, device: str) -> None:
        self._available_devices.discard(device)
        self._sync()

    def _effective_device(self) -> str | None:
        selected = self.device.currentData()
        return self.output.inherited_device(self._saved_device) if selected is None else selected

    def set_text_limit(self, value: int) -> None:
        self._text_limit = text_limit(value)
        self.input.setPlaceholderText(tr("Текст для озвучки (до {0} символов)", "Text for speech (up to {0} characters)").format(self._text_limit))
        self._sync()

    def _sync(self, *_: object) -> None:
        count = len(self.input.text())
        within_budget = count <= self._text_limit
        self.length_label.setText((tr("Символов: {0}/{1}", "Characters: {0}/{1}") if within_budget
                                  else tr("Символов: {0}/{1}. Сократите фразу перед озвучкой.", "Characters: {0}/{1}. Shorten the phrase before speaking.")).format(count, self._text_limit))
        voice = self._choices.get(self.voice.currentData())
        from lindoma.core.privacy import offline_enabled
        cloud = bool(voice and str(voice.source) == "edge")
        cloud_blocked = cloud and offline_enabled()
        ready = bool(voice and (self.cloud_ok.isChecked() and not cloud_blocked if cloud else voice.is_local))
        device = self._effective_device()
        device_missing = bool(device and device not in self._available_devices)
        own = self.job.cancel_event is not None
        self.send.setEnabled(bool(not self._warm and not self._scanning and not self._scan_failed and not self.output.busy and not self.output.streaming
                                  and within_budget and self.input.text().strip() and ready and not device_missing))
        self.stop_button.setEnabled(bool((own and not self.job.cancel_event.is_set()) or (self._warm and not self._warm[1].is_set())))
        for widget in (self.voice, self.speed, self.volume_slider, self.volume, self.device):
            widget.setEnabled(not own)
        self.voice.setEnabled(not own and not self._scan_failed)
        self.retry_scan.setVisible(self._scan_failed)
        self.retry_scan.setEnabled(self._scan_failed and not self._scanning and not own)
        self.cloud_ok.setEnabled(not own and not cloud_blocked)
        self.mixed_ok.setEnabled(bool(not own and voice and voice.is_local and str(voice.source) == "silero" and voice.id in mixed_ru_en.VOICES))
        if not own:
            too_long = tr("Фраза длиннее лимита. Сократите текст или измените лимит в настройках.",
                          "The phrase is too long. Shorten it or change the limit in Settings.")
            if self.output.streaming:
                self.status.setText(tr('Сначала остановите озвучку трансляции.', 'Stop stream speech first.'))
            elif self._warm and self._warm[1].is_set():
                self.status.setText(tr("Отменяю подготовку…", "Cancelling warm-up…"))
            elif self._warm:
                self.status.setText(tr('Подготавливаю Silero… Уже можно вводить фразу.', 'Preparing Silero… You can type your phrase now.'))
            elif self.output.busy:
                self.status.setText(tr('Сначала дождитесь окончания другого прослушивания.', 'Wait for the other preview to finish.'))
            elif self._scanning:
                self.status.setText(tr('Проверяю доступные голоса и устройства…', 'Checking available voices and devices…'))
            elif self._scan_failed:
                self.status.setText(tr("Не удалось проверить голоса. Повторите проверку, чтобы включить озвучку.",
                                       "Could not check voices. Retry to enable speech."))
            elif device_missing:
                self.status.setText(tr("Выбранный аудиовыход недоступен. Выберите другой выход.", "The selected audio output is unavailable. Choose another device."))
            elif cloud_blocked:
                self.status.setText(tr("Edge TTS недоступен в автономном режиме. Выберите локальный голос.", "Edge TTS is unavailable in offline mode. Choose a local voice."))
            elif not within_budget:
                self.status.setText(too_long)
            elif self.status.text() in (too_long, tr("Edge TTS недоступен в автономном режиме. Выберите локальный голос.", "Edge TTS is unavailable in offline mode. Choose a local voice."),
                                       tr("Выбранный аудиовыход недоступен. Выберите другой выход.", "The selected audio output is unavailable. Choose another device."),
                                       tr('Проверяю доступные голоса и устройства…', 'Checking available voices and devices…'),
                                       tr('Сначала остановите озвучку трансляции.', 'Stop stream speech first.'),
                                       tr('Сначала дождитесь окончания другого прослушивания.', 'Wait for the other preview to finish.'),
                                       tr('Выберите голос и введите фразу.', 'Choose a voice and enter a phrase.'),
                                       tr('Подтвердите отправку текста в Edge TTS.', 'Allow sending text to Edge TTS to continue.'),
                                       tr('Готово к озвучке.', 'Ready to speak.')):
                if not self.input.text().strip() or not voice:
                    text = tr('Выберите голос и введите фразу.', 'Choose a voice and enter a phrase.')
                elif str(voice.source) == "edge" and not self.cloud_ok.isChecked():
                    text = tr('Подтвердите отправку текста в Edge TTS.', 'Allow sending text to Edge TTS to continue.')
                else:
                    text = tr('Готово к озвучке.', 'Ready to speak.') if ready else tr('Выберите голос и введите фразу.', 'Choose a voice and enter a phrase.')
                self.status.setText(text)

    def _set_mixed_checked(self, enabled: bool) -> None:
        self._mixed_enabled = enabled
        self.mixed_ok.blockSignals(True)
        self.mixed_ok.setChecked(enabled)
        self.mixed_ok.blockSignals(False)

    def _save_mixed(self, enabled: bool) -> None:
        def update(data: SettingsData) -> None:
            data[_MIXED_OPTION] = enabled
        try:
            update_settings(self._settings_path or current().settings_file, update)
        except (OSError, ValueError, RecursionError):
            self._set_mixed_checked(self._mixed_enabled)
            self.status.setText(tr("Не удалось сохранить настройку произношения. Попробуйте ещё раз.",
                                   "Could not save the pronunciation setting. Try again."))
            return
        self._mixed_enabled = enabled

    def _draft_edited(self, *_: object) -> None:
        self._edited_during_playback = True

    def speak(self) -> None:
        # Privacy may have changed in Settings while this tab was visible.
        self._sync()
        if not self.send.isEnabled():
            return
        text = self.input.text().strip()
        voice = self._choices.get(self.voice.currentData())
        if not voice or not text or len(self.input.text()) > self._text_limit:
            return
        try:
            snapshot = read_settings(self._settings_path or current().settings_file, strict=True)
            settings = filter_settings_from_data(snapshot)
        except (OSError, ValueError, RecursionError):
            self.status.setText(tr("Настройки фильтра не прочитаны. Исправьте или восстановите settings.json. Озвучка отменена.",
                                   "Could not read the chat filters. Repair or restore settings.json. Nothing was sent."))
            return
        if len(self.input.text()) > settings.test_text_limit:
            self.set_text_limit(settings.test_text_limit)
            return
        self._set_mixed_checked(snapshot.get(_MIXED_OPTION) is True)
        mixed = self._mixed_enabled and str(voice.source) == "silero" and voice.id in mixed_ru_en.VOICES
        checker = MessageFilter(settings)
        decision = checker.check_content(text, platform=TEST_CHAT_SCOPE)
        replaced = decision.text != text
        spoken = decision.text
        allow_retry = False
        prepare: Callable[[], _PreparedSpeech] | None = None
        try:
            if decision.action == "skip":
                raise FilteredSynthesis(decision.reason_code)
            spoken, masked = mention_speech.checked_speech(
                spoken, mention_speech.from_settings(snapshot), checker,
                russian=mention_speech.is_russian_voice(voice.id, voice.language), platform=TEST_CHAT_SCOPE)
            replaced = replaced or masked
            if mixed:
                approved = spoken
                approved_display = spoken if masked else decision.text
                was_replaced = replaced
                selected_voice = voice.id

                def prepare_mixed() -> _PreparedSpeech:
                    final, additional = mixed_ru_en.prepare_approved(
                        approved, selected_voice, checker, platform=TEST_CHAT_SCOPE)
                    return _PreparedSpeech(final, final if additional else approved_display,
                                           was_replaced or additional,
                                           checker.allows_silero_retry(final, selected_voice, platform=TEST_CHAT_SCOPE))
                prepare = prepare_mixed
            elif str(voice.source) == "silero":
                spoken, additional = checker.checked_silero_text(spoken, voice.id, platform=TEST_CHAT_SCOPE)
                replaced = replaced or additional
                allow_retry = checker.allows_silero_retry(spoken, voice.id, platform=TEST_CHAT_SCOPE)
        except FilteredSynthesis:
            self.status.setText(tr("Фраза скрыта фильтром озвучки.", "Phrase blocked by the speech filter."))
            return
        except SileroWorkerError as exc:
            self.status.setText(silero_failure_message(exc))
            return
        if self.job.start(self.registry._get_engine, str(voice.source), voice.id, spoken,
                          self.speed.value(), self.volume.value() / 100.0,
                          self._effective_device(), allow_retry=allow_retry, prepare=prepare):
            self._edited_during_playback = False
            self._submitted = (self.input.text(), voice.name, spoken, replaced)
            self.input.selectAll()
            self.status.setText(tr('Готовлю фразу…', 'Preparing phrase…'))
        self._sync()

    def _playing(self) -> None:
        if self.job.cancel_event is not None and not self.job.cancel_event.is_set():
            self.status.setText(tr('Воспроизведение…', 'Playing…'))

    def stop(self) -> None:
        self.cancel_prepare()
        self._sync()
        if self.job.cancel_event is not None:
            self.job.stop()
            self.status.setText(tr('Останавливаю. Незавершённая фраза не будет воспроизведена.', 'Stopping. The unfinished phrase will not play.'))
            self._sync()

    def _done(self, message: str, played: bool=False, prepared: _PreparedSpeech | None = None) -> None:
        submitted, self._submitted = self._submitted, None
        if played and submitted:
            draft, name, spoken, replaced = submitted
            if prepared is not None:
                spoken, replaced = prepared.display, prepared.replaced
            self.history.appendPlainText(f"{name}: {spoken if replaced else draft.strip()}")
            if replaced:
                message += " " + tr("Фильтр заменил текст.", "The speech filter replaced text.")
            if not self._edited_during_playback and self.input.text() == draft:
                self.input.clear()
        self.status.setText(message)
        self._sync()
