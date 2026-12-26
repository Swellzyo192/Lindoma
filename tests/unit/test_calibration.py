"""Step 8 — deterministic tests for hardware calibration.

No real engines, no network, no real timing assertions: fake engines return a
pre-built WAV of a known duration, and the recommendation logic is exercised by
constructing :class:`Calibration` objects directly. This keeps the suite fast
and reproducible while still covering calibrate(), persistence and
recommend-engine logic.
"""

from __future__ import annotations

import io
import wave

import pytest

from lindoma.hardware import scanner
from lindoma.hardware.scanner import (
    Calibration,
    EngineMeasurement,
    HardwareProfile,
    HardwareScanner,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_wav(seconds: float = 2.0, framerate: int = 22050) -> bytes:
    """Build a silent 16-bit PCM WAV of an exact duration."""
    n = int(seconds * framerate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(framerate)
        w.writeframes(b"\x00\x00" * n)
    return buf.getvalue()


class FakeEngine:
    """Deterministic engine stub: returns a fixed WAV, records calls."""

    def __init__(self, wav_bytes: bytes, fail: bool = False):
        self._wav = wav_bytes
        self.fail = fail
        self.calls: list[tuple] = []

    def ensure_voice(self, voice_id: str) -> None:
        self.calls.append(("ensure", voice_id))

    def speak(self, text: str, voice_id: str, speed: float = 1.0) -> bytes:
        self.calls.append(("speak", text, voice_id, speed))
        if self.fail:
            raise RuntimeError("fake synthesis failure")
        return self._wav


def make_calibration(piper_rtf=None, edge_rtf=None, piper_ok=True, edge_ok=True,
                     piper_peak=100.0, edge_peak=80.0) -> Calibration:
    # Always materialise both measurements so a failed engine (ok=False,
    # rtf=None) is still present for the recommendation / reason logic.
    measurements = {
        "piper": EngineMeasurement(
            engine="piper", voice_id="p", ok=piper_ok, rtf=piper_rtf,
            peak_rss_mb=piper_peak, latency_ms=500.0,
            error=None if piper_ok else "boom",
        ),
        "edge": EngineMeasurement(
            engine="edge", voice_id="e", ok=edge_ok, rtf=edge_rtf,
            peak_rss_mb=edge_peak, latency_ms=300.0,
            error=None if edge_ok else "boom",
        ),
    }
    return Calibration(timestamp="2026-12-09T00:00:00+00:00",
                       phrase=scanner.CALIBRATION_PHRASE, measurements=measurements)


# ---------------------------------------------------------------------------
# calibrate() with fake engines
# ---------------------------------------------------------------------------


def test_calibrate_piper_only_measures_and_computes_metrics():
    eng = FakeEngine(make_wav(2.0))
    cal = scanner.calibrate(engines={"piper": eng}, save=False, internet=False)

    assert "piper" in cal.measurements
    assert "edge" not in cal.measurements
    m = cal.measurements["piper"]
    assert m.ok is True
    assert m.error is None
    assert m.audio_duration_s == pytest.approx(2.0)
    assert m.wall_time_s is not None and m.wall_time_s > 0
    assert m.rtf is not None and m.rtf > 0
    assert m.latency_ms == pytest.approx(m.wall_time_s * 1000.0)
    # psutil is a declared dependency, so peak RSS must be recorded
    assert m.peak_rss_mb is not None and m.peak_rss_mb > 0
    # the fake engine was driven with the calibration phrase + piper voice
    assert ("ensure", scanner.CALIBRATION_PIPER_VOICE) in eng.calls
    assert ("speak", scanner.CALIBRATION_PHRASE, scanner.CALIBRATION_PIPER_VOICE, 1.0) in eng.calls


def test_calibrate_both_engines_measured():
    piper = FakeEngine(make_wav(2.0))
    edge = FakeEngine(make_wav(1.5))
    cal = scanner.calibrate(engines={"piper": piper, "edge": edge}, save=False)

    assert set(cal.measurements) == {"piper", "edge"}
    assert cal.measurements["piper"].ok is True
    assert cal.measurements["edge"].ok is True
    assert cal.measurements["edge"].audio_duration_s == pytest.approx(1.5)
    assert cal.measurements["edge"].voice_id == scanner.CALIBRATION_EDGE_VOICE


def test_calibrate_engine_failure_is_captured():
    eng = FakeEngine(make_wav(1.0), fail=True)
    cal = scanner.calibrate(engines={"piper": eng}, save=False, internet=False)

    m = cal.measurements["piper"]
    assert m.ok is False
    assert m.error is not None and "fake synthesis failure" in m.error
    assert m.wall_time_s is not None and m.wall_time_s >= 0
    # recommendation still resolves (fallback) instead of raising
    assert cal.recommended_engine in ("piper", "edge")


def test_calibrate_sets_recommendation_from_measurements():
    # fast piper -> piper recommended
    cal = scanner.calibrate(
        engines={"piper": FakeEngine(make_wav(2.0))}, save=False, internet=False
    )
    assert cal.recommended_engine == "piper"
    assert cal.reason


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------


def test_calibration_roundtrips_through_disk(tmp_path):
    path = tmp_path / "calibration.json"
    cal = scanner.calibrate(engines={"piper": FakeEngine(make_wav(2.0))}, path=path, internet=False)

    assert path.is_file()
    loaded = scanner.load_calibration(path)
    assert loaded is not None
    assert loaded.timestamp == cal.timestamp
    assert loaded.phrase == cal.phrase
    assert loaded.recommended_engine == cal.recommended_engine
    assert loaded.reason == cal.reason
    assert set(loaded.measurements) == set(cal.measurements)
    lm = loaded.measurements["piper"]
    om = cal.measurements["piper"]
    assert lm.ok == om.ok
    assert lm.audio_duration_s == pytest.approx(om.audio_duration_s)
    assert lm.rtf == pytest.approx(om.rtf)
    assert lm.peak_rss_mb == pytest.approx(om.peak_rss_mb)


def test_load_calibration_missing_file_returns_none(tmp_path):
    assert scanner.load_calibration(tmp_path / "nope.json") is None


def test_load_calibration_corrupt_file_returns_none(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    assert scanner.load_calibration(path) is None


# ---------------------------------------------------------------------------
# recommend_engine() logic (directly constructed, fully deterministic)
# ---------------------------------------------------------------------------


def test_recommend_piper_when_rtf_acceptable():
    cal = make_calibration(piper_rtf=0.5, edge_rtf=0.9)
    engine, reason = scanner.recommend_engine(cal)
    assert engine == "piper"
    assert "0.50" in reason


def test_recommend_edge_when_piper_rtf_too_high():
    cal = make_calibration(piper_rtf=2.0, edge_rtf=0.8)
    engine, reason = scanner.recommend_engine(cal)
    assert engine == "edge"
    assert "2.00" in reason and "0.80" in reason


def test_recommend_edge_when_piper_not_measured():
    cal = make_calibration(piper_rtf=None, edge_rtf=0.8, piper_ok=False)
    engine, reason = scanner.recommend_engine(cal)
    assert engine == "edge"
    assert "не замерен" in reason


def test_recommend_fallback_piper_when_both_fail():
    cal = make_calibration(piper_rtf=None, edge_rtf=None, piper_ok=False, edge_ok=False)
    engine, reason = scanner.recommend_engine(cal)
    assert engine == "piper"
    assert "Ни один движок" in reason


def test_recommend_piper_when_ok_but_rtf_unmeasured():
    cal = make_calibration(piper_rtf=None, edge_rtf=None, piper_ok=True, edge_ok=False)
    engine, reason = scanner.recommend_engine(cal)
    assert engine == "piper"
    assert "RTF не замерен" in reason


def test_recommend_threshold_boundary():
    # RTF exactly at the threshold is still acceptable (<=)
    cal = make_calibration(piper_rtf=scanner.RTF_GOOD, edge_rtf=0.1)
    engine, _ = scanner.recommend_engine(cal)
    assert engine == "piper"
    # just above the threshold -> edge
    cal2 = make_calibration(piper_rtf=scanner.RTF_GOOD + 0.01, edge_rtf=0.1)
    engine2, _ = scanner.recommend_engine(cal2)
    assert engine2 == "edge"


# ---------------------------------------------------------------------------
# current_recommendation() (reads on-disk calibration)
# ---------------------------------------------------------------------------


def test_current_recommendation_without_calibration(monkeypatch):
    monkeypatch.setattr(scanner, "load_calibration", lambda path=None: None)
    engine, reason = scanner.current_recommendation()
    assert engine == "piper"
    assert "Калибровать" in reason


def test_current_recommendation_uses_stored_calibration(monkeypatch):
    cal = make_calibration(piper_rtf=3.0, edge_rtf=0.7)
    monkeypatch.setattr(scanner, "load_calibration", lambda path=None: cal)
    engine, reason = scanner.current_recommendation()
    assert engine == "edge"
    assert "0.70" in reason


# ---------------------------------------------------------------------------
# get_engine_recommendations() — no fabricated numbers, real ones when given
# ---------------------------------------------------------------------------


FABRICATED = ["0% CPU", "1-3% CPU", "1500+", "178 голосов", "8GB+", "54 голоса"]


@pytest.mark.parametrize("profile", list(HardwareProfile))
def test_engine_recommendations_have_no_fabricated_numbers(profile):
    recs = HardwareScanner.get_engine_recommendations(profile)
    blob = " ".join(r["reason"] for r in recs)
    for bad in FABRICATED:
        assert bad not in blob


def test_engine_recommendations_cite_real_calibration():
    cal = make_calibration(piper_rtf=0.42, edge_rtf=0.9, piper_peak=123.0)
    recs = HardwareScanner.get_engine_recommendations(HardwareProfile.MID, calibration=cal)
    piper = next(r for r in recs if r["engine"] == "piper")
    assert "0.42" in piper["reason"]
    assert "123" in piper["reason"]


def test_engine_recommendations_failed_measurement_noted():
    cal = make_calibration(piper_rtf=None, piper_ok=False, edge_ok=False)
    recs = HardwareScanner.get_engine_recommendations(HardwareProfile.MID, calibration=cal)
    piper = next(r for r in recs if r["engine"] == "piper")
    assert "замер не удался" in piper["reason"]

def test_calibration_accepts_speech_only_capability():
    class SpeechOnly:
        def speak(self, text: str, voice_id: str) -> bytes:
            return make_wav(1.0)

    result = scanner.calibrate(engines={"piper": SpeechOnly()}, save=False)
    assert result.measurements["piper"].ok


def test_invalid_optional_provisioner_keeps_failure_classification():
    class InvalidProvisioner:
        ensure_voice = None

        def speak(self, text: str, voice_id: str) -> bytes:
            raise AssertionError("Synthesis must not run when provisioning fails")

    result = scanner.calibrate(engines={"piper": InvalidProvisioner()}, save=False)
    measurement = result.measurements["piper"]
    assert not measurement.ok
    assert measurement.error == "ensure_voice: 'NoneType' object is not callable"
