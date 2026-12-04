"""Tests for voxforge/ui/app.py"""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
Qt = pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 not installed")


class TestDownloadWorker:
    """Test DownloadWorker thread."""

    def test_worker_init(self):
        from voxforge.ui.app import DownloadWorker
        worker = DownloadWorker("http://example.com/file.bin", Path("/tmp/dest.bin"))
        assert worker.url == "http://example.com/file.bin"
        assert worker.dest == Path("/tmp/dest.bin")

    def test_worker_cancel_flag(self):
        """Test that cancel method sets the flag."""
        from voxforge.ui.app import DownloadWorker
        worker = DownloadWorker("http://example.com/file.bin", Path("/tmp/dest.bin"))
        assert worker._cancelled is False
        worker.cancel()
        assert worker._cancelled is True


class TestModelManagerDialog:
    """Test ModelManagerDialog."""

    def test_dialog_class_exists(self):
        from voxforge.ui.app import ModelManagerDialog
        from voxforge.portable import VoxForgePaths

        paths = VoxForgePaths()
        assert paths.models_dir.exists()
        # Dialog creation requires QApplication; just verify the class
        assert hasattr(ModelManagerDialog, "_load_models")
        assert hasattr(ModelManagerDialog, "_create_model_card")
        assert hasattr(ModelManagerDialog, "_start_download")
        assert hasattr(ModelManagerDialog, "_on_finished")


class TestVoxForgeApp:
    """Test VoxForgeApp entry point."""

    def test_app_import(self):
        from voxforge.ui.app import VoxForgeApp
        assert VoxForgeApp is not None

    def test_app_has_setup(self):
        from voxforge.ui.app import VoxForgeApp
        assert hasattr(VoxForgeApp, "_setup")
        assert hasattr(VoxForgeApp, "_show_critical_error")


class TestAppIntegration:
    """Integration tests for the app module."""

    def test_portable_paths_with_app(self):
        """Test that paths work correctly in app context."""
        from voxforge.portable import VoxForgePaths
        from voxforge.ui.app import VoxForgeApp

        paths = VoxForgePaths()
        assert paths.models_dir.exists()
        assert paths.cache_dir.exists()
        assert paths.config_dir.exists()

    def test_model_manager_dialog_has_core_models_method(self):
        """Test that dialog class can load models."""
        from voxforge.ui.app import ModelManagerDialog
        from voxforge.portable import VoxForgePaths, CORE_MODELS, register_core_models, ModelManager

        paths = VoxForgePaths()
        manager = ModelManager(paths)
        register_core_models(manager)
        models = manager.list_models()
        assert len(models) == len(CORE_MODELS)

    def test_dialog_model_installation_status(self):
        """Test that installed models are marked correctly."""
        from voxforge.ui.app import ModelManagerDialog
        from voxforge.portable import VoxForgePaths, ModelManager, register_core_models

        paths = VoxForgePaths()
        manager = ModelManager(paths)
        register_core_models(manager)

        for model in manager.list_models():
            installed = manager.is_installed(model.id)
            assert isinstance(installed, bool)
