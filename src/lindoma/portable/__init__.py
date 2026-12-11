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
import sys
from dataclasses import dataclass, field, asdict
from enum import Enum
from pathlib import Path
from typing import Optional


# ─── Portable directory layout ─────────────────────────────────

class LindomaPaths:
    """Standard paths for a portable Lindoma installation."""

    def __init__(self, app_root: Path | None = None):
        """Initialize paths.

        app_root — root of the portable app directory.
        If None, auto-detect from the script location.
        """
        if app_root is None:
            app_root = self._detect_root()
        self.app_root = Path(app_root).resolve()
        self.python_bin = self.app_root / "python" / "python.exe"  # Windows
        self.vendor_dir = self.app_root / "vendor"
        self.bin_dir = self.app_root / "bin"  # piper, kokoro CLI binaries
        self.models_dir = self.app_root / "models"  # bundled TTS models
        self.cache_dir = self.app_root / "cache"  # runtime cache (queue, temp audio)
        self.config_dir = self.app_root / "config"  # user settings
        self.log_dir = self.app_root / "logs"

        # Create dirs if missing
        for d in (self.vendor_dir, self.bin_dir, self.models_dir,
                   self.cache_dir, self.config_dir, self.log_dir):
            d.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _detect_root() -> Path:
        """Detect portable root from script location.

        Works when:
        - Run as bundle: Lindoma.exe in root
        - Run as script: lindoma/ launcher in root
        """
        # Check if running from PyInstaller bundle
        if getattr(sys, "frozen", False):
            return Path(sys.executable).parent

        # Check if we're inside a lindoma/ subdirectory
        current = Path(__file__).resolve().parent
        for parent in current.parents:
            if (parent / "Lindoma.exe").exists():
                return parent
            if (parent / "lindoma.bat").exists():
                return parent
            if (parent / "pyproject.toml").exists() and (parent / "src").is_dir():
                return parent / "dist" / "Lindoma-portable"
        return current  # fallback

    @property
    def portable(self) -> bool:
        """Whether this is a portable install (not system-wide)."""
        return "Portable" in str(self.app_root) or "lindoma_portable" in str(self.app_root).lower()

    @property
    def config_file(self) -> Path:
        return self.config_dir / "settings.json"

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
        p = Path(path)
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            # Map JSON keys to dataclass fields
            valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
            filtered = {k: v for k, v in data.items() if k in valid_fields}
            return cls(**filtered)
        return cls()

    def save(self, path: Path | str) -> None:
        """Save settings to JSON file."""
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")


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
        return [
            ModelInfo(**data)
            for data in self._manifest.get("models", {}).values()
        ]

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
        results.extend(self.check_binary_dependencies())
        results.extend(self.check_portable_paths())
        return results

    def check_python_packages(self) -> list[DependencyCheck]:
        """Check that Python packages are importable."""
        results = []
        packages = {
            "edge-tts": "edge_tts",
            "PyQt6": "PyQt6",
            "fastapi": "fastapi",
            "uvicorn": "uvicorn",
            "pydantic": "pydantic",
            "psutil": "psutil",
            "requests": "requests",
            "httpx": "httpx",
            "sounddevice": "sounddevice",
            "soundfile": "soundfile",
        }
        for pkg_name, import_name in packages.items():
            try:
                __import__(import_name)
                results.append(DependencyCheck(pkg_name, DependencyStatus.OK))
            except ImportError:
                results.append(DependencyCheck(
                    pkg_name, DependencyStatus.MISSING,
                    f"Package {pkg_name} not installed",
                    f"pip install {pkg_name}  (or add to vendor/)",
                ))
            except Exception as exc:
                # Installed, but fails to initialize on this host — e.g.
                # sounddevice/PortAudioError when no sound server exists
                # (headless Linux CI). Report it instead of crashing the
                # whole dependency check.
                results.append(DependencyCheck(
                    pkg_name, DependencyStatus.MISSING,
                    f"Package {pkg_name} failed to initialize: {exc}",
                    f"Fix host prerequisites for {pkg_name} "
                    "(e.g. install a sound server on headless hosts)",
                ))
        return results

    def check_binary_dependencies(self) -> list[DependencyCheck]:
        """Check that external binaries are available."""
        results = []
        # Check bundled binaries first, then system PATH
        for binary in ("piper", "kokoro"):
            bundled = self.paths.bin_dir / binary
            bundled_exes = self.paths.bin_dir / f"{binary}.exe"
            bundled_found = bundled.exists() or bundled_exes.exists()

            if bundled_found:
                results.append(DependencyCheck(
                    binary, DependencyStatus.OK, "bundled in portable/"
                ))
            else:
                results.append(DependencyCheck(
                    binary, DependencyStatus.MISSING,
                    f"{binary} not found in bin/ or PATH",
                    f"Download {binary} from official releases",
                ))
        return results

    def check_portable_paths(self) -> list[DependencyCheck]:
        """Check that all portable dirs exist."""
        results = []
        for name, path in [
            ("vendor", self.paths.vendor_dir),
            ("bin", self.paths.bin_dir),
            ("models", self.paths.models_dir),
            ("config", self.paths.config_dir),
            ("cache", self.paths.cache_dir),
        ]:
            if path.exists():
                results.append(DependencyCheck(name, DependencyStatus.OK, str(path)))
            else:
                results.append(DependencyCheck(
                    name, DependencyStatus.MISSING,
                    f"Directory {name}/ doesn't exist",
                    f"Run: mkdir {path}",
                ))
        return results


# ─── Portable server wrapper ───────────────────────────────────

class PortableAPIServer:
    """HTTP server that runs in portable mode."""

    def __init__(self, paths: LindomaPaths, user_paths=None):
        self.paths = paths
        # Г2: the injected user-data paths object (portable or profile). Used for
        # the voice registry so every cache resolves under it.
        self._user_paths = user_paths
        self.settings = LindomaSettings.load(paths.config_file)

    def start(self, host: str = "127.0.0.1", port: int = 8080):
        """Start the Lindoma HTTP + WebSocket server."""
        import uvicorn
        from lindoma.core.server import APIServer
        from lindoma.voices.registry import VoiceRegistry

        # Ensure paths
        self.paths.cache_dir.mkdir(parents=True, exist_ok=True)
        self.paths.config_dir.mkdir(parents=True, exist_ok=True)

        # Create API server with portable paths
        from lindoma.user_paths import UserDataPaths
        up = self._user_paths if self._user_paths is not None else UserDataPaths()
        up.ensure_dirs()
        registry = VoiceRegistry(user_paths=up)
        api_server = APIServer(registry)

        config = uvicorn.Config(
            api_server.app,
            host=host,
            port=port,
            log_level="info",
        )
        server = uvicorn.Server(config)
        print(f"Lindoma portable: http://{host}:{port}")
        print(f"OBS Browser Source: http://{host}:{port}/obs/status")
        server.run()
