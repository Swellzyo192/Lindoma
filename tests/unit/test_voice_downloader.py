"""Tests for ``lindoma.core.voice_downloader`` (step 8 - voice catalog).

Covers URL construction, cache path helpers, installed-voice detection, the
streaming ``download_voice`` (with a fake URL opener, no network) and the
best-effort ``ensure_voice_index_copy`` seed.
"""

from pathlib import Path
import hashlib

import pytest

from lindoma.core import voice_downloader as vd


# ============================================
# Fake HTTP response / opener (no network)
# ============================================

class _FakeResponse:
    """Minimal context-managed response with ``.headers`` and ``.read(n)``."""

    def __init__(self, payload: bytes) -> None:
        self._payload = payload
        self._offset = 0
        self.headers = {"Content-Length": str(len(payload))}

    def read(self, n: int) -> bytes:
        chunk = self._payload[self._offset:self._offset + n]
        self._offset += len(chunk)
        return chunk

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc) -> bool:
        return False


_TEST_CONFIG = b'{"audio": {"sample_rate": 22050}}'


@pytest.fixture(autouse=True)
def _fixture_assets_are_not_upstream_models(monkeypatch):
    # These synthetic byte fixtures aren't the real pinned artifacts.
    monkeypatch.setattr(vd, "PINNED_VOICES", {})


def _fixture_pin(model, config):
    return len(model), hashlib.sha256(model).hexdigest(), len(config), hashlib.sha256(config).hexdigest()

def _fake_opener(onnx_bytes: bytes = b"MODEL", config_bytes: bytes = _TEST_CONFIG,
                 *, voice_id: str = "ru_RU-irina-medium"):
    """Register synthetic bytes under exactly the voice tested; no pin bypass."""
    vd.PINNED_VOICES[voice_id] = _fixture_pin(onnx_bytes, config_bytes)
    def opener(url: str) -> _FakeResponse:
        if url.endswith(".onnx.json") or ".onnx.json?" in url:
            return _FakeResponse(config_bytes)
        return _FakeResponse(onnx_bytes)
    return opener


# ============================================
# _parse_voice_id
# ============================================

class TestParseVoiceId:
    def test_valid_ru_id(self):
        assert vd._parse_voice_id("ru_RU-irina-medium") == ("ru", "ru_RU", "irina", "medium")

    def test_valid_en_id(self):
        assert vd._parse_voice_id("en_US-lessac-high") == ("en", "en_US", "lessac", "high")

    def test_missing_underscore(self):
        assert vd._parse_voice_id("ruRU-irina-medium") is None

    def test_missing_dash(self):
        assert vd._parse_voice_id("ru_RU_irina_medium") is None

    def test_empty_name(self):
        assert vd._parse_voice_id("ru_RU--medium") is None

    def test_empty_quality(self):
        assert vd._parse_voice_id("ru_RU-irina-") is None


# ============================================
# piper_urls / _config_url_from
# ============================================

class TestPiperUrls:
    def test_urls_from_voice_id(self):
        onnx, config = vd.piper_urls("ru_RU-irina-medium")
        assert onnx.endswith(".onnx?download=true")
        assert config.endswith(".onnx.json?download=true")
        assert "/ru/ru_RU/irina/medium/" in onnx
        assert "ru_RU-irina-medium.onnx" in onnx

    def test_bundled_legacy_url_maps_to_pinned_revision(self):
        voice = "en_US-lessac-medium"
        onnx, config = vd.piper_urls(voice)
        legacy_url = onnx.replace(vd.PIPER_REVISION, "main")
        assert vd.piper_urls(voice, legacy_url) == (onnx, config)
        assert vd.PIPER_REVISION in onnx

    def test_bad_id_without_url_raises(self):
        with pytest.raises(ValueError):
            vd.piper_urls("badid")


# ============================================
# Path helpers
# ============================================

