"""Regression tests for the verified portable build inputs."""

import hashlib
import importlib.util
import re
import subprocess
import sys
import zipfile
from io import BytesIO
from pathlib import Path

import pytest

from lindoma import __version__

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("verified_portable", ROOT / "build_portable.py")
assert spec and spec.loader
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


def test_checked_in_portable_lock_pins_every_requirement() -> None:
    assert build.validated_lock(build.PORTABLE_LOCK)
    sources = build.PORTABLE_LOCK.with_suffix(".in").read_text(encoding="utf-8")
    pinned = build.PORTABLE_LOCK.read_text(encoding="utf-8").lower()
    for name in re.findall(r"^[\w-]+", sources, re.MULTILINE):
        assert f"\n{name.lower()}==" in pinned, name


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


def test_prune_keeps_only_what_the_gui_and_catalog_voices_load(tmp_path: Path) -> None:
    kept = {
        *(f"PyQt6/{pattern.replace('*', 'x')}" for pattern in build.QT_KEEP),
        "piper_tts/voice.py",
        "numpy/__init__.py",
    }
    unused = {
        "PyQt6/QtQml.pyd",
        "PyQt6/Qt6/bin/Qt6Quick.dll",
        "PyQt6/Qt6/plugins/sqldrivers/qsqlite.dll",
        *(f"piper_tts/{name}" for name in build.PIPER_UNUSED),
    }
    for name in kept | unused:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")

    build.prune_packages(tmp_path)

    left = {path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*") if path.is_file()}
    assert left == kept


def test_prune_stops_when_a_needed_qt_file_is_missing(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        build.prune_packages(tmp_path)


def test_exe_carries_the_version_and_icon(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    commands: list[list[str]] = []

    def fake_download(_url: str, sha256: str, dest: Path, _open_response: object) -> None:
        assert sha256 == build.NSIS_SHA256
        with zipfile.ZipFile(dest, "w") as archive:
            archive.writestr("nsis-3.13/makensis.exe", b"")

    monkeypatch.setattr(build, "BUILD_DIR", tmp_path)
    monkeypatch.setattr(build, "project_version", lambda: "0.5.3rc2")
    monkeypatch.setattr(build, "download_verified", fake_download)
    monkeypatch.setattr(build, "run", commands.append)

    build.create_exe()

    (command,) = commands
    assert {
        "/DVERSION=0.5.3rc2",
        "/DFILE_VERSION=0.5.3.2",
        f"/DOUTPUT={tmp_path / 'Lindoma.exe'}",
        str(ROOT / "scripts" / "launcher.nsi"),
    } <= set(command)
    icon = next(part.removeprefix("/DICON=") for part in command if part.startswith("/DICON="))
    assert Path(icon).is_file()


def test_checked_in_version_is_readable() -> None:
    assert build.project_version() == __version__


@pytest.mark.parametrize(
    ("fields", "licence"),
    [
        ("License-Expression: MIT\nLicense: ignored", "MIT"),
        ("Classifier: License :: OSI Approved :: BSD License\nLicense: Copyright", "BSD License"),
        ("License: GPL v3\n        Full text of the licence", "GPL v3"),
        ("Classifier: Topic :: Internet", "see the licence files or the project page"),
    ],
)
def test_notices_name_the_licence_and_its_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fields: str, licence: str
) -> None:
    info = tmp_path / "sample-1.2.dist-info"
    (info / "licenses").mkdir(parents=True)
    (info / "licenses" / "LICENSE").touch()
    (info / "METADATA").write_text(f"Name: sample\nVersion: 1.2\n{fields}\n", encoding="utf-8")
    (info / "RECORD").write_text("sample.py,,\nsample-1.2.dist-info/licenses/LICENSE,,\n")
    monkeypatch.setattr(build, "BUILD_DIR", tmp_path)

    build.write_notices(tmp_path)

    notices = (tmp_path / "THIRD-PARTY-NOTICES.txt").read_text(encoding="utf-8")
    assert (
        f"""sample 1.2: {licence}
  https://pypi.org/project/sample/1.2/
  vendor/site-packages/sample-1.2.dist-info/licenses/LICENSE
"""
        in notices
    )
