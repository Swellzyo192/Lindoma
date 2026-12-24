"""Offline tests for scripts/generate_previews.py (step B2).

No network, no real models: the engine seams (download_voice / synthesize /
edge_tts.Communicate) are patched, and WAV fixtures are generated with soundfile.
"""

from __future__ import annotations

import importlib.util
import io
import sys
import wave
from pathlib import Path
from typing import Literal

import numpy as np
import pytest
import soundfile

from lindoma.voices.index import VoiceMetadata

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "generate_previews.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("generate_previews_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["generate_previews_under_test"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def mod():
    return _load_module()


def _make_wav(rate: int = 22050, channels: int = 1, seconds: float = 1.0) -> bytes:
    """Build a valid WAV byte string for the given rate/channels/length."""
    n = int(rate * seconds)
    t = np.arange(n) / rate
    mono = np.sin(2 * np.pi * 440.0 * t).astype("float32")
    data = mono if channels == 1 else np.column_stack([mono] * channels)
    buf = io.BytesIO()
    soundfile.write(buf, data, rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _voice(voice_id: str, engine: Literal["piper", "edge", "kokoro"] = "piper") -> VoiceMetadata:
    return VoiceMetadata(
        voice_id=voice_id,
        engine=engine,
        language="en",
        gender="female",
        quality="medium",
        sample_rate=22050,
        license="Apache-2.0",
        preview_url=None,
        download_url=None,
        download_size_mb=0.0,
        tags=[],
        created_at="2026-12-09T00:00:00Z",
    )


def _wav_format(data: bytes) -> tuple[int, int, int]:
    with wave.open(io.BytesIO(data)) as w:
        return w.getframerate(), w.getnchannels(), w.getsampwidth()


# --- 1. main() reads the index through load_voice_index() -------------------


def test_main_reads_index_via_load_voice_index(mod, monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(mod, "load_voice_index", lambda: calls.append(1) or [])
    rc = mod.main([])
    assert calls == [1]
    assert rc == 0


# --- 2. Piper voice triggers download_voice() + synthesize() ----------------


def test_piper_voice_calls_download_and_synthesize(mod, monkeypatch, tmp_path):
    dl: list[str] = []
    syn: list[tuple[str, str]] = []
    wav = _make_wav(rate=22050, channels=1)
    monkeypatch.setattr(mod, "download_voice", lambda vid, cd: dl.append(vid) or cd)
    monkeypatch.setattr(mod, "synthesize", lambda vid, t, cd: syn.append((vid, t)) or wav)
    voice = _voice("en_US-lessac-medium", engine="piper")
    counts = mod.generate_all([voice], tmp_path / "previews", tmp_path / "cache")
    assert dl == ["en_US-lessac-medium"]
    assert syn == [("en_US-lessac-medium", mod.SAMPLE_TEXT)]
    assert counts["written"] == 1


# --- 3. Edge voice triggers edge_tts.Communicate() --------------------------


def test_edge_voice_calls_communicate(mod, monkeypatch, tmp_path):
    calls: list[tuple[str, str]] = []

    class FakeCommunicate:
        def __init__(self, text, voice_id, **kwargs):
            calls.append((text, voice_id))

        async def stream(self):
            yield {"type": "audio", "data": b"FAKE_MP3"}

    monkeypatch.setattr(mod.edge_tts, "Communicate", FakeCommunicate)
    wav = _make_wav(rate=24000, channels=1)
    monkeypatch.setattr(mod, "_mp3_to_wav", lambda b: wav)
    voice = _voice("en-US-AvaNeural", engine="edge")
    counts = mod.generate_all([voice], tmp_path / "previews", tmp_path / "cache")
    assert calls == [(mod.SAMPLE_TEXT, "en-US-AvaNeural")]
    assert counts["written"] == 1
    assert (tmp_path / "previews" / "en-US-AvaNeural.wav").exists()


# --- 4. Output WAV is 16 kHz / 16-bit / mono --------------------------------


def test_convert_to_target_is_16k_mono_16bit(mod):
    src = _make_wav(rate=22050, channels=2, seconds=1.0)
    out = mod.convert_to_target(src)
    rate, channels, width = _wav_format(out)
    assert rate == 16000
    assert channels == 1
    assert width == 2


def test_generated_preview_file_is_16k_mono_16bit(mod, monkeypatch, tmp_path):
    wav = _make_wav(rate=22050, channels=1)
    monkeypatch.setattr(mod, "download_voice", lambda vid, cd: cd)
    monkeypatch.setattr(mod, "synthesize", lambda vid, t, cd: wav)
    voice = _voice("de_DE-thorsten-high", engine="piper")
    previews = tmp_path / "previews"
    mod.generate_all([voice], previews, tmp_path / "cache")
    out = previews / "de_DE-thorsten-high.wav"
    assert out.exists()
    rate, channels, width = _wav_format(out.read_bytes())
    assert rate == 16000
    assert channels == 1
    assert width == 2


# --- 5. Existing previews are skipped unless --force ------------------------


def test_existing_preview_skipped_unless_force(mod, monkeypatch, tmp_path):
    wav = _make_wav(rate=22050, channels=1)
    monkeypatch.setattr(mod, "download_voice", lambda vid, cd: cd)
    monkeypatch.setattr(mod, "synthesize", lambda vid, t, cd: wav)
    voice = _voice("en_US-lessac-medium", engine="piper")
    previews = tmp_path / "previews"
    previews.mkdir()
    out = previews / "en_US-lessac-medium.wav"
    out.write_bytes(b"PREVIOUS")

    counts = mod.generate_all([voice], previews, tmp_path / "cache")
    assert counts["skipped"] == 1
    assert counts["written"] == 0
    assert out.read_bytes() == b"PREVIOUS"

    counts = mod.generate_all([voice], previews, tmp_path / "cache", force=True)
    assert counts["written"] == 1
    assert out.read_bytes() != b"PREVIOUS"


# --- 6. A failing voice is logged but does not abort the run ----------------


def test_one_voice_error_does_not_abort_run(mod, monkeypatch, tmp_path):
    wav = _make_wav(rate=22050, channels=1)

    def fake_download(vid, cd):
        if vid == "bad-voice":
            raise RuntimeError("model missing")
        return cd

    monkeypatch.setattr(mod, "download_voice", fake_download)
    monkeypatch.setattr(mod, "synthesize", lambda vid, t, cd: wav)
    bad = _voice("bad-voice", engine="piper")
    good = _voice("good-voice", engine="piper")
    previews = tmp_path / "previews"
    counts = mod.generate_all([bad, good], previews, tmp_path / "cache")
    assert counts["failed"] == 1
    assert counts["written"] == 1
    assert (previews / "good-voice.wav").exists()
    assert not (previews / "bad-voice.wav").exists()


# --- 7. Unsupported engine is treated as a failure, not a crash -------------


def test_unsupported_engine_is_logged_as_failed(mod, tmp_path):
    voice = _voice("kokoro-voice", engine="kokoro")
    previews = tmp_path / "previews"
    counts = mod.generate_all([voice], previews, tmp_path / "cache")
    assert counts["failed"] == 1
    assert not (previews / "kokoro-voice.wav").exists()