class TestPathHelpers:
    def test_model_path_default(self):
        p = vd.model_path("ru_RU-irina-medium")
        assert p == vd.PIPER_CACHE_DIR / "ru_RU-irina-medium.onnx"

    def test_model_path_custom_dir(self, tmp_path):
        p = vd.model_path("v1", cache_dir=tmp_path)
        assert p == tmp_path / "v1.onnx"

    def test_config_path_custom_dir(self, tmp_path):
        p = vd.config_path("v1", cache_dir=tmp_path)
        assert p == tmp_path / "v1.onnx.json"

    def test_preview_path_default(self):
        p = vd.preview_path("v1")
        assert p == vd.PREVIEWS_DIR / "v1.wav"

    def test_preview_path_custom_dir(self, tmp_path):
        p = vd.preview_path("v1", previews_dir=tmp_path)
        assert p == tmp_path / "v1.wav"


# ============================================
# is_voice_installed
# ============================================

class TestIsVoiceInstalled:
    def test_not_installed_when_missing(self, tmp_path):
        assert vd.is_voice_installed("v1", cache_dir=tmp_path) is False

    def test_unregistered_pair_not_installed(self, tmp_path):
        (tmp_path / "v1.onnx").write_bytes(b"MODEL")
        (tmp_path / "v1.onnx.json").write_bytes(b"{}")
        assert vd.is_voice_installed("v1", cache_dir=tmp_path) is False

    def test_not_installed_when_only_onnx(self, tmp_path):
        (tmp_path / "v1.onnx").write_bytes(b"MODEL")
        assert vd.is_voice_installed("v1", cache_dir=tmp_path) is False

    def test_not_installed_when_empty_onnx(self, tmp_path):
        (tmp_path / "v1.onnx").write_bytes(b"")
        (tmp_path / "v1.onnx.json").write_bytes(b"{}")
        assert vd.is_voice_installed("v1", cache_dir=tmp_path) is False


# ============================================
# installed_piper_voices
# ============================================

class TestInstalledPiperVoices:
    def test_empty_dir(self, tmp_path):
        assert vd.installed_piper_voices(cache_dir=tmp_path) == []

    def test_missing_dir(self, tmp_path):
        assert vd.installed_piper_voices(cache_dir=tmp_path / "nope") == []

    def test_lists_complete_voices(self, tmp_path):
        (tmp_path / "ru_RU-irina-medium.onnx").write_bytes(b"MODEL")
        (tmp_path / "ru_RU-irina-medium.onnx.json").write_bytes(b"{}")
        (tmp_path / "en_US-lessac-high.onnx").write_bytes(b"MODEL")
        (tmp_path / "en_US-lessac-high.onnx.json").write_bytes(b"{}")
        for vid in ("ru_RU-irina-medium", "en_US-lessac-high"):
            vd.PINNED_VOICES[vid] = _fixture_pin(b"MODEL", b"{}")
        result = vd.installed_piper_voices(cache_dir=tmp_path)
        assert result == ["en_US-lessac-high", "ru_RU-irina-medium"]

    def test_skips_onnx_without_config(self, tmp_path):
        (tmp_path / "v1.onnx").write_bytes(b"MODEL")
        assert vd.installed_piper_voices(cache_dir=tmp_path) == []

    def test_skips_empty_onnx(self, tmp_path):
        (tmp_path / "v1.onnx").write_bytes(b"")
        (tmp_path / "v1.onnx.json").write_bytes(b"{}")
        assert vd.installed_piper_voices(cache_dir=tmp_path) == []


# ============================================
# download_voice
# ============================================

