#!/usr/bin/env python3
"""Build a portable Lindoma distribution.

Creates a self-contained folder that:
- Bundles Python (embeddable)
- Bundles all pip packages (vendor/)
- Bundles piper/kokoro CLI binaries (bin/)
- Ships a manifest.json of downloadable models
- Creates Lindoma.exe (PyInstaller) or lindoma.bat (no-build)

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
BUILD_DIR = ROOT / "dist" / "Lindoma-Portable"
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
    "obsws-python>=1.0",
]

# Optional packages (bundled if --full)
OPTIONAL_PACKAGES = [
    "piper-tts>=1.2",
    "kokoro-onnx>=0.1",
    "twitchio>=3.0",
    "pytchat>=0.5",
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

# Embedded Python — official embeddable package bundled into python/.
# This is what makes the distribution run with NO system Python installed.
EMBEDDED_PYTHON_VERSION = "3.14.3"
EMBEDDED_PYTHON_URL = (
    "https://www.python.org/ftp/python/"
    f"{EMBEDDED_PYTHON_VERSION}/python-{EMBEDDED_PYTHON_VERSION}-embed-amd64.zip"
)
# Visual C++ runtime DLLs that PyQt6 / onnxruntime / numpy need on a machine
# without the VC redist. Copied from System32 into python/ so the bundled
# interpreter finds them first (the executable's own directory is searched first).
VC_RUNTIME_DLLS = [
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_2.dll",
    "concrt140.dll",
    "vccorlib140.dll",
]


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
    with httpx.stream("GET", url, timeout=httpx.Timeout(30.0, read=120.0)) as r:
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
    """Copy Lindoma source into portable build."""
    print("\nBundling source code...")
    src = ROOT / "src" / "lindoma"
    dst = BUILD_DIR / "src" / "lindoma"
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
    from lindoma.portable import LindomaSettings
    settings = LindomaSettings()
    settings.save(CONFIG_DIR / "settings.json")
    print("Settings saved to config/settings.json")


def create_manifest():
    """Create models manifest.json."""
    from lindoma.portable import ModelManager, ModelType, ModelInfo, register_core_models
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
    """Create lindoma.bat launcher in the portable root.

    The batch file launches the chat-reader GUI with --portable so every write
    stays inside the bundle. The trailing backslash of %~dp0 is stripped before
    it is quoted, so the C++ runtime cannot let the quoted --portable path escape.
    """
    launcher = BUILD_DIR / "lindoma.bat"
    lines = [
        "@echo off",
        "rem Lindoma Portable Launcher",
        "set APP_DIR=%~dp0",
        "set PYTHONPATH=%APP_DIR%src;%APP_DIR%vendor\\site-packages",
        "set PATH=%APP_DIR%bin;%PATH%",
        "",
        "echo ================================",
        "echo   Lindoma Portable Launcher",
        "echo ================================",
        "echo.",
        "",
        "rem Try to find Python",
        "if exist \"%APP_DIR%python\\python.exe\" (",
        "    set PYTHON=%APP_DIR%python\\python.exe",
        ") else if exist \"%APP_DIR%python314\\python.exe\" (",
        "    set PYTHON=%APP_DIR%python314\\python.exe",
        ") else (",
        "    set PYTHON=python",
        ")",
        "",
        "rem Run the app (chat-reader GUI; --portable keeps every write inside the bundle)",
        "rem Strip the trailing backslash so the quoted --portable path cannot escape its quotes.",
        "set \"APP_ROOT=%APP_DIR:~0,-1%\"",
        "%PYTHON% -m lindoma.cli --gui --portable \"%APP_ROOT%\" %*",
        "",
        "pause",
    ]
    launcher.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
    print(f"Launcher created: {launcher}")


def bundle_setup_twitch():
    """Copy scripts/setup_twitch.py into the bundle so the Twitch token can be
    set up from the portable root. In the bundle setup_twitch.py resolves its
    .env to parents[1]/.env, i.e. the portable root — exactly where we want it."""
    src = ROOT / "scripts" / "setup_twitch.py"
    if not src.exists():
        print("  setup_twitch.py not found — skipping", file=sys.stderr)
        return
    dst_dir = BUILD_DIR / "scripts"
    dst_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst_dir / "setup_twitch.py")
    print("  bundled scripts/setup_twitch.py")


def create_setup_twitch_launcher():
    """Create setup_twitch.bat in the portable root — runs the bundled
    Device-Code-Flow setup with the embedded Python. The token is written to
    .env in the bundle root and is never echoed to the console."""
    launcher = BUILD_DIR / "setup_twitch.bat"
    lines = [
        "@echo off",
        "rem Lindoma Portable — Twitch setup (Device Code Flow)",
        "set APP_DIR=%~dp0",
        "set PYTHONPATH=%APP_DIR%src;%APP_DIR%vendor\\site-packages",
        "",
        "if exist \"%APP_DIR%python\\python.exe\" (",
        "    set PYTHON=%APP_DIR%python\\python.exe",
        ") else if exist \"%APP_DIR%python314\\python.exe\" (",
        "    set PYTHON=%APP_DIR%python314\\python.exe",
        ") else (",
        "    set PYTHON=python",
        ")",
        "",
        "rem Token is never printed; it lands in .env next to this batch file.",
        "%PYTHON% \"%APP_DIR%scripts\\setup_twitch.py\" %*",
        "",
        "pause",
    ]
    launcher.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
    print(f"Launcher created: {launcher}")


def bundle_embedded_python():
    """Download the official embeddable Python and unpack it into python/.

    The embeddable package is a self-contained CPython (python.exe + stdlib
    python314.zip + C-extension .pyd files). We rewrite its ``._pth`` so the
    bundled interpreter also sees ``src/`` and ``vendor/site-packages/`` and
    initialises ``site`` — that is what makes the vendored cp314 wheels
    importable with NO system Python present.
    """
    print("\nBundling embeddable Python...")
    py_dir = BUILD_DIR / "python"
    py_dir.mkdir(parents=True, exist_ok=True)

    zip_path = BUILD_DIR / f"python-{EMBEDDED_PYTHON_VERSION}-embed-amd64.zip"
    download(EMBEDDED_PYTHON_URL, zip_path)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(py_dir)
    zip_path.unlink()

    # Rewrite the ._pth file: keep the stdlib zip, add src + vendor/site-packages,
    # and turn on site initialisation.
    pth_files = list(py_dir.glob("python*._pth"))
    if not pth_files:
        print("No ._pth file found in embedded Python!", file=sys.stderr)
        sys.exit(1)
    pth_file = pth_files[0]
    stdlib_zip = pth_file.name[: -len("._pth")] + ".zip"  # python314.zip
    pth_file.write_text(
        f"{stdlib_zip}\n"
        ".\n"
        "..\\vendor\\site-packages\n"
        "..\\src\n"
        "import site\n",
        encoding="utf-8",
    )
    print(f"  rewrote {pth_file.name}: site on, +src +vendor/site-packages")

    # Bundle the VC runtime DLLs so PyQt6/onnxruntime load without the redist.
    system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    copied = []
    for dll in VC_RUNTIME_DLLS:
        src = system32 / dll
        if src.exists():
            shutil.copy2(src, py_dir / dll)
            copied.append(dll)
    print(f"  bundled VC runtime DLLs: {', '.join(copied) if copied else 'none found'}")
    print(f"  embedded Python {EMBEDDED_PYTHON_VERSION} ready in python/")


def clean_build_junk():
    """Strip build detritus (__pycache__, *.pyc, tests/, vendor wheels) before zipping."""
    print("\nCleaning build junk...")
    pycache_count = 0
    for pycache in list(BUILD_DIR.rglob("__pycache__")):
        shutil.rmtree(pycache, ignore_errors=True)
        pycache_count += 1
    pyc_count = 0
    for pyc in BUILD_DIR.rglob("*.pyc"):
        pyc.unlink(missing_ok=True)
        pyc_count += 1

    tests_dir = BUILD_DIR / "tests"
    had_tests = tests_dir.exists()
    if had_tests:
        shutil.rmtree(tests_dir)

    wheel_count = 0
    for whl in VENDOR_DIR.glob("*.whl"):
        whl.unlink()
        wheel_count += 1

    print(
        f"  removed {pycache_count} __pycache__, {pyc_count} .pyc, "
        f"{'tests/' if had_tests else 'no tests/'}, {wheel_count} vendor wheels"
    )


def create_zip():
    """Zip the portable folder into dist/Lindoma-Portable-v<version>.zip."""
    print("\nCreating zip archive...")
    init_py = ROOT / "src" / "lindoma" / "__init__.py"
    version = "0.0.0"
    for line in init_py.read_text(encoding="utf-8").splitlines():
        if line.startswith("__version__"):
            version = line.split("=", 1)[1].strip().strip('"').strip("'")
            break
    zip_path = ROOT / "dist" / f"Lindoma-Portable-v{version}.zip"
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists():
        zip_path.unlink()
    # Детерминированная упаковка (фикс. mtime, сортировка, чистка RECORD/bin):
    # shutil.make_archive плывёт по mtime — воспроизводимость терялась.
    sys.path.insert(0, str(ROOT / "scripts"))
    import pack_portable
    pack_portable.write_build_info(BUILD_DIR)
    tmp_zip = ROOT / "pack_out.tmp.zip"  # вне dist: иначе rglob захватит сам выход
    pack_portable.pack(BUILD_DIR.parent, tmp_zip)
    tmp_zip.replace(zip_path)
    print(f"  zip: {zip_path} ({size_mb(zip_path):.1f} MB)")
    return zip_path


def create_pyinstaller_exe():
    """Create Lindoma.exe using PyInstaller."""
    print("\nBuilding Lindoma.exe with PyInstaller...")
    exe_spec = BUILD_DIR / "lindoma.spec"
    spec_content = f'''
a = Analysis(
    ["src/lindoma/cli.py"],
    pathex=[],
    binaries=[],
    datas=[
        ("src/lindoma/ui/resources", "lindoma/ui/resources"),
        ("src/lindoma/obs/templates", "lindoma/obs/templates"),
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
exe = EXE(pyz, a.scripts, a.binaries, a.datas, name="Lindoma", console=False, target_arch=None, codesign_id=None)
'''
    exe_spec.write_text(spec_content)
    print("Spec created at", exe_spec)
    return exe_spec


def print_summary():
    """Print build summary."""
    total = size_mb(BUILD_DIR)
    print("\n" + "=" * 60)
    print(f"  Lindoma Portable build complete!")
    print(f"  Location: {BUILD_DIR}")
    print(f"  Total size: {total:.1f} MB")
    print(f"  Directories:")
    for d in ("vendor", "bin", "models", "config", "cache", "logs"):
        sub = BUILD_DIR / d
        if sub.exists():
            print(f"    {d}/  ({size_mb(sub):.1f} MB)")
    print(f"\n  To run: double-click {BUILD_DIR / 'lindoma.bat'}")
    print(f"  Or: explorer {BUILD_DIR}")
    print("=" * 60)


# ─── Main ──────────────────────────────────────────────────────


def main():
    parser = argparse.ArgumentParser(description="Build Lindoma Portable")
    parser.add_argument("--clean", action="store_true", help="Clean build dir first (now always done)")
    parser.add_argument("--no-exe", action="store_true", help="Skip PyInstaller build")
    parser.add_argument("--core-only", action="store_true", help="Only core packages (skip optional)")
    parser.add_argument("--with-models", action="store_true", help="Download Kokoro models")
    parser.add_argument("--no-binaries", action="store_true", help="Skip CLI binary downloads")
    args = parser.parse_args()

    # v0.3.1 G2: the repo-root .env holds the Twitch token - a secret. Abort the
    # build while it is present so it can never leak into the bundle, the log
    # archives or the diagnostic reports.
    env_file = ROOT / ".env"
    if env_file.exists():
        print(f"[env] ОШИБКА: найден секретный {env_file} — он не должен попадать в сборку.",
              file=sys.stderr)
        print("      Удали .env (или перенеси Twitch-креды) и запусти сборку заново.",
              file=sys.stderr)
        return 1

    # v0.3.1 G2: clean BEFORE building so no stale artifact (or stale .env) survives.
    cleanup()
    print(f"[clean] удалён {BUILD_DIR}")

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

    # Launcher (chat-reader GUI) + Twitch setup (script + batch)
    create_launcher()
    bundle_setup_twitch()
    create_setup_twitch_launcher()

    # Embedded Python — the whole point: run with no system Python installed.
    bundle_embedded_python()

    # Strip build detritus before zipping.
    clean_build_junk()

    # PyInstaller
    if not args.no_exe:
        create_pyinstaller_exe()

    # Zip the distribution for release.
    create_zip()

    print_summary()
    return 0


if __name__ == "__main__":
    main()
