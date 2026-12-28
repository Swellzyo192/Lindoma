"""Playback of WAV clips on an audio output."""

from __future__ import annotations

import io
import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from lindoma.core.bounded import StageStoppedError

if TYPE_CHECKING:
    from collections.abc import Callable

    import numpy as np
    import numpy.typing as npt

# The default buffer (about 35 ms) runs dry under synthesis load, which is heard as crackling.
PLAYBACK_LATENCY_S = 0.2
# Some backends drop the buffered tail on stop, so the silence outlasts the buffer.
_TAIL_SILENCE_S = PLAYBACK_LATENCY_S + 0.05
# Short blocks let Stop and the volume act at once.
_BLOCK_S = 0.02


def _full_volume() -> float:
    return 1.0


def _ignore() -> None:
    return


@dataclass(frozen=True)
class Output:
    """Where and how a clip is played. ``volume`` is read before every block."""

    device: str | int | None = None
    volume: Callable[[], float] = _full_volume
    cancel: threading.Event = field(default_factory=threading.Event)
    strict: bool = False
    # Opening the device can take longer than synthesis, so it is called after the device is open.
    started: Callable[[], None] = _ignore
    first_write: Callable[[], None] = _ignore


def play(wav: bytes, output: Output, gain: float = 1.0) -> None:
    """Decode the WAV and play it to the end."""
    import soundfile as sf

    samples, sample_rate = sf.read(io.BytesIO(wav), dtype="float32")
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    write_samples(samples * gain, sample_rate, output)


def write_samples(samples: npt.NDArray[np.float32], sample_rate: int, output: Output) -> None:
    """Write mono samples to the device, or to the system default if that fails."""
    try:
        _write(samples, sample_rate, output, output.device)
    except StageStoppedError:
        raise
    except Exception:
        if output.strict or output.device is None or output.cancel.is_set():
            raise
        _write(samples, sample_rate, output, None)


def _write(
    samples: npt.NDArray[np.float32], sample_rate: int, output: Output, device: str | int | None
) -> None:
    import numpy as np
    import sounddevice as sd

    if output.cancel.is_set():
        raise StageStoppedError
    silence = np.zeros(int(sample_rate * _TAIL_SILENCE_S), dtype="float32")
    stream: Any = sd.OutputStream(
        samplerate=sample_rate, channels=1, device=device, latency=PLAYBACK_LATENCY_S
    )
    with stream:
        output.started()
        block = max(1, int(sample_rate * _BLOCK_S))
        for start in range(0, len(samples), block):
            if output.cancel.is_set():
                break
            volume = output.volume()
            part = samples[start : start + block]
            stream.write(part if volume == 1.0 else part * volume)
            if start == 0:
                output.first_write()
        else:
            stream.write(silence)
        if output.cancel.is_set():
            stream.abort()
            raise StageStoppedError
