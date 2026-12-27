"""Install a private, optional CPU runtime. No project dependency or startup download.

On Windows the worker has its own pinned CPython. Only this installer downloads
anything; neither a system Python nor pip in Lindoma's interpreter is required.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from lindoma.core.model_transport import DownloadError, checked_cache_path, stream_artifact
from lindoma.core.voice_pins import SILERO_CIS_MODEL, SILERO_STRESS, PinnedFile
from lindoma.tts.silero_errors import (
    PROCESS_FAILED,
    TIMEOUT,
    UNSUPPORTED_SYSTEM,
    SileroError,
    start_failure,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from lindoma.core.voice_downloader import ProgressCallback

MODEL_URL = "https://models.silero.ai/models/tts/ru/v5_6_ru.pt"
# Independently published pin, not a publisher signature. Only official HTTPS bytes
# matching this fingerprint can ever be loaded (see docs/silero-supply.md).
MODEL_SHA256 = "04cc9b1d08ce38bcaa9d02c488d80d3e6806d17f7eaa7c95982f36a3cbf50b2e"
MODEL_BYTES = 147_664_410
MODEL_ORIGINS = frozenset({"models.silero.ai"})
PYTHON_ORIGINS = frozenset(
    {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
)
TORCH_ORIGINS = frozenset({"download-r2.pytorch.org", "download.pytorch.org"})
PYPI_ORIGINS = frozenset({"files.pythonhosted.org"})
_MAX_DOWNLOAD = 500 * 1024**2
_STAGE_PREFIX = "runtime-"
_GENERATION = re.compile(r"runtime-[0-9a-f]{32}\Z")
_INSTALL_LOCK = threading.Lock()


@dataclass(frozen=True)
class SileroPackage:
    """What one group of voices needs besides the runtime, which all packages share."""

    title: str
    licence: str
    model: PinnedFile
    # Marks the stress for a model that cannot do it itself.
    accentor: PinnedFile | None = None

    @property
    def files(self) -> tuple[PinnedFile, ...]:
        return (self.model,) if self.accentor is None else (self.model, self.accentor)


RU = SileroPackage("Silero RU", "CC BY-NC-SA 4.0", PinnedFile(MODEL_URL, MODEL_BYTES, MODEL_SHA256))
CIS = SileroPackage("Silero CIS", "MIT", SILERO_CIS_MODEL, SILERO_STRESS)
PACKAGES = {"ru": RU, "cis": CIS}


def _is_redirect(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def _private_dir(path: Path) -> Path:
    if _is_redirect(path):
        raise ValueError("Silero cache/runtime directory must not be a link or junction")
    return path


def file_path(cache_dir: Path | str, file: PinnedFile) -> Path:
    return checked_cache_path(_private_dir(Path(cache_dir)), file.url.rpartition("/")[2])


def files_present(cache_dir: Path, package: SileroPackage) -> bool:
    """Compare the sizes only; the process checks the digests before it loads the files."""
    try:
        return all(file_path(cache_dir, f).stat().st_size == f.size for f in package.files)
    except (OSError, ValueError):
        return False


def _generation(cache_dir: Path) -> Path | None:
    pointer = checked_cache_path(_private_dir(cache_dir), "active.txt")
    try:
        with pointer.open("rb") as handle:
            name = handle.read(64).decode("ascii").strip()
    except (OSError, UnicodeError):
        name = ""
    if not _GENERATION.fullmatch(name):
        return None
    return _private_dir(cache_dir / name)


def _exe(runtime: Path) -> Path:
    if os.name == "nt":
        return runtime / "python.exe"
    return _private_dir(runtime / "bin") / "python"


def python_path(cache_dir: Path | str) -> Path:
    """Fixed private executable, never guesses a system executable on PATH."""
    cache_dir = _private_dir(Path(cache_dir))
    generation = _generation(cache_dir)
    if generation is None:
        # Nonexistent name is for diagnostics only; never execute an uncommitted runtime.
        return cache_dir / "active.txt" / ("python.exe" if os.name == "nt" else "python")
    path = _exe(generation)
    if _is_redirect(path):
        raise ValueError("Silero worker must not be a link")
    return path


def verify_file(cache_dir: Path, file: PinnedFile) -> bool:
    try:
        with file_path(cache_dir, file).open("rb") as stream:
            st = os.fstat(stream.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size != file.size:
                return False
            return hashlib.file_digest(stream, "sha256").hexdigest() == file.sha256
    except (OSError, ValueError):
        return False


@contextlib.contextmanager
def _exclusive(root):
    """A crash releases the OS lock. The reusable lock file contains no credentials."""
    if not _INSTALL_LOCK.acquire(False):
        raise RuntimeError("Установка Silero уже выполняется")
    try:
        lockfile = checked_cache_path(root, "install.lock")
        with lockfile.open("a+b") as lock:
            if os.name == "nt":
                import msvcrt

                if not lock.seek(0, os.SEEK_END):
                    lock.write(b"0")
                    lock.flush()
                lock.seek(0)
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    raise RuntimeError("Установка Silero уже выполняется") from None
            else:
                import fcntl

                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise RuntimeError("Установка Silero уже выполняется") from None
            yield
    finally:
        _INSTALL_LOCK.release()


def _unpack_python(archive, target, check):
    # The pinned Windows archive is an install-only python/ tree. No links,
    # absolute names, drive names, NT streams, device names, or extraction escapes.
    reserved = {"CON", "PRN", "AUX", "NUL"} | {
        f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)
    }
    count = total = 0
    with tarfile.open(archive, "r|gz") as tar:
        for member in tar:
            check()
            count += 1
            total += member.size
            parts = PurePosixPath(member.name).parts
            if (
                not parts
                or parts[0] != "python"
                or len(parts) > 64
                or any(
                    p in (".", "..")
                    or not p
                    or ":" in p
                    or "\\" in p
                    or p.rstrip(". ") != p
                    or p.split(".")[0].upper() in reserved
                    for p in parts
                )
                or not (member.isdir() or member.isfile())
                or member.size < 0
                or count > 100000
                or total > 800 * 1024**2
            ):
                raise ValueError("Unexpected archive member in the Silero Python runtime")
            dest = target.joinpath(*parts[1:])
            if member.isdir():
                dest.mkdir(parents=True, exist_ok=True)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(member) as src, dest.open("xb") as dst:
                    while chunk := src.read(1024 * 1024):
                        check()
                        dst.write(chunk)


def _run(args: list[Path | str], check: Callable[[], None], cwd: Path, timeout: float) -> None:
    # No shell, system/user PYTHONPATH, pip mirror/configuration or inherited chat secrets.
    keep = {
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "TMPDIR",
        "LANG",
        "LC_ALL",
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(
        PIP_CONFIG_FILE=os.devnull,
        PIP_DISABLE_PIP_VERSION_CHECK="1",
        OMP_NUM_THREADS="2",
        MKL_NUM_THREADS="2",
        TORCH_HOME=str(cwd / ".torch"),
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        process = subprocess.Popen(
            args,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
    except OSError as exc:
        raise SileroError(start_failure(exc)) from exc
    with process as proc:
        try:
            deadline = time.monotonic() + timeout
            while proc.poll() is None:
                check()
                if time.monotonic() >= deadline:
                    raise SileroError(TIMEOUT)
                time.sleep(0.08)
            if proc.returncode:
                raise SileroError(PROCESS_FAILED)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


# Run pip from ensurepip's bundled, offline wheel (not installed into the base).
# Linux distributions that split ensurepip must install python3.12-venv.
_PIP_BOOTSTRAP = """import ensurepip, pathlib, runpy, sys
wheels = list((pathlib.Path(ensurepip.__file__).parent / '_bundled').glob('pip-*.whl'))
if not wheels:
    import sysconfig
    path = sysconfig.get_config_var('WHEEL_PKG_DIR')
    wheels = sorted(pathlib.Path(path).glob('pip-*.whl')) if path else []
