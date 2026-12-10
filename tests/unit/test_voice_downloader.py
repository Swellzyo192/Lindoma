"""Tests for ``lindoma.core.voice_downloader`` (ШАГ 8 — каталог голосов).

Covers URL construction, cache path helpers, installed-voice detection, the
streaming ``download_voice`` (with a fake URL opener, no network) and the
best-effort ``ensure_voice_index_copy`` seed.
"""

from pathlib import Path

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


def _fake_opener(onnx_bytes: bytes = b"MODEL", config_bytes: bytes = b"{}"):
    """Return a url_opener that serves onnx/config payloads by URL suffix."""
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

    def test_urls_from_explicit_download_url(self):
        onnx, config = vd.piper_urls("whatever", download_url="https://x/y.onnx")
        assert onnx == "https://x/y.onnx"
        assert config == "https://x/y.onnx.json"

    def test_config_url_swap_onnx(self):
        assert vd._config_url_from("https://x/y.onnx") == "https://x/y.onnx.json"

    def test_config_url_swap_query(self):
        assert vd._config_url_from("https://x/y.onnx?download=true") == "https://x/y.onnx.json?download=true"

    def test_config_url_fallback(self):
        assert vd._config_url_from("https://x/y") == "https://x/y.json"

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

    def test_installed_when_both_present(self, tmp_path):
        (tmp_path / "v1.onnx").write_bytes(b"MODEL")
        (tmp_path / "v1.onnx.json").write_bytes(b"{}")
        assert vd.is_voice_installed("v1", cache_dir=tmp_path) is True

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
            url_opener=_fake_opener(b"MODELBYTES", b"CONFIG"),
        )
        assert result == tmp_path / "ru_RU-irina-medium.onnx"
        assert (tmp_path / "ru_RU-irina-medium.onnx").read_bytes() == b"MODELBYTES"
        assert (tmp_path / "ru_RU-irina-medium.onnx.json").read_bytes() == b"CONFIG"

    def test_progress_called_and_reaches_100(self, tmp_path):
        calls = []
        vd.download_voice(
            "v1",
            cache_dir=tmp_path,
            download_url="https://x/v1.onnx",
            on_progress=lambda p, d, t: calls.append((p, d, t)),
            url_opener=_fake_opener(b"X" * 1024, b"{}"),
        )
        assert len(calls) >= 1
        assert calls[-1][0] == pytest.approx(100.0)

    def test_no_part_file_left_after_success(self, tmp_path):
        vd.download_voice("v1", cache_dir=tmp_path, download_url="https://x/v1.onnx", url_opener=_fake_opener())
        assert not (tmp_path / "v1.onnx.part").exists()
        assert not (tmp_path / "v1.onnx.json.part").exists()

    def test_installed_after_download(self, tmp_path):
        vd.download_voice("v1", cache_dir=tmp_path, download_url="https://x/v1.onnx", url_opener=_fake_opener())
        assert vd.is_voice_installed("v1", cache_dir=tmp_path) is True

    def test_explicit_download_url_used(self, tmp_path):
        result = vd.download_voice(
            "custom",
            cache_dir=tmp_path,
            download_url="https://example.com/custom.onnx",
            url_opener=_fake_opener(b"M", b"C"),
        )
        assert result == tmp_path / "custom.onnx"

    def test_transport_error_raises(self, tmp_path):
        def boom(url):
            raise OSError("network down")
        with pytest.raises(OSError):
            vd.download_voice("v1", cache_dir=tmp_path, download_url="https://x/v1.onnx", url_opener=boom)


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