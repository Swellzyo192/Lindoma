"""Malformed, syntactically valid calibration JSON must not crash Settings."""
import json

import pytest

from lindoma.hardware import scanner


@pytest.mark.parametrize(
    "change",
    [
        {"rtf": "1.4"},
        {"rtf": True},
        {"rtf": float("nan")},
        {"rtf": float("inf")},
        {"rtf": -0.5},
        {"peak_rss_mb": []},
        {"audio_duration_s": {}},
        {"latency_ms": "unknown"},
        {"wall_time_s": -1},
        {"ok": "false"},
        {"engine": 3},
        {"voice_id": []},
        {"error": 12},
    ],
)
def test_invalid_measurement_returns_no_calibration(tmp_path, change, monkeypatch):
    path = tmp_path / "calibration.json"
    payload = {"measurements": {"piper": {"ok": True, **change}}}
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert scanner.load_calibration(path) is None
    monkeypatch.setattr(scanner, "calibration_path", lambda: path)
    assert scanner.current_recommendation()[0] == "piper"


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"measurements": []},
        {"measurements": {"piper": []}},
        {"measurements": {"piper": {"ok": True}}, "reason": []},
        {"recommended_engine": 1},
    ],
)
def test_invalid_calibration_shape_returns_none(tmp_path, payload):
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert scanner.load_calibration(path) is None


def test_good_calibration_and_oversize_file(tmp_path):
    path = tmp_path / "calibration.json"
    payload = {"measurements": {"piper": {"engine": "piper", "ok": True, "rtf": 0.6}}}
    path.write_text(json.dumps(payload), encoding="utf-8")
    cal = scanner.load_calibration(path)
    assert cal is not None
    assert scanner.recommend_engine(cal)[0] == "piper"
    path.write_text(" " * (scanner._MAX_CALIBRATION_BYTES + 1), encoding="utf-8")
    assert scanner.load_calibration(path) is None