if not wheels:
    raise SystemExit('Missing bundled ensurepip wheel')
sys.path.insert(0, str(wheels[-1]))
runpy.run_module('pip', run_name='__main__')
"""

_SMOKE = """import hashlib, os, sys, torch
assert sys.version_info[:2] == (3,12) and torch.__version__ == '2.15.0+cpu'
assert torch.version.cuda is None
torch.set_num_threads(2)
with open(sys.argv[1], 'rb') as f:
    assert os.fstat(f.fileno()).st_size == int(sys.argv[3])
    assert hashlib.file_digest(f, 'sha256').hexdigest() == sys.argv[2]
    f.seek(0)
    m = torch.package.PackageImporter(f).load_pickle('tts_models', 'model')
    m.to(torch.device('cpu'))
    with torch.inference_mode():
        audio = m.apply_tts(text='Проверка.', speaker=m.speakers[0], sample_rate=24000)
    assert audio.numel() > 0 and torch.isfinite(audio).all() and audio.abs().max().item() > 0
"""


_RECEIPT = "runtime-tree.sha256"


def _entries(root: Path) -> Iterator[Path]:
    for directory, dirs, filenames in os.walk(root, followlinks=False, onerror=_raise):
        dirs[:] = sorted(n for n in dirs if n != "__pycache__")
        for name in sorted([*dirs, *filenames]):
            path = Path(directory) / name
            if path != root / _RECEIPT and path.suffix != ".pyc":
                yield path


def _tree_hash(root: Path, lock: dict[str, Any], check: Callable[[], None]) -> str:
    """Repair integrity for accidental cache damage (not a same-user trust boundary)."""
    digest = hashlib.sha256(json.dumps(lock, sort_keys=True).encode())
    for path in _entries(root):
        check()
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
        if _is_redirect(path):
            rel = os.readlink(path)
            if Path(rel).is_absolute() or ".." in Path(rel).parts:
                raise ValueError("Unexpected external link in Silero runtime")
            digest.update(b"L" + os.fsencode(rel) + b"\0")
        elif path.is_dir():
            digest.update(b"D")
        elif stat.S_ISREG(path.lstat().st_mode):
            digest.update(b"F")
            with path.open("rb") as f:
                while data := f.read(1024 * 1024):
                    check()
                    digest.update(data)
        else:
            raise ValueError("Unexpected special file in Silero runtime")
    return digest.hexdigest()


def _raise(error: OSError) -> None:
    raise error


def _intact(generation: Path, lock: dict[str, Any], check: Callable[[], None]) -> bool:
    if not generation.is_dir():
        return False
    try:
        receipt = checked_cache_path(generation, _RECEIPT)
        with receipt.open("rb") as stream:
            expected = stream.read(80).decode("ascii").strip()
        return (
            bool(re.fullmatch(r"[a-f0-9]{64}", expected))
            and _tree_hash(generation, lock, check) == expected
        )
    except (OSError, UnicodeError, ValueError):
        return False


class _Downloads:
    """Fetches the files of one installation and reports them as a single progress."""

    def __init__(
        self,
        folder: Path,
        steps: int,
        on_progress: ProgressCallback | None,
        check: Callable[[], None],
    ) -> None:
        self.folder = folder  # temporary, for this installation only
        self.check = check  # raises when the user cancelled
        self._steps = steps
        self._done = 0
        self._on_progress = on_progress

    def step(self) -> None:
        """Count a step that needed no download."""
        self._done += 1

    def fetch(
        self, url: str, dest: Path, origins: frozenset[str], sha256: str, size: int | None
    ) -> None:
        def report(pct: float, mb: float, total_mb: float) -> None:
            if self._on_progress:
                self._on_progress(100 * (self._done + pct / 100) / self._steps, mb, total_mb)

        stream_artifact(
            url,
            dest,
            origins=origins,
            expected_sha256=sha256,
            expected_size=size,
            max_bytes=_MAX_DOWNLOAD,
            check_cancelled=self.check,
            on_progress=report,
        )
        self.step()


def _target_system() -> str:
    """Return the platform of the wheels; SileroError when there are none."""
    target = "windows" if os.name == "nt" else "linux" if sys.platform == "linux" else ""
    x64 = platform.machine().lower() in ("amd64", "x86_64") and sys.maxsize > 2**32
    # On Linux the runtime is a copy of this interpreter.
    ours = sys.version_info[:2] == (3, 12) and sys.implementation.name == "cpython"
    if not x64 or not target or (target == "linux" and not ours):
        raise SileroError(UNSUPPORTED_SYSTEM)
    return target


def _fetch_package(root: Path, package: SileroPackage, downloads: _Downloads) -> dict[Path, Path]:
    """Download the missing and damaged files; return them by the path they belong to."""
    staged: dict[Path, Path] = {}
    for file in package.files:
        if verify_file(root, file):
            downloads.step()
            continue
        path = file_path(root, file)
        staged[path] = downloads.folder / path.name
        origins = MODEL_ORIGINS if file is package.model else PYPI_ORIGINS
        downloads.fetch(file.url, staged[path], origins, file.sha256, file.size)
    return staged


def _create_interpreter(
    generation: Path, source: dict[str, str] | None, downloads: _Downloads
) -> None:
    """Unpack the pinned interpreter; without a ``source`` copy the running one."""
    if source is not None:
        archive = downloads.folder / "python.tar.gz"
        downloads.fetch(source["url"], archive, PYTHON_ORIGINS, source["sha256"], None)
        _unpack_python(archive, generation, downloads.check)
        return
    import venv  # absent from some Windows embedded distributions

    venv.EnvBuilder(symlinks=False, with_pip=False).create(generation)
    downloads.step()


def _install_wheels(exe: Path, wheels: list[dict[str, Any]], downloads: _Downloads) -> None:
    tmp = downloads.folder
    house = tmp / "wheels"
    house.mkdir()
    pins: list[str] = []
    for item in wheels:
        name, version = item["name"].split("-")[:2]
        origins = TORCH_ORIGINS if name == "torch" else PYPI_ORIGINS
        downloads.fetch(
            item["url"], house / item["name"], origins, item["sha256"], item.get("size")
        )
        pins.append(f"{name}=={version} --hash=sha256:{item['sha256']}")
    requirements = tmp / "runtime.lock"
    requirements.write_text("\n".join(pins) + "\n", encoding="ascii")
    options = [
        "--isolated",
        "install",
        "--no-index",
        "--no-deps",
        "--no-input",
        "--disable-pip-version-check",
        "--no-compile",
        "--require-hashes",
        "--only-binary=:all:",
    ]
    command = [exe, "-I", "-c", _PIP_BOOTSTRAP, *options]
    command += ["--find-links", str(house), "-r", str(requirements)]
    _run(command, downloads.check, tmp, 600)
    downloads.step()


def _create_runtime(
    root: Path,
    target: str,
    lock: dict[str, Any],
    downloads: _Downloads,
    verify: Callable[[Path], None],
) -> str:
    """Build a runtime beside the active one, ``verify`` it and return its name."""
    generation = root / (_STAGE_PREFIX + uuid4().hex)
    generation.mkdir(mode=0o700)
    try:
        source = lock["python"] if target == "windows" else None
        _create_interpreter(generation, source, downloads)
        _install_wheels(_exe(generation), _wheels(lock, target), downloads)
        verify(generation)
        receipt = _tree_hash(generation, lock, downloads.check)
        (generation / _RECEIPT).write_text(receipt, encoding="ascii")
        downloads.check()
    except BaseException:
        shutil.rmtree(generation, ignore_errors=True)
        raise
    return generation.name


def _wheels(lock: dict[str, Any], target: str) -> list[dict[str, Any]]:
    return [wheel for wheel in lock["wheels"] if wheel["platform"] in (target, "any")]


def install(
    cache_dir: Path | str,
    package: SileroPackage = RU,
    *,
    accept_license: bool = False,
    on_progress: ProgressCallback | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> Path:
    """Opt-in, staged install. Previous runtime/model survive all validation failures."""
    if accept_license is not True:
        message = f"Для установки требуется согласие с лицензией Silero {package.licence}"
        raise ValueError(message)
    target = _target_system()
    root = _private_dir(Path(cache_dir).absolute())
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    check = check_cancelled or (lambda: None)
    lock = json.loads(
        files("lindoma.tts").joinpath("assets", "silero-runtime.json").read_text("utf8")
    )
    steps = len(package.files) + len(_wheels(lock, target)) + 2
    model = file_path(root, package.model)
    with _exclusive(root), tempfile.TemporaryDirectory(prefix="stage-", dir=root) as name:
        check()
        tmp = Path(name)
        downloads = _Downloads(tmp, steps, on_progress, check)
        staged = _fetch_package(root, package, downloads)

        def verify(runtime: Path) -> None:
            pin = package.model
            arguments = [str(staged.get(model, model)), pin.sha256, str(pin.size)]
            _run([_exe(runtime), "-I", "-B", "-c", _SMOKE, *arguments], check, tmp, 180)
            check()

        pointer = tmp / "active.txt"
        active = _generation(root)
        # A damaged model does not need the hundreds of MiB of untouched dependencies
        # again. Never probe a runtime that failed its receipt.
        if active is not None and _intact(active, lock, check):
            verify(active)
        else:
            created = _create_runtime(root, target, lock, downloads, verify)
            pointer.write_text(created, encoding="ascii")
        for path, download in staged.items():
            download.replace(path)
        if pointer.exists():
            pointer.replace(checked_cache_path(root, "active.txt"))
    if on_progress:
        on_progress(100, 0, 0)
    return model


def install_with_consent(
    cache_dir: Path,
    package: SileroPackage,
    on_progress: ProgressCallback,
    check_cancelled: Callable[[], None],
) -> None:
    """Install after the user accepted the licence in the catalog."""
    install(
        cache_dir,
        package,
        accept_license=True,
        on_progress=on_progress,
        check_cancelled=check_cancelled,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Установка официальной модели Silero и отдельной CPU-среды"
    )
    parser.add_argument(
        "--package",
        choices=PACKAGES,
        default="ru",
        help="ru: CC BY-NC-SA 4.0 (некоммерческая модель); cis: языки СНГ, MIT",
    )
    parser.add_argument(
        "--accept-license",
        action="store_true",
        help="Принимаю лицензию выбранного пакета",
    )
    parser.add_argument("--portable", type=Path, metavar="ROOT")
    args = parser.parse_args(argv)
    from lindoma.user_paths import UserDataPaths

    package = PACKAGES[args.package]
    up = UserDataPaths(args.portable, portable=args.portable is not None)
    try:
        install(up.cache_dir / "silero", package, accept_license=args.accept_license)
    except (OSError, ValueError, RuntimeError, DownloadError, tarfile.TarError) as exc:
        parser.exit(1, f"Silero: {exc}\n")
    sys.stdout.write(f"{package.title}: установлен, проверен локальный синтез.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
