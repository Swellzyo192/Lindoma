"""The channel of a stream is read from its page."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from pytchat import util
from pytchat.core.pytchat import PytchatCore
from pytchat.exceptions import InvalidVideoIdException

from lindoma.chat.listeners import YouTubeListener
from lindoma.chat.youtube_channel import channel_id

VIDEO = "abcdefghijk"
OWNER = "UC" + "o" * 22
OTHER = "UC" + "x" * 22


def _client(pages: dict[str, str]) -> httpx.Client:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=pages.get(request.url.path, ""))

    return httpx.Client(transport=httpx.MockTransport(answer))


@pytest.mark.parametrize(
    "pages",
    [
        {"/watch": f'"channelId":"{OWNER}", "channelId":"{OTHER}"'},
        {"/watch": "consent page", f"/embed/{VIDEO}": rf"\"channelId\":\"{OWNER}\""},
    ],
)
def test_owner_of_the_stream_is_found(pages: dict[str, str]) -> None:
    assert channel_id(_client(pages), VIDEO) == OWNER


def test_page_without_a_channel_is_an_error() -> None:
    with pytest.raises(InvalidVideoIdException, match=VIDEO):
        channel_id(_client({}), VIDEO)


def test_connection_uses_this_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pytchat.util.get_channelid", None)
    used: list[object] = []

    def setup(core: PytchatCore) -> None:
        used.append(vars(util)["get_channelid"])
        core.terminate()

    monkeypatch.setattr(PytchatCore, "_setup", setup)

    async def session() -> None:
        listener = YouTubeListener()
        await listener.connect(VIDEO)
        await listener.disconnect()

    asyncio.run(session())
    assert used == [channel_id]
