"""Unit tests for cli.py (argparse, main, launch functions)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import pytest
from unittest.mock import patch, MagicMock, call

Qt = pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")


class TestMain:
    """Tests for cli.main()."""

    @patch("lindoma.cli.argparse.ArgumentParser.parse_args")
    def test_version_flag_exits(self, mock_parse):
        """--version prints version and returns 0."""
        mock_parse.return_value = MagicMock(
            portable=None, check_deps=False, gui=False,
            host="127.0.0.1", port=8080, version=True,
        )
        from lindoma.cli import main
        result = main()
        assert result == 0

    @patch("lindoma.cli.argparse.ArgumentParser.parse_args")
    def test_defaults(self, mock_parse):
        """Without --headless the CLI launches the desktop."""
        mock_parse.return_value = MagicMock(
            portable=None, check_deps=False, gui=False,
            host="127.0.0.1", port=8080, version=False,
        )
        with patch("lindoma.cli.launch_gui") as mock_gui, patch("lindoma.cli.launch_server") as mock_server:
            from lindoma.cli import main
            main()
            mock_gui.assert_called_once()
            mock_server.assert_not_called()

    @patch("lindoma.cli.argparse.ArgumentParser.parse_args")
    def test_check_deps_delegates(self, mock_parse):
        mock_parse.return_value = MagicMock(
            portable=None, check_deps=True, gui=False,
            host="127.0.0.1", port=8080, version=False,
        )
        with patch("lindoma.cli.DependencyChecker") as mock_checker_cls:
            mock_checker = MagicMock()
            mock_checker_cls.return_value = mock_checker
            mock_result_ok = MagicMock(status=MagicMock(value="ok"))
            mock_result_missing = MagicMock(status=MagicMock(value="missing"), install_command="pip install x")
            mock_checker.check_all.return_value = [mock_result_ok, mock_result_missing]
            from lindoma.cli import main
            result = main()
            assert result == 1  # has missing
            mock_checker.check_all.assert_called_once()

    @patch("lindoma.cli.argparse.ArgumentParser.parse_args")
    def test_check_deps_all_ok(self, mock_parse):
        mock_parse.return_value = MagicMock(
            portable=None, check_deps=True, gui=False,
            host="127.0.0.1", port=8080, version=False,
        )
        with patch("lindoma.cli.DependencyChecker") as mock_checker_cls:
            mock_checker = MagicMock()
            mock_checker_cls.return_value = mock_checker
            mock_result = MagicMock(status=MagicMock(value="ok"))
            mock_checker.check_all.return_value = [mock_result, mock_result]
            from lindoma.cli import main
            result = main()
            assert result == 0  # all ok

    @patch("lindoma.cli.argparse.ArgumentParser.parse_args")
    def test_gui_flag(self, mock_parse):
        mock_parse.return_value = MagicMock(
            portable=None, check_deps=False, gui=True,
            host="127.0.0.1", port=8080, version=False,
        )
        with patch("lindoma.cli.launch_gui") as mock_gui:
            from lindoma.cli import main
            main()
            # paths should be passed
            assert mock_gui.call_args is not None


class TestLaunchFunctions:
    """Tests for launch_gui and launch_server helpers."""

    @patch("lindoma.ui.app.LindomaApp")
    @patch("PyQt6.QtWidgets.QApplication")
    @patch("lindoma.cli.sys.exit")
    def test_launch_gui(self, mock_exit, mock_qapp, mock_app_cls):
        from lindoma.cli import launch_gui
        paths = MagicMock()
        mock_app_cls.return_value = MagicMock()
        launch_gui(paths)
        mock_qapp.assert_called_once()
        mock_app_cls.assert_called_once_with(paths=paths, user_paths=None)
        mock_app_cls.return_value.show.assert_called_once()
        mock_qapp.return_value.exec.assert_called_once()

    @patch("lindoma.portable.PortableAPIServer")
    def test_launch_server(self, mock_server_cls):
        from lindoma.cli import launch_server
        paths = MagicMock()
        server = MagicMock()
        mock_server_cls.return_value = server
        launch_server(paths, "127.0.0.1", 9090)
        server.start.assert_called_once_with("127.0.0.1", 9090)

    def test_portable_server_start_passes_no_cache_dir(self, tmp_path):
        """Regression: PortableAPIServer.start must not pass cache_dir to APIServer.

        APIServer.__init__ has no cache_dir parameter; VoiceRegistry already
        receives the cache dir. Passing cache_dir=... raised TypeError and broke
        the portable server launch (found during the v0.2.0 launch check).
        """
        from lindoma.portable import PortableAPIServer, LindomaPaths
        paths = LindomaPaths(tmp_path)
        with patch("lindoma.core.server.APIServer") as mock_api, \
             patch("lindoma.voices.registry.VoiceRegistry"), \
             patch("uvicorn.Config"), \
             patch("uvicorn.Server") as mock_srv:
            PortableAPIServer(paths).start("127.0.0.1", 8123)
        mock_api.assert_called_once()
        _args, kwargs = mock_api.call_args
        assert "cache_dir" not in kwargs, "APIServer must not receive cache_dir"
        mock_srv.return_value.run.assert_called_once()


class TestPortabilityDetection:
    """Tests for portable mode detection logic in main()."""

    @patch("lindoma.cli.argparse.ArgumentParser.parse_args")
    def test_portable_auto_detects_vendor(self, mock_parse, tmp_path):
        mock_parse.return_value = MagicMock(
            portable="auto", check_deps=False, gui=False,
            host="127.0.0.1", port=8080, version=False,
        )
        # Create fake vendor dir next to the module
        vendor_dir = tmp_path / "vendor"
        vendor_dir.mkdir()
        app_root = tmp_path

        with patch("lindoma.cli.Path") as mock_Path_cls:
            # Fake __file__ path
            fake_cli_py = MagicMock(spec=Path)
            fake_cli_py.resolve.return_value = fake_cli_py
            # parent.parent.parent = tmp_path
            parent_chain = tmp_path
            fake_cli_py.parent = MagicMock()
            fake_cli_py.parent.parent = MagicMock()
            fake_cli_py.parent.parent.parent = parent_chain
            # (parent_chain / "vendor").is_dir() = True
            vendor_path = MagicMock()
            vendor_path.is_dir.return_value = True
            fake_cli_py.__truediv__ = lambda self, other: vendor_path if other == "vendor" else vendor_path

            mock_Path_cls.return_value = fake_cli_py

            with patch("lindoma.cli.LindomaPaths") as mock_paths:
                with patch("lindoma.cli.launch_gui"):
                    from lindoma.cli import main
                    main()
                    mock_paths.assert_called_once_with(app_root=tmp_path)


class TestLaunchGuiImportError:
    """Test graceful PyQt6 import error in launch_gui."""

    def test_pyqt6_missing_prints_error(self):
        import sys as _sys
        import importlib
        import io

        # Remove cached lindoma modules so re-import triggers fresh PyQt6 lookup
        saved_app = _sys.modules.pop("lindoma.ui.app", None)
        saved_main = _sys.modules.pop("lindoma.cli.main", None)
        saved_launch_gui = _sys.modules.pop("lindoma.cli.launch_gui", None)
        saved_portable = _sys.modules.pop("lindoma.portable", None)
        # Also remove submodules that might be cached
        for key in list(_sys.modules.keys()):
            if key.startswith("lindoma.ui."):
                _sys.modules.pop(key, None)

        captured = io.StringIO()

        # patch.dict with None blocks the import of PyQt6.QtWidgets
        with patch.dict(_sys.modules, {"PyQt6.QtWidgets": None}):
            with patch("lindoma.cli.sys.stderr", new_callable=lambda: MagicMock(write=lambda msg: captured.write(msg))):
                import lindoma.cli
                importlib.reload(lindoma.cli)
                launch_gui = lindoma.cli.launch_gui
                launch_gui(MagicMock())

        if saved_app: _sys.modules["lindoma.ui.app"] = saved_app
        if saved_main: _sys.modules["lindoma.cli.main"] = saved_main
        if saved_launch_gui: _sys.modules["lindoma.cli.launch_gui"] = saved_launch_gui
        if saved_portable: _sys.modules["lindoma.portable"] = saved_portable

        assert "GUI component unavailable" in captured.getvalue() and "--check-deps" in captured.getvalue()
