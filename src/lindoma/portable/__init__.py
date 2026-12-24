"""Lindoma portable launcher and bootstrap.

Provides:
- Portable directory structure (app runs from any folder, no system install)
- Self-contained Python environment (embeds Python or uses vendor/ pip packages)
- Built-in model downloader for Piper/Kokoro
- Auto-detection of bundled vs system dependencies
- One-click launcher (Lindoma.exe or lindoma.bat)
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, asdict
from enum import Enum
from pathlib import Path
from typing import Optional

from lindoma.user_paths import UserDataPaths


# ─── Portable directory layout ─────────────────────────────────


class LindomaPaths:
    """Resolve bundle paths and editable user data without writing into a wheel."""

    def __init__(self, app_root: Path | None = None, *, user_paths: UserDataPaths | None = None):
        if app_root is not None:
            app_root = Path(app_root).resolve()
        if user_paths is None:
            user_paths = UserDataPaths(app_root, portable=app_root is not None)
        self.user_paths = user_paths
        self.app_root = app_root if app_root is not None else user_paths.root
        self.python_bin = self.app_root / "python" / "python.exe"  # Windows
        self.vendor_dir = self.app_root / "vendor"
        self.bin_dir = self.app_root / "bin"  # piper, kokoro CLI binaries
        self.models_dir = (self.app_root if self.portable else user_paths.cache_dir) / "models"
        self.cache_dir = user_paths.cache_dir
        self.config_dir = user_paths.config_dir
        self.log_dir = user_paths.log_dir

        if self.portable:
            self.user_paths.ensure_dirs()
            self.models_dir.mkdir(parents=True, exist_ok=True)

    @property
    def portable(self) -> bool:
        """Whether this is a portable install (not system-wide)."""
        return self.user_paths.portable

    @property
    def config_file(self) -> Path:
        return self.user_paths.settings_file

    @property
    def models_manifest(self) -> Path:
        return self.models_dir / "manifest.json"


# ─── Settings ──────────────────────────────────────────────────


@dataclass
class LindomaSettings:
    """Portable app settings stored as JSON."""

    # TTS engines
    edge_tts_enabled: bool = True
    piper_enabled: bool = True
    kokoro_enabled: bool = True
    elevenlabs_enabled: bool = False
    azure_enabled: bool = False

    # Paths
    models_dir: str = "models"
    cache_dir: str = "cache"

    # Audio
    output_device: str = ""  # empty = default
    default_volume: float = 1.0
    default_speed: float = 1.0

    # OBS integration
    obs_enabled: bool = False
    obs_host: str = "127.0.0.1"
    obs_port: int = 4455
    obs_password: str = ""
    obs_browser_source: str = "Lindoma Queue"
    obs_scene: str = "Default"

    # Queue
    max_queue_size: int = 50
    auto_play: bool = True
    pause_on_speak: bool = False

    @classmethod
    def load(cls, path: Path | str) -> LindomaSettings:
        """Load settings from JSON file."""
        from lindoma.core.settings_store import read_settings

        data = read_settings(path)
        fields = cls.__dataclass_fields__
        return cls(**{key: value for key, value in data.items() if key in fields})

    def save(self, path: Path | str) -> None:
        """Save known fields without overwriting other settings."""
        from lindoma.core.settings_store import update_settings

        update_settings(path, lambda data: data.update(asdict(self)))


# ─── Model manager ─────────────────────────────────────────────


class ModelType(Enum):
    PIPER_VOICE = "piper_voice"
    PIPER_MODEL = "piper_model"
    KOKORO_MAIN = "kokoro_main"
    KOKORO_VOICES = "kokoro_voices"


@dataclass
class ModelInfo:
    """Metadata about a downloadable model."""

    id: str
    name: str
    type: ModelType
    size_mb: float
    url: str
    filename: str
    installed: bool = False
    install_path: Optional[str] = None


class ModelManager:
    """Download and manage TTS models for portable install."""

    def __init__(self, paths: LindomaPaths):
        self.paths = paths
        self._manifest = self._load_manifest()

    def _load_manifest(self) -> dict:
        if self.paths.models_manifest.exists():
            return json.loads(self.paths.models_manifest.read_text(encoding="utf-8"))
        return {"models": {}, "last_check": None}

    def _save_manifest(self):
        self.paths.models_manifest.parent.mkdir(parents=True, exist_ok=True)
        self.paths.models_manifest.write_text(
            json.dumps(self._manifest, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def register_model(self, model: ModelInfo):
        """Register a model in the manifest."""
        self._manifest["models"][model.id] = {
            "id": model.id,
            "name": model.name,
            "type": model.type.value,
            "size_mb": model.size_mb,
            "url": model.url,
            "filename": model.filename,
            "installed": model.installed,
            "install_path": model.install_path or "",
        }
        self._save_manifest()

    def get_model(self, model_id: str) -> Optional[ModelInfo]:
        """Get model info by ID."""
        data = self._manifest.get("models", {}).get(model_id)
        if not data:
            return None
        return ModelInfo(
            id=data["id"],
            name=data["name"],
            type=ModelType(data["type"]),
            size_mb=data["size_mb"],
            url=data["url"],
            filename=data["filename"],
            installed=data.get("installed", False),
            install_path=data.get("install_path"),
        )

    def list_models(self) -> list[ModelInfo]:
        """List all registered models."""
        return [ModelInfo(**data) for data in self._manifest.get("models", {}).values()]

    def is_installed(self, model_id: str) -> bool:
        """Check if a model is installed."""
        model = self.get_model(model_id)
        if not model:
            return False
        if model.type == ModelType.PIPER_VOICE:
            return (self.paths.models_dir / f"{model.filename}.onnx").exists()
        if model.type == ModelType.PIPER_MODEL:
            return (self.paths.models_dir / f"{model.filename}.onnx").exists()
        if model.type == ModelType.KOKORO_MAIN:
            return (self.paths.models_dir / "kokoro-v1.0.onnx").exists()
        if model.type == ModelType.KOKORO_VOICES:
            return (self.paths.models_dir / "voices-v1.0.bin").exists()
        return False

    def mark_installed(self, model_id: str, install_path: str = ""):
        """Mark a model as installed."""
        data = self._manifest["models"].get(model_id, {})
        data["installed"] = True
        data["install_path"] = install_path
        self._save_manifest()


# ─── Predefined portable models ────────────────────────────────

# Core models that come with the portable package
CORE_MODELS = [
    # Kokoro (required for local TTS)
    ModelInfo(
        id="kokoro-main",
        name="Kokoro-82M (main model)",
        type=ModelType.KOKORO_MAIN,
        size_mb=380,
        url="https://huggingface.co/hexgrad/Kokoro-82M/resolve/main/kokoro-v1.0.onnx",
        filename="kokoro-v1.0",
    ),
    ModelInfo(
        id="kokoro-voices",
        name="Kokoro voices.bin",
        type=ModelType.KOKORO_VOICES,
        size_mb=15,
        url="https://huggingface.co/hexgrad/Kokoro-82M/resolve/main/voices-v1.0.bin",
        filename="voices-v1.0",
    ),
    # Popular Piper voices
    ModelInfo(
        id="piper-ru-irina",
        name="Piper: Irina (Russian female)",
        type=ModelType.PIPER_VOICE,
        size_mb=20,
        url="https://huggingface.co/rhasspy/piper-ru/resolve/main/ru_RU-irina_medium.onnx",
        filename="ru_RU-irina_medium",
    ),
    ModelInfo(
        id="piper-en-lessac",
        name="Piper: Lessac (English male)",
        type=ModelType.PIPER_VOICE,
        size_mb=28,
        url="https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US-lessac/medium/en_US-lessac_medium.onnx",
        filename="en_US-lessac_medium",
    ),
]


def register_core_models(manager: ModelManager):
    """Register all core models in the manifest."""
    for model in CORE_MODELS:
        model.installed = manager.is_installed(model.id)
        manager.register_model(model)


# ─── Dependency checker ────────────────────────────────────────


class DependencyStatus(Enum):
    OK = "ok"
    MISSING = "missing"
    OUTDATED = "outdated"


@dataclass
class DependencyCheck:
    name: str
    status: DependencyStatus
    message: str = ""
    install_command: str = ""


class DependencyChecker:
    """Check that all required dependencies are available."""

    def __init__(self, paths: LindomaPaths):
        self.paths = paths

    def check_all(self) -> list[DependencyCheck]:
        results = []
        results.extend(self.check_python_packages())
        results.extend(self.check_portable_paths())
        return results

    def check_python_packages(
        self, *, only: tuple[str, ...] | None = None
    ) -> list[DependencyCheck]:
        """Check that Python packages are importable."""
        results = []
        packages = {
            "edge-tts": "edge_tts",
            "piper-tts": "piper_tts.voice",
            "kokoro-onnx": "kokoro_onnx",
            "twitchio": "twitchio",
            "pytchat": "pytchat",
            "PyQt6": "PyQt6.QtWidgets",
            "fastapi": "fastapi",
            "uvicorn": "uvicorn",
            "pydantic": "pydantic",
            "pydantic-settings": "pydantic_settings",
            "jsonschema": "jsonschema",
            "pyyaml": "yaml",
            "psutil": "psutil",
            "requests": "requests",
            "httpx": "httpx",
            "sounddevice": "sounddevice",
            "soundfile": "soundfile",
        }
        for pkg_name, import_name in packages.items():
            if only is not None and pkg_name not in only:
                continue
            try:
                __import__(import_name)
                results.append(DependencyCheck(pkg_name, DependencyStatus.OK))
            except ModuleNotFoundError as exc:
                # A missing transitive dependency is not the same as a
                # missing top-level distribution.
                package_missing = exc.name in (import_name, import_name.partition(".")[0])
                results.append(
                    DependencyCheck(
                        pkg_name,
                        DependencyStatus.MISSING,
                        (
                            f"Package {pkg_name} not installed"
                            if package_missing
                            else f"Package {pkg_name} cannot import dependency {exc.name}"
                        ),
                        f"Reinstall {pkg_name} and its dependencies",
                    )
                )
            except Exception as exc:
                # Installed, but fails to initialize on this host — e.g.
                # sounddevice/PortAudioError when no sound server exists
                # (headless Linux CI). Report it instead of crashing the
                # whole dependency check.
                results.append(
                    DependencyCheck(
                        pkg_name,
                        DependencyStatus.MISSING,
                        f"Package {pkg_name} failed to initialize: {exc}",
                        f"Fix host prerequisites for {pkg_name} "
                        "(e.g. install a sound server on headless hosts)",
                    )
                )
        return results

    def check_portable_paths(self) -> list[DependencyCheck]:
        """Only runtime directories are required; the engines use Python APIs."""
        if not self.paths.portable:
            return []
        results = []
        for name, path in [
            ("config", self.paths.config_dir),
            ("cache", self.paths.cache_dir),
            ("logs", self.paths.log_dir),
        ]:
            if path.is_dir():
                results.append(DependencyCheck(name, DependencyStatus.OK, str(path)))
            else:
                results.append(
                    DependencyCheck(
                        name,
                        DependencyStatus.MISSING,
                        f"Directory {name}/ doesn't exist",
                        f"Run: mkdir {path}",
                    )
                )
        return results


# ─── Portable server wrapper ───────────────────────────────────


class PortableAPIServer:
    """HTTP server that runs in portable mode."""

    def __init__(self, paths: LindomaPaths, user_paths=None):
        self.paths = paths
        # G2: the injected user-data paths object (portable or profile). Used for
        # the voice registry so every cache resolves under it.
        self._user_paths = user_paths if user_paths is not None else paths.user_paths
        self.settings = LindomaSettings.load(paths.config_file)

    def start(self, host: str = "127.0.0.1", port: int = 8080):
        """Start the experimental loopback-only HTTP server."""
        import uvicorn
        from lindoma.core.server import APIServer, local_uvicorn_config, require_loopback_bind
        from lindoma.voices.registry import VoiceRegistry

        require_loopback_bind(host)

        # Create API server with portable paths
        up = self._user_paths
        up.ensure_dirs()
        registry = VoiceRegistry(user_paths=up)
        api_server = APIServer(registry)

        config = local_uvicorn_config(api_server.app, host, port)
        server = uvicorn.Server(config)
        authority = f"[{host}]" if ":" in host else host
        print(f"Lindoma experimental local API: http://{authority}:{port}")
        print(f"OBS Browser Source: http://{authority}:{port}/obs/status")
        server.run()
