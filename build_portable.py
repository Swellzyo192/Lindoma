#!/usr/bin/env python3
"""Build the verified Windows x64 portable release ZIP.

Run with the exact standard CPython version identified below. The package set
comes from the checked-in hash lock; no unverified binaries/models are shipped.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import IO, TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from importlib.metadata import PackageMetadata

# ─── Configuration ─────────────────────────────────────────────

ROOT = Path(__file__).resolve().parent
BUILD_DIR = ROOT / "dist" / "Lindoma-Portable"
VENDOR_DIR = BUILD_DIR / "vendor"
BIN_DIR = BUILD_DIR / "bin"
MODELS_DIR = BUILD_DIR / "models"
CACHE_DIR = BUILD_DIR / "cache"
CONFIG_DIR = BUILD_DIR / "config"
LOGS_DIR = BUILD_DIR / "logs"

# Packages and transitive dependencies resolved for the embedded ABI.
PORTABLE_LOCK = ROOT / "requirements" / "portable-win.lock"
PYPI_INDEX = "https://pypi.org/simple"

# Upstream SHA-256: https://www.python.org/downloads/release/python-31411/
EMBEDDED_PYTHON_VERSION = "3.14.11"
EMBEDDED_PYTHON_SHA256 = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
EMBEDDED_PYTHON_URL = (
    "https://www.python.org/ftp/python/"
    f"{EMBEDDED_PYTHON_VERSION}/python-{EMBEDDED_PYTHON_VERSION}-embed-amd64.zip"
)

# Compiler of Lindoma.exe. The publisher lists only an MD5; the same SHA-256 is in
# https://github.com/conda-forge/nsis-feedstock/blob/main/recipe/meta.yaml
NSIS_SHA256 = "ba63dffc4410ee89193e1cb5a41989991bd77c61068da17e3156d136b7b0b3d8"
NSIS_URL = "https://downloads.sourceforge.net/project/nsis/NSIS%203/3.13/nsis-3.13.zip"

NOTICES_HEADER = f"""Third-party components of the Lindoma portable build

The code of Lindoma has the MIT licence, see LICENSE. The components below keep their own
licences. PyQt6, piper-tts, phonemizer-fork, obsws-python and eSpeak NG are under the GPL,
so the archive as a whole is not MIT-only.

CPython {EMBEDDED_PYTHON_VERSION}: PSF-2.0
  https://www.python.org/downloads/source/
  python/LICENSE.txt

NSIS (start code of Lindoma.exe): zlib/libpng
  https://nsis.sourceforge.io/License

eSpeak NG (inside espeakng-loader and piper-tts): GPL-3.0-or-later
  https://github.com/espeak-ng/espeak-ng
