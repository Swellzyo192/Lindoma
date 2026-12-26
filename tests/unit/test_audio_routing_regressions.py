"""Offline coverage of WAV format, strict routing and experimental HTTP results."""
import asyncio
import io
import struct
import wave
from unittest.mock import AsyncMock

import pytest

from lindoma.tts import InstanceManager, TTSInstance
from lindoma.tts.audio_utils import apply_audio_volume, mix_audio_streams
from lindoma.tts.types import AudioRoute
from lindoma.voices.model import VoiceSource


def _wav(values, rate=22050, channels=1):
    out = io.BytesIO()
    with wave.open(out, "wb") as stream:
        stream.setnchannels(channels)
        stream.setsampwidth(2)
        stream.setframerate(rate)
        stream.writeframes(struct.pack(f"<{len(values)}h", *values))
    return out.getvalue()


def _decode(data):
    with wave.open(io.BytesIO(data), "rb") as stream:
        samples = stream.readframes(stream.getnframes())
        return stream.getframerate(), stream.getnchannels(), struct.unpack(f"<{len(samples)//2}h", samples)


@pytest.mark.parametrize(("gain", "expected"), [(0, 0), (0.5, 400), (1, 800)])
def test_gain_scales_samples_and_keeps_wav(gain, expected):
    assert _decode(apply_audio_volume(_wav([800, -800]), gain)) == (22050, 1, (expected, -expected))


def test_mix_normalizes_channels_and_rate():
    a = _wav([100, 300, 100, 300], rate=12000, channels=2)
    b = _wav([200] * 4, rate=24000)
    assert _decode(mix_audio_streams([(a, 1), (b, 1)])) == (24000, 1, (400,) * 4)


@pytest.mark.asyncio
async def test_local_request_never_reuses_cloud_and_routes_are_not_dropped(monkeypatch):
    calls = []

    class Engine:
        def __init__(self, source):
            self.source = source

        def speak(self, *, text, voice_id, speed):
            calls.append((text, voice_id, self.source))
            return _wav([800])

    monkeypatch.setattr(TTSInstance, "_create_engine", lambda self, cfg: Engine(cfg.source))
    manager = InstanceManager()
    cloud = manager.create_instance("cloud", "cloud-voice", VoiceSource.EDGE)
    routes = [
        AudioRoute("first", "local-voice", VoiceSource.PIPER, volume=0.5),
        AudioRoute("second", "other-local", VoiceSource.KOKORO),
    ]
    for _ in range(12):
        result = await manager.pipeline.speak_many(routes)
        assert not result.failed and result.active_count == 2
        assert _decode(result.mixed_audio)[2] == (1200,)
        assert list(manager.instances) == [cloud.id]
    assert len(calls) == 24 and {c[0] for c in calls} == {"first", "second"}
    assert VoiceSource.EDGE not in {c[2] for c in calls}
    with pytest.raises(ValueError, match="does not match"):
        await manager.speak("never", "local-voice", VoiceSource.PIPER, instance_id=cloud.id)


@pytest.mark.asyncio
async def test_multiple_batch_requests_for_same_explicit_instance_are_serial(monkeypatch):
    monkeypatch.setattr(TTSInstance, "_create_engine", lambda *_: object())
    manager = InstanceManager()
    instance = manager.create_instance("local", "voice", VoiceSource.PIPER)

    async def speak(text, **_kwargs):
        # Behave like a real instance that can handle only one call at a time.
        from lindoma.tts import InstanceState
        assert instance.can_speak
        instance.state = InstanceState.SPEAKING
        await asyncio.sleep(.005)
        instance.state = InstanceState.IDLE
        return _wav([5])

    instance.speak = AsyncMock(side_effect=speak)
    routes = [AudioRoute(text, "voice", VoiceSource.PIPER, instance_id=instance.id)
              for text in ("one", "two")]
    result = await manager.pipeline.speak_many(routes)
    assert result.active_count == 2 and not result.failed
    assert [call.args[0] for call in instance.speak.await_args_list] == ["one", "two"]


def test_http_returns_wav_and_distinguishes_busy(client, api_server, monkeypatch):
    synth = AsyncMock(side_effect=[_wav([1, 2]), None])
    monkeypatch.setattr(api_server.instance_manager, "speak", synth)
    payload = {"text": "test", "voice": "ru_RU-irina-medium"}
    first = client.post("/instances/speak", json=payload)
    assert first.status_code == 200 and first.headers["content-type"] == "audio/wav"
    assert _decode(first.content) == (22050, 1, (1, 2))
    assert synth.await_args.kwargs["source"] == VoiceSource.PIPER
    assert client.post("/instances/speak", json=payload).status_code == 409
    assert client.post("/instances/speak", json={**payload, "source": "unknown"}).status_code == 422
    assert client.post("/instances/speak", json={**payload, "voice": "local"}).status_code == 422
    assert synth.await_count == 2
