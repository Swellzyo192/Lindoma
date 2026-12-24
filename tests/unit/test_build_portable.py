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


def test_build_does_not_abort_without_env(tmp_path, monkeypatch):
    """Without .env the guard must not fire (build proceeds past it).

    We stop right after the guard by making cleanup() raise a sentinel, so the
    test proves the guard passed without running the whole (slow) build.
    """
    monkeypatch.setattr(bp, "ROOT", tmp_path)
    monkeypatch.setattr(bp, "BUILD_DIR", tmp_path / "dist" / "Lindoma-Portable")
    monkeypatch.setattr(sys, "argv", ["build_portable.py"])

    monkeypatch.setattr(bp, "supports_build_host", lambda: True)

    class _Sentinel(Exception):
        pass

    def _stop(*_a, **_k):
        raise _Sentinel

    monkeypatch.setattr(bp, "cleanup", _stop)

    with pytest.raises(_Sentinel):
        bp.main()
    # If we got here, the .env guard did NOT abort (no .env was present).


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


def test_launchers_quote_interpreter_propagate_exit_and_support_unattended_smoke(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(bp, "BUILD_DIR", tmp_path)
    bp.create_launcher()
    bp.create_setup_twitch_launcher()
    gui = (tmp_path / "lindoma.bat").read_text(encoding="utf-8")
    setup = (tmp_path / "setup_twitch.bat").read_text(encoding="utf-8")
    for launcher in (gui, setup):
        assert '"%PYTHON%" ' in launcher
        assert "if not defined LINDOMA_LAUNCHER_SMOKE pause" in launcher
        assert "exit /b %RESULT%" in launcher
    assert '--env-file "%APP_DIR%.env"' in setup