"""


# ─── Utility ───────────────────────────────────────────────────


class OpenUrl(Protocol):
    def __call__(self, url: str, /, *, timeout: int) -> IO[bytes]: ...


def run(cmd, cwd=None, check=True):
    """Run a command and print output."""
    print(f"$ {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=check)
    if result.stdout:
        print(result.stdout.strip())
    if result.stderr:
        print(result.stderr.strip(), file=sys.stderr)
    return result


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download_verified(url: str, sha256: str, dest: Path, open_response: OpenUrl) -> None:
    """Download to a temporary name; the file appears at dest only after the check."""
    partial = dest.with_name(dest.name + ".part")
    try:
        with open_response(url, timeout=120) as response, partial.open("wb") as target:
            shutil.copyfileobj(response, target, 65536)
        actual = sha256_file(partial)
        if actual != sha256:
            message = f"SHA-256 mismatch of {dest.name} (got {actual})"
            raise RuntimeError(message)
        partial.replace(dest)
    finally:
        partial.unlink(missing_ok=True)


def download_verified_python(dest: Path, *, open_response: OpenUrl | None = None) -> None:
    """Python.org serves the pinned release at its exact URL: do not follow redirects."""
    from urllib.request import HTTPRedirectHandler, build_opener

    class NoRedirects(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    open_response = open_response or build_opener(NoRedirects()).open
    download_verified(EMBEDDED_PYTHON_URL, EMBEDDED_PYTHON_SHA256, dest, open_response)


def size_mb(path):
    """Get size of path in MB."""
    if path.is_file():
        return path.stat().st_size / (1024**2)
    total = 0
    for f in path.rglob("*"):
        if f.is_file():
            total += f.stat().st_size
    return total / (1024**2)


def project_version() -> str:
    """Read the version without importing the application."""
    source = (ROOT / "src" / "lindoma" / "__init__.py").read_text(encoding="utf-8")
    (version,) = re.findall(r'^__version__ = "(.+)"$', source, re.MULTILINE)
    return version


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


def validated_lock(lock: Path) -> set[str]:
    """Accept only pins and SHA-256 hashes, never PIP options or URL inputs."""
    try:
        contents = lock.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError("Missing portable lock; see PORTABLE.md") from exc
    logical_lines = contents.replace("\\\n", " ").splitlines()
    pin = r"[A-Za-z0-9][A-Za-z0-9._-]*==[A-Za-z0-9][A-Za-z0-9._+!-]*"
    sha = r"--hash=sha256:[a-f0-9]{64}"
    hashes = set()
    for line in logical_lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if not re.fullmatch(rf"{pin}(?:\s+{sha})+", line):
            raise RuntimeError(f"Invalid portable lock entry: {line[:100]}")
        hashes.update(re.findall(r"sha256:([a-f0-9]{64})", line))
    if not hashes:
        raise RuntimeError("Portable lock has no hashed wheels")
    return hashes


def bundle_python_packages(lock: Path) -> None:
    """Verify wheels from PyPI, then install from the local wheelhouse only."""
    from importlib.metadata import distributions

    expected_hashes = validated_lock(lock)
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PIP_")}
    env["PIP_CONFIG_FILE"] = os.devnull
    base = [sys.executable, "-m", "pip", "--disable-pip-version-check", "--no-cache-dir"]
    options = ["--require-hashes", "--only-binary=:all:", "-r", str(lock)]
    wheelhouse = VENDOR_DIR / "wheelhouse"
    wheelhouse.mkdir(parents=True, exist_ok=False)
    subprocess.run(
        base + ["download", "--index-url", PYPI_INDEX, "--dest", str(wheelhouse)] + options,
        env=env,
        check=True,
    )
    wheels = sorted(wheelhouse.glob("*.whl"))
    inventory = [{"filename": wheel.name, "sha256": sha256_file(wheel)} for wheel in wheels]
    if not inventory or any(wheel["sha256"] not in expected_hashes for wheel in inventory):
        raise RuntimeError("Downloaded wheels do not match the portable lock")
    vendor_sp = VENDOR_DIR / "site-packages"
    subprocess.run(
        base
        + ["install", "--no-index", "--find-links", str(wheelhouse), "--target", str(vendor_sp)]
        + options,
        env=env,
        check=True,
    )
    packages = sorted(
        (
            {"name": dist.metadata["Name"], "version": dist.version}
            for dist in distributions(path=[str(vendor_sp)])
        ),
        key=lambda dist: dist["name"].lower(),
    )
    manifest = {
        "platform": "win_amd64",
        "python": {
            "version": EMBEDDED_PYTHON_VERSION,
            "url": EMBEDDED_PYTHON_URL,
            "sha256": EMBEDDED_PYTHON_SHA256,
        },
        "index": PYPI_INDEX,
        "lock_sha256": sha256_file(lock),
        "wheels": inventory,
        "packages": packages,
    }
    (BUILD_DIR / "DEPENDENCIES.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    shutil.rmtree(wheelhouse)


def licence_name(package: PackageMetadata) -> str:
    """Pick the licence from the three places where package metadata may name it."""
    expression = package.get_all("License-Expression") or []
    classifiers = package.get_all("Classifier") or []
    names = [name.rpartition(" :: ")[2] for name in classifiers if name.startswith("License ::")]
    first_line = "".join(package.get_all("License") or []).splitlines()[:1]
    found = ", ".join(expression or names or first_line)
    return found or "see the licence files or the project page"


def write_notices(site_packages: Path) -> None:
    """List the licence, the licence files and the source page of every bundled component."""
    from importlib.metadata import distributions

    lines = [NOTICES_HEADER]
    packages = distributions(path=[str(site_packages)])
    for dist in sorted(packages, key=lambda dist: dist.name.lower()):
        files = [
            f"  vendor/site-packages/{path.as_posix()}"
            for path in dist.files or []
            if path.name.upper().startswith(("LICEN", "COPYING", "NOTICE"))
        ]
        lines += [
            f"{dist.name} {dist.version}: {licence_name(dist.metadata)}",
            f"  https://pypi.org/project/{dist.name}/{dist.version}/",
            *files,
            "",
        ]
    (BUILD_DIR / "THIRD-PARTY-NOTICES.txt").write_text("\n".join(lines), encoding="utf-8")


def bundle_source_code():
    """Copy Lindoma source into portable build."""
    print("\nBundling source code...")
    src = ROOT / "src" / "lindoma"
    dst = BUILD_DIR / "src" / "lindoma"
    if src.exists():
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst)
        # Also ship the project's redistribution notice.
        shutil.copy2(ROOT / "LICENSE", BUILD_DIR / "LICENSE")
        shutil.copy2(src / "assets" / "lindoma.ico", BUILD_DIR / "Lindoma.ico")
        shutil.copy2(ROOT / "PORTABLE.md", BUILD_DIR / "PORTABLE.md")
        (BUILD_DIR / "docs").mkdir(exist_ok=True)
        shutil.copy2(ROOT / "docs" / "silero.md", BUILD_DIR / "docs" / "silero.md")
        shutil.copy2(ROOT / "docs" / "silero-supply.md", BUILD_DIR / "docs" / "silero-supply.md")
        shutil.copy2(ROOT / "docs" / "gui-controls.md", BUILD_DIR / "docs" / "gui-controls.md")
        (BUILD_DIR / "scripts").mkdir(exist_ok=True)
        shutil.copy2(
            ROOT / "scripts" / "benchmark_silero.py", BUILD_DIR / "scripts" / "benchmark_silero.py"
        )
        for f in ROOT.glob("*.toml"):
            shutil.copy(f, BUILD_DIR)
        for d in ("tests", "assets"):
            srcd = ROOT / d
            if srcd.exists():
                shutil.copytree(srcd, BUILD_DIR / d)
    total = sum(f.stat().st_size for f in dst.rglob("*") if f.is_file()) / (1024**2)
    print(f"Source bundled ({total:.1f} MB)")


def _portable_build_helpers():
    """Load stdlib-only helpers from this checkout, not a preinstalled Lindoma."""
    sys.path.insert(0, str(ROOT / "src"))
    try:
        from lindoma.portable import (
            LindomaPaths,
            LindomaSettings,
            ModelManager,
            register_core_models,
        )
    finally:
        sys.path.pop(0)
    return LindomaPaths, LindomaSettings, ModelManager, register_core_models


def create_settings():
    """Create default settings.json."""
    _, LindomaSettings, _, _ = _portable_build_helpers()
    settings = LindomaSettings()
    settings.save(CONFIG_DIR / "settings.json")
    print("Settings saved to config/settings.json")


def create_manifest():
    """Create models manifest.json."""
    LindomaPaths, _, ModelManager, register_core_models = _portable_build_helpers()
    manager = ModelManager(LindomaPaths(app_root=BUILD_DIR))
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
        "setlocal DisableDelayedExpansion",
        "rem Lindoma Portable Launcher",
        'set "APP_DIR=%~dp0"',
        'set "PYTHONPATH=%APP_DIR%src;%APP_DIR%vendor\\site-packages"',
        'set "PATH=%APP_DIR%bin;%PATH%"',
        "",
        "echo ================================",
        "echo   Lindoma Portable Launcher",
        "echo ================================",
        "echo.",
        "",
        "rem Try to find Python",
        'if exist "%APP_DIR%python\\python.exe" (',
        '    set "PYTHON=%APP_DIR%python\\python.exe"',
        ') else if exist "%APP_DIR%python314\\python.exe" (',
        '    set "PYTHON=%APP_DIR%python314\\python.exe"',
        ") else (",
        '    set "PYTHON=python"',
        ")",
        "",
        "rem Run the app (chat-reader GUI; --portable keeps every write inside the bundle)",
        "rem Strip the trailing backslash so the quoted --portable path cannot escape its quotes.",
        'set "APP_ROOT=%APP_DIR:~0,-1%"',
        '"%PYTHON%" -X utf8 -m lindoma.cli --gui --portable "%APP_ROOT%" %*',
        "",
        'set "RESULT=%ERRORLEVEL%"',
        "if not defined LINDOMA_LAUNCHER_SMOKE pause",
        "exit /b %RESULT%",
    ]
    launcher.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
    print(f"Launcher created: {launcher}")


def create_exe() -> None:
    """Compile Lindoma.exe with the pinned NSIS."""
    from urllib.request import build_opener

    version = project_version()
    numbers = [*re.findall(r"\d+", version), "0", "0"][:4]
    defines = {
        "OUTPUT": BUILD_DIR / "Lindoma.exe",
        "ICON": ROOT / "src" / "lindoma" / "assets" / "lindoma.ico",
        "VERSION": version,
        "FILE_VERSION": ".".join(numbers),
    }
    with tempfile.TemporaryDirectory() as name:
        archive = Path(name) / "nsis.zip"
        download_verified(NSIS_URL, NSIS_SHA256, archive, build_opener().open)
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(name)
        (makensis,) = Path(name).glob("nsis-*/makensis.exe")
        run(
            [
                *(str(makensis), "/NOCONFIG", "/V2", "/WX", "/INPUTCHARSET", "UTF8"),
                *(f"/D{key}={value}" for key, value in defines.items()),
                str(ROOT / "scripts" / "launcher.nsi"),
            ]
        )


def bundle_setup_twitch():
    """Copy the Windows Twitch setup entry point into the bundle."""
    src = ROOT / "scripts" / "setup_twitch.py"
    if not src.exists():
        print("  setup_twitch.py not found; skipping", file=sys.stderr)
        return
    dst_dir = BUILD_DIR / "scripts"
    dst_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst_dir / "setup_twitch.py")
    print("  bundled scripts/setup_twitch.py")


def create_setup_twitch_launcher():
    """Create setup_twitch.bat in the portable root — runs the bundled
    Device-Code-Flow setup with the embedded Python and Credential Manager.
    """
    launcher = BUILD_DIR / "setup_twitch.bat"
    lines = [
        "@echo off",
        "setlocal DisableDelayedExpansion",
        "rem Lindoma Portable - Twitch setup (Device Code Flow)",
        'set "APP_DIR=%~dp0"',
        'set "PYTHONPATH=%APP_DIR%src;%APP_DIR%vendor\\site-packages"',
        "",
        'if exist "%APP_DIR%python\\python.exe" (',
        '    set "PYTHON=%APP_DIR%python\\python.exe"',
        ') else if exist "%APP_DIR%python314\\python.exe" (',
        '    set "PYTHON=%APP_DIR%python314\\python.exe"',
        ") else (",
        '    set "PYTHON=python"',
        ")",
        "",
        "rem The path identifies the Credential Manager profile, not a secret file.",
        '"%PYTHON%" -X utf8 "%APP_DIR%scripts\\setup_twitch.py" --env-file "%APP_DIR%.env" %*',
        "",
        'set "RESULT=%ERRORLEVEL%"',
        "if not defined LINDOMA_LAUNCHER_SMOKE pause",
        "exit /b %RESULT%",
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
    download_verified_python(zip_path)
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
        f"{stdlib_zip}\n.\n..\\vendor\\site-packages\n..\\src\nimport site\n",
        encoding="utf-8",
    )
    print(f"  rewrote {pth_file.name}: site on, +src +vendor/site-packages")

    print(f"  embedded Python {EMBEDDED_PYTHON_VERSION} ready in python/")


# QtCore, QtGui and QtWidgets are the only imports; the icon plugins need Qt6Svg.
QT_KEEP = (
    "__init__.py",
    "sip.*.pyd",
    "QtCore.pyd",
    "QtGui.pyd",
    "QtWidgets.pyd",
    "Qt6/bin/Qt6Core.dll",
    "Qt6/bin/Qt6Gui.dll",
    "Qt6/bin/Qt6Svg.dll",
    "Qt6/bin/Qt6Widgets.dll",
    "Qt6/bin/msvcp140*.dll",
    "Qt6/bin/vcruntime140*.dll",
    "Qt6/plugins/iconengines/*",
    "Qt6/plugins/imageformats/*",
    "Qt6/plugins/platforms/*",
    "Qt6/plugins/styles/*",
)
# Needed only by Arabic and Hebrew Piper voices; the catalog has none.
PIPER_UNUSED = ("hebrew/nakdimon.onnx", "tashkeel/model.onnx")


def prune_packages(site_packages: Path) -> None:
    qt = site_packages / "PyQt6"
    keep: set[Path] = set()
    for pattern in QT_KEEP:
        matches = set(qt.glob(pattern))
        if not matches:
            raise FileNotFoundError(qt / pattern)
        keep |= matches
    unused = [path for path in qt.rglob("*") if path.is_file() and path not in keep]
    unused += [site_packages / "piper_tts" / name for name in PIPER_UNUSED]
    for path in unused:
        path.unlink()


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
    zip_path = ROOT / "dist" / f"Lindoma-Portable-v{project_version()}.zip"
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    # Детерминированная упаковка (фикс. mtime, сортировка, чистка RECORD/bin):
    # shutil.make_archive плывёт по mtime — воспроизводимость терялась.
    sys.path.insert(0, str(ROOT / "scripts"))
    import pack_portable

    pack_portable.write_build_info(BUILD_DIR, source_root=ROOT)
    # Restrict the input to this bundle, not other artifacts in dist/.
    fd, name = tempfile.mkstemp(prefix=".pack-", suffix=".zip", dir=zip_path.parent)
    os.close(fd)
    tmp_zip = Path(name)
    try:
        pack_portable.pack(BUILD_DIR, tmp_zip, prefix=BUILD_DIR.name)
        tmp_zip.replace(zip_path)
    finally:
        tmp_zip.unlink(missing_ok=True)
    print(f"  zip: {zip_path} ({size_mb(zip_path):.1f} MB)")
    return zip_path


def print_summary():
    """Print build summary."""
    total = size_mb(BUILD_DIR)
    print("\n" + "=" * 60)
    print("  Lindoma Portable build complete!")
    print(f"  Location: {BUILD_DIR}")
    print(f"  Total size: {total:.1f} MB")
    print("  Directories:")
    for d in ("vendor", "bin", "models", "config", "cache", "logs"):
        sub = BUILD_DIR / d
        if sub.exists():
            print(f"    {d}/  ({size_mb(sub):.1f} MB)")
    print("=" * 60)


# ─── Main ──────────────────────────────────────────────────────


def supports_build_host() -> bool:
    import sysconfig

    return (
        sys.platform == "win32"
        and platform.machine().lower() in ("amd64", "x86_64")
        and platform.python_implementation() == "CPython"
        and platform.python_version() == EMBEDDED_PYTHON_VERSION
        and not sysconfig.get_config_var("Py_GIL_DISABLED")
    )


def main():
    parser = argparse.ArgumentParser(description="Build Lindoma Portable")
    parser.add_argument(
        "--clean", action="store_true", help="Clean build dir first (now always done)"
    )
    parser.add_argument("--no-exe", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--core-only", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--with-models", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--no-binaries", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.with_models or args.core_only:
        parser.error(
            "Only the complete locked bundle is supported; unlocked models are not shipped"
        )
    # v0.3.1 G2: the repo-root .env holds the Twitch token - a secret. Abort the
    # build while it is present so it can never leak into the bundle, the log
    # archives or the diagnostic reports.
    env_file = ROOT / ".env"
    if env_file.exists():
        print(
            f"[env] ERROR: secret file {env_file} must not be included in the release.",
            file=sys.stderr,
        )
        print("      Move .env out of the checkout and rerun the build.", file=sys.stderr)
        return 1
    if not supports_build_host():
        parser.error(f"Build requires standard Windows x64 CPython {EMBEDDED_PYTHON_VERSION}")
    validated_lock(PORTABLE_LOCK)

    # v0.3.1 G2: clean BEFORE building so no stale artifact (or stale .env) survives.
    cleanup()
    print(f"[clean] Removed {BUILD_DIR}")

    BUILD_DIR.mkdir(parents=True, exist_ok=True)

    create_directory_structure()

    bundle_python_packages(PORTABLE_LOCK)
    prune_packages(VENDOR_DIR / "site-packages")
    write_notices(VENDOR_DIR / "site-packages")
    bundle_source_code()

    # Settings + manifest
    create_settings()
    create_manifest()

    # Launcher (chat-reader GUI) + Twitch setup (script + batch)
    create_launcher()
    create_exe()
    bundle_setup_twitch()
    create_setup_twitch_launcher()

    # Embedded Python — the whole point: run with no system Python installed.
    bundle_embedded_python()

    # Strip build detritus before zipping.
    clean_build_junk()

    # Zip the distribution for release.
    create_zip()

    print_summary()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
