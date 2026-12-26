"""Public routing and optional-install contract. No network, audio device or model."""

import io
import threading
import wave
from unittest.mock import Mock

import pytest

from lindoma.core import runtime
from lindoma.tts.silero_engine import CIS_VOICE_IDS, SILERO_VOICE_IDS, SileroEngine
from lindoma.voices.index import filter_voices


def _wav():
    with io.BytesIO() as data:
        with wave.open(data, "wb") as w:
            w.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
            w.writeframes(b"\x00\x01" * 24)
        return data.getvalue()


def test_index_is_complete_and_local_only():
    rows = filter_voices(engine="silero")
    assert {v.voice_id for v in rows} == set(SILERO_VOICE_IDS + CIS_VOICE_IDS)
    assert all(
        v.language == "ru"
        and v.license == ("MIT" if v.voice_id in CIS_VOICE_IDS else "CC-BY-NC-SA-4.0")
        for v in rows
    )
    # No per-card URL for a PyTorch package. Only the pinned installer may fetch it.
    assert all(v.download_url is None for v in rows)


def test_simple_mode_only_offers_installed_pack(monkeypatch):
    controller = runtime.SimpleModeController()
    monkeypatch.setattr(SileroEngine, "is_ready", lambda self, *args: False)
    assert not any(v.engine == "silero" for v in controller.list_voices())
    monkeypatch.setattr(SileroEngine, "is_ready", lambda self, *args: True)
    assert {v.id for v in controller.list_voices() if v.engine == "silero"} == set(
        SILERO_VOICE_IDS + CIS_VOICE_IDS
    )
    assert runtime.resolve_engine_name(runtime.DEFAULT_VOICE) == "piper"
    for voice_id in SILERO_VOICE_IDS + CIS_VOICE_IDS:
        assert controller._resolve_engine(voice_id) == "silero"
    with pytest.raises(ValueError):
        controller._resolve_engine("silero_ru_no_such_speaker")


def test_silero_timeout_cancels_worker_without_changing_voice():
    release = threading.Event()
    silero = Mock()
    silero.speak.side_effect = lambda *a, **k: release.wait(5)
    silero.cancel.side_effect = release.set
    fallback = Mock()
    controller = runtime.SimpleModeController(engines={"silero": silero}, fallback_engine=fallback)
    controller._engine_name = "silero"
    controller._synthesis_timeout_s = 0.02
    try:
        with pytest.raises(runtime.Timeout):
            controller._synthesize("Привет", SILERO_VOICE_IDS[0])
        silero.cancel.assert_called_once()
        fallback.speak.assert_not_called()
    finally:
        release.set()


def test_api_explicit_silero_does_not_route_elsewhere(client, monkeypatch):
    monkeypatch.setattr(SileroEngine, "is_ready", lambda self, *args: False)
    payload = {"voice": SILERO_VOICE_IDS[0], "text": "Привет"}
    for source in ("piper", "edge", "kokoro"):
        assert (
            client.post("/instances/speak", json={**payload, "source": source}).status_code == 422
        )
    r = client.post("/instances/speak", json={**payload, "source": "silero"})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "silero_model_not_ready"
    for invalid_text in (" ", "x" * 1001):
        assert (
            client.post(
                "/instances/speak", json={**payload, "source": "silero", "text": invalid_text}
            ).status_code
            == 422
        )
    assert (
        client.post(
            "/instances/speak", json={**payload, "voice": "af_heart", "source": "silero"}
        ).status_code
        == 422
    )


def test_api_temp_worker_returns_wav_and_closes(client, monkeypatch):
    wav = _wav()
    calls = []
    closed = []

    def synth(self, text, voice_id, speed=1, **_):
        calls.append((text, voice_id))
        return wav

    monkeypatch.setattr(SileroEngine, "speak", synth)
    monkeypatch.setattr(SileroEngine, "close", lambda self: closed.append(self))
    r = client.post(
        "/instances/speak",
        json={"source": "silero", "voice": SILERO_VOICE_IDS[0], "text": "Привет"},
    )
    assert r.status_code == 200 and r.content == wav
    assert calls == [("Привет", SILERO_VOICE_IDS[0])] and len(closed) == 1


def test_named_api_instance_retains_configuration_not_torch_worker(client, monkeypatch):
    voice = SILERO_VOICE_IDS[1]
    result = client.post(
        "/instances/create", json={"source": "silero", "voice_id": voice, "name": "local"}
    )
    assert result.status_code == 200
    ident = result.json()["id"]
    closed = Mock()
    monkeypatch.setattr(SileroEngine, "speak", lambda *args, **kwargs: _wav())
    monkeypatch.setattr(SileroEngine, "close", closed)
    r = client.post(
        "/instances/speak",
        json={"source": "silero", "voice": voice, "instance_id": ident, "text": "Да"},
    )
    assert r.status_code == 200
    closed.assert_called_once()
    assert client.get("/instances/" + ident).json()["voice_id"] == voice
