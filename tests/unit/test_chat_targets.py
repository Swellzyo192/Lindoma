"""What the user types becomes a channel login or a video id without any request."""

import pytest

from lindoma.chat.twitch_session import (
    SessionFailure,
    TwitchSessionError,
    normalize_twitch_channel,
)
from lindoma.chat.youtube_target import youtube_video_id

VIDEO = "aB0_-deFgH9"


@pytest.mark.parametrize(
    "target",
    [
        "room_123",
        " @Room_123 ",
        "#room_123",
        "https://www.twitch.tv/room_123/",
        "HTTPS://M.TWITCH.TV/Room_123?private=value",
        "twitch.tv/room_123/chat",
        "https://www.twitch.tv/popout/room_123/chat?popout=1",
    ],
)
def test_twitch_channel_forms(target: str) -> None:
    assert normalize_twitch_channel(target) == "room_123"


@pytest.mark.parametrize(
    "target",
    [
        "",
        "#",
        "not a login",
        "a" * 26,
        "канал",
        "/channel",
        "https://www.twitch.tv/",
        "https://twitch.tv/videos/123",
        "https://www.twitch.tv/directory",
        "https://twitch.tv/popout/chat",
        "https://twitch.tv/room/name",
        "https://twitch.tv:777/room",
        "https://twitch.tv@outside.invalid/room",
        "https://twitch.tv.outside.invalid/room",
        "https://outside.invalid/twitch.tv/room",
        "https://www.twitch.tv/a%2Fb",
        "https://[bad",
    ],
)
def test_other_twitch_input_is_refused_without_echo(target: str) -> None:
    with pytest.raises(TwitchSessionError) as error:
        normalize_twitch_channel(target)
    assert error.value.code is SessionFailure.INVALID_CHANNEL
    assert "outside" not in str(error.value)


@pytest.mark.parametrize(
    "target",
    [
        VIDEO,
        f" {VIDEO} ",
        f"youtu.be/{VIDEO}?si=X",
        f"https://youtube.com/watch?v={VIDEO}&t=20",
        f"https://www.youtube.com/watch?app=desktop&v={VIDEO}",
        f"https://m.youtube.com/live/{VIDEO}#fragment",
        f"http://www.youtube.com/embed/{VIDEO}",
        f"https://www.youtube.com/shorts/{VIDEO}/",
    ],
)
def test_youtube_forms(target: str) -> None:
    assert youtube_video_id(target) == VIDEO


@pytest.mark.parametrize(
    "target",
    [
        "",
        "user",
        f"https://not-youtube.org/watch?v={VIDEO}",
        f"https://youtu.be@bad.host/{VIDEO}",
        "https://youtube.com/@channel/live",
        "https://www.youtube.com/watch",
        f"file://youtube.com/watch?v={VIDEO}",
        "https://[bad",
        f"{VIDEO}extra",
    ],
)
def test_other_youtube_input_is_refused(target: str) -> None:
    with pytest.raises(ValueError, match="YouTube"):
        youtube_video_id(target)