class TestDownloadVoice:
    def test_writes_both_files(self, tmp_path):
        result = vd.download_voice(
            "ru_RU-irina-medium",
            cache_dir=tmp_path,
            url_opener=_fake_opener(b"MODELBYTES"),
        )
        assert result == tmp_path / "ru_RU-irina-medium.onnx"
        assert result.read_bytes() == b"MODELBYTES"
        assert (tmp_path / "ru_RU-irina-medium.onnx.json").read_bytes() == _TEST_CONFIG

    def test_progress_called_and_reaches_100(self, tmp_path):
        calls = []
        vd.download_voice(
            "ru_RU-irina-medium",
            cache_dir=tmp_path,
            on_progress=lambda p, d, t: calls.append((p, d, t)),
            url_opener=_fake_opener(b"X" * 1024),
        )
        assert calls and calls[-1][0] == pytest.approx(100.0)

    def test_stage_cleaned_and_installed_after_download(self, tmp_path):
        vid = "ru_RU-irina-medium"
        vd.download_voice(vid, cache_dir=tmp_path, url_opener=_fake_opener())
        assert sorted(p.name for p in tmp_path.iterdir()) == [
            f"{vid}.onnx", f"{vid}.onnx.json",
        ]
        assert vd.is_voice_installed(vid, cache_dir=tmp_path)

    def test_transport_error_raises(self, tmp_path):
        vd.PINNED_VOICES["ru_RU-irina-medium"] = _fixture_pin(b"MODEL", _TEST_CONFIG)
        def boom(url):
            raise OSError("network down")
        with pytest.raises(OSError):
            vd.download_voice("ru_RU-irina-medium", cache_dir=tmp_path, url_opener=boom)


# ============================================
# ensure_voice_index_copy
# ============================================

class TestEnsureVoiceIndexCopy:
    def test_copies_bundled_index(self, tmp_path, monkeypatch):
        bundled = tmp_path / "bundled_index.json"
        bundled.write_text('[{"voice_id": "v1"}]', encoding="utf-8")
        monkeypatch.setattr("lindoma.voices.index.INDEX_PATH", bundled)

        config_dir = tmp_path / "config"
        monkeypatch.setattr(vd, "CONFIG_DIR", config_dir)
        monkeypatch.setattr(vd, "VOICE_INDEX_COPY", config_dir / "voice_index.json")

        result = vd.ensure_voice_index_copy()
        assert result == config_dir / "voice_index.json"
        assert (config_dir / "voice_index.json").read_text(encoding="utf-8") == '[{"voice_id": "v1"}]'

    def test_returns_none_when_bundled_missing(self, tmp_path, monkeypatch):
        monkeypatch.setattr("lindoma.voices.index.INDEX_PATH", tmp_path / "missing.json")
        monkeypatch.setattr(vd, "CONFIG_DIR", tmp_path / "config")
        monkeypatch.setattr(vd, "VOICE_INDEX_COPY", tmp_path / "config" / "voice_index.json")
        assert vd.ensure_voice_index_copy() is None


# ============================================
# G3-lite regression: hardened download and validation
# ============================================

class _TruncatingResponse:
    """A response that delivers FEWER bytes than Content-Length declares.

    Simulates truncation during download: the header promises N bytes but the
    stream breaks off at M < N. Before the fix _stream_url treated it as success.
    """

    def __init__(self, payload: bytes, content_length: int) -> None:
        self._payload = payload
        self._offset = 0
        self.headers = {"Content-Length": str(content_length)}

    def read(self, n: int) -> bytes:
        chunk = self._payload[self._offset:self._offset + n]
        self._offset += len(chunk)
        return chunk

    def __enter__(self) -> "_TruncatingResponse":
        return self

    def __exit__(self, *exc) -> bool:
        return False


