"""Read the live chat of a YouTube stream."""

from __future__ import annotations

import json
from base64 import urlsafe_b64encode
from typing import TYPE_CHECKING
from urllib.parse import quote

import httpx

from lindoma.chat.youtube_text import mapping, read_items, sequence, string
from lindoma.core.language import tr

if TYPE_CHECKING:
    from lindoma.chat.youtube_text import YouTubeItem

_CHAT_PAGE = "https://www.youtube.com/live_chat"
_STREAM_PAGE = "https://www.youtube.com/watch"
_POLL = "https://www.youtube.com/youtubei/v1/live_chat/get_live_chat"
_BROWSER = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/143.0.0.0 Safari/537.36"
)
_NEXT = ("invalidationContinuationData", "timedContinuationData", "reloadContinuationData")
_REPLAY = "playerSeekContinuationData"
_DEFAULT_INTERVAL_MS = 5_000
_MAX_INTERVAL_MS = 60_000


class NoChatError(Exception):
    """The stream has no live chat: it is turned off, or the stream is over."""


class UnknownAnswerError(Exception):
    """YouTube answered in a form this module does not know."""

    def __init__(self) -> None:
        super().__init__(tr("неожиданный ответ YouTube", "unexpected answer of YouTube"))


def _embedded(page: str, name: str) -> dict[str, object]:
    """Return the JSON object that follows ``name`` in a script of the page."""
    _, found, rest = page.partition(name)
    if not found:
        raise UnknownAnswerError
    return mapping(json.JSONDecoder().raw_decode(rest)[0])


def _path(source: object, *keys: str) -> dict[str, object]:
    for key in keys:
        source = mapping(source).get(key)
    return mapping(source)


def _varint(number: int) -> bytes:
    low, rest = number & 0x7F, number >> 7
    return bytes([low | 0x80]) + _varint(rest) if rest else bytes([low])


def _field(number: int, value: bytes | int) -> bytes:
    """Encode one field of a protobuf message."""
    if isinstance(value, int):
        return _varint(number << 3) + _varint(value)
    return _varint(number << 3 | 2) + _varint(len(value)) + value


def _all_messages(contents: dict[str, object]) -> str:
    """Return the continuation of "Live chat"; "Top chat" before it hides messages."""
    header = _path(contents, "liveChatRenderer", "header", "liveChatHeaderRenderer")
    menu = _path(header, "viewSelector", "sortFilterSubMenuRenderer")
    views = sequence(menu.get("subMenuItems"))
    view = _path(views[-1] if views else None, "continuation", "reloadContinuationData")
    continuation = string(view.get("continuation"))
    if not continuation:
        raise UnknownAnswerError
    return continuation


def _named_chat(channel_id: str, video_id: str) -> str:
    """Encode the continuation of "Live chat"; "Top chat" is 4 in the field 16."""
    stream = _field(1, channel_id.encode()) + _field(2, video_id.encode())
    target = _field(1, _field(5, stream)) + _field(4, 1)
    request = _field(3, urlsafe_b64encode(target)) + _field(6, 1) + _field(16, _field(1, 1))
    return quote(urlsafe_b64encode(_field(119693434, request)))


class YouTubeChat:
    """The chat of one stream from the moment of the connection."""

    def __init__(self, video_id: str) -> None:
        self.interval = 0.0
        self._client = httpx.Client(headers={"User-Agent": _BROWSER}, timeout=10)
        try:
            self._open(video_id)
        except BaseException:
            self.close()
            raise

    def _open(self, video_id: str) -> None:
        page = self._get(_CHAT_PAGE, video_id)
        self._context = _embedded(page, '"INNERTUBE_CONTEXT":')
        contents = _path(_embedded(page, 'ytInitialData"] = '), "contents")
        # An age-restricted stream hides its chat here, but answers a request that names it.
        self._continuation = (
            _all_messages(contents)
            if "liveChatRenderer" in contents
            else _named_chat(self._channel_id(video_id), video_id)
        )
        history = self.read()
        if history is None:
            raise NoChatError

    def _get(self, page: str, video_id: str) -> str:
        return self._client.get(page, params={"v": video_id}).raise_for_status().text

    def _channel_id(self, video_id: str) -> str:
        page = self._get(_STREAM_PAGE, video_id)
        channel_id = page.partition('"channelId":"')[2].partition('"')[0]
        if not channel_id:
            raise UnknownAnswerError
        return channel_id

    def read(self) -> list[YouTubeItem] | None:
        """Return the messages since the last call, or None when the chat is over."""
        response = self._client.post(
            _POLL, json={"context": self._context, "continuation": self._continuation}
        )
        answer = mapping(response.raise_for_status().json())
        if "error" in answer or "errors" in mapping(answer.get("responseContext")):
            raise UnknownAnswerError
        chat = _path(answer, "continuationContents", "liveChatContinuation")
        following = sequence(chat.get("continuations"))
        if not following or _REPLAY in mapping(following[0]):
            return None
        data: dict[str, object] = {}
        for kind in _NEXT:
            data = data or _path(following[0], kind)
        self._continuation = string(data.get("continuation"))
        if not self._continuation:
            raise UnknownAnswerError
        interval = data.get("timeoutMs")
        if not isinstance(interval, int):
            interval = _DEFAULT_INTERVAL_MS
        self.interval = min(interval, _MAX_INTERVAL_MS) / 1000
        return list(read_items(sequence(chat.get("actions"))))

    def close(self) -> None:
        self._client.close()
