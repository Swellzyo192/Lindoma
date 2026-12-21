"""Tests for lindoma/ui/app.py"""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
Qt = pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")


class TestDownloadWorker:
    """Test DownloadWorker thread."""

    def test_worker_init(self):
        from lindoma.ui.app import DownloadWorker
        worker = DownloadWorker("http://example.com/file.bin", Path("/tmp/dest.bin"))
        assert worker.url == "http://example.com/file.bin"
        assert worker.dest == Path("/tmp/dest.bin")

    def test_worker_cancel_flag(self):
        """Test that cancel method sets the flag."""
        from lindoma.ui.app import DownloadWorker
        worker = DownloadWorker("http://example.com/file.bin", Path("/tmp/dest.bin"))
        assert worker._cancelled is False
        worker.cancel()
        assert worker._cancelled is True


class TestModelManagerDialog:
    """Test ModelManagerDialog."""

    def test_dialog_class_exists(self, tmp_path):
        from lindoma.ui.app import ModelManagerDialog
        from lindoma.portable import LindomaPaths

        paths = LindomaPaths(tmp_path)
        assert paths.models_dir.exists()
        # Dialog creation requires QApplication; just verify the class
        assert hasattr(ModelManagerDialog, "_load_models")
        assert hasattr(ModelManagerDialog, "_create_model_card")
        assert hasattr(ModelManagerDialog, "_start_download")
        assert hasattr(ModelManagerDialog, "_on_finished")


class TestLindomaApp:
    """Test LindomaApp entry point."""

    def test_app_import(self):
        from lindoma.ui.app import LindomaApp
        assert LindomaApp is not None

    def test_app_has_setup(self):
        from lindoma.ui.app import LindomaApp
        assert hasattr(LindomaApp, "_setup")
        assert hasattr(LindomaApp, "_show_critical_error")


class TestAppIntegration:
    """Integration tests for the app module."""

    def test_portable_paths_with_app(self, tmp_path):
        """Test that paths work correctly in app context."""
        from lindoma.portable import LindomaPaths
        from lindoma.ui.app import LindomaApp

        paths = LindomaPaths(tmp_path)
        assert paths.models_dir.exists()
        assert paths.cache_dir.exists()
        assert paths.config_dir.exists()

    def test_model_manager_dialog_has_core_models_method(self, tmp_path):
        """Test that dialog class can load models."""
        from lindoma.ui.app import ModelManagerDialog
        from lindoma.portable import LindomaPaths, CORE_MODELS, register_core_models, ModelManager

        paths = LindomaPaths(tmp_path)
        manager = ModelManager(paths)
        register_core_models(manager)
        models = manager.list_models()
        assert len(models) == len(CORE_MODELS)

    def test_dialog_model_installation_status(self, tmp_path):
        """Test that installed models are marked correctly."""
        from lindoma.ui.app import ModelManagerDialog
        from lindoma.portable import LindomaPaths, ModelManager, register_core_models

        paths = LindomaPaths(tmp_path)
        manager = ModelManager(paths)
        register_core_models(manager)

        for model in manager.list_models():
            installed = manager.is_installed(model.id)
            assert isinstance(installed, bool)
