"""Published recordings of voices that are not installed."""

from __future__ import annotations

import hashlib
import io
import wave
from typing import TYPE_CHECKING

import pytest

from lindoma.core import model_transport, voice_samples
from lindoma.core.model_transport import PIPER_ORIGINS, DownloadError
from lindoma.core.voice_pins import VOICE_SAMPLES, PinnedFile
from lindoma.ui import voice_catalog as vc
from lindoma.voices.index import load_voice_index

if TYPE_CHECKING:
    from pathlib import Path

VOICE = "af_heart"
URL = "https://huggingface.co/a/b/resolve/c/heart.wav"


def _wav() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24000)
        wav.writeframes(b"\x01\x02" * 2400)
    return buffer.getvalue()


@pytest.fixture
def requests(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    content = _wav()
    file = PinnedFile(URL, len(content), hashlib.sha256(content).hexdigest())
    monkeypatch.setattr(voice_samples, "VOICE_SAMPLES", {VOICE: file})
    urls: list[str] = []

    def respond(url: str, origins: frozenset[str]) -> io.BytesIO:
        assert origins == PIPER_ORIGINS
        urls.append(url)
        return io.BytesIO(content)

    monkeypatch.setattr(model_transport, "open_trusted", respond)
    return urls


def _go_on() -> None:
    pass


def test_sample_is_downloaded_once(requests: list[str], tmp_path: Path) -> None:
    first = voice_samples.sample_wav(VOICE, tmp_path, _go_on)
    assert voice_samples.sample_wav(VOICE, tmp_path, _go_on) == first
    assert requests == [URL]
    assert vc._valid_preview(first)


def test_damaged_sample_is_downloaded_again(requests: list[str], tmp_path: Path) -> None:
    voice_samples.sample_wav(VOICE, tmp_path, _go_on)
    (tmp_path / f"{VOICE}.sample.wav").write_bytes(b"damaged")
    voice_samples.sample_wav(VOICE, tmp_path, _go_on)
    assert len(requests) == 2


@pytest.mark.usefixtures("requests")
def test_other_content_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def respond(*_args: object, **_kwargs: object) -> io.BytesIO:
        return io.BytesIO(_wav()[::-1])

    monkeypatch.setattr(model_transport, "open_trusted", respond)
    with pytest.raises(DownloadError):
        voice_samples.sample_wav(VOICE, tmp_path, _go_on)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.usefixtures("requests")
def test_listening_without_installation(tmp_path: Path) -> None:
    def engine() -> object:
        pytest.fail("a voice that is not installed must not start its engine")

    voice = vc.CatalogVoice(VOICE, "Heart", "kokoro", "en", "female", "high")
    assert voice.can_listen
    assert vc._valid_preview(vc._preview_audio(voice, tmp_path, engine))
    silent = vc.CatalogVoice("silero_ru_baya", "Baya", "silero", "ru", "female", "high")
    assert not silent.can_listen
    with pytest.raises(RuntimeError, match="Сначала установите"):
        vc._preview_audio(silent, tmp_path, engine)


def test_every_sample_belongs_to_a_voice_of_the_catalog() -> None:
    assert VOICE_SAMPLES.keys() <= {entry.voice_id for entry in load_voice_index()}
