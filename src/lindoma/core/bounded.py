"""Time limits for engine calls that cannot be interrupted."""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Generic, TypeVar, cast

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import TracebackType

T = TypeVar("T")

_POLL_S = 0.05


class StageStoppedError(RuntimeError):
    """The caller no longer needs the result of a running stage."""


@dataclass(frozen=True)
class Stage:
    """A kind of work with its own limit of simultaneous calls."""

    name: str
    slots: threading.BoundedSemaphore


# The fallback has its own slots: hanging primary calls must not block the recovery.
_FALLBACK_SLOTS = threading.BoundedSemaphore(2)
SYNTHESIS = Stage("синтез", threading.BoundedSemaphore(4))
LOADING = Stage("подготовка голоса", threading.BoundedSemaphore(2))
FALLBACK_SYNTHESIS = Stage("резервный синтез", _FALLBACK_SLOTS)
FALLBACK_LOADING = Stage("подготовка резервного голоса", _FALLBACK_SLOTS)

_lock = threading.Lock()
_busy_engines: set[int] = set()


class _Outcome(Generic[T]):
    """Carries the result or the error of a call out of its thread."""

    def __init__(self) -> None:
        self.value: T | None = None
        self.error: BaseException | None = None

    def __enter__(self) -> None:
        return None

    def __exit__(
        self,
        _type: type[BaseException] | None,
        error: BaseException | None,
        _traceback: TracebackType | None,
    ) -> bool:
        self.error = error
        return True


def is_busy(engine: object) -> bool:
    """Tell whether a call to the engine is still running, even after its time limit."""
    return id(engine) in _busy_engines


def wait_until_idle(engine: object, timeout_s: float, cancel: threading.Event) -> None:
    """Stop does not end a native call, so the next session can find its engine busy."""
    deadline = time.monotonic() + timeout_s
    while is_busy(engine) and time.monotonic() < deadline:
        if cancel.wait(_POLL_S):
            return


def _claim(stage: Stage, engine: object) -> None:
    with _lock:
        if is_busy(engine):
            message = f"{stage.name}: предыдущая операция ещё выполняется"
            raise TimeoutError(message)
        if not stage.slots.acquire(blocking=False):
            message = f"{stage.name}: все рабочие слоты заняты"
            raise TimeoutError(message)
        _busy_engines.add(id(engine))


def _release(stage: Stage, engine: object) -> None:
    with _lock:
        _busy_engines.remove(id(engine))
        stage.slots.release()


def _wait(done: threading.Event, stage: Stage, timeout_s: float, cancel: threading.Event) -> None:
    deadline = time.monotonic() + timeout_s if timeout_s > 0 else math.inf
    while not done.is_set():
        if cancel.is_set():
            break
        left = deadline - time.monotonic()
        if left <= 0:
            message = f"{stage.name} дольше {timeout_s:g}s"
            raise TimeoutError(message)
        done.wait(min(left, _POLL_S))
    if cancel.is_set():
        raise StageStoppedError


def run_bounded(
    call: Callable[[], T],
    stage: Stage,
    timeout_s: float,
    engine: object,
    cancel: threading.Event,
) -> T:
    """Run the call in its own thread and wait for at most ``timeout_s`` (0: no limit).

    An overdue call keeps its slot and its engine until it really returns.
    """
    if cancel.is_set():
        raise StageStoppedError
    _claim(stage, engine)
    outcome: _Outcome[T] = _Outcome()
    done = threading.Event()

    def work() -> None:
        with outcome:
            outcome.value = call()
        _release(stage, engine)
        done.set()

    # A pool would join a hung native call when the app exits.
    thread = threading.Thread(target=work, daemon=True, name="lindoma-bounded-stage")
    try:
        thread.start()
    except RuntimeError:
        _release(stage, engine)
        raise
    _wait(done, stage, timeout_s, cancel)
    if outcome.error is not None:
        raise outcome.error
    return cast("T", outcome.value)
