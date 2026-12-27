"""Piper voices from a JSON catalog on a site."""

from __future__ import annotations

import hashlib
import io
import json
import socket
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest
from onnx_models import onnx_model

from lindoma.core import community_voices as cv
from lindoma.core import model_transport
from lindoma.core import voice_downloader as vd
from lindoma.core.model_transport import DownloadError
from lindoma.core.voice_site import add_link

if TYPE_CHECKING:
    from pathlib import Path

    from lindoma.core.community_voices import CommunityVoice

CATALOG = "https://voices.example.com/tts/catalog.json"
MODEL = onnx_model()
CONFIG = json.dumps(
    {
        "audio": {"sample_rate": 22050},
        "espeak": {"voice": "ru"},
        "num_symbols": 4,
        "num_speakers": 1,
        "phoneme_id_map": {"_": [0], "a": [3]},
    }
).encode()


def _file(url: str, content: bytes) -> dict[str, Any]:
    return {"url": url, "bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}


class _Site:
    """Answer the requests to one host."""

    def __init__(self) -> None:
        self.voice: dict[str, Any] = {
            "language": "ru-RU",
            "model": _file("voices/mine.onnx", MODEL),
            "config": _file("voices/mine.onnx.json", CONFIG),
        }
        self.catalog: Any = {"format": "lindoma.piper-catalog.v1", "voices": [self.voice]}
        self.urls: list[str] = []

    def open(self, url: str, origins: frozenset[str], *handlers: object) -> io.BytesIO:
        assert origins == {"voices.example.com"}
        assert handlers
        self.urls.append(url)
        return io.BytesIO(
            {
                CATALOG: json.dumps(self.catalog).encode(),
                "https://voices.example.com/tts/voices/mine.onnx": MODEL,
                "https://voices.example.com/tts/voices/mine.onnx.json": CONFIG,
            }[url]
        )


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> _Site:
    site = _Site()
    monkeypatch.setattr(model_transport, "open_trusted", site.open)
    return site


def _only(directory: Path) -> CommunityVoice:
    (voice,) = cv.community_voices(directory).values()
    return voice


@pytest.mark.parametrize(
    "base", ["voices/", "/tts/voices/", "https://voices.example.com/tts/voices/"]
)
def test_voice_is_added_installed_and_kept(base: str, site: _Site, tmp_path: Path) -> None:
    site.voice["model"]["url"] = f"{base}mine.onnx"
    site.voice["config"]["url"] = f"{base}mine.onnx.json"
    assert add_link(f" {CATALOG} ", tmp_path) == 1
    voice = _only(tmp_path)
    assert (voice.name, voice.language) == ("mine", "ru")
    assert site.urls == [CATALOG]
    assert not vd.is_voice_installed(voice.id, tmp_path)

    cv.install_community_voice(voice, tmp_path)
    assert vd.is_voice_intact(voice.id, tmp_path)
    cv.remove_repository(CATALOG, tmp_path)
    assert _only(tmp_path).id == voice.id


def test_removed_catalog_takes_its_voices_with_it(site: _Site, tmp_path: Path) -> None:
    add_link(CATALOG, tmp_path)
    site.voice["model"]["sha256"] = "0" * 64
    add_link(CATALOG, tmp_path)
    assert _only(tmp_path).model_sha256 == "0" * 64
    cv.remove_repository(CATALOG, tmp_path)
    assert cv.community_voices(tmp_path) == {}


def test_changed_file_is_not_installed(site: _Site, tmp_path: Path) -> None:
    site.voice["model"]["sha256"] = "0" * 64
    add_link(CATALOG, tmp_path)
    with pytest.raises(DownloadError, match="контрольная сумма"):
        cv.install_community_voice(_only(tmp_path), tmp_path)
    assert list(tmp_path.glob("custom-*")) == []


@pytest.mark.parametrize(
    ("part", "change"),
    [
        ("model", {"url": "https://other.example.com/tts/voices/mine.onnx"}),
        ("model", {"url": "http://voices.example.com/tts/voices/mine.onnx"}),
        ("model", {"url": "voices/мой.onnx"}),
        ("model", {"url": "voices/mine.onnx?token=1"}),
        ("config", {"url": "voices/other.json"}),
        ("model", {"bytes": model_transport.MAX_MODEL_BYTES + 1}),
        ("model", {"bytes": "10"}),
        ("config", {"bytes": cv.MAX_CONFIG_BYTES + 1}),
        ("config", {"sha256": ""}),
    ],
)
def test_unusable_voice_is_not_listed(
    part: str, change: dict[str, Any], site: _Site, tmp_path: Path
) -> None:
    site.voice[part] |= change
    with pytest.raises(DownloadError, match="нет голосов"):
        add_link(CATALOG, tmp_path)
    assert cv.community_voices(tmp_path) == {}


@pytest.mark.parametrize("catalog", [[], {}, {"format": "other", "voices": []}, "<html>"])
def test_other_pages_are_named(catalog: object, site: _Site, tmp_path: Path) -> None:
    site.catalog = catalog
    with pytest.raises(DownloadError, match="нет каталога"):
        add_link(CATALOG, tmp_path)


@pytest.mark.parametrize(
    "link",
    [
        "http://voices.example.com/catalog.json",
        "file:///etc/catalog.json",
        "https://me@voices.example.com/catalog.json",
        "https://voices.example.com:8443/catalog.json",
        "https://",
    ],
)
def test_other_links_are_refused_without_a_request(link: str, site: _Site, tmp_path: Path) -> None:
    with pytest.raises(DownloadError, match="нужна"):
        add_link(link, tmp_path)
    assert site.urls == []


@pytest.fixture
def connect(monkeypatch: pytest.MonkeyPatch) -> Mock:
    connect = Mock(side_effect=ConnectionRefusedError)
    monkeypatch.setattr(socket, "create_connection", connect)
    monkeypatch.setattr(model_transport, "RETRY_DELAYS", ())
    return connect


def _resolve_to(monkeypatch: pytest.MonkeyPatch, *addresses: str) -> None:
    found = [(0, 0, 0, "", (address, 443)) for address in addresses]
    monkeypatch.setattr(socket, "getaddrinfo", Mock(side_effect=[found]))


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "::1",
        "fd00::1",
        "::ffff:127.0.0.1",
        "64:ff9b::7f00:1",
    ],
)
def test_name_of_a_local_address_is_refused(
    address: str, connect: Mock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _resolve_to(monkeypatch, "93.184.215.14", address)
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:3128")
    with pytest.raises(DownloadError, match="локальной сети"):
        add_link(CATALOG, tmp_path)
    connect.assert_not_called()


def test_connection_goes_to_the_checked_address(
    connect: Mock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _resolve_to(monkeypatch, "93.184.215.14", "2606:4700::1111")
    with pytest.raises(DownloadError, match="соединение с voices"):
        add_link(CATALOG, tmp_path)
    assert [call.args[0] for call in connect.call_args_list] == [
        ("93.184.215.14", 443),
        ("2606:4700::1111", 443),
    ]
