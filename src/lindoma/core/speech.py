"""Speech for one voice: load it, synthesize a text, fall back to Piper."""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, NamedTuple, TypeVar

from lindoma.core.bounded import (
    FALLBACK_LOADING,
    FALLBACK_SYNTHESIS,
    LOADING,
    SYNTHESIS,
    Stage,
    StageStoppedError,
    run_bounded,
    wait_until_idle,
)
from lindoma.core.logger import monotonic_ms
from lindoma.core.voice_options import DEFAULT_VOICE
from lindoma.core.voice_settings import DEFAULT_SPEED, get_voice_tuning

if TYPE_CHECKING:
    from collections.abc import Callable

    from lindoma.voices.engines import EngineSpec

T = TypeVar("T")

FALLBACK_VOICE = DEFAULT_VOICE
DEFAULT_SYNTHESIS_TIMEOUT_S = 10.0
# A cold ONNX model can need a real download, unlike steady-state synthesis.
DEFAULT_MODEL_PREP_TIMEOUT_S = 120.0


class Speech(NamedTuple):
    """A synthesized message."""

    wav: bytes
    fell_back: bool
    synth_ms: float


@dataclass(frozen=True)
class Speaker:
    """One voice on its engine. Every call blocks, so use a worker thread."""

    spec: EngineSpec
    engine: Any
    voice_id: str
    # Speaks when a cloud engine fails; a chosen local voice is never replaced.
    fallback_engine: Any = None
    fallback_voice: str = FALLBACK_VOICE
    synthesis_timeout_s: float = DEFAULT_SYNTHESIS_TIMEOUT_S
    loading_timeout_s: float = DEFAULT_MODEL_PREP_TIMEOUT_S
    cancel: threading.Event = field(default_factory=threading.Event)

    @property
    def needs_loading(self) -> bool:
        """Cloud engines have nothing to load."""
        return hasattr(self.engine, "ensure_voice")

    def wait_until_idle(self) -> None:
        """Wait for the call that a previous session left on the engine."""
        wait_until_idle(self.engine, self.synthesis_timeout_s, self.cancel)

    def load(self) -> None:
        """Load the voice; an engine process starts here, before the first message."""
        if self.spec.own_process:
            self._run_in_process(
                lambda: self.engine.warm_up(self.voice_id, self.cancel),
                LOADING,
                self.loading_timeout_s,
            )
            return
        run_bounded(
            lambda: self.engine.ensure_voice(self.voice_id),
            LOADING,
            self.loading_timeout_s,
            self.engine,
            self.cancel,
        )

    def synthesize(self, text: str, speed: float | None = None) -> Speech:
        """Synthesize the text; without ``speed`` use the saved speed of the voice."""
        started = time.perf_counter()
        if speed is None:
            speed = get_voice_tuning(self.voice_id).speed
        options = {} if math.isclose(speed, DEFAULT_SPEED) else {"speed": speed}
        fell_back = False
        if self.spec.own_process:
            wav = self._speak_in_process(text, options)
        else:
            try:
                wav = self._speak(text, options)
            except OSError:  # no network, or a time limit
                if not self.spec.cloud or self.fallback_engine in (None, self.engine):
                    raise
                wav = self._speak_on_fallback(text, options)
                fell_back = True
        return Speech(wav, fell_back, monotonic_ms(started))

    def _speak(self, text: str, options: dict[str, float]) -> bytes:
        # A call that ran out of time still occupies the engine.
        self.wait_until_idle()
        return run_bounded(
            lambda: self.engine.speak(text, self.voice_id, **options),
            SYNTHESIS,
            self.synthesis_timeout_s,
            self.engine,
            self.cancel,
        )

    def _speak_in_process(self, text: str, options: dict[str, float]) -> bytes:
        if not self.engine.has_warm_worker:  # it crashed or was stopped after a time limit
            self.load()
        return self._run_in_process(
            lambda: self.engine.speak(text, self.voice_id, cancel_event=self.cancel, **options),
            SYNTHESIS,
            self.synthesis_timeout_s,
        )

    def _run_in_process(self, call: Callable[[], T], stage: Stage, timeout_s: float) -> T:
        try:
            return run_bounded(call, stage, timeout_s, self.engine, self.cancel)
        except (TimeoutError, StageStoppedError):
            self.engine.cancel()
            # The stopped call needs a moment to return; the next one would find it busy.
            self.wait_until_idle()
            raise

    def _speak_on_fallback(self, text: str, options: dict[str, float]) -> bytes:
        engine = self.fallback_engine
        try:
            if hasattr(engine, "ensure_voice"):
                run_bounded(
                    lambda: engine.ensure_voice(self.fallback_voice),
                    FALLBACK_LOADING,
                    self.loading_timeout_s,
                    engine,
                    self.cancel,
                )
            return run_bounded(
                lambda: engine.speak(text, self.fallback_voice, **options),
                FALLBACK_SYNTHESIS,
                self.synthesis_timeout_s,
                engine,
                self.cancel,
            )
        except ModuleNotFoundError as exc:
            message = (
                f"Piper fallback недоступен: {exc}. "
                "Установите пакет piper-tts (pip install piper-tts)."
            )
            raise RuntimeError(message) from exc
