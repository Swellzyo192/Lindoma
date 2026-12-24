"""Tests for lindoma.portable module."""

import json
import tempfile
from pathlib import Path

import pytest

from lindoma.portable import (
    CORE_MODELS,
    DependencyChecker,
    DependencyStatus,
    LindomaPaths,
    LindomaSettings,
    ModelInfo,
    ModelManager,
    ModelType,
    register_core_models,
)

# ─── LindomaPaths ─────────────────────────────────────────────


class TestLindomaPaths:
    def test_creates_runtime_dirs_not_bundle_payload(self, tmp_path):
        root = tmp_path / "Lindoma-Portable"
        paths = LindomaPaths(app_root=root)
        for d in ("models", "cache", "config", "logs"):
            assert (root / d).is_dir()
        for d in ("vendor", "bin"):
            assert not (root / d).exists()

    def test_config_file_path(self, tmp_path):
        paths = LindomaPaths(app_root=tmp_path / "Vf")
        assert "settings.json" in paths.config_file.name

    def test_models_manifest_path(self, tmp_path):
        paths = LindomaPaths(app_root=tmp_path / "Vf")
        assert "manifest.json" in paths.models_manifest.name

    def test_portable_detection(self, tmp_path):
        paths = LindomaPaths(app_root=tmp_path / "arbitrary folder")
        assert paths.portable is True

    def test_non_portable_detection(self, tmp_path, monkeypatch):
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        paths = LindomaPaths()
        assert paths.portable is False
        assert paths.cache_dir == tmp_path / ".cache" / "lindoma"
        assert paths.config_dir == tmp_path / ".config" / "lindoma"
        assert not list(tmp_path.iterdir())


# ─── LindomaSettings ──────────────────────────────────────────


class TestLindomaSettings:
    def test_defaults(self):
        s = LindomaSettings()
        assert s.edge_tts_enabled is True
        assert s.piper_enabled is True
        assert s.kokoro_enabled is True
        assert s.obs_enabled is False
        assert s.max_queue_size == 50
        assert s.auto_play is True
        assert s.obs_host == "127.0.0.1"
        assert s.obs_port == 4455

    def test_custom_values(self):
        s = LindomaSettings(
            obs_enabled=True,
            obs_host="192.168.1.100",
            obs_port=9999,
            obs_password="secret",
            obs_scene="Stream",
            obs_browser_source="Lindoma Live",
        )
        assert s.obs_enabled is True
        assert s.obs_host == "192.168.1.100"
        assert s.obs_port == 9999
        assert s.obs_password == "secret"
        assert s.obs_scene == "Stream"

    def test_save_load_roundtrip(self, tmp_path):
        original = LindomaSettings(
            obs_enabled=True,
            obs_host="10.0.0.5",
            obs_port=8888,
            max_queue_size=100,
            default_speed=1.5,
        )
        path = tmp_path / "settings.json"
        original.save(path)
        loaded = LindomaSettings.load(path)
        assert loaded.obs_enabled == original.obs_enabled
        assert loaded.obs_host == original.obs_host
        assert loaded.obs_port == original.obs_port
        assert loaded.max_queue_size == original.max_queue_size
        assert loaded.default_speed == original.default_speed

    def test_load_missing_file_returns_defaults(self, tmp_path):
        path = tmp_path / "nonexistent.json"
        s = LindomaSettings.load(path)
        assert s.edge_tts_enabled is True

    def test_save_creates_parent_dirs(self, tmp_path):
        s = LindomaSettings()
        deep_path = tmp_path / "a" / "b" / "c" / "settings.json"
        s.save(deep_path)
        assert deep_path.exists()


# ─── ModelManager ──────────────────────────────────────────────


