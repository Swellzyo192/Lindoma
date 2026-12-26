"""Lindoma CLI — portable-aware launcher."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

_BOOT_STARTED = time.monotonic()

from lindoma.portable import DependencyChecker, LindomaPaths
from lindoma.user_paths import UserDataPaths, apply_user_paths


def main(argv: list[str] | None = None, *, default_gui: bool = True) -> int | None:
    parser = argparse.ArgumentParser(description="Lindoma — Text-to-Speech queue")
    parser.add_argument("--portable", type=str, nargs="?", const="auto",
                        help="Run in portable mode. Optional path to app root.")
    parser.add_argument("--check-deps", action="store_true",
                        help="Check dependencies and exit.")
    parser.add_argument("--host", default="127.0.0.1",
                        choices=("127.0.0.1", "::1"), help="Loopback bind for --headless")
    parser.add_argument("--port", type=int, default=8080,
                        help="API server port (default: 8080)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--gui", action="store_true", help="Launch the desktop GUI")
    mode.add_argument("--headless", action="store_true", help="Launch the experimental local API")
    parser.add_argument("--version", action="store_true",
                        help="Show version")
    parser.add_argument("--build-id", action="store_true",
                        help="Show the active Portable build ID")
    args = parser.parse_args() if argv is None else parser.parse_args(argv)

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

    # G2: create the user-data paths object ONCE and inject it everywhere, so a
    # single --portable flag relocates the whole application (settings, cache,
    # models, previews, logs) — not just the bundle.
    paths = LindomaPaths(app_root=app_root)
    user_paths = paths.user_paths
    apply_user_paths(user_paths)

    if (paths.portable and app_root is not None
            and (Path(app_root) / "python" / "python314._pth").is_file()
            and (Path(app_root) / "BUILD_INFO.json").is_file()):
        # Never pass off a different installed copy as the selected Portable.
        # Source takes precedence in the bundle's embedded Python path file.
        expected = (Path(app_root) / "src" / "lindoma" / "cli.py").resolve()
        if Path(__file__).resolve() != expected:
            print("Error: the active Lindoma source is not from this portable folder.", file=sys.stderr)
            return 2

    if getattr(args, "build_id", False) is True:
        from lindoma.core.build_identity import portable_build_id
        result = portable_build_id(user_paths)
        if not result:
            print("Portable build ID unavailable.", file=sys.stderr)
            return 1
        print(result)
        return 0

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


def launch_gui(paths: LindomaPaths, user_paths: UserDataPaths | None = None) -> int:
    """Launch the PyQt6 GUI."""
    timings: list[tuple[str, float]] = []
    previous = _BOOT_STARTED
    def mark(stage: str) -> None:
        nonlocal previous
        now = time.monotonic()
        timings.append((stage, round((now - previous) * 1000, 2)))
        previous = now
    mark("profile_ready")
    try:
        from lindoma.ui.app import GuiStartupError, LindomaApp
    except ImportError as exc:
        missing = getattr(exc, "name", None) or "GUI"
        print(f"Error: GUI component unavailable ({missing}). Run --check-deps.",
              file=sys.stderr)
        return 1

    from PyQt6.QtWidgets import QApplication
    import sys as _sys
    mark("gui_import")

    if _sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Swellzyo.Lindoma")
        except (AttributeError, OSError):
            pass

    app = QApplication(_sys.argv)
    mark("qt_application")
    try:
        window = LindomaApp(paths=paths, user_paths=user_paths)
    except GuiStartupError as exc:
        if os.environ.get("LINDOMA_GUI_SMOKE") == "1":
            return 1
        from PyQt6.QtWidgets import QMessageBox
        QMessageBox.critical(None, "Lindoma", str(exc))
        return 1
    mark("window_construct")
    window.show()
    mark("window_show")
    from PyQt6.QtCore import QTimer
    def first_event_loop() -> None:
        mark("event_loop")
        # No diagnostic disk writes on the GUI thread. Fixed stage names and
        # durations only; this deliberately excludes NSIS/Windows startup time.
        from threading import Thread
        from lindoma.core.logger import get_logger
        snapshot = tuple(timings)
        def record() -> None:
            log = get_logger("startup")
            for stage, ms in snapshot:
                log.log("startup_stage", stage=stage, duration_ms=ms)
        Thread(target=record, name="lindoma-startup-log", daemon=True).start()
    QTimer.singleShot(0, first_event_loop)
    if os.environ.get("LINDOMA_GUI_SMOKE") == "1":
        # Gate smoke-hook: no-op in ordinary launches. pythonw.exe has no
        # reliable stdout; the EXE test uses one exclusive local marker.
        def smoke_ready() -> None:
            if os.environ.get("LINDOMA_EXE_SMOKE") == "1":
                import json
                from lindoma import __version__
                from lindoma.core.build_identity import portable_build_id
                build_id = portable_build_id(user_paths)
                if not paths.portable or not build_id or not window.isVisible():
                    app.exit(1)
                    return
                try:
                    with (paths.app_root / "lindoma-exe-smoke.json").open("x", encoding="utf-8") as marker:
                        json.dump({"version": __version__, "build_id": build_id,
                                   "window": type(window).__name__, "visible": True,
                                   "event_loop": True}, marker)
                except OSError:
                    app.exit(1)
                    return
            elif _sys.stdout is not None:
                print(f"GUI_READY window={type(window).__name__} visible={window.isVisible()}", flush=True)
            QTimer.singleShot(1500, app.quit)
        QTimer.singleShot(0, smoke_ready)
    _sys.exit(app.exec())


def launch_server(paths: LindomaPaths, host: str, port: int,
                  user_paths: UserDataPaths | None = None) -> None:
    """Launch the HTTP API server."""
    from lindoma.core.server import require_loopback_bind
    from lindoma.portable import PortableAPIServer
    require_loopback_bind(host)
    server = PortableAPIServer(paths, user_paths=user_paths)
    server.start(host, port)


def desktop_main() -> int | None:
    """Package entry point; desktop by default, same flags as the module."""
    return main()


if __name__ == "__main__":
    raise SystemExit(main())
