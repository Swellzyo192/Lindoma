"""ч.3 п.10 — reconnect-ветка: разрыв в середине стрима виден в логе.

В ч.2 ветка не была проверена: падение соединения в середине стрима не писало
``reconnect_attempt``, поэтому «восстановление» было невозможно подтвердить по
логу. Здесь фейковый обрыв и проверка события с reason и backoff.
"""

from __future__ import annotations

import asyncio

import pytest

from lindoma.core.runtime import SimpleModeController


class _FakeListener:
    """Disconnects immediately on every wait, then stays up."""

    def __init__(self) -> None:
        self.connects = 0
        self.drops = 0

    async def connect(self, channel: str) -> None:
        self.connects += 1

    async def wait_disconnected(self):
        self.drops += 1
        return None


class _FakeLog:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def __getattr__(self, name: str):
        def _record(*args, **kwargs) -> None:
            self.events.append({"event": name, **kwargs})

        return _record


@pytest.mark.asyncio
async def test_midstream_drop_emits_reconnect_attempt() -> None:
    listener = _FakeListener()
    log = _FakeLog()
    ctl = SimpleModeController(listener_factory=lambda: listener, reconnect_delay=0.01)
    ctl._log = log

    # One drop is enough; cancel the supervision loop instead of racing it with
    # a stop event (the loop breaks on stop before it can log the drop).
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(ctl._supervise(listener, "chan", asyncio.Event()), 0.2)

    reconnects = [e for e in log.events if e["event"] == "reconnect_attempt"]
    assert reconnects, "разрыв в середине стрима не залогирован"
    assert reconnects[0]["reason"] == "disconnected"
    assert reconnects[0]["backoff_s"] > 0
    assert reconnects[0]["platform"] == "twitch"
    assert listener.connects >= 2, "после обрыва не было переподключения"

def test_queue_full_drop_is_logged() -> None:
    """D1: переполнение очереди пишет message_dropped(reason=queue_full)."""
    import asyncio

    from lindoma.core.runtime import SimpleModeController

    log = _FakeLog()
    ctl = SimpleModeController(listener_factory=lambda: _FakeListener(), reconnect_delay=0.01)
    ctl._log = log
    queue: asyncio.Queue = asyncio.Queue(maxsize=1)
    handler = ctl._make_handler(queue)

    class _Msg:
        def __init__(self, user: str, message: str) -> None:
            self.user = user
            self.message = message

    handler(_Msg("a", "первое"))
    handler(_Msg("b", "второе"))  # вытесняет "первое"
    drops = [e for e in log.events if e["event"] == "message_dropped"]
    assert drops and drops[0]["reason"] == "queue_full"
    assert drops[0]["user"] == "a"
    # Plaintext hashing happens in the logger (covered by test_logger); here we
    # only assert the runtime emits the drop with the right reason.
