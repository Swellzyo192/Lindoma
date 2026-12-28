import hashlib
import subprocess
import sys
from pathlib import Path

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


def test_validate_archive_members_rejects_unsafe_paths_and_user_data(tmp_path: Path) -> None:
    import runpy
    import zipfile

    import pytest

    validate = runpy.run_path(str(ROOT / "scripts/release_gate.py"))["_validate_archive_members"]
    rejected = (
        ("lindoma.bat", "../escape.txt", r"Unsafe path"),
        ("lindoma.bat", "/abs.txt", r"Unsafe path"),
        ("lindoma.bat", "C:/abs.txt", r"Unsafe path"),
        ("Lindoma-Portable/lindoma.bat", "Lindoma-Portable/../escape.txt", r"Unsafe path"),
        ("lindoma.bat", "config/settings.json", r"User data or secret"),
        ("lindoma.bat", "Config/settings.json", r"User data or secret"),
        ("Lindoma-Portable/lindoma.bat", "Lindoma-Portable/config/settings.json", r"User data"),
        ("Lindoma-Portable/lindoma.bat", "Lindoma-Portable/Config/settings.json", r"User data"),
        ("OtherRoot/lindoma.bat", "OtherRoot/config/settings.json", r"User data or secret"),
        ("Lindoma-Portable/lindoma.bat", "Lindoma-Portable/cache/piper/voice.onnx", r"User data"),
        ("Lindoma-Portable/lindoma.bat", "Lindoma-Portable/Cache/piper/voice.onnx", r"User data"),
        ("Lindoma-Portable/lindoma.bat", "Lindoma-Portable/logs/runtime.log", r"User data"),
        ("Lindoma-Portable/lindoma.bat", "Lindoma-Portable/LOGS/runtime.log", r"User data"),
        ("Lindoma-Portable/lindoma.bat", "Lindoma-Portable/.env", r"User data or secret"),
        ("Lindoma-Portable/lindoma.bat", "Lindoma-Portable/.ENV", r"User data or secret"),
        ("Lindoma-Portable/lindoma.bat", "Lindoma-Portable/debug.log", r"Log file"),
        ("lindoma.bat", "debug.LOG", r"Log file"),
        ("Lindoma-Portable/lindoma.bat", "other/file.txt", r"Mixed root"),
        ("OtherRoot/lindoma.bat", "SecondRoot/file.txt", r"Mixed root"),
        ("a/b/lindoma.bat", "a/b/file.txt", r"exactly one lindoma\.bat"),
        ("Lindoma-Portable/lindoma.bat", "Lindoma-Portable/sub/lindoma.bat", r"exactly one"),
    )
    for index, (launcher, member, pattern) in enumerate(rejected):
        archive_path = tmp_path / f"bad-{index}.zip"
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr(launcher, b"echo ok")
            info = zipfile.ZipInfo("placeholder")
            info.filename = member
            archive.writestr(info, b"x")
        with zipfile.ZipFile(archive_path) as archive, pytest.raises(ValueError, match=pattern):
            validate(archive)

    no_launcher = tmp_path / "no-launcher.zip"
    with zipfile.ZipFile(no_launcher, "w") as archive:
        archive.writestr("Lindoma-Portable/readme.txt", b"x")
    with zipfile.ZipFile(no_launcher) as archive, pytest.raises(ValueError, match=r"exactly one"):
        validate(archive)

    from types import SimpleNamespace

    backslash_info = zipfile.ZipInfo("placeholder")
    backslash_info.filename = "Lindoma-Portable\\lindoma.bat"
    with pytest.raises(ValueError, match=r"Unsafe path"):
        validate(SimpleNamespace(infolist=lambda: [backslash_info]))

    for label, members in (
        (
            "prefixed",
            ("Lindoma-Portable/lindoma.bat", "Lindoma-Portable/vendor/site-packages/pkg/logs/a.py"),
        ),
        (
            "flat",
            ("lindoma.bat", "vendor/site-packages/pkg/logs/a.py"),
        ),
    ):
        clean_path = tmp_path / f"clean-{label}.zip"
        with zipfile.ZipFile(clean_path, "w") as archive:
            for member in members:
                archive.writestr(member, b"ok")
        with zipfile.ZipFile(clean_path) as archive:
            validate(archive)
