"""Desktop custom voice routes stay separate from the unauthenticated local API."""

from unittest.mock import Mock, patch

import pytest

from lindoma.core import runtime
from lindoma.voices.model import Voice, VoiceQuality, VoiceSource

KOKORO = "userkokoro-" + "0" * 64 + "-af_test"
SILERO = "silero_custom_" + "1" * 64 + "_test"


def test_custom_kokoro_ready_without_official_pack(monkeypatch):
    voice = Voice(
        KOKORO,
        "Local test",
        VoiceSource.KOKORO,
        "en",
        "English",
        VoiceQuality.NEURAL,
        is_local=True,
    )
    engine = Mock()
    engine.is_ready.return_value = False
    engine.list_voices.return_value = [voice]
    ctl = runtime.SimpleModeController(engines={"kokoro": engine, "piper": Mock()})
    assert runtime.resolve_engine_name(KOKORO) == "kokoro"
    assert ctl._resolve_engine(KOKORO) == "kokoro"
    assert any(v.id == KOKORO and v.engine == "kokoro" for v in ctl.list_voices())
    monkeypatch.setattr(ctl, "_resolve_output_device", lambda *_: None)
    with patch.object(runtime.threading, "Thread"):
        ctl.start("demo", KOKORO)
    engine.ensure_voice.assert_called_once_with(KOKORO)
    engine.ensure_model.assert_not_called()


@pytest.mark.parametrize(
    "voice, source",
    [
        ("userpiper-" + "0" * 40, "piper"),
        (KOKORO, "kokoro"),
        (SILERO, "silero"),
        ("USERKOKORO-" + "0" * 40, "kokoro"),
        ("SILERO_CUSTOM_" + "1" * 40, "silero"),
    ],
)
def test_local_api_refuses_imported_voice_requests(client, voice, source):
    payload = {"voice": voice, "text": "Test", "source": source}
    for path in ("/instances/speak", "/api/speak", "/obs/speak"):
        assert client.post(path, json=payload).status_code == 422
    assert (
        client.post(
            "/instances/create", json={"voice_id": voice, "source": source, "name": "local"}
        ).status_code
        == 422
    )
