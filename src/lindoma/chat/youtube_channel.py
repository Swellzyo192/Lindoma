"""Find the channel of a stream; YouTube gives no chat without it."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from pytchat import config, util
from pytchat.exceptions import InvalidVideoIdException

if TYPE_CHECKING:
    import httpx

_PAGES = ("https://www.youtube.com/watch?v=", "https://www.youtube.com/embed/")
_OWNER = re.compile(r'\\?"channelId\\?":\\?"(UC[\w-]{22})')


def channel_id(client: httpx.Client, video_id: str) -> str:
    """Return the owner of the stream: the first channel its page names."""
    for page in _PAGES:
        owner = _OWNER.search(client.get(page + video_id, headers=config.headers).text)
        if owner:
            return owner[1]
    message = f"YouTube does not name the channel of {video_id}"
    raise InvalidVideoIdException(message)


def install_channel_lookup() -> None:
    """Replace the lookup of pytchat: the pages it reads no longer name the channel."""
    util.get_channelid = channel_id
