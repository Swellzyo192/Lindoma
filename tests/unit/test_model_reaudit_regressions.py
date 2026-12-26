"""Model acquisition, recovery, preferences and HTTP readiness regressions."""
import hashlib
import io
import json

import pytest

from lindoma.core import model_transport as mt
from lindoma.core import voice_downloader as vd
from lindoma.tts.piper_engine import PiperEngine, PiperModelNotReady
from lindoma.voices.registry import VoiceRegistry

VOICE = "en_US-lessac-medium"
MODEL = b"Local synthetic test fixture"
CONFIG = b'{"audio":{"sample_rate":22050}}'


def _pin(monkeypatch):
    digest = lambda data: hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(vd, "PINNED_VOICES", {
        VOICE: (len(MODEL), digest(MODEL), len(CONFIG), digest(CONFIG)),
    })


def _response(url, origins):
    assert origins == mt.PIPER_ORIGINS
    return io.BytesIO(CONFIG if ".onnx.json?" in url else MODEL)


def test_managed_pair_detects_and_repairs_damage_without_touching_custom(tmp_path, monkeypatch):
    _pin(monkeypatch)
    monkeypatch.setattr(mt, "open_trusted", _response)
    engine = PiperEngine(tmp_path)
    custom = vd.model_path("custom", tmp_path)
    custom.write_bytes(b"local only")
    m = engine.ensure_voice(VOICE)
    assert vd.is_voice_installed(VOICE, tmp_path)
    m.write_bytes(b"x" * len(MODEL))
    assert not vd.is_voice_installed(VOICE, tmp_path)
    assert engine.ensure_voice(VOICE).read_bytes() == MODEL
    cfg = vd.config_path(VOICE, tmp_path)
    cfg.write_bytes(CONFIG[:-1])
    assert not vd.is_voice_installed(VOICE, tmp_path)
    engine.ensure_voice(VOICE)
    assert cfg.read_bytes() == CONFIG
    with pytest.raises(PiperModelNotReady):
        engine.ensure_voice("custom")
    assert custom.read_bytes() == b"local only"


def test_catalog_worker_uses_common_transport_and_preserves_pair_on_cancel(tmp_path, monkeypatch):
    from PyQt6.QtCore import QObject
    from lindoma.ui.voice_catalog import _DownloadThread
    owner = QObject()
    _pin(monkeypatch)
    urls = []

    def fixture(url, origins):
        urls.append(url)
        return _response(url, origins)

    monkeypatch.setattr(mt, "open_trusted", fixture)
    thread = _DownloadThread((tmp_path, VOICE), None, owner)
    thread.run()
    assert thread.error is None and len(urls) == 2
    urls.clear()

    def cancel_after_config_open():
        if len(urls) == 2:
            raise InterruptedError("private-download-context")

    monkeypatch.setattr(thread, "_check_interrupted", cancel_after_config_open)
    thread.run()
    from lindoma.ui.catalog_errors import install_failure_text

    assert len(urls) == 2
    assert thread._failure_meta["error_code"] == "cancelled"
    assert thread.error == install_failure_text("cancelled")
    assert "private-download-context" not in thread.error
    assert vd.is_voice_installed(VOICE, tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == [VOICE + ".onnx", VOICE + ".onnx.json"]


@pytest.mark.parametrize("invalid", [b"{", b"[]", b"\xff", b'{"favorites":0,"ratings":[]}'])
def test_local_voice_preferences_recover_without_overwriting_on_start(tmp_path, invalid):
    path = tmp_path / "voice_cache.json"
    path.write_bytes(invalid)
    reg = VoiceRegistry(tmp_path)
    assert not reg.is_favorite("a") and path.read_bytes() == invalid
    if invalid == b'{"favorites":0,"ratings":[]}':
        # Valid object; malformed preference fields can be normalized.
        reg.favorite_voice("a")
        assert VoiceRegistry(tmp_path).is_favorite("a")
    else:
        with pytest.raises(OSError):
            reg.favorite_voice("a")
        assert not reg.is_favorite("a") and path.read_bytes() == invalid


def test_local_voice_preferences_salvage_valid_entries(tmp_path):
    path = tmp_path / "voice_cache.json"
    path.write_text(json.dumps({"favorites": [123, "a", "a"], "ratings": {
        "bad": [], "bool": True, "nan": "NaN", "valid": "4.5"}, "other": 1}))
    reg = VoiceRegistry(tmp_path)
    assert reg.is_favorite("a") and reg.get_rating("valid") == 4.5
    assert reg.get_rating("bool") == reg.get_rating("nan") == 0
    reg.favorite_voice("new")
    assert json.loads(path.read_text()) == {
        "favorites": ["a", "new"], "ratings": {"valid": 4.5}, "other": 1}


def test_cold_piper_http_requests_manual_install(client, monkeypatch):
    def no_download(*args, **kwargs):
        pytest.fail("HTTP synthesis must not silently acquire a model")
    monkeypatch.setattr(vd, "download_voice", no_download)
    response = client.post("/instances/speak", json={"text": "test", "voice": VOICE})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "piper_model_not_ready"
