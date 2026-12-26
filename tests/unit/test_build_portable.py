"""v0.3.1 G2 regression - the portable build and its launchers.

Pins the contract introduced by the bat/build substep:

* the build aborts while the secret repo-root ``.env`` is present, so the
  Twitch token can never leak into the bundle or the artifacts;
* the build cleans ``dist/Lindoma-Portable`` BEFORE rebuilding, so no stale
  artifact survives;
* ``lindoma.bat`` launches the chat-reader GUI with ``--portable`` and quotes
  the trailing-backslash-stripped root path (works from a path with spaces);
* ``setup_twitch.bat`` is generated and runs the bundled ``setup_twitch.py``;
* ``bundle_setup_twitch()`` copies the setup script into the bundle.
"""

from __future__ import annotations

import hashlib
import shutil
import struct
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import build_portable as bp  # noqa: E402


# ---------------------------------------------------------------------------
# .env secret guard
# ---------------------------------------------------------------------------

def test_build_aborts_when_env_present(tmp_path, monkeypatch):
    """The build must return non-zero while the secret .env is present."""
    (tmp_path / ".env").write_text(
        "TWITCH_CLIENT_ID=***\nTWITCH_CLIENT_SECRET=***\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(bp, "ROOT", tmp_path)
    monkeypatch.setattr(bp, "BUILD_DIR", tmp_path / "dist" / "Lindoma-Portable")
    monkeypatch.setattr(sys, "argv", ["build_portable.py"])

    rc = bp.main()

    assert rc == 1
    # The guard fires before any heavy work, so the build dir is untouched.
    assert not (tmp_path / "dist" / "Lindoma-Portable").exists()


@pytest.fixture
def build_preflight(tmp_path, monkeypatch):
    """Minimal isolated source/staging tree and a non-executable PE header fixture."""
    monkeypatch.setattr(bp, "ROOT", tmp_path)
    stage = tmp_path / "dist" / "Lindoma-Portable"
    monkeypatch.setattr(bp, "BUILD_DIR", stage)
    monkeypatch.setattr(bp, "supports_build_host", lambda: True)
    (tmp_path / "scripts").mkdir()
    shutil.copyfile(REPO_ROOT / "scripts/build_launcher.py", tmp_path / "scripts/build_launcher.py")
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "0.5.3rc1"\n', encoding="utf-8")
    exe = tmp_path / "Lindoma.exe"
    payload = bytearray(256)
    payload[:2] = b"MZ"
    pe = 64
    struct.pack_into("<I", payload, 0x3c, pe)
    payload[pe:pe+4] = b"PE\0\0"
    struct.pack_into("<H", payload, pe+4, 0x8664)
    struct.pack_into("<H", payload, pe+24, 0x20b)
    struct.pack_into("<H", payload, pe+24+68, 2)
    version = "FileVersion\0".encode("utf-16le") + "0.5.3rc1\0".encode("utf-16le")
    payload[164:164+len(version)] = version
    exe.write_bytes(payload)
    return exe, hashlib.sha256(payload).hexdigest(), stage


def test_build_does_not_abort_without_env(build_preflight, monkeypatch):
    """Valid supplied PE/SHA follows the existing build path without downloads."""
    exe, digest, _ = build_preflight
    monkeypatch.setattr(sys, "argv", ["build_portable.py", "--launcher-exe", str(exe),
                                     "--launcher-sha256", digest.upper()])

    class _Sentinel(Exception):
        pass

    def _stop(*_a, **_k):
        raise _Sentinel

    monkeypatch.setattr(bp, "cleanup", _stop)
    with pytest.raises(_Sentinel):
        bp.main()


@pytest.mark.parametrize("case, error", [
    ("missing", "Build requires --launcher-exe and --launcher-sha256"),
    ("missing-sha", "Build requires --launcher-exe and --launcher-sha256"),
    ("missing-exe", "Build requires --launcher-exe and --launcher-sha256"),
    ("invalid-digest", "Launcher SHA-256 mismatch"),
    ("wrong-hash", "Launcher SHA-256 mismatch"),
    ("bad-exe", "Not a Windows executable"),
    ("inside-staging", "outside the staging directory"),
    ("no-exe", "The release requires the project EXE launcher"),
])
def test_invalid_launcher_fails_before_cleanup_or_download(build_preflight, monkeypatch, capsys, case, error):
    exe, digest, stage = build_preflight
    stage.mkdir(parents=True)
    sentinel = stage / "existing.txt"
    sentinel.write_text("existing staging data", encoding="utf-8")
    args = ["--launcher-exe", str(exe), "--launcher-sha256", digest]
    if case == "missing":
        args = []
    elif case == "missing-sha":
        args = args[:2]
    elif case == "missing-exe":
        args = args[2:]
    elif case == "invalid-digest":
        args[-1] = "invalid"
    elif case == "wrong-hash":
        args[-1] = "0" * 64
    elif case == "bad-exe":
        exe.write_bytes(b"not an executable")
    elif case == "inside-staging":
        moved = stage / "Lindoma.exe"
        shutil.copyfile(exe, moved)
        args[1] = str(moved)
    elif case == "no-exe":
        args = ["--no-exe"]
    monkeypatch.setattr(sys, "argv", ["build_portable.py", *args])
    def reached(*_a, **_k):
        pytest.fail("Invalid launcher reached build side effects")
    monkeypatch.setattr(bp, "cleanup", reached)
    monkeypatch.setattr(bp, "validated_lock", reached)
    monkeypatch.setattr(bp, "bundle_python_packages", reached)
    with pytest.raises(SystemExit) as exc:
        bp.main()
    assert exc.value.code == 2
    assert error in capsys.readouterr().err
    assert sentinel.read_text(encoding="utf-8") == "existing staging data"


# ---------------------------------------------------------------------------
# lindoma.bat launcher
# ---------------------------------------------------------------------------

def test_launcher_runs_gui_with_portable(tmp_path, monkeypatch):
    """lindoma.bat must launch the chat-reader GUI with --portable."""
    monkeypatch.setattr(bp, "BUILD_DIR", tmp_path)
    bp.create_launcher()

    bat = (tmp_path / "lindoma.bat").read_text(encoding="utf-8")
    assert "--gui" in bat, "launcher must start the GUI, not the bare server"
    assert "--portable" in bat
    # Trailing backslash of %~dp0 is stripped before the path is quoted, so a
    # path with spaces cannot let the quoted --portable argument escape.
    assert 'set "APP_ROOT=%APP_DIR:~0,-1%"' in bat
    assert '--portable "%APP_ROOT%"' in bat
    # CRLF line endings for a Windows batch file (binary read: read_text()
    # would collapse \r\n to \n in universal-newline mode).
    assert b"\r\n" in (tmp_path / "lindoma.bat").read_bytes()


def test_launcher_works_from_path_with_spaces(tmp_path, monkeypatch):
    """The generated batch must quote every path so spaces survive."""
    spaced = tmp_path / "Program Files" / "Lindoma Portable"
    spaced.mkdir(parents=True)
    monkeypatch.setattr(bp, "BUILD_DIR", spaced)
    bp.create_launcher()

    bat = (spaced / "lindoma.bat").read_text(encoding="utf-8")
    # Every %APP_DIR% expansion that reaches a command is wrapped in quotes.
    assert 'set "PYTHONPATH=%APP_DIR%src;' in bat
    assert '--portable "%APP_ROOT%"' in bat


# ---------------------------------------------------------------------------
# setup_twitch.bat + bundled setup script
# ---------------------------------------------------------------------------

def test_setup_twitch_launcher_created(tmp_path, monkeypatch):
    """setup_twitch.bat is generated and runs the bundled setup script."""
    monkeypatch.setattr(bp, "BUILD_DIR", tmp_path)
    bp.create_setup_twitch_launcher()

    bat = (tmp_path / "setup_twitch.bat").read_text(encoding="utf-8")
    assert "setup_twitch.py" in bat
    assert "--gui" not in bat, "the setup batch must not launch the GUI"
    assert b"\r\n" in (tmp_path / "setup_twitch.bat").read_bytes()


def test_bundle_setup_twitch_copies_script(tmp_path, monkeypatch):
    """bundle_setup_twitch() copies scripts/setup_twitch.py into the bundle."""
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "setup_twitch.py").write_text("# setup\n", encoding="utf-8")
    monkeypatch.setattr(bp, "ROOT", tmp_path)
    monkeypatch.setattr(bp, "BUILD_DIR", tmp_path / "dist" / "Lindoma-Portable")

    bp.bundle_setup_twitch()

    copied = tmp_path / "dist" / "Lindoma-Portable" / "scripts" / "setup_twitch.py"
    assert copied.exists()
    assert copied.read_text(encoding="utf-8") == "# setup\n"

def test_launchers_quote_interpreter_propagate_exit_and_support_unattended_smoke(tmp_path, monkeypatch):
    monkeypatch.setattr(bp, "BUILD_DIR", tmp_path)
    bp.create_launcher()
    bp.create_setup_twitch_launcher()
    gui = (tmp_path / "lindoma.bat").read_text(encoding="utf-8")
    setup = (tmp_path / "setup_twitch.bat").read_text(encoding="utf-8")
    for launcher in (gui, setup):
        assert '"%PYTHON%" ' in launcher
        assert 'if not defined LINDOMA_LAUNCHER_SMOKE pause' in launcher
        assert 'exit /b %RESULT%' in launcher
    assert '--env-file "%APP_DIR%.env"' in setup