class TestModelManager:
    def setup_method(self):
        self.tmpdir = Path(tempfile.mkdtemp())
        self.paths = LindomaPaths(app_root=self.tmpdir)
        self.manager = ModelManager(self.paths)

    def test_register_and_get_model(self):
        model = ModelInfo(
            id="test-model",
            name="Test",
            type=ModelType.PIPER_VOICE,
            size_mb=20,
            url="https://example.com/model.onnx",
            filename="test",
        )
        self.manager.register_model(model)
        retrieved = self.manager.get_model("test-model")
        assert retrieved is not None
        assert retrieved.id == "test-model"
        assert retrieved.size_mb == 20

    def test_list_models_empty(self):
        assert self.manager.list_models() == []

    def test_list_models_after_registration(self):
        for i in range(3):
            m = ModelInfo(
                id=f"m{i}",
                name=f"Model{i}",
                type=ModelType.PIPER_VOICE,
                size_mb=10,
                url="https://x.com/x.onnx",
                filename=f"m{i}",
            )
            self.manager.register_model(m)
        assert len(self.manager.list_models()) == 3

    def test_is_installed_missing(self):
        assert self.manager.is_installed("nonexistent") is False

    def test_mark_installed(self):
        m = ModelInfo(
            id="test",
            name="Test",
            type=ModelType.KOKORO_MAIN,
            size_mb=100,
            url="https://x.com/x.onnx",
            filename="test",
        )
        self.manager.register_model(m)
        self.manager.mark_installed("test", "/some/path")
        retrieved = self.manager.get_model("test")
        assert retrieved.installed is True
        assert retrieved.install_path == "/some/path"

    def test_manifest_persists(self):
        m = ModelInfo(
            id="persist",
            name="Persist",
            type=ModelType.PIPER_VOICE,
            size_mb=10,
            url="https://x.com/x.onnx",
            filename="persist",
        )
        self.manager.register_model(m)
        # New manager reads same manifest
        m2 = ModelManager(self.paths)
        assert m2.get_model("persist") is not None

    def test_core_models_registration(self):
        register_core_models(self.manager)
        models = self.manager.list_models()
        ids = [m.id for m in models]
        for core_id in ("kokoro-main", "kokoro-voices", "piper-ru-irina", "piper-en-lessac"):
            assert core_id in ids


# ─── DependencyChecker ─────────────────────────────────────────


class TestDependencyChecker:
    def test_check_all_returns_results(self, tmp_path):
        paths = LindomaPaths(app_root=tmp_path)
        checker = DependencyChecker(paths)
        results = checker.check_all()
        assert len(results) > 0

    def test_all_results_have_name_and_status(self, tmp_path):
        paths = LindomaPaths(app_root=tmp_path)
        checker = DependencyChecker(paths)
        results = checker.check_all()
        for r in results:
            assert r.name
            assert r.status in (DependencyStatus.OK, DependencyStatus.MISSING)

    def test_init_failure_reported_not_raised(self, tmp_path, monkeypatch):
        """A package that imports but fails to initialize (e.g. sounddevice
        without a sound server on headless Linux) must be reported as
        MISSING, not crash the whole dependency check.
        """
        import builtins

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "sounddevice":
                raise RuntimeError("Error initializing PortAudio (simulated)")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)
        checker = DependencyChecker(LindomaPaths(app_root=tmp_path))
        results = checker.check_python_packages()
        sd = next(r for r in results if r.name == "sounddevice")
        assert sd.status == DependencyStatus.MISSING
        assert "failed to initialize" in sd.message

    def test_portable_paths_check(self, tmp_path):
        paths = LindomaPaths(app_root=tmp_path)
        # All dirs created by LindomaPaths
        checker = DependencyChecker(paths)
        results = checker.check_portable_paths()
        for r in results:
            assert r.status == DependencyStatus.OK

    def test_portable_paths_missing(self, tmp_path):
        # Create paths without some dirs
        root = tmp_path / "Vf"
        root.mkdir()
        (root / "vendor").mkdir()
        (root / "bin").mkdir()
        # cache/config/logs not created yet
        paths = LindomaPaths(app_root=root)
        paths.cache_dir.rmdir()
        checker = DependencyChecker(paths)
        results = checker.check_portable_paths()
        assert {r.name for r in results if r.status == DependencyStatus.MISSING} == {"cache"}


# ─── ModelInfo / ModelType ─────────────────────────────────────


class TestModelInfo:
    def test_default_not_installed(self):
        m = ModelInfo(
            id="x", name="X", type=ModelType.PIPER_VOICE, size_mb=10, url="x", filename="x"
        )
        assert m.installed is False

    def test_model_type_enum(self):
        assert ModelType.PIPER_VOICE.value == "piper_voice"
        assert ModelType.KOKORO_MAIN.value == "kokoro_main"

    def test_core_models_valid(self):
        for m in CORE_MODELS:
            assert m.id
            assert m.name
            assert m.size_mb > 0
            assert m.url
            assert m.filename


# ─── Integration ───────────────────────────────────────────────


class TestPortableIntegration:
    """Test that portable components work together."""

    def test_full_workflow(self, tmp_path):
        """Register models -> save manifest -> load manifest."""
        paths = LindomaPaths(app_root=tmp_path / "Vf")
        manager = ModelManager(paths)

        # Register core models
        register_core_models(manager)
        models = manager.list_models()
        assert len(models) == len(CORE_MODELS)

        # Save settings
        settings = LindomaSettings(obs_enabled=True)
        settings.save(paths.config_file)

        # Load settings
        loaded = LindomaSettings.load(paths.config_file)
        assert loaded.obs_enabled is True
