"""Lindoma CLI — portable-aware launcher."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from lindoma.portable import LindomaPaths, LindomaSettings, DependencyChecker
from lindoma.user_paths import UserDataPaths, apply_user_paths


def main():
    parser = argparse.ArgumentParser(description="Lindoma — Text-to-Speech queue")
    parser.add_argument("--portable", type=str, nargs="?", const="auto",
                        help="Run in portable mode. Optional path to app root.")
    parser.add_argument("--check-deps", action="store_true",
                        help="Check dependencies and exit.")
    parser.add_argument("--host", default="127.0.0.1",
                        help="API server host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8080,
                        help="API server port (default: 8080)")
    parser.add_argument("--gui", action="store_true",
                        help="Launch PyQt GUI instead of API server")
    parser.add_argument("--version", action="store_true",
                        help="Show version")
    args = parser.parse_args()

    if args.version:
        from lindoma import __version__
        print(f"Lindoma {__version__}")
        return 0

    # Detect portable mode
    app_root = None
    if args.portable == "auto":
        # Auto-detect: check if vendor/ exists next to us
        here = Path(__file__).resolve().parent.parent.parent
        if (here / "vendor").is_dir() or (here / "Lindoma.exe").exists():
            app_root = here
    elif args.portable and args.portable != "auto":
        app_root = Path(args.portable)

    paths = LindomaPaths(app_root=app_root) if app_root else LindomaPaths()

    # G2: create the user-data paths object ONCE and inject it everywhere, so a
    # single --portable flag relocates the whole application (settings, cache,
    # models, previews, logs) — not just the bundle.
    user_paths = (
        UserDataPaths(root=app_root, portable=True) if app_root else UserDataPaths()
    )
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

    if args.gui:
        launch_gui(paths, user_paths)
    else:
        launch_server(paths, args.host, args.port, user_paths)


def launch_gui(paths, user_paths=None):
    """Launch the PyQt6 GUI."""
    try:
        from lindoma.ui.app import LindomaApp
    except ImportError:
        print("Error: PyQt6 not found. Install with: pip install PyQt6", file=sys.stderr)
        return

    from PyQt6.QtWidgets import QApplication
    import sys as _sys

    app = QApplication(_sys.argv)
    window = LindomaApp(paths=paths, user_paths=user_paths)
    window.show()
    if os.environ.get("LINDOMA_GUI_SMOKE"):
        # Смоук-хук гейта: маркер + авто-выход, по умолчанию no-op.
        from PyQt6.QtCore import QTimer
        print(f"GUI_READY window={type(window).__name__} visible={window.isVisible()}", flush=True)
        QTimer.singleShot(1500, app.quit)
    _sys.exit(app.exec())


def launch_server(paths, host, port, user_paths=None):
    """Launch the HTTP API server."""
    from lindoma.portable import PortableAPIServer
    server = PortableAPIServer(paths, user_paths=user_paths)
    server.start(host, port)


if __name__ == "__main__":
    main()
