"""The test chat: one typed message, spoken as the stream would speak it."""

from __future__ import annotations

from functools import partial
from threading import Event, Thread
from typing import TYPE_CHECKING, NamedTuple

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from typing_extensions import override

from lindoma.core.bounded import StageStoppedError
from lindoma.core.message_filters import MessageFilter, load_filter_settings, skip_reason
from lindoma.core.mixed_preview import prepare_preview
from lindoma.core.text_limits import DEFAULT_TEXT_LIMIT, MAX_RAW_CHAT
from lindoma.core.voice_effect import EffectError, apply_effect
from lindoma.core.voice_options import find_engine_name
from lindoma.tts.silero_text import SileroInputError
from lindoma.ui.cards import label, name_widget
from lindoma.ui.error_text import error_text
from lindoma.ui.i18n import tr
from lindoma.ui.phrase_settings import PhraseSettings
from lindoma.ui.preview_controller import preview_controller
from lindoma.ui.safe_text import plain
from lindoma.ui.style_state import set_style_state
from lindoma.voices.engines import ENGINES

if TYPE_CHECKING:
    from collections.abc import Callable

    from PyQt6.QtGui import QHideEvent, QShowEvent

    from lindoma.core.speech import Speaker
    from lindoma.ui.simple_mode import SimpleModeWindow

HISTORY_LINES = 40
_HISTORY_HEIGHT = 110


def _check_stopped(cancel: Event) -> None:
    if cancel.is_set():
        raise StageStoppedError


class _Phrase(NamedTuple):
    text: str
    platform: str
    voice_id: str
    voice_name: str
    speed: float
    volume: float
    # A device name, "" for the system default or None for the device of the stream.
    output: str | None
    mixed: bool


