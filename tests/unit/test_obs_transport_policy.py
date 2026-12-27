"""Defensive policy checks with a mocked local transport and no live OBS connection."""

from __future__ import annotations

import asyncio
import ipaddress
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from lindoma import obs


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("host", "port", "password"),
    [
        ("studio.example", 4455, ""),
        ("192.0.2.10", 4455, ""),
        ("::", 4455, ""),
        ("127.0.0.1", 0, ""),
        ("127.0.0.1", 4455, "test-password"),
    ],
)
async def test_unsupported_obs_configuration_does_not_open_socket(
    monkeypatch, caplog, host, port, password
):
    socket = AsyncMock()
    monkeypatch.setattr(obs, "_open_loopback_websocket", socket)
    connection = obs.OBSConnection(host=host, port=port, password=password)

    assert await connection.connect() is False
    assert connection.connected is False
    socket.assert_not_awaited()
    if password:
        assert password not in repr(connection)
        assert password not in caplog.text


class _MockWebSocket:
    def __init__(self, *, reply_to_subscription=True):
        self._responses = asyncio.Queue()
        self._reply_to_subscription = reply_to_subscription
        self.requests = []
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        response = await self._responses.get()
        if response is None:
            raise StopAsyncIteration
        return json.dumps(response)

    async def send(self, raw):
        request = json.loads(raw)
        self.requests.append(request)
        kind = request["request_type"]
        if kind == "SubscribeToOBSEvents" and not self._reply_to_subscription:
            await self._responses.put(None)
            return
        data = {"sceneName": "Test scene"} if kind == "GetCurrentProgramScene" else {}
        await self._responses.put({"request_id": request["request_id"], "data": data})

    async def close(self):
        self.closed = True


@pytest.mark.asyncio
@pytest.mark.parametrize(("host", "address"), [("localhost", "127.0.0.1"), ("[::1]", "::1")])
async def test_legacy_obs_starts_after_successful_local_subscription(monkeypatch, host, address):
    ws = _MockWebSocket()
    dial = AsyncMock(return_value=ws)
    monkeypatch.setattr(obs, "_open_loopback_websocket", dial)
    connection = obs.OBSConnection(host=host)
    try:
        assert await connection.connect() is True
        assert connection.connected
        dial.assert_awaited_once_with(ipaddress.ip_address(address), obs.OBS_DEFAULT_PORT)
        assert await connection.get_current_scene() == "Test scene"
    finally:
        await connection.disconnect()
    assert ws.closed
    assert not connection.connected


@pytest.mark.asyncio
async def test_transport_upgrade_without_observed_subscription_is_not_connected(monkeypatch):
    ws = _MockWebSocket(reply_to_subscription=False)
    monkeypatch.setattr(obs, "_open_loopback_websocket", AsyncMock(return_value=ws))
    connection = obs.OBSConnection()
    assert await connection.connect() is False
    assert connection.connected is False
    assert ws.closed


@pytest.mark.asyncio
async def test_loopback_transport_passes_no_auth_headers_to_websocket(monkeypatch):
    from websockets.asyncio import client

    connected_socket = MagicMock()
    open_socket = MagicMock(return_value=connected_socket)
    monkeypatch.setattr(obs.socket, "socket", open_socket)
    dial = AsyncMock()
    monkeypatch.setattr(asyncio.get_running_loop(), "sock_connect", dial)
    handshake = AsyncMock(return_value=object())
    monkeypatch.setattr(client, "connect", handshake)

    ws = await obs._open_loopback_websocket(ipaddress.ip_address("127.0.0.1"), 4455)
    assert ws is handshake.return_value
    dial.assert_awaited_once_with(connected_socket, ("127.0.0.1", 4455))
    args, kwargs = handshake.await_args
    assert args == ("ws://127.0.0.1:4455",)
    assert kwargs["sock"] is connected_socket
    assert "additional_headers" not in kwargs and "extra_headers" not in kwargs


def test_obs_browser_source_renders_queue_fields_as_plain_text():
    html = obs.BROWSER_SOURCE_HTML
    assert "text.textContent = hiddenText(item.text_length);" in html
    assert "textContent = hiddenText(current.text_length);" in html
    assert "voice.textContent" in html
    assert "innerHTML" not in html
    assert "fetch('/api/queue')" in html


@pytest.mark.asyncio
async def test_removed_obs_trigger_unsubscribes_and_clears_cooldown():
    connection = obs.OBSConnection()
    engine = obs.OBSTriggerEngine(connection)
    event = obs.OBSEvent.STREAM_START
    action = obs.OBSAction(obs.TriggerAction.SPEAK_TEXT, {"text": "test voice", "voice": "test"})
    trigger = obs.OBSTrigger("t1", "Test", event, [action], cooldown=30)
    handler = AsyncMock()
    engine.register_handler(obs.TriggerAction.SPEAK_TEXT, handler)

    assert engine.add_trigger(trigger)
    assert not engine.add_trigger(trigger)
    assert len(connection._event_handlers[event.value]) == 1
    await connection._dispatch_event(event.value, {})
    handler.assert_awaited_once()
    assert trigger.id in engine._last_fired

    assert engine.remove_trigger(trigger.id)
    assert trigger.id not in engine._last_fired
    assert not connection._event_handlers[event.value]
    await connection._dispatch_event(event.value, {})
    handler.assert_awaited_once()

    assert engine.add_trigger(trigger)
    await connection._dispatch_event(event.value, {})
    assert handler.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [obs.TriggerAction.SPEAK, obs.TriggerAction.SPEAK_TEXT])
async def test_obs_trigger_logs_length_only(caplog, kind):
    engine = obs.OBSTriggerEngine(obs.OBSConnection())
    text = "sample text to keep out of the log"
    action = obs.OBSAction(kind, {"text": text, "voice": "test"})
    trigger = obs.OBSTrigger("t", "Test", obs.OBSEvent.STREAM_START, [action])
    with caplog.at_level("INFO", logger="lindoma.obs"):
        await engine._execute_action(trigger, action)
    assert f"{len(text)} characters" in caplog.text
    assert text not in caplog.text
