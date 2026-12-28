import hashlib
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _gate(*args):
    return subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/release_gate.py"),
            "--only",
            "C",
            "--version",
            "0.5.0",
            *map(str, args),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )


def test_missing_zip_cannot_greenlight_release():
    result = _gate()
    assert result.returncode != 0
    assert "requires an existing --zip" in result.stderr
    assert "GATE: PASS" not in result.stdout


def test_wrong_hash_rejected_before_launch(tmp_path):
    archive = tmp_path / "fake.zip"
    archive.write_bytes(b"synthetic release bytes")
    result = _gate("--zip", archive, "--sha256", "0" * 64)
    assert result.returncode == 1
    assert "SHA-256 mismatch" in result.stdout
    assert "GATE: PASS" not in result.stdout


def test_existing_archive_requires_expected_digest(tmp_path):
    archive = tmp_path / "fake.zip"
    archive.write_bytes(b"synthetic release bytes")
    result = _gate("--zip", archive)
    assert result.returncode != 0
    assert "expected --sha256" in result.stderr


def test_verified_bytes_are_reported_before_smoke(tmp_path):
    archive = tmp_path / "fake.zip"
    data = b"synthetic release bytes"
    archive.write_bytes(data)
    expected = hashlib.sha256(data).hexdigest()
    result = _gate("--zip", archive, "--sha256", expected)
    assert f"Archive SHA-256: {expected}; size: {len(data)} bytes" in result.stdout
    # The fixture is not a real archive, so a matching digest must not be enough.
    assert result.returncode != 0
    assert "GATE: PASS" not in result.stdout


def test_launcher_explicit_relative_bat(monkeypatch, tmp_path):
    import runpy
    from unittest.mock import Mock

    run = runpy.run_path(str(ROOT / "scripts/release_gate.py"))["_run_launcher"]
    runner = Mock()
    monkeypatch.setattr(subprocess, "run", runner)
    bundle = tmp_path / "Тест Lindoma"
    run(bundle, "lindoma.bat", "--version", env={"SYSTEMROOT": "C:/Windows"})
    assert runner.call_args.args[0][1:] == ["/d", "/c", r".\lindoma.bat", "--version"]
    assert runner.call_args.kwargs["cwd"] == bundle


def test_archive_with_user_data_is_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import runpy

    archive = tmp_path / "release.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("Lindoma/lindoma.bat", "")
        output.writestr("Lindoma/.env", "")
    monkeypatch.setattr(sys, "path", [str(ROOT / "scripts"), *sys.path])
    scenario = runpy.run_path(str(ROOT / "scripts/release_gate.py"))["scenario_c"]
    monkeypatch.setitem(scenario.__globals__, "os", SimpleNamespace(name="nt"))

    assert not scenario(archive, "0.5.0")
    assert ".env must not be in the release" in capsys.readouterr().out
