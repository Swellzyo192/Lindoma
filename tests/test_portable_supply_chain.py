"""Regression tests for the verified portable build inputs."""

from io import BytesIO
from pathlib import Path
import hashlib
import importlib.util
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("verified_portable", ROOT / "build_portable.py")
assert spec and spec.loader
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


def test_checked_in_portable_lock_pins_full_wheel_set():
    hashes = build.validated_lock(build.PORTABLE_LOCK)
    assert len(hashes) >= 70


def test_missing_lock_fails_closed(tmp_path):
    with pytest.raises(RuntimeError, match="Missing portable lock"):
        build.validated_lock(tmp_path / "does-not-exist.lock")


def test_verified_archive_is_committed_only_on_valid_digest(tmp_path, monkeypatch):
    file = tmp_path / "embedded.zip"
    payload = b"fixture representing verified bytes"
    calls = []

    def fixture_open(url, *, timeout):
        calls.append(url)
        return BytesIO(payload)

    monkeypatch.setattr(build, "EMBEDDED_PYTHON_SHA256", hashlib.sha256(payload).hexdigest())
    build.download_verified_python(file, open_response=fixture_open)
    assert file.read_bytes() == payload
    assert calls == [build.EMBEDDED_PYTHON_URL]
    assert not file.with_suffix(".zip.part").exists()


def test_bad_archive_digest_cannot_leave_artifact(tmp_path, monkeypatch):
    file = tmp_path / "embedded.zip"
    monkeypatch.setattr(build, "EMBEDDED_PYTHON_SHA256", "0" * 64)
    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        build.download_verified_python(file, open_response=lambda url, timeout: BytesIO(b"fixture"))
    assert not list(tmp_path.iterdir())


def test_unverified_optional_models_are_disabled():
    result = subprocess.run(
        [sys.executable, str(ROOT / "build_portable.py"), "--with-models"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode != 0
    assert "unlocked models are not shipped" in result.stderr


def test_portable_lock_includes_settings_dependencies():
    hashes = build.validated_lock(build.PORTABLE_LOCK)
    assert "4847e7bee4579e8cc3c74beb22e462807270811e6aaadb4d07271a481e9daa75" in hashes
    assert "42269a8a5b3fd54ffa6f3d84b18abed50064717576b4ecf03dc4a55d8aa04fdc" in hashes
