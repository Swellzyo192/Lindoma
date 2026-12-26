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
import struct
import tomllib
import sys
import tempfile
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


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download_verified_python(dest: Path, *, open_response=None) -> None:
    """Download only the pinned publisher's artifact; verify before use."""
    from urllib.request import build_opener, HTTPRedirectHandler

    class NoRedirects(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    open_response = open_response or build_opener(NoRedirects()).open
    partial = dest.with_name(dest.name + ".part")
    try:
        # Python.org serves this exact release URL; do not follow redirects
        # and do not accept caller-controlled artifact origins.
        with open_response(EMBEDDED_PYTHON_URL, timeout=120) as response:
            with partial.open("wb") as target:
                shutil.copyfileobj(response, target, 65536)
        actual = sha256_file(partial)
        if actual != EMBEDDED_PYTHON_SHA256:
            raise RuntimeError(f"Embedded Python SHA-256 mismatch (got {actual})")
        partial.replace(dest)
    finally:
        partial.unlink(missing_ok=True)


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
    subprocess.run(base + ["download", "--index-url", PYPI_INDEX, "--dest", str(wheelhouse)]
                   + options, env=env, check=True)
    wheels = sorted(wheelhouse.glob("*.whl"))
    inventory = [{"filename": wheel.name, "sha256": sha256_file(wheel)} for wheel in wheels]
    if not inventory or any(wheel["sha256"] not in expected_hashes for wheel in inventory):
        raise RuntimeError("Downloaded wheels do not match the portable lock")
    vendor_sp = VENDOR_DIR / "site-packages"
    subprocess.run(base + ["install", "--no-index", "--find-links", str(wheelhouse),
                           "--target", str(vendor_sp)] + options, env=env, check=True)
    packages = sorted(
        ({"name": dist.metadata["Name"], "version": dist.version}
         for dist in distributions(path=[str(vendor_sp)])),
        key=lambda dist: dist["name"].lower(),
    )
    manifest = {
        "platform": "win_amd64",
        "python": {"version": EMBEDDED_PYTHON_VERSION, "url": EMBEDDED_PYTHON_URL,
                   "sha256": EMBEDDED_PYTHON_SHA256},
        "index": PYPI_INDEX,
        "lock_sha256": sha256_file(lock),
        "wheels": inventory,
        "packages": packages,
    }
    (BUILD_DIR / "DEPENDENCIES.json").write_text(json.dumps(manifest, indent=2) + "\n",
                                                  encoding="utf-8")
    shutil.rmtree(wheelhouse)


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
        for doc in sorted((ROOT / "docs").glob("*.md")):
            shutil.copy2(doc, BUILD_DIR / "docs" / doc.name)
        (BUILD_DIR / "scripts").mkdir(exist_ok=True)
        for name in ("build_silero_offline_kit.py", "benchmark_silero.py", "pack_portable.py",
                     "portable_launcher.nsi", "build_launcher.py"):
            shutil.copy2(ROOT / "scripts" / name, BUILD_DIR / "scripts" / name)
        for name in ("Build-Full-Silero.bat", "pyproject.toml", "THIRD-PARTY-NOTICES.md"):
            shutil.copy2(ROOT / name, BUILD_DIR / name)
    total = sum(f.stat().st_size for f in dst.rglob("*") if f.is_file()) / (1024 ** 2)
    print(f"Source bundled ({total:.1f} MB)")


def _portable_build_helpers():
    """Load stdlib-only helpers from this checkout, not a preinstalled Lindoma."""
    sys.path.insert(0, str(ROOT / "src"))
    try:
        from lindoma.portable import LindomaPaths, LindomaSettings, ModelManager, register_core_models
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
        "set \"APP_DIR=%~dp0\"",
        "set \"PYTHONPATH=%APP_DIR%src;%APP_DIR%vendor\\site-packages\"",
        "set \"PATH=%APP_DIR%bin;%PATH%\"",
        "",
        "echo ================================",
        "echo   Lindoma Portable Launcher",
        "echo ================================",
        "echo.",
        "",
        "rem Try to find Python",
        "set \"PYTHON=%APP_DIR%python\\python.exe\"",
        "if not exist \"%PYTHON%\" (",
        "    echo Missing bundled Python. Extract the complete archive. 1>&2",
        "    exit /b 2",
        ")",
        "",
        "rem Run the app (chat-reader GUI; --portable keeps every write inside the bundle)",
        "rem Strip the trailing backslash so the quoted --portable path cannot escape its quotes.",
        "set \"APP_ROOT=%APP_DIR:~0,-1%\"",
        "\"%PYTHON%\" -X utf8 -m lindoma.cli --gui --portable \"%APP_ROOT%\" %*",
        "",
        "set \"RESULT=%ERRORLEVEL%\"",
        "if not defined LINDOMA_LAUNCHER_SMOKE pause",
        "exit /b %RESULT%",
    ]
    launcher.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
    print(f"Launcher created: {launcher}")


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
    Device-Code-Flow setup with the embedded Python and Credential Manager."""
    launcher = BUILD_DIR / "setup_twitch.bat"
    lines = [
        "@echo off",
        "setlocal DisableDelayedExpansion",
        "rem Lindoma Portable - Twitch setup (Device Code Flow)",
        "set \"APP_DIR=%~dp0\"",
        "set \"PYTHONPATH=%APP_DIR%src;%APP_DIR%vendor\\site-packages\"",
        "",
        "set \"PYTHON=%APP_DIR%python\\python.exe\"",
        "if not exist \"%PYTHON%\" (",
        "    echo Missing bundled Python. Extract the complete archive. 1>&2",
        "    exit /b 2",
        ")",
        "",
        "rem The path identifies the Credential Manager profile, not a secret file.",
        "\"%PYTHON%\" -X utf8 \"%APP_DIR%scripts\\setup_twitch.py\" --env-file \"%APP_DIR%.env\" %*",
        "",
        "set \"RESULT=%ERRORLEVEL%\"",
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
        f"{stdlib_zip}\n"
        ".\n"
        "..\\src\n"
        "..\\vendor\\site-packages\n"
        "import site\n",
        encoding="utf-8",
    )
    print(f"  rewrote {pth_file.name}: site on, +src +vendor/site-packages")

    print(f"  embedded Python {EMBEDDED_PYTHON_VERSION} ready in python/")


# Conservative trim of the exact pinned Qt wheel set. No Piper files removed.
QT_KEEP = (
    "__init__.py", "sip.*.pyd", "*.pyi", "py.typed",
    "QtCore.pyd", "QtGui.pyd", "QtWidgets.pyd", "bindings/**/*",
    "Qt6/translations/**/*",
    "Qt6/bin/Qt6Core.dll", "Qt6/bin/Qt6Gui.dll", "Qt6/bin/Qt6Svg.dll",
    "Qt6/bin/Qt6Widgets.dll", "Qt6/bin/msvcp140*.dll", "Qt6/bin/vcruntime140*.dll",
    "Qt6/bin/concrt140.dll", "Qt6/bin/vccorlib140.dll", "Qt6/bin/opengl32sw.dll",
    "Qt6/plugins/iconengines/**/*", "Qt6/plugins/imageformats/**/*",
    "Qt6/plugins/platforms/**/*", "Qt6/plugins/styles/**/*",
)


def _pe_imports(path):
    """Read ordinary and delayed PE imports from the trusted pinned wheel files."""
    data = path.read_bytes()
    if data[:2] != b"MZ":
        raise ValueError("Invalid Qt PE artifact")
    u16 = lambda i: struct.unpack_from("<H", data, i)[0]
    u32 = lambda i: struct.unpack_from("<I", data, i)[0]
    pe = u32(0x3c)
    if data[pe:pe+4] != b"PE\0\0":
        raise ValueError("Invalid Qt PE signature")
    count, opt = u16(pe+6), pe+24
    magic, optsize = u16(opt), u16(pe+20)
    if magic == 0x20b:
        dd, image = opt+112, struct.unpack_from("<Q", data, opt+24)[0]
    elif magic == 0x10b:
        dd, image = opt+96, u32(opt+28)
    else:
        raise ValueError("Invalid Qt PE magic")
    sections = []
    for i in range(count):
        vsize, rva, size, raw = struct.unpack_from("<IIII", data, opt+optsize+i*40+8)
        sections.append((rva, rva+max(vsize, size), raw))
    def offset(v):
        return next((raw+v-lo for lo, hi, raw in sections if lo <= v < hi), v)
    def name(v):
        start = offset(v)
        end = data.index(b"\0", start, min(len(data), start+260))
        return data[start:end].decode("ascii").casefold()
    result = set()
    for typ, nfields in ((1, 5), (13, 8)):
        addr, length = struct.unpack_from("<II", data, dd+8*typ)
        if not addr:
            continue
        start = offset(addr)
        step = 4*nfields
        if start+length > len(data):
            raise ValueError("Invalid Qt PE import range")
        for i in range(start, start+length, step):
            vals = struct.unpack_from("<"+"I"*nfields, data, i)
            if not any(vals):
                break
            result.add(name(vals[3] if typ == 1 else vals[1] if vals[0] & 1 else vals[1]-image))
    return result


def prune_qt(site_packages):
    """Trim only Qt; preserve license/binding/translation/runtime fallbacks.

    Static dependency closure is necessary, not proof of native GUI acceptance.
    """
    sp = Path(site_packages)
    inventory = json.loads((sp.parents[1] / "DEPENDENCIES.json").read_text(encoding="utf-8"))
    packages = {p["name"].casefold().replace("_", "-"): p["version"] for p in inventory["packages"]}
    if packages.get("pyqt6") != "6.12.2" or packages.get("pyqt6-qt6") != "6.12.1":
        raise ValueError("Qt compact inventory must be re-reviewed for a new Qt version")
    qt = sp / "PyQt6"
    keep = {p for pattern in QT_KEEP for p in qt.glob(pattern) if p.is_file()}
    mandatory = {"QtCore.pyd", "QtGui.pyd", "QtWidgets.pyd", "Qt6/bin/Qt6Core.dll",
                 "Qt6/bin/Qt6Gui.dll", "Qt6/bin/Qt6Widgets.dll", "Qt6/bin/Qt6Svg.dll",
                 "Qt6/bin/opengl32sw.dll", "Qt6/plugins/platforms/qwindows.dll"}
    if not mandatory.issubset({p.relative_to(qt).as_posix() for p in keep}):
        raise ValueError("Incomplete Qt staging tree")
    files = {p for p in qt.rglob("*") if p.is_file()}
    if any(p.is_symlink() or getattr(p, "is_junction", lambda: False)() for p in qt.rglob("*")):
        raise ValueError("Unexpected linked Qt artifact")
    keep |= {p for p in files if re.search(r"licen[cs]e|copying|notice|copyright", p.name, re.I)}
    pe = {p for p in files if p.suffix.lower() in {".dll", ".pyd", ".exe"}}
    byname = {}
    for p in pe:
        byname.setdefault(p.name.casefold(), set()).add(p)
    pending = list(keep & pe)
    scanned = set()
    while pending:
        p = pending.pop()
        if p in scanned:
            continue
        scanned.add(p)
        for name in _pe_imports(p):
            for dependency in byname.get(name, set()):
                if dependency not in keep:
                    keep.add(dependency)
                    pending.append(dependency)
    removed = {p.relative_to(sp.parents[1]).as_posix(): sha256_file(p) for p in sorted(files-keep)}
    if not removed:
        raise ValueError("No unused Qt files found; compact input must be full")
    for p in files-keep:
        p.unlink()
    (sp.parents[1] / "QT-TRIM.json").write_text(json.dumps({"schema": 1, "removed": removed},
        sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"Qt compact: removed {len(removed)} files; preserved {len(scanned)} PE dependencies")


def create_exe(launcher_exe=None, launcher_sha256=None, *, compiler_cache=None):
    """Use pinned cross-compilation, or a separately verified compiler artifact."""
    sys.path.insert(0, str(ROOT / "scripts"))
    from build_launcher import check_launcher, compile_launcher, project_version
    version = project_version(ROOT)
    target = BUILD_DIR / "Lindoma.exe"
    if launcher_exe is not None:
        if launcher_sha256 is None:
            raise ValueError("A supplied launcher requires its expected SHA-256")
        check_launcher(launcher_exe, version, launcher_sha256.lower())
        shutil.copyfile(launcher_exe, target)
        check_launcher(target, version, launcher_sha256.lower())
    elif launcher_sha256 is not None:
        raise ValueError("Expected launcher SHA requires an EXE artifact")
    else:
        compile_launcher(target, root=ROOT, cache=compiler_cache)
    print(f"Launcher: {version}, SHA-256 {sha256_file(target)}")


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


def create_zip(*, variant="full", output=None):
    """Zip the verified portable tree; Compact must be an explicit choice."""
    if variant not in {"full", "compact"}:
        raise ValueError("Invalid portable variant")
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    suffix = "-Compact" if variant == "compact" else ""
    zip_path = Path(output) if output is not None else ROOT / "dist" / f"Lindoma-Portable-v{version}{suffix}.zip"
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    # Детерминированная упаковка (фикс. mtime, сортировка, чистка RECORD/bin):
    # shutil.make_archive плывёт по mtime — воспроизводимость терялась.
    sys.path.insert(0, str(ROOT / "scripts"))
    import pack_portable
    pack_portable.write_build_info(BUILD_DIR, source_root=ROOT, variant=variant)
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
    print(f"  Lindoma Portable build complete!")
    print(f"  Location: {BUILD_DIR}")
    print(f"  Total size: {total:.1f} MB")
    print(f"  Directories:")
    for d in ("vendor", "bin", "models", "config", "cache", "logs"):
        sub = BUILD_DIR / d
        if sub.exists():
            print(f"    {d}/  ({size_mb(sub):.1f} MB)")
    print(f"\n  To run: double-click {BUILD_DIR / 'Lindoma.exe'} (or lindoma.bat for diagnostics)")
    print(f"  Or: explorer {BUILD_DIR}")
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

def _preflight_launcher(launcher_exe: Path | None, launcher_sha256: str | None) -> None:
    """Reject missing or invalid required Windows build input before cleanup/downloads."""
    if launcher_exe is None or launcher_sha256 is None:
        raise ValueError("Build requires --launcher-exe and --launcher-sha256. "
                         "Compile the pinned launcher in Linux/WSL first (see PORTABLE.md).")
    if launcher_exe.resolve().is_relative_to(BUILD_DIR.resolve()):
        raise ValueError("Launcher artifact must be outside the staging directory that is rebuilt")
    sys.path.insert(0, str(ROOT / "scripts"))
    from build_launcher import check_launcher, project_version
    check_launcher(launcher_exe, project_version(ROOT), launcher_sha256.lower())


def main():
    parser = argparse.ArgumentParser(description="Build Lindoma Portable")
    parser.add_argument("--clean", action="store_true", help="Clean build dir first (now always done)")
    parser.add_argument("--no-exe", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--core-only", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--with-models", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--no-binaries", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--variant", choices=("full", "compact"), default="full",
                        help="full default; compact conservatively trims unused Qt files")
    parser.add_argument("--launcher-exe", type=Path,
                        help="verified EXE cross-compiled by scripts/build_launcher.py")
    parser.add_argument("--launcher-sha256", help="expected SHA-256 of that compiler output")
    args = parser.parse_args()

    # v0.3.1 G2: the repo-root .env holds the Twitch token - a secret. Abort the
    # build while it is present so it can never leak into the bundle, the log
    # archives or the diagnostic reports.
    env_file = ROOT / ".env"
    if env_file.exists():
        print(f"[env] ERROR: secret file {env_file} must not be included in the release.",
              file=sys.stderr)
        print("      Move .env out of the checkout and rerun the build.",
              file=sys.stderr)
        return 1

    if args.no_exe or args.no_binaries:
        parser.error("The release requires the project EXE launcher")
    if args.with_models or args.core_only:
        parser.error("Only the complete locked bundle is supported; unlocked models are not shipped")
    if not supports_build_host():
        parser.error(f"Build requires standard Windows x64 CPython {EMBEDDED_PYTHON_VERSION}")
    try:
        _preflight_launcher(args.launcher_exe, args.launcher_sha256)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    validated_lock(PORTABLE_LOCK)

    # v0.3.1 G2: clean BEFORE building so no stale artifact (or stale .env) survives.
    cleanup()
    print(f"[clean] Removed {BUILD_DIR}")

    BUILD_DIR.mkdir(parents=True, exist_ok=True)

    create_directory_structure()

    bundle_python_packages(PORTABLE_LOCK)
    bundle_source_code()

    # Settings + manifest
    create_settings()
    create_manifest()

    # Launcher (chat-reader GUI) + Twitch setup (script + batch)
    create_launcher()
    bundle_setup_twitch()
    create_setup_twitch_launcher()

    # Embedded Python — the whole point: run with no system Python installed.
    bundle_embedded_python()
    create_exe(args.launcher_exe, args.launcher_sha256)

    # Strip build detritus before zipping.
    clean_build_junk()
    if args.variant == "compact":
        prune_qt(VENDOR_DIR / "site-packages")

    # Zip the distribution for release.
    create_zip(variant=args.variant)

    print_summary()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
