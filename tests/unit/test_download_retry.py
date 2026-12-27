"""Failures of a model download: what is retried and what the user reads."""

from __future__ import annotations

import hashlib
import io
import socket
import ssl
import time
from email.message import Message
from typing import TYPE_CHECKING
from unittest.mock import Mock
from urllib.error import HTTPError, URLError

import pytest

from lindoma.core import model_transport as mt
from lindoma.core import voice_downloader as vd

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

VOICE = "en_US-lessac-medium"
MODEL = b"model bytes"
CONFIG = b'{"audio":{"sample_rate":22050}}'


class _Response(io.BytesIO):
    def __init__(self, data: bytes, size: int | None = None) -> None:
        super().__init__(data)
        self.headers = {"Content-Length": str(size or len(data))}


def _status(code: int) -> HTTPError:
    return HTTPError("https://example.org/hidden", code, "hidden", Message(), None)


def _pin(monkeypatch: pytest.MonkeyPatch, model_size: int = len(MODEL)) -> None:
    digests = [hashlib.sha256(data).hexdigest() for data in (MODEL, CONFIG)]
    pins = {VOICE: (model_size, digests[0], len(CONFIG), digests[1])}
    monkeypatch.setattr(vd, "PINNED_VOICES", pins)


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Mock:
    _pin(monkeypatch)
    opener = Mock()
    monkeypatch.setattr(mt, "build_opener", Mock(return_value=opener))
    monkeypatch.setattr(mt, "RETRY_DELAYS", (0, 0))
    return opener.open


@pytest.mark.parametrize(
    "failure",
    [
        lambda: URLError(socket.gaierror("hidden")),
        lambda: URLError(TimeoutError("hidden")),
        lambda: ConnectionResetError("hidden"),
        lambda: _status(503),
        lambda: _Response(MODEL[:3], len(MODEL)),
    ],
)
def test_broken_connection_is_retried_from_the_start(
    server: Mock, tmp_path: Path, failure: Callable[[], object]
) -> None:
    server.side_effect = [failure(), _Response(MODEL), _Response(CONFIG)]
    assert vd.download_voice(VOICE, tmp_path).read_bytes() == MODEL


def test_retries_are_bounded(server: Mock, tmp_path: Path) -> None:
    server.side_effect = TimeoutError("hidden")
    with pytest.raises(mt.DownloadError, match=r"huggingface\.co не ответил вовремя"):
        vd.download_voice(VOICE, tmp_path)
    assert server.call_count == 1 + len(mt.RETRY_DELAYS)


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (lambda: URLError(ssl.SSLCertVerificationError("hidden")), "сертификат"),
        (lambda: _status(404), "ошибкой 404"),
        (lambda: URLError(OSError("hidden")), "нет соединения"),
        (lambda: _Response(b"other bytes"), "контрольная сумма"),
        (lambda: _Response(MODEL, 5), "размер"),
    ],
)
def test_permanent_failure_is_named_and_not_retried(
    server: Mock, tmp_path: Path, failure: Callable[[], object], reason: str
) -> None:
    server.side_effect = [failure()]
    with pytest.raises(mt.DownloadError, match=reason) as caught:
        vd.download_voice(VOICE, tmp_path)
    assert "hidden" not in str(caught.value)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (lambda: URLError(ssl.SSLCertVerificationError("hidden")), "certificate"),
        (lambda: URLError(socket.gaierror("hidden")), "DNS"),
        (lambda: TimeoutError("hidden"), "in time"),
        (lambda: ConnectionResetError("hidden"), "broken"),
        (lambda: URLError(OSError("Tunnel connection failed: 407")), "proxy"),
        (lambda: _status(404), "error 404"),
        (lambda: _Response(b"other bytes"), "checksum"),
        (lambda: _Response(MODEL, 5), "size"),
    ],
)
def test_reason_is_named_in_english_too(
    server: Mock, tmp_path: Path, failure: Callable[[], object], reason: str
) -> None:
    server.side_effect = [failure() for _attempt in range(1 + len(mt.RETRY_DELAYS))]
    with pytest.raises(mt.DownloadError) as caught:
        vd.download_voice(VOICE, tmp_path)
    assert reason in caught.value.english
    assert caught.value.english.isascii()


def test_cancel_works_during_the_pause(
    server: Mock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mt, "RETRY_DELAYS", (60,))
    server.side_effect = TimeoutError
    check = Mock(side_effect=[None, InterruptedError])
    with pytest.raises(InterruptedError):
        vd.download_voice(VOICE, tmp_path, check_cancelled=check)
    assert server.call_count == 1


def test_large_file_gets_time_for_a_slow_connection(
    server: Mock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    size = 325_532_387
    _pin(monkeypatch, size)
    monkeypatch.setattr(mt, "RETRY_DELAYS", ())
    monkeypatch.setattr(time, "monotonic", Mock(side_effect=[0.0, 600.0, 600.0]))
    server.side_effect = [_Response(MODEL, size)]
    with pytest.raises(mt.DownloadError, match="не полностью"):
        vd.download_voice(VOICE, tmp_path)
