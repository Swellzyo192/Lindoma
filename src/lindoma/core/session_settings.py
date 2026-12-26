"""Last explicit desktop choices: no credentials, query strings or chat history."""
from __future__ import annotations

from dataclasses import dataclass
from lindoma.core.settings_store import read_settings, update_settings
from lindoma.user_paths import current


@dataclass(frozen=True)
class SessionSettings:
    platform: str = "twitch"
    channel: str = ""
    video_id: str = ""
    voice_id: str = ""
    master_volume: int = 80
    output_device: str = ""


def _text(value, maximum):
    return value if isinstance(value, str) and len(value) <= maximum and value.isprintable() else ""


def _target(value, platform):
    if not isinstance(value, str) or not value.strip():
        return ""
    if platform == "twitch":
        from lindoma.chat.twitch_session import normalize_twitch_channel, TwitchChannelError
        try:
            return normalize_twitch_channel(value)
        except TwitchChannelError:
            return ""
    from lindoma.chat.youtube_target import youtube_video_id
    try:
        return youtube_video_id(value)
    except ValueError:
        return ""


def load_session(path=None):
    data = read_settings(path or current().settings_file)
    raw = data.get("session")
    raw = raw if isinstance(raw, dict) else {}
    volume = raw.get("master_volume")
    platform = raw.get("platform")
    return SessionSettings(
        platform=platform if platform in ("twitch", "youtube") else "twitch",
        channel=_target(raw.get("channel"), "twitch"),
        video_id=_target(raw.get("video_id"), "youtube"),
        voice_id=_text(raw.get("voice_id"), 256),
        master_volume=volume if type(volume) is int and 0 <= volume <= 100 else 80,
        output_device=_text(data.get("output_device"), 1024),
    )


def save_session(path=None, **changes):
    """One transaction; omitted fields stay unchanged (including temporary device)."""
    if changes.keys() - SessionSettings.__dataclass_fields__.keys():
        raise ValueError("Unknown desktop setting")
    new = dict(changes)
    for name, platform in (("channel", "twitch"), ("video_id", "youtube")):
        if name in new:
            value = new[name]
            canonical = _target(value, platform)
            if value and not canonical:
                raise ValueError("Invalid chat target")
            new[name] = canonical
    for name, maximum in (("voice_id", 256), ("output_device", 1024)):
        if name in new and (not isinstance(new[name], str)
                            or (new[name] and not _text(new[name], maximum))):
            raise ValueError("Invalid desktop setting")
    if "platform" in new and new["platform"] not in ("twitch", "youtube"):
        raise ValueError("Invalid platform")
    if "master_volume" in new and (type(new["master_volume"]) is not int
                                   or not 0 <= new["master_volume"] <= 100):
        raise ValueError("Invalid volume")
    def merge(data):
        previous = data.get("session")
        session = dict(previous) if isinstance(previous, dict) else {}
        for key, value in new.items():
            if key == "output_device":
                data[key] = value
            else:
                session[key] = value
        data["session"] = session
    update_settings(path or current().settings_file, merge)
