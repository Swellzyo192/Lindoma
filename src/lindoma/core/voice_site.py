"""Piper voices from a site of the user: a JSON catalog with the size and SHA-256 of every file."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urljoin, urlsplit

from lindoma.core.community_voices import (
    HUB,
    MAX_LISTING_BYTES,
    CommunityVoice,
    add_repository,
    is_site_link,
    save_repository,
)
from lindoma.core.model_transport import DownloadError, open_public, stream_artifact

if TYPE_CHECKING:
    from collections.abc import Callable

FORMAT = "lindoma.piper-catalog.v1"


def add_link(text: str, directory: Path, check_cancelled: Callable[[], None] | None = None) -> int:
    """Save the voices of a Hugging Face repository or of a site; return their number."""
    link = text.strip()
    if link.startswith("https://") and not link.startswith(HUB):
        return _add_site(link, directory, check_cancelled)
    return add_repository(link, directory, check_cancelled)


def _add_site(url: str, directory: Path, check_cancelled: Callable[[], None] | None) -> int:
    if not is_site_link(url):
        reason = (
            "нужна https-ссылка без пароля, порта и знака #.",
            "an https link without a password, a port and # is needed.",
        )
        raise DownloadError(*reason)
    with tempfile.TemporaryDirectory(prefix="lindoma-listing-") as work:
        listing = Path(work) / "catalog.json"
        stream_artifact(
            url,
            listing,
            origins=frozenset({urlsplit(url).hostname or ""}),
            max_bytes=MAX_LISTING_BYTES,
            url_opener=open_public,
            check_cancelled=check_cancelled,
        )
        found = _voices_of(url, listing.read_bytes())
    if not found:
        reason = (
            "в каталоге нет голосов Piper с адресом, размером и SHA-256 каждого файла.",
            "the catalog has no Piper voices with the address, size and SHA-256 of every file.",
        )
        raise DownloadError(*reason)
    save_repository(url, found, directory)
    return len(found)


def _voices_of(url: str, content: bytes) -> list[CommunityVoice]:
    records: Any = None
    try:
        catalog: dict[str, Any] = json.loads(content)
        if catalog["format"] == FORMAT:
            records = catalog["voices"]
    except (KeyError, TypeError, ValueError, RecursionError):
        pass
    if not isinstance(records, list):
        reason = (
            f"по ссылке нет каталога JSON с форматом {FORMAT}.",
            f"there is no JSON catalog of the format {FORMAT} at this link.",
        )
        raise DownloadError(*reason)
    voices: list[CommunityVoice] = []
    for record in cast("list[Any]", records):
        try:
            voices.append(_voice_of(url, record))
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return voices


def _voice_of(url: str, record: dict[str, Any]) -> CommunityVoice:
    model, config = record["model"], record["config"]
    voice = CommunityVoice(
        repository=url,
        commit="",
        path=urlsplit(urljoin(url, model["url"])).path.removeprefix("/"),
        language=record.get("language", "").split("-")[0],
        model_size=model["bytes"],
        model_sha256=model["sha256"],
        config_size=config["bytes"],
        config_sha256=config["sha256"],
    )
    addresses = (urljoin(url, model["url"]), urljoin(url, config["url"]))
    if addresses != (voice.url, f"{voice.url}.json"):
        message = "Files of another host or with unexpected names"
        raise ValueError(message)
    return voice