class TestG3HardenedDownload:
    """G3-lite: truncation -> not installed + .part removed; timeout; Content-Length."""

    def test_truncated_download_raises_and_cleans_part(self, tmp_path):
        """Content-Length declared but fewer bytes arrived -> truncation.

        Before the fix: _stream_url silently renamed .part to the final path,
        the truncated .onnx counted as "installed", and .part stayed on disk.
        """
        voice_id = "ru_RU-irina-medium"
        full_len = 1000
        truncated = b"X" * 400  # fewer bytes than the declared Content-Length
        vd.PINNED_VOICES[voice_id] = _fixture_pin(b"X" * full_len, _TEST_CONFIG)
        calls = []

        def opener(url: str):
            calls.append(url)
            return _TruncatingResponse(truncated, full_len)

        with pytest.raises(vd.DownloadError) as err:
            vd.download_voice(voice_id, cache_dir=tmp_path, url_opener=opener)
        assert err.value.code == "truncated"
        assert len(calls) == 2  # bounded retry, not an early unknown-ID refusal

        # The final .onnx is NOT published (a truncated file must never become a model).
        assert not vd.model_path(voice_id, tmp_path).exists()
        # .part removed on error.
        assert not (tmp_path / f"{voice_id}.onnx.part").exists()
        # is_voice_installed()==False.
        assert vd.is_voice_installed(voice_id, tmp_path) is False

    def test_download_without_content_length_uses_reasonable_max(self, tmp_path, monkeypatch):
        """No Content-Length -> a sensible ceiling; an oversized stream is cut at it."""
        voice_id = "en_US-lessac-medium"
        # announce a max far below the payload so the max actually bites.
        monkeypatch.setattr(vd, "_MAX_DOWNLOAD_BYTES", 128)
        big = b"Y" * 129
        vd.PINNED_VOICES[voice_id] = _fixture_pin(big, _TEST_CONFIG)
        calls = []

        def opener(url: str):
            calls.append(url)
            # No Content-Length (empty headers) -> work against the ceiling.
            resp = _TruncatingResponse(big, len(big))
            resp.headers = {}
            return resp

        with pytest.raises(vd.DownloadError) as err:
            vd.download_voice(voice_id, cache_dir=tmp_path, url_opener=opener)
        assert err.value.code == "size"
        assert len(calls) == 1
        assert vd.is_voice_installed(voice_id, tmp_path) is False

    def test_successful_download_publishes_files(self, tmp_path):
        """Control: a full download with a correct Content-Length publishes both files."""
        voice_id = "ru_RU-denis-medium"
        payload = b"Z" * 500
        vd.PINNED_VOICES[voice_id] = _fixture_pin(payload, _TEST_CONFIG)

        def opener(url: str):
            sample = _TEST_CONFIG if ".onnx.json?" in url else payload
            return _TruncatingResponse(sample, len(sample))

        out = vd.download_voice(voice_id, cache_dir=tmp_path, url_opener=opener)

        assert out.exists()
        assert vd.config_path(voice_id, tmp_path).exists()
        assert vd.is_voice_installed(voice_id, tmp_path) is True


class TestG3PiperSharedLoader:
    """G3-lite: the Piper chat path goes through the shared downloader."""

    def test_piper_ensure_voice_uses_shared_loader(self, tmp_path):
        """PiperEngine.ensure_voice must call voice_downloader.download_voice,
        not bypass it via piper_tts.download_voices.download_voice."""
        from lindoma.tts.piper_engine import PiperEngine
        from unittest.mock import patch

        eng = PiperEngine(cache_dir=tmp_path)
        voice_id = "ru_RU-irina-medium"

        called = {}
        vd.PINNED_VOICES[voice_id] = _fixture_pin(b"model", _TEST_CONFIG)

        def fake_download(vid, cache_dir=None, download_url=None, on_progress=None, url_opener=None):
            called["vid"] = vid
            (Path(cache_dir) / f"{vid}.onnx").write_bytes(b"model")
            (Path(cache_dir) / f"{vid}.onnx.json").write_bytes(_TEST_CONFIG)
            return Path(cache_dir) / f"{vid}.onnx"

        with patch.object(vd, "download_voice", fake_download):
            eng.ensure_voice(voice_id)

        assert called.get("vid") == voice_id, (
            "PiperEngine.ensure_voice must route through the shared hardened loader"
        )
        assert vd.is_voice_installed(voice_id, tmp_path)


