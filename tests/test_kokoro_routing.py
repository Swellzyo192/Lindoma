"""Kokoro provisioning is explicit; local API never silently downloads models."""

import io
import wave
from unittest.mock import Mock

from lindoma.tts.kokoro_engine import KokoroEngine


def test_cold_kokoro_api_is_retryable(client, monkeypatch):
    monkeypatch.setattr(KokoroEngine, "is_ready", lambda self: False)
    download = Mock(side_effect=AssertionError("API must not download a cold model"))
    monkeypatch.setattr(KokoroEngine, "ensure_model", download)
    voice = "af_heart"
    request = {"source": "kokoro", "voice": voice, "text": "Test"}
    cold = client.post("/instances/speak", json=request)
    assert cold.status_code == 409
    assert cold.json()["detail"]["code"] == "kokoro_model_not_ready"
    created = client.post(
        "/instances/create", json={"source": "kokoro", "voice_id": voice, "name": "local"}
    )
    assert created.status_code == 200
    ident = created.json()["id"]
    request["instance_id"] = ident
    cold = client.post("/instances/speak", json=request)
    assert cold.status_code == 409
    assert cold.json()["detail"]["code"] == "kokoro_model_not_ready"
    assert client.get("/instances/" + ident).json()["state"] == "idle"
    download.assert_not_called()
    with io.BytesIO() as data:
        with wave.open(data, "wb") as w:
            w.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
            w.writeframes(b"\x00\x01" * 24)
        wav = data.getvalue()
    monkeypatch.setattr(KokoroEngine, "speak", lambda *a, **k: wav)
    good = client.post("/instances/speak", json=request)
    assert good.status_code == 200 and good.content == wav
    download.assert_not_called()


def test_explicit_kokoro_timeout_never_switches_to_piper():
    import threading

    import pytest

    from lindoma.core.runtime import SimpleModeController, Timeout

    release = threading.Event()
    engine = Mock()
    engine.speak.side_effect = lambda *a, **k: release.wait(5)
    fallback = Mock()
    c = SimpleModeController(engines={"kokoro": engine}, fallback_engine=fallback)
    c._engine_name = "kokoro"
    c._synthesis_timeout_s = 0.02
    try:
        with pytest.raises(Timeout):
            c._synthesize("Test", "af_heart")
        fallback.ensure_voice.assert_not_called()
        fallback.speak.assert_not_called()
    finally:
        release.set()


def test_russian_adaptation_rejects_mismatched_routes(client, monkeypatch):
    from lindoma.tts import kokoro_ru

    download = Mock(side_effect=AssertionError("API must never install"))
    monkeypatch.setattr(kokoro_ru, "install", download)
    for source in ("edge", "piper", "silero"):
        r = client.post(
            "/instances/speak",
            json={"source": source, "voice": "kokoro_ru_sveta", "text": "Привет"},
        )
        assert r.status_code == 422
    r = client.post(
        "/instances/create",
        json={"name": "unknown", "source": "kokoro", "voice_id": "kokoro_ru_unknown"},
    )
    assert r.status_code == 422
    download.assert_not_called()


def test_runtime_ru_id_is_not_piper():
    import pytest

    from lindoma.core.runtime import resolve_engine_name

    assert resolve_engine_name("kokoro_ru_sveta") == "kokoro"
    with pytest.raises(ValueError):
        resolve_engine_name("kokoro_ru_fake")
