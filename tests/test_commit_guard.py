"""Commit-guard regression: refuse on .env* and secrets in the index."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import check_staged as cg  # noqa: E402


def _repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    return tmp_path


def test_guard_rejects_env_file(tmp_path, monkeypatch):
    _repo(tmp_path)
    (tmp_path / ".env.live").write_text("TOKEN=x\n")
    subprocess.run(["git", "add", ".env.live"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    assert cg.main() == 1


def test_guard_allows_env_example(tmp_path, monkeypatch):
    _repo(tmp_path)
    (tmp_path / ".env.example").write_text("TOKEN=placeholder\n")
    subprocess.run(["git", "add", ".env.example"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    assert cg.main() == 0


def test_guard_rejects_secret_line(tmp_path, monkeypatch):
    _repo(tmp_path)
    (tmp_path / "conf.txt").write_text("LINDOMA_TWITCH_TOKEN=***\n")
    subprocess.run(["git", "add", "conf.txt"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    assert cg.main() == 1


def test_guard_checks_refresh_token_assignment(tmp_path, monkeypatch):
    _repo(tmp_path)
    (tmp_path / "example.txt").write_text("lindoma_twitch_refresh_token=synthetic-check\n")
    subprocess.run(["git", "add", "example.txt"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    assert cg.main() == 1


@pytest.mark.parametrize(("extra", "expected"), [(b"plain", 0), (b"TOKEN=fixture", 1)])
def test_guard_scans_non_utf8_assets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra: bytes, expected: int
) -> None:
    monkeypatch.chdir(_repo(tmp_path))
    (tmp_path / "asset.bin").write_bytes(b"\xff\x00\xfe\n" + extra)
    subprocess.run([cg.git_executable(), "add", "asset.bin"], check=True)
    assert cg.main() == expected
