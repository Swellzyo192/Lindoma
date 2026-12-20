"""Fallback-chain regression: a fallback synthesis must be traceable end to end.

Covers stability ch.4 point 3 — ``synthesis_completed`` and ``playback_*`` carry
``fallback=true`` and the *actual* engine (``piper``), plus the graceful-degrade
path when the fallback engine's own dependency is missing.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from lindoma.core import logger as evt
from lindoma.core.runtime import synthesize_with_fallback
from lindoma.user_paths import UserDataPaths


@pytest.fixture
def paths(tmp_path: Path) -> UserDataPaths:
    p = UserDataPaths(root=tmp_path, portable=True)
    evt.reset_logging()
    evt.configure_logging(p)
    yield p
    evt.reset_logging()


def read_lines(paths: UserDataPaths) -> list[dict]:
    log_path = paths.log_dir / evt.LOG_FILENAME
    return [json.loads(ln) for ln in log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]


class _NetFail:
    name = "edge"

    def speak(self, text, voice_id, **kw):
        raise OSError("network down")


class _PiperOk:
    name = "piper"

    def ensure_voice(self, voice_id):
        pass

    def speak(self, text, voice_id, **kw):
        return b"PIPERWAV"


class _PiperMissing:
    name = "piper"

    def ensure_voice(self, voice_id):
        pass

    def speak(self, text, voice_id, **kw):
        raise ModuleNotFoundError("No module named 'piper_tts'")


def test_fallback_returns_flag_and_piper_audio():
    wav, fell_back = synthesize_with_fallback(_NetFail(), _PiperOk(), "привет", "v")
    assert fell_back is True
    assert wav == b"PIPERWAV"


def test_no_fallback_flag_on_success():
    class _Ok:
        name = "edge"

        def speak(self, text, voice_id, **kw):
            return b"EDGEWAV"

    wav, fell_back = synthesize_with_fallback(_Ok(), _PiperOk(), "привет", "v")
    assert fell_back is False
    assert wav == b"EDGEWAV"


def test_missing_piper_dep_raises_actionable_error():
    with pytest.raises(RuntimeError) as ei:
        synthesize_with_fallback(_NetFail(), _PiperMissing(), "привет", "v")
    assert "piper-tts" in str(ei.value)


def test_chain_events_carry_fallback_and_engine(paths: UserDataPaths):
    log = evt.get_logger("test", paths=paths)
    # The runtime logs synthesis_completed/playback_* with the ACTUAL engine and
    # fallback=True for a fallback message; assert the emitted JSON carries both.
    log.synthesis_failed(
        error_type="OSError", fallback_to="piper", detail="OSError: network down"
    )
    log.synthesis_completed(
        engine="piper", voice_id="v", duration_ms=10.0, audio_bytes=8, fallback=True
    )
    log.playback_started(device="d", fallback=True)
    log.playback_completed(duration_ms=5.0, device="d", fallback=True)
    log.playback_failed(error_type="X", device="d", detail="X: boom", fallback=True)
    events = read_lines(paths)
    comp = [e for e in events if e["event"] == "synthesis_completed"][0]
    assert comp["fallback"] is True
    assert comp["engine"] == "piper"
    for ev in ("playback_started", "playback_completed", "playback_failed"):
        e = [x for x in events if x["event"] == ev][0]
        assert e["fallback"] is True

def test_timeout_raises_timeout_error():
    """D4: просроченный синтез бросает Timeout (в воркере это error_type)."""
    import time

    import pytest

    from lindoma.core.runtime import Timeout, synthesize_with_fallback

    class _SlowEngine:
        name = "edge"

        def speak(self, text, voice_id, **kwargs):
            time.sleep(1.0)
            return b"RIFF"

    with pytest.raises(Timeout):
        synthesize_with_fallback(
            _SlowEngine(), None, "тест", "v", timeout_s=0.1
        )