class TestG3ModelValidation:
    def test_model_init_error_preserves_cache(self, tmp_path):
        """A missing runtime or rejected model must not delete user files."""
        from unittest.mock import patch

        import piper_tts.voice as pv
        from lindoma.tts.piper_engine import PiperEngine

        eng = PiperEngine(cache_dir=tmp_path)
        voice_id = "ru_RU-irina-medium"
        model = tmp_path / f"{voice_id}.onnx"
        config = tmp_path / f"{voice_id}.onnx.json"
        model.write_bytes(b"fixture")
        config.write_bytes(_TEST_CONFIG)
        vd.PINNED_VOICES[voice_id] = _fixture_pin(b"fixture", _TEST_CONFIG)
        assert vd.is_voice_installed(voice_id, tmp_path)

        with patch("piper_tts.config.PiperConfig.from_dict",return_value=object()), patch("lindoma.hardware.onnx_backend.create_session",side_effect=RuntimeError("model initialization failed")) as init_session:
            with pytest.raises(RuntimeError, match="model initialization failed"):
                eng._load_voice(voice_id)
            init_session.assert_called_once()
        assert model.read_bytes() == b"fixture"
        assert config.read_bytes() == _TEST_CONFIG

    def test_text_synthesis_error_does_not_delete_model(self, tmp_path):
        """A text-synthesis error (not a model-init error) -> the model survives.

        Before the fix: any error in _load_voice/_synthesize could lead to deletion.
        """
        from lindoma.tts.piper_engine import PiperEngine
        from unittest.mock import patch

        eng = PiperEngine(cache_dir=tmp_path)
        voice_id = "ru_RU-irina-medium"
        model = tmp_path / f"{voice_id}.onnx"
        config = tmp_path / f"{voice_id}.onnx.json"
        model.write_bytes(b"good-model")
        config.write_bytes(_TEST_CONFIG)
        vd.PINNED_VOICES[voice_id] = _fixture_pin(b"good-model", _TEST_CONFIG)
        assert vd.is_voice_installed(voice_id, tmp_path)

        class _FakeVoice:
            def synthesize(self, text, syn_config=None):
                raise RuntimeError("synthesis text error")

        import piper_tts.voice as pv
        with patch.object(pv, "PiperVoice",return_value=_FakeVoice()), patch("piper_tts.config.PiperConfig.from_dict",return_value=object()), patch("lindoma.hardware.onnx_backend.create_session",return_value=object()):
            with pytest.raises(RuntimeError, match="synthesis text error"):
                eng.speak("привет", voice_id)

        # the model was NOT deleted - the error was in the text, not the model
        assert model.exists()
        assert config.exists()

def test_incomplete_download_never_publishes_either_file(tmp_path):
    opener = _fake_opener(b"downloaded model", _TEST_CONFIG, voice_id="en_US-lessac-medium")
    calls = []

    def fail_on_config(url):
        calls.append(url)
        if ".onnx.json" in url:
            raise TimeoutError("synthetic transport timeout")
        return opener(url)

    with pytest.raises(TimeoutError):
        vd.download_voice("en_US-lessac-medium", cache_dir=tmp_path, url_opener=fail_on_config)
    assert list(tmp_path.iterdir()) == []
    assert len(calls) == 2 and ".onnx.json" in calls[-1]


def test_default_downloader_uses_trusted_timeout_transport(tmp_path, monkeypatch):
    from lindoma.core import model_transport as mt

    calls = []
    opener = _fake_opener(voice_id="en_US-lessac-medium")

    class TestOpener:
        def open(self, url, *, timeout):
            calls.append(timeout)
            return opener(url)

    def fake_build(handler):
        assert isinstance(handler, mt.TrustedModelRedirect)
        assert handler.origins == mt.PIPER_ORIGINS
        return TestOpener()

    monkeypatch.setattr(mt, "build_opener", fake_build)
    vd.download_voice("en_US-lessac-medium", cache_dir=tmp_path)
    assert len(calls) == 2 and all(value > 0 for value in calls)
    assert vd.is_voice_installed("en_US-lessac-medium", tmp_path)
