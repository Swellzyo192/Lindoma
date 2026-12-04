#!/usr/bin/env python3
"""Build a portable VoxForge distribution.

Creates a self-contained folder that:
- Bundles Python (embeddable)
- Bundles all pip packages (vendor/)
- Bundles piper/kokoro CLI binaries (bin/)
- Ships a manifest.json of downloadable models
- Creates VoxForge.exe (PyInstaller) or voxforge.bat (no-build)

Usage:
    python build_portable.py              # full build (PyInstaller)
    python build_portable.py --no-exe     # folder-only portable (no PyInstaller)
    python build_portable.py --core-only  # core bundle, no models (~150MB)
    python build_portable.py --with-models  # core + Kokoro model (~530MB)
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path


# ─── Configuration ─────────────────────────────────────────────

ROOT = Path(__file__).resolve().parent
BUILD_DIR = ROOT / "dist" / "VoxForge-Portable"
VENDOR_DIR = BUILD_DIR / "vendor"
BIN_DIR = BUILD_DIR / "bin"
MODELS_DIR = BUILD_DIR / "models"
CACHE_DIR = BUILD_DIR / "cache"
CONFIG_DIR = BUILD_DIR / "config"
LOGS_DIR = BUILD_DIR / "logs"

# Required pip packages for portable build
REQUIRED_PACKAGES = [
    "edge-tts>=1.0",
    "PyQt6>=6.6",
    "pydantic>=2.0",
    "fastapi>=0.115",
    "uvicorn>=0.30",
    "httpx>=0.27",
    "requests>=2.31",
    "sounddevice>=0.5",
    "soundfile>=0.13",
    "psutil>=6.0",
    "pyyaml>=6.0",
    "websockets>=12.0",
    "obs-websocket-py>=0.3",
]

# Optional packages (bundled if --full)
OPTIONAL_PACKAGES = [
    "piper-tts>=1.2",
    "kokoro-onnx>=0.1",
    "tmi.py>=1.5",
    "youtube-chat>=3.0",
]

# Piper CLI binary (Windows)
PIPER_BINARY_URL = "https://github.com/rhasspy/piper/releases/download/2024.06.13/piper_windows_amd64.zip"
PIPER_BINARY_NAME = "piper.exe"

# Kokoro CLI binary (Windows)  
KOKORO_BINARY_URL = "https://github.com/hexgrad/kokoro/releases/latest/download/kokoro_windows_amd64.zip"
KOKORO_BINARY_NAME = "kokoro.exe"

# Model URLs (from HuggingFace)
KOKORO_MODEL_URL = "https://huggingface.co/hexgrad/Kokoro-82M/resolve/main/kokoro-v1.0.onnx"
KOKORO_VOICES_URL = "https://huggingface.co/hexgrad/Kokoro-82M/resolve/main/voices-v1.0.bin"


# ─── Utility ───────────────────────────────────────────────────


def run(cmd, cwd=None, check=True):
    """Run a command and print output."""
    print(f"$ {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=check)
    if result.stdout:
        print(result.stdout.strip())
    if result.stderr:
        print(result.stderr.strip(), file=sys.stderr)
    return result


def download(url, dest, chunk_size=8192):
    """Download a file with progress."""
    import httpx
    print(f"Downloading {url} -> {dest} ({dest.parent})")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with httpx.stream("GET", url) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length", 0))
        downloaded = 0
        with open(dest, "wb") as f:
            for chunk in r.iter_bytes(chunk_size):
                f.write(chunk)
                downloaded += len(chunk)
                if total:
                    pct = downloaded / total * 100
                    print(f"\r  {pct:.1f}% ({downloaded}/{total})", end="", flush=True)
        print()  # newline


def size_mb(path):
    """Get size of path in MB."""
    if path.is_file():
        return path.stat().st_size / (1024 ** 2)
    total = 0
    for f in path.rglob("*"):
        if f.is_file():
            total += f.stat().st_size
    return total / (1024 ** 2)


def cleanup():
    """Remove build directory."""
    if BUILD_DIR.exists():
        print(f"Cleaning {BUILD_DIR}")
        shutil.rmtree(BUILD_DIR)


# ─── Build steps ───────────────────────────────────────────────


def create_directory_structure():
    """Create the portable directory layout."""
    print("Creating directory structure...")
    for d in (VENDOR_DIR, BIN_DIR, MODELS_DIR, CACHE_DIR, CONFIG_DIR, LOGS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def bundle_python_packages(packages, core_only=True):
    """Download and install pip packages into vendor/site-packages."""
    print("\nBundling Python packages...")

    # Step 1: download wheels
    VENDOR_DIR.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable, "-m", "pip", "download",
        "-d", str(VENDOR_DIR),
        "--only-binary=:all:",
    ] + packages
    run(cmd)

    # Step 2: install wheels into vendor/site-packages
    vendor_sp = VENDOR_DIR / "site-packages"
    vendor_sp.mkdir(parents=True, exist_ok=True)

    wheels = list(VENDOR_DIR.glob("*.whl"))
    if not wheels:
        print("No wheels found!", file=sys.stderr)
        sys.exit(1)

    result = subprocess.run(
        [sys.executable, "-m", "pip", "install", "--no-deps", "--target", str(vendor_sp)]
        + [str(w) for w in wheels],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        print(f"pip install failed:\n{result.stderr}", file=sys.stderr)
        sys.exit(1)

    # Count installed packages (exclude __pycache__)
    pkg_count = sum(1 for f in vendor_sp.rglob("*.py") if "__pycache__" not in f.parts)
    total_mb = sum(f.stat().st_size for f in vendor_sp.rglob("*") if f.is_file()) / (1024 ** 2)
    print(f"Bundled {pkg_count} packages ({total_mb:.1f} MB) into vendor/site-packages/")
    return vendor_sp


def download_binaries():
    """Download piper and kokoro CLI binaries."""
    print("\nDownloading CLI binaries...")

    # Piper
    piper_zip = BIN_DIR / "piper.zip"
    try:
        download(PIPER_BINARY_URL, piper_zip)
        with zipfile.ZipFile(piper_zip) as zf:
            zf.extractall(BIN_DIR)
        piper_zip.unlink()
        print(f"  Piper CLI installed to {BIN_DIR}")
    except Exception as e:
        print(f"  Piper download failed: {e} (user will need to download manually)")

    # Kokoro
    kokoro_zip = BIN_DIR / "kokoro.zip"
    try:
        download(KOKORO_BINARY_URL, kokoro_zip)
        with zipfile.ZipFile(kokoro_zip) as zf:
            for item in zf.infolist():
                if item.filename.endswith("kokoro.exe"):
                    zf.extract(item, BIN_DIR)
                    break
        kokoro_zip.unlink()
        print(f"  Kokoro CLI installed to {BIN_DIR}")
    except Exception as e:
        print(f"  Kokoro download failed: {e}")


def download_models():
    """Download TTS models into models/."""
    print("\nDownloading models...")

    # Kokoro main model
    kokoro_model = MODELS_DIR / "kokoro-v1.0.onnx"
    if not kokoro_model.exists():
        try:
            download(KOKORO_MODEL_URL, kokoro_model)
        except Exception as e:
            print(f"  Kokoro model download failed: {e}")

    # Kokoro voices
    kokoro_voices = MODELS_DIR / "voices-v1.0.bin"
    if not kokoro_voices.exists():
        try:
            download(KOKORO_VOICES_URL, kokoro_voices)
        except Exception as e:
            print(f"  Kokoro voices download failed: {e}")

    total_mb = size_mb(MODELS_DIR)
    print(f"Models downloaded ({total_mb:.1f} MB)")


def bundle_source_code():
    """Copy VoxForge source into portable build."""
    print("\nBundling source code...")
    src = ROOT / "src" / "voxforge"
    dst = BUILD_DIR / "src" / "voxforge"
    if src.exists():
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst)
        # Also copy pyproject.toml and other essentials
        for f in ROOT.glob("*.toml"):
            shutil.copy(f, BUILD_DIR)
        for d in ("tests", "assets"):
            srcd = ROOT / d
            if srcd.exists():
                shutil.copytree(srcd, BUILD_DIR / d)
    total = sum(f.stat().st_size for f in dst.rglob("*") if f.is_file()) / (1024 ** 2)
    print(f"Source bundled ({total:.1f} MB)")


def create_settings():
    """Create default settings.json."""
    from voxforge.portable import VoxForgeSettings
    settings = VoxForgeSettings()
    settings.save(CONFIG_DIR / "settings.json")
    print("Settings saved to config/settings.json")


def create_manifest():
    """Create models manifest.json."""
    from voxforge.portable import ModelManager, ModelType, ModelInfo, register_core_models
    paths = type('Paths', (), {
        'models_dir': MODELS_DIR,
        'models_manifest': MODELS_DIR / "manifest.json",
    })()
    class FakePaths:
        models_dir = MODELS_DIR
        models_manifest = MODELS_DIR / "manifest.json"

    manager = ModelManager(FakePaths)
    register_core_models(manager)
    print(f"Manifest saved to {MODELS_DIR / 'manifest.json'} ({len(manager.list_models())} models)")


def create_launcher():
    """Create voxforge.bat launcher in the portable root."""
    launcher = BUILD_DIR / "voxforge.bat"
    launcher.write_text("@echo off\r\nrem VoxForge Portable Launcher\r\nset APP_DIR=%~dp0\r\nset PYTHONPATH=%APP_DIR%src;%APP_DIR%vendor\\site-packages\r\nset PATH=%APP_DIR%bin;%PATH%\r\n\r\necho ================================\r\necho   VoxForge Portable Launcher\r\necho ================================\r\necho.\r\n\r\nrem Try to find Python\r\nif exist \"%APP_DIR%python\\python.exe\" (\r\n    set PYTHON=%APP_DIR%python\\python.exe\r\n) else if exist \"%APP_DIR%python314\\python.exe\" (\r\n    set PYTHON=%APP_DIR%python314\\python.exe\r\n) else (\r\n    set PYTHON=python\r\n)\r\n\r\nrem Run the app\r\n%PYTHON% -m voxforge.cli --portable \"%APP_DIR%\" %*\r\n\r\npause\r\n", encoding="utf-8")
    print(f"Launcher created: {launcher}")


def create_pyinstaller_exe():
    """Create VoxForge.exe using PyInstaller."""
    print("\nBuilding VoxForge.exe with PyInstaller...")
    exe_spec = BUILD_DIR / "voxforge.spec"
    spec_content = f'''
a = Analysis(
    ["src/voxforge/cli.py"],
    pathex=[],
    binaries=[],
    datas=[
        ("src/voxforge/ui/resources", "voxforge/ui/resources"),
        ("src/voxforge/obs/templates", "voxforge/obs/templates"),
    ],
    hiddenimports=[
        "PyQt6",
        "edge_tts",
        "fastapi",
        "uvicorn",
        "pydantic",
        "httpx",
        "requests",
        "sounddevice",
        "soundfile",
        "psutil",
        "pyyaml",
    ],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, name="VoxForge", console=False, target_arch=None, codesign_id=None)
'''
    exe_spec.write_text(spec_content)
    print("Spec created at", exe_spec)
    return exe_spec


def print_summary():
    """Print build summary."""
    total = size_mb(BUILD_DIR)
    print("\n" + "=" * 60)
    print(f"  VoxForge Portable build complete!")
    print(f"  Location: {BUILD_DIR}")
    print(f"  Total size: {total:.1f} MB")
    print(f"  Directories:")
    for d in ("vendor", "bin", "models", "config", "cache", "logs"):
        sub = BUILD_DIR / d
        if sub.exists():
            print(f"    {d}/  ({size_mb(sub):.1f} MB)")
    print(f"\n  To run: double-click {BUILD_DIR / 'voxforge.bat'}")
    print(f"  Or: explorer {BUILD_DIR}")
    print("=" * 60)


# ─── Main ──────────────────────────────────────────────────────


def main():
    parser = argparse.ArgumentParser(description="Build VoxForge Portable")
    parser.add_argument("--clean", action="store_true", help="Clean build dir first")
    parser.add_argument("--no-exe", action="store_true", help="Skip PyInstaller build")
    parser.add_argument("--core-only", action="store_true", help="Only core packages (skip optional)")
    parser.add_argument("--with-models", action="store_true", help="Download Kokoro models")
    parser.add_argument("--no-binaries", action="store_true", help="Skip CLI binary downloads")
    args = parser.parse_args()

    if args.clean:
        cleanup()

    BUILD_DIR.mkdir(parents=True, exist_ok=True)

    create_directory_structure()

    # Core packages
    bundle_python_packages(REQUIRED_PACKAGES, core_only=True)

    # Bundle source code
    bundle_source_code()

    # Optional packages
    if not args.core_only:
        bundle_python_packages(OPTIONAL_PACKAGES, core_only=False)

    # CLI binaries
    if not args.no_binaries:
        download_binaries()

    # Models
    if args.with_models:
        download_models()

    # Settings + manifest
    create_settings()
    create_manifest()

    # Launcher
    create_launcher()

    # PyInstaller
    if not args.no_exe:
        create_pyinstaller_exe()

    print_summary()


if __name__ == "__main__":
    main()
