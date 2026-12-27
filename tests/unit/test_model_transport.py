"""Offline checks for trusted model acquisition and ordinary cache failures."""

from __future__ import annotations

import hashlib
import io
import zipfile
from typing import TYPE_CHECKING
from urllib.request import Request

import pytest

from lindoma.core import model_transport as mt
from lindoma.core import voice_downloader as vd
from lindoma.core.voice_pins import KOKORO_MODEL, KOKORO_STYLES, PinnedFile
from lindoma.tts import kokoro_engine as kokoro

if TYPE_CHECKING:
    from pathlib import Path

_CONFIG = b'{"audio": {"sample_rate": 22050}}'


class _FixtureResponse(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}


def test_piper_checksums_before_publishing_a_complete_pair(tmp_path, monkeypatch):
    voice = "en_US-lessac-medium"
    model = b"fixture model bytes"
    checksum = lambda data: hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(
        vd,
        "PINNED_VOICES",
        {
            voice: (len(model), checksum(model), len(_CONFIG), checksum(_CONFIG)),
        },
    )

    def response(url):
        return _FixtureResponse(_CONFIG if ".onnx.json?" in url else model)

    installed = vd.download_voice(voice, cache_dir=tmp_path, url_opener=response)
    assert installed.read_bytes() == model

    def stale_config(url):
        stale = _CONFIG.replace(b"22050", b"24000")
        return _FixtureResponse(stale if ".onnx.json?" in url else model)

    with pytest.raises(mt.DownloadError, match="контрольная сумма"):
        vd.download_voice(voice, cache_dir=tmp_path, url_opener=stale_config)
    assert installed.read_bytes() == model
    assert vd.config_path(voice, tmp_path).read_bytes() == _CONFIG
    assert len(list(tmp_path.iterdir())) == 2


def test_redirect_policy_permits_expected_piper_cdn_only():
    redirect = mt.TrustedModelRedirect(mt.PIPER_ORIGINS)
    source = Request("https://huggingface.co/")
    request = redirect.redirect_request(
        source,
        None,
        302,
        "Found",
        {},
        "https://us.aws.cdn.hf.co/benign-fixture",
    )
    assert request.host == "us.aws.cdn.hf.co"
    with pytest.raises(mt.DownloadError, match="неизвестный адрес"):
        redirect.redirect_request(
            source,
            None,
            302,
            "Found",
            {},
            "https://example.com/benign-fixture",
        )


def test_cache_link_is_not_treated_as_installed_data(tmp_path):
    piper = tmp_path / "model-cache"
    piper.mkdir()
    regular = tmp_path / "benign-file"
    regular.write_bytes(_CONFIG)
    linked = piper / "local-voice.onnx.json"
    try:
        linked.symlink_to(regular)
    except OSError:
        pytest.skip("symlink not available")
    (piper / "local-voice.onnx").write_bytes(b"fixture")
    assert not vd.is_voice_installed("local-voice", piper)
    assert not vd.installed_piper_voices(piper)
    assert regular.read_bytes() == _CONFIG


def test_kokoro_pair_uses_only_fixed_release_assets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = b"fixture model bytes"
    styles = io.BytesIO()
    with zipfile.ZipFile(styles, mode="w") as archive:
        for voice in kokoro.KOKORO_VOICE_IDS:
            archive.writestr(f"{voice}.npy", "fixture")
    models = {KOKORO_MODEL.url: model, KOKORO_STYLES.url: styles.getvalue()}
    monkeypatch.setattr(
        kokoro,
        "KOKORO_MODEL",
        PinnedFile(KOKORO_MODEL.url, len(model), hashlib.sha256(model).hexdigest()),
    )
    monkeypatch.setattr(
        kokoro,
        "KOKORO_STYLES",
        PinnedFile(
            KOKORO_STYLES.url, len(styles.getvalue()), hashlib.sha256(styles.getvalue()).hexdigest()
        ),
    )
    requests: list[str] = []
    interrupted = True

    def fake_open(url: str, origins: frozenset[str]) -> io.BytesIO:
        assert origins == mt.KOKORO_ORIGINS
        requests.append(url)
        if url == KOKORO_STYLES.url and interrupted:
            raise OSError("fixture stopped")
        return _FixtureResponse(models[url])

    monkeypatch.setattr(mt, "open_trusted", fake_open)
    engine = kokoro.KokoroEngine(cache_dir=tmp_path)
    with pytest.raises(OSError, match="fixture stopped"):
        engine.ensure_model()
    assert not list(tmp_path.iterdir())

    interrupted = False
    model_path, styles_path = engine.ensure_model()
    assert model_path.read_bytes() == model
    assert styles_path.read_bytes() == styles.getvalue()
    assert engine._is_model_downloaded()
    assert requests == [KOKORO_MODEL.url, KOKORO_STYLES.url] * 2

    model_path.write_bytes(b"x" * len(model))
    with pytest.raises(kokoro.KokoroModelNotReady):
        engine.speak("test", "af_heart")
    assert not engine.is_ready()
    engine.ensure_model()
    assert model_path.read_bytes() == model