class PhrasePage(QWidget):
    """Shares the audio output with the previews, which a running stream blocks."""

    # Text and role of the status line.
    _finished = pyqtSignal(str, str)
    _spoken = pyqtSignal(str)

    def __init__(self, session: SimpleModeWindow) -> None:
        super().__init__()
        self._session = session
        self._output = preview_controller()
        self._speaker: Speaker | None = None
        self.busy = False
        self.settings = PhraseSettings(session)
        self.history = QPlainTextEdit()
        self.history.setReadOnly(True)
        self.history.setMaximumBlockCount(HISTORY_LINES)
        # Take the free space, but do not ask for a scroll bar of the page.
        self.history.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.history.setMinimumHeight(_HISTORY_HEIGHT)
        self.history.setAccessibleName(tr("Озвученные фразы", "Spoken phrases"))
        self.history.setPlaceholderText(
            tr("Здесь появятся озвученные фразы", "Spoken phrases appear here")
        )
        self.counter = label("", "muted")
        self.counter.setWordWrap(False)
        self.text = QLineEdit()
        self._text_limit = DEFAULT_TEXT_LIMIT
        name_widget(self.text, "test-message")
        self.text.setAccessibleName(tr("Сообщение", "Message"))
        self.text.setPlaceholderText(tr("Напишите сообщение", "Type a message"))
        self.speak_button = QPushButton(tr("Озвучить", "Speak"))
        self.speak_button.setProperty("role", "accent")
        self.stop_button = QPushButton(tr("Стоп", "Stop"))
        self.status = plain(label("", "muted"))
        self.blocked = label(
            tr(
                "Идёт озвучка стрима. Остановите её, чтобы проверить голос.",
                "The stream is being read. Stop it to test the voice.",
            ),
            "warning",
        )
        self._setup_ui()
        self.text.textChanged.connect(self._sync)
        self.text.returnPressed.connect(self.speak)
        self.speak_button.clicked.connect(self.speak)
        self.stop_button.clicked.connect(self.stop)
        self._output.changed.connect(self._sync)
        self._finished.connect(self._finish)
        self._spoken.connect(self.history.appendPlainText)
        self.settings.voice_changed.connect(self._change_voice)
        self._sync()

    def _setup_ui(self) -> None:
        self.settings.save_failed.connect(self._save_error)
        self.counter.setToolTip(
            tr(
                "Проверяется всё сообщение, число справа — предел озвучки.",
                "The whole message is filtered; the number on the right is the speech limit.",
            )
        )
        # Qt counts an emoji as two characters.
        self.text.setMaxLength(2 * (MAX_RAW_CHAT + 1))
        note = tr(
            "Сообщение проходит те же фильтры, что и чат стрима. Подключаться к чату не нужно, "
            "настройки стрима не меняются.",
            "The message passes the same filters as the stream chat. No chat connection is "
            "needed, and the settings of the stream stay as they are.",
        )
        message, buttons = QHBoxLayout(), QHBoxLayout()
        message.addWidget(self.text, 1)
        message.addWidget(self.counter)
        buttons.addWidget(self.speak_button, 1)
        buttons.addWidget(self.stop_button)
        layout = QVBoxLayout(self)
        layout.addWidget(label(note, "muted"))
        layout.addLayout(message)
        layout.addLayout(buttons)
        layout.addWidget(self.blocked)
        layout.addWidget(self.status)
        layout.addWidget(self.settings)
        layout.addWidget(self.history, 1)

    def _sync(self) -> None:
        free = not self._output.busy and not self._output.streaming
        self.speak_button.setEnabled(free and bool(self.text.text().strip()))
        self.stop_button.setEnabled(self.busy)
        self.counter.setText(f"{len(self.text.text())} / {self._text_limit}")
        self.blocked.setVisible(self._output.streaming)

    def _show(self, text: str, role: str) -> None:
        set_style_state(self.status, "role", role)
        self.status.setText(text)

    def _save_error(self) -> None:
        self._show(
            tr(
                "Не удалось сохранить настройку произношения.",
                "Could not save pronunciation setting.",
            ),
            "error",
        )

    def speak(self) -> None:
        if not self.text.text().strip():
            return
        job = partial(
            self._speak,
            _Phrase(
                self.text.text(),
                self._session.platform,
                self.settings.voice_id,
                self.settings.voice_name,
                self.settings.speed.value() / 100,
                self.settings.volume.value() / 100,
                self.settings.output,
                self.settings.mixed.isChecked(),
            ),
        )
        self._run(job, tr("Готовлю речь…", "Preparing the speech…"), tr("Готово.", "Done."))

    def _load_voice(self) -> None:
        """Start an engine process before the first phrase, which would wait for it."""
        voice_id = self.settings.voice_id
        if voice_id and ENGINES[find_engine_name(voice_id)].own_process:
            self._run(
                partial(self._load, voice_id),
                tr("Загружаю голос…", "Loading the voice…"),
                tr("Голос готов.", "The voice is ready."),
            )

    def _run(self, job: Callable[[Event], object], start: str, done: str) -> None:
        cancel = self._output.begin(self)
        if cancel is None:
            return
        self.busy = True
        self._sync()
        self._show(start, "muted")
        arguments = (partial(job, cancel), done)
        Thread(target=self._work, args=arguments, daemon=True, name="lindoma-test-chat").start()

    def stop(self) -> None:
        self._output.cancel(self)

    def _work(self, job: Callable[[], None], done: str) -> None:
        text_shown, role = tr("Не удалось озвучить.", "Could not speak."), "error"
        try:
            job()
        except StageStoppedError:
            text_shown, role = tr("Остановлено.", "Stopped."), "muted"
        except SileroInputError as exc:
            reason = skip_reason(exc.code)
            skipped = tr("Фильтр не пропустит сообщение: {0}.", "The filter skips this: {0}.")
            text_shown, role = skipped.format(reason), "warning"
        except EffectError as exc:
            text_shown, role = error_text(exc), "warning"
        except (OSError, ImportError, RuntimeError, ValueError) as exc:
            failed = tr("Не удалось озвучить: {0}", "Could not speak: {0}")
            text_shown = failed.format(error_text(exc))
        else:
            text_shown, role = done, "success"
        finally:
            self._finished.emit(text_shown, role)

    def _load(self, voice_id: str, cancel: Event) -> Speaker:
        _check_stopped(cancel)
        speaker = self._speaker = self._session.controller.test_speaker(voice_id, cancel)
        speaker.wait_until_idle()
        _check_stopped(cancel)
        if speaker.needs_loading:
            speaker.load()
        _check_stopped(cancel)
        return speaker

    def _speak(self, phrase: _Phrase, cancel: Event) -> None:
        settings = load_filter_settings()
        prepared = prepare_preview(
            phrase.text,
            find_engine_name(phrase.voice_id),
            phrase.voice_id,
            MessageFilter(settings, platform=phrase.platform),
            mixed=phrase.mixed,
        )
        _check_stopped(cancel)
        speaker = self._load(phrase.voice_id, cancel)
        speech = speaker.synthesize(prepared.spoken, phrase.speed)
        _check_stopped(cancel)
        wav, failure = speech.wav, None
        try:
            wav = apply_effect(wav, cancel.is_set)
        except EffectError as exc:
            failure = exc
        _check_stopped(cancel)
        self._output.play(wav, cancel, phrase.volume, phrase.output)
        _check_stopped(cancel)
        self._spoken.emit(f"{phrase.voice_name}: {prepared.display}")
        if failure is not None:
            raise failure

    def _finish(self, text: str, role: str) -> None:
        self.busy = False
        self._output.finish(self)
        self._show(text, role)

    @override
    def showEvent(self, a0: QShowEvent | None) -> None:
        super().showEvent(a0)
        try:
            limit = load_filter_settings().test_text_limit
        except OSError:
            limit = DEFAULT_TEXT_LIMIT
        self._text_limit = limit
        self.settings.refresh()
        self._sync()
        self.text.setFocus()
        self._load_voice()

    @override
    def hideEvent(self, a0: QHideEvent | None) -> None:
        self.stop()
        self._close_process()
        super().hideEvent(a0)

    def _change_voice(self) -> None:
        engine = ENGINES[find_engine_name(self.settings.voice_id)]
        if self._speaker is not None and self._speaker.spec is not engine:
            self.stop()
            self._close_process()
        self._load_voice()

    def _close_process(self) -> None:
        """Keep an engine process warm between two phrases, but not after the page."""
        speaker, self._speaker = self._speaker, None
        if speaker is not None and speaker.spec.own_process and not self._output.streaming:
            speaker.engine.close()
