"""EventSub revocation received before its REST confirmation must be terminal."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from lindoma.chat.listeners import ChatEventListener, TwitchListener
from lindoma.chat.twitch_session import TwitchSessionError
from lindoma.core.runtime import SimpleModeController


@pytest.mark.asyncio
@pytest.mark.parametrize("completion", ["success", "transport_error"])
async def test_revocation_during_subscribe_does_not_reconnect(monkeypatch, completion):
    import twitchio

    events = {}
    subscriptions = []
    stop = asyncio.Event()
    client = Mock()
    client.login = AsyncMock()
    client.close = AsyncMock()
    client.fetch_users = AsyncMock(return_value=[SimpleNamespace(id="fixture-broadcaster")])

    def listen():
        def register(fn):
            events[fn.__name__] = fn
            return fn
        return register

    client.listen.side_effect = listen

    async def subscribe(*args, **kwargs):
        subscriptions.append(True)
        if len(subscriptions) > 1:
            stop.set()  # Bound the baseline failure deterministically.
        await events["event_message"](SimpleNamespace(text="must not be delivered"))
        await events["event_subscription_revoked"](
            SimpleNamespace(status=SimpleNamespace(value="authorization_revoked"))
        )
        if completion == "transport_error":
            raise ConnectionError("closed while awaiting confirmation")
        return {"data": [{"id": "test-sub"}]}

    client.subscribe_websocket = AsyncMock(side_effect=subscribe)
    monkeypatch.setattr(twitchio, "Client", lambda **kw: client)
    monkeypatch.setattr(TwitchListener, "_validate_access", staticmethod(
        AsyncMock(return_value=SimpleNamespace(user_id="fixture-reader"))
    ))
    monkeypatch.setattr("lindoma.core.privacy.require_network", lambda: None)
    listener = TwitchListener("local", "fixture")
    seen = []
    connected = []
    listener.set_event_listener(ChatEventListener(on_message=seen.append, on_connect=lambda: connected.append(True)))
    controller = SimpleModeController(reconnect_delay=.001)
    controller._log = Mock()
    try:
        # Use the real supervisor, which would retry a transient ConnectionError.
        with pytest.raises(TwitchSessionError, match="отозвана") as failure:
            await asyncio.wait_for(controller._supervise(listener, "room", stop), timeout=2)
    finally:
        await listener.disconnect()
    assert failure.value.code == "revoked"
    assert "отозвана" in controller._safe_fatal_status(failure.value)
    assert len(subscriptions) == 1
    assert not seen and not connected and not listener.connected
    controller._log.reconnect_attempt.assert_not_called()
