"""One temporary poll error can reconnect and the same chat event is not repeated."""

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from lindoma.chat.listeners import ChatEventListener, YouTubeListener
from lindoma.core.runtime import SimpleModeController


@pytest.mark.asyncio
async def test_youtube_poll_interruption_reconnects_without_duplicate(monkeypatch):
    import pytchat

    item = SimpleNamespace(id="chat-stub-1", author=SimpleNamespace(name="reader"), message="test")
    first = Mock()
    first.is_alive.return_value = True
    first.get.side_effect = [[item], TimeoutError()]
    second = Mock()
    second.is_alive.return_value = True
    second.get.return_value = [item]
    fake_create = Mock(side_effect=[first, second])
    monkeypatch.setattr(pytchat, "create", fake_create)
    seen = []
    listener = YouTubeListener()
    listener.set_event_listener(ChatEventListener(on_message=seen.append))
    controller = SimpleModeController(platform="youtube", reconnect_delay=0.01)
    stop = asyncio.Event()
    supervise = asyncio.create_task(controller._supervise(listener, "video-stub1", stop))
    try:
        for _ in range(125):
            await asyncio.sleep(0.02)
            if second.get.called:
                break
        assert second.get.called and fake_create.call_count == 2
        assert [msg.message for msg in seen] == ["test"]
        assert first.terminate.call_count == 1
    finally:
        stop.set()
        await asyncio.wait_for(supervise, 3)
        await listener.disconnect()
