"""Lindoma CLI — portable-aware launcher."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from lindoma.build_info import build_commit
from lindoma.portable import DependencyChecker, LindomaPaths
from lindoma.user_paths import apply_user_paths


def main(argv: list[str] | None = None, *, default_gui: bool = True):
    parser = argparse.ArgumentParser(description="Lindoma — Text-to-Speech queue")
    parser.add_argument(
        "--portable",
        type=str,
        nargs="?",
        const="auto",
        help="Run in portable mode. Optional path to app root.",
    )
    parser.add_argument("--check-deps", action="store_true", help="Check dependencies and exit.")
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        choices=("127.0.0.1", "::1"),
        help="Loopback bind for --headless",
    )
    parser.add_argument("--port", type=int, default=8080, help="API server port (default: 8080)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--gui", action="store_true", help="Launch the desktop GUI")
    mode.add_argument("--headless", action="store_true", help="Launch the experimental local API")
    parser.add_argument("--version", action="store_true", help="Show version")
    args = parser.parse_args() if argv is None else parser.parse_args(argv)

    if args.version:
        return show_version()

    app_root = None
    if args.portable == "auto":
        here = Path(__file__).resolve().parent.parent.parent
        if (here / "vendor").is_dir() or (here / "Lindoma.exe").exists():
            app_root = here
    elif args.portable and args.portable != "auto":
        app_root = Path(args.portable)

    paths = LindomaPaths(app_root=app_root)
    user_paths = paths.user_paths
    apply_user_paths(user_paths)

    if args.check_deps:
        checker = DependencyChecker(paths)
        results = checker.check_all()
        ok = 0
        missing = 0
        for r in results:
            status = "OK" if r.status.value == "ok" else "MISSING"
            icon = "✓" if r.status.value == "ok" else "✗"
            print(f"  [{icon}] {r.name}: {r.status.value} — {r.message}")
            if r.status.value == "ok":
                ok += 1
            else:
                missing += 1
                if r.install_command:
                    print(f"       Fix: {r.install_command}")
        print(f"\n{ok} OK, {missing} missing")
        return 1 if missing else 0

    if getattr(args, "headless", False) is True:
        return launch_server(paths, args.host, args.port, user_paths)
    return launch_gui(paths, user_paths)


def show_version() -> int:
    from lindoma import __version__

    commit = build_commit()
    build = f"Build {commit}\n" if commit else ""
    # Lindoma.exe runs pythonw.exe, which has no output stream.
    if sys.stdout is not None:
        sys.stdout.write(f"Lindoma {__version__}\n{build}")
    return 0


def launch_gui(paths, user_paths=None):
    """Launch the PyQt6 GUI."""
    try:
        from lindoma.ui.app import GuiStartupError, LindomaApp
        from lindoma.ui.internal_error import ErrorReporter
    except ImportError as exc:
        missing = getattr(exc, "name", None) or "GUI"
        print(f"Error: GUI component unavailable ({missing}). Run --check-deps.", file=sys.stderr)
        return 1

    import sys as _sys

    from PyQt6.QtWidgets import QApplication

    if _sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Swellzyo.Lindoma")
        except (AttributeError, OSError):
            pass

    app = QApplication(_sys.argv)
    smoke = bool(os.environ.get("LINDOMA_GUI_SMOKE"))
    # A smoke run has to fail on an error, not to wait for an answer to a message.
    if not smoke:
        _sys.excepthook = ErrorReporter().report
    try:
        window = LindomaApp(paths=paths, user_paths=user_paths)
        if not smoke and not window.confirm_first_start():
            return 0
    except GuiStartupError as exc:
        from PyQt6.QtWidgets import QMessageBox

        QMessageBox.critical(None, "Lindoma", str(exc))
        return 1
    window.show()
    if smoke:
        # release_gate.py waits for the GUI_READY marker.
        from PyQt6.QtCore import QTimer

        print(f"GUI_READY window={type(window).__name__} visible={window.isVisible()}", flush=True)
        QTimer.singleShot(1500, app.quit)
    _sys.exit(app.exec())


def launch_server(paths, host, port, user_paths=None):
    """Launch the HTTP API server."""
    from lindoma.core.server import require_loopback_bind
    from lindoma.portable import PortableAPIServer

    require_loopback_bind(host)
    server = PortableAPIServer(paths, user_paths=user_paths)
    server.start(host, port)


def desktop_main():
    """Package entry point; desktop by default, same flags as the module."""
    return main()


if __name__ == "__main__":
    raise SystemExit(main())
