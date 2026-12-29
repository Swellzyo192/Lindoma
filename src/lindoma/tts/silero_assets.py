"""Install a private, optional CPU runtime. No project dependency or startup download.

On Windows the worker has its own pinned CPython. Only this installer downloads
anything, or takes the same files from a folder that save_files() filled on another
computer; neither a system Python nor pip in Lindoma's interpreter is required.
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
from typing import TYPE_CHECKING, Any, NamedTuple
from uuid import uuid4

from lindoma.core.model_transport import DownloadError, checked_cache_path, stream_artifact
from lindoma.core.voice_pins import SILERO_CIS_MODEL, SILERO_STRESS, PinnedFile
from lindoma.tts.silero_errors import (
    FOLDER_INCOMPLETE,
    LONG_PATH,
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
# Our own pin, not a publisher signature (see docs/silero-supply.md).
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
_LONGEST_TORCH_PATH = 130
_INSTALL_LOCK = threading.Lock()


@dataclass(frozen=True)
class SileroPackage:
    """What one group of voices needs besides the runtime, which all packages share."""

    title: str
    licence: str
    licence_url: str
    model: PinnedFile
    accentor: PinnedFile | None = None

    @property
    def files(self) -> tuple[PinnedFile, ...]:
        return (self.model,) if self.accentor is None else (self.model, self.accentor)


RU = SileroPackage(
    "Silero RU",
    "CC BY-NC-SA 4.0",
    "https://creativecommons.org/licenses/by-nc-sa/4.0/",
    PinnedFile(MODEL_URL, MODEL_BYTES, MODEL_SHA256),
)
CIS = SileroPackage(
    "Silero CIS",
    "MIT",
    "https://github.com/snakers4/silero-models/blob/master/LICENSE_CIS",
    SILERO_CIS_MODEL,
    SILERO_STRESS,
)
PACKAGES = {"ru": RU, "cis": CIS}


def _is_redirect(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def _private_dir(path: Path) -> Path:
    if _is_redirect(path):
        raise ValueError("Silero cache/runtime directory must not be a link or junction")
    return path


def file_path(cache_dir: Path | str, file: PinnedFile) -> Path:
    return checked_cache_path(_private_dir(Path(cache_dir)), _file_name(file))


def _file_name(file: PinnedFile) -> str:
    return file.url.rpartition("/")[2]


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
    if not name.startswith(_STAGE_PREFIX) or not name.removeprefix(_STAGE_PREFIX).isalnum():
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
        # A nonexistent path for diagnostics: never execute an uncommitted runtime.
        return cache_dir / "active.txt" / ("python.exe" if os.name == "nt" else "python")
    path = _exe(generation)
    if _is_redirect(path):
        raise ValueError("Silero worker must not be a link")
    return path


def _is_exact(path: Path, size: int | None, sha256: str) -> bool:
    try:
        with path.open("rb") as stream:
            st = os.fstat(stream.fileno())
            if not stat.S_ISREG(st.st_mode) or size not in (None, st.st_size):
                return False
            return hashlib.file_digest(stream, "sha256").hexdigest() == sha256
    except OSError:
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
    # No system PYTHONPATH, pip configuration or inherited chat secrets.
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


# pip comes from ensurepip's bundled wheel, offline; some Linux distributions need python3.12-venv.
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


def runtime_matches_lock(generation: Path, lock: dict[str, Any]) -> bool:
    """Verify a runtime receipt against the requested lock without running Python."""
    return _intact(generation, lock, lambda: None)


class Transfer(NamedTuple):
    """Where the files of an installation come from and who hears about it."""

    on_progress: ProgressCallback | None = None
    check: Callable[[], None] = lambda: None  # raises when the user cancelled
    source: Path | None = None  # a folder of save_files(), used instead of the network


_NETWORK = Transfer()


class _Artifact(NamedTuple):
    name: str  # in the temporary folder and in a folder of save_files()
    url: str
    sha256: str
    size: int | None
    origins: frozenset[str]


class _Downloads:
    """Fetches the files of one installation and reports them as a single progress."""

    def __init__(self, folder: Path, steps: int, transfer: Transfer) -> None:
        self.folder = folder
        self.check = transfer.check
        self._steps = steps
        self._done = 0
        self._on_progress = transfer.on_progress
        self._source = transfer.source

    def step(self) -> None:
        """Count a step that needed no download."""
        self._done += 1

    def fetch(self, artifact: _Artifact) -> Path:
        dest = self.folder / artifact.name
        if self._source is not None:
            self._copy(self._source / artifact.name, dest, artifact)
        else:
            stream_artifact(
                artifact.url,
                dest,
                origins=artifact.origins,
                expected_sha256=artifact.sha256,
                expected_size=artifact.size,
                max_bytes=_MAX_DOWNLOAD,
                check_cancelled=self.check,
                on_progress=self._report,
            )
        self.step()
        return dest

    def _report(self, pct: float, mb: float, total_mb: float) -> None:
        if self._on_progress:
            self._on_progress(100 * (self._done + pct / 100) / self._steps, mb, total_mb)

    def _copy(self, source: Path, dest: Path, artifact: _Artifact) -> None:
        """Copy and check the copy: the file in the user's folder may change meanwhile."""
        try:
            _private_dir(source.parent)
            if not stat.S_ISREG(source.lstat().st_mode):
                raise SileroError(FOLDER_INCOMPLETE)
        except (OSError, ValueError) as exc:
            raise SileroError(FOLDER_INCOMPLETE) from exc
        with source.open("rb") as reader, dest.open("wb") as writer:
            info = os.fstat(reader.fileno())
            size = info.st_size
            if (
                not stat.S_ISREG(info.st_mode)
                or not 0 < size <= _MAX_DOWNLOAD
                or artifact.size not in (None, size)
            ):
                raise SileroError(FOLDER_INCOMPLETE)
            while data := reader.read(1024 * 1024):
                self.check()
                if writer.tell() + len(data) > size:
                    raise SileroError(FOLDER_INCOMPLETE)
                writer.write(data)
                self._report(100 * writer.tell() / size, writer.tell() / 1e6, size / 1e6)
        if not _is_exact(dest, artifact.size, artifact.sha256):
            raise SileroError(FOLDER_INCOMPLETE)


def _target_system() -> str:
    """Return the platform of the wheels; SileroError when there are none."""
    target = "windows" if os.name == "nt" else "linux" if sys.platform == "linux" else ""
    x64 = platform.machine().lower() in ("amd64", "x86_64") and sys.maxsize > 2**32
    ours = sys.version_info[:2] == (3, 12) and sys.implementation.name == "cpython"
    if not x64 or not target or (target == "linux" and not ours):
        raise SileroError(UNSUPPORTED_SYSTEM)
    return target


def _package_artifacts(package: SileroPackage) -> list[_Artifact]:
    return [
        _Artifact(
            _file_name(file),
            file.url,
            file.sha256,
            file.size,
            MODEL_ORIGINS if file is package.model else PYPI_ORIGINS,
        )
        for file in package.files
    ]


def _python_artifact(source: dict[str, str]) -> _Artifact:
    return _Artifact("python.tar.gz", source["url"], source["sha256"], None, PYTHON_ORIGINS)


def _wheel_artifacts(lock: dict[str, Any], target: str) -> list[_Artifact]:
    return [
        _Artifact(
            wheel["name"],
            wheel["url"],
            wheel["sha256"],
            wheel.get("size"),
            TORCH_ORIGINS if wheel["name"].startswith("torch-") else PYPI_ORIGINS,
        )
        for wheel in lock["wheels"]
        if wheel["platform"] in (target, "any")
    ]


def _fetch_missing(path: Path, artifact: _Artifact, downloads: _Downloads) -> Path | None:
    """Return the new file for ``path``, None when the present one is good."""
    if _is_exact(path, artifact.size, artifact.sha256):
        downloads.step()
        return None
    return downloads.fetch(artifact)


def _create_interpreter(
    generation: Path, source: dict[str, str] | None, downloads: _Downloads
) -> None:
    """Unpack the pinned interpreter; without a ``source`` copy the running one."""
    if source is not None:
        archive = downloads.fetch(_python_artifact(source))
        _unpack_python(archive, generation, downloads.check)
        return
    import venv  # absent from some Windows embedded distributions

    venv.EnvBuilder(symlinks=False, with_pip=False).create(generation)
    downloads.step()


def _install_wheels(exe: Path, wheels: list[_Artifact], downloads: _Downloads) -> None:
    tmp = downloads.folder
    pins: list[str] = []
    for wheel in wheels:
        downloads.fetch(wheel)
        name, version = wheel.name.split("-")[:2]
        pins.append(f"{name}=={version} --hash=sha256:{wheel.sha256}")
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
    command += ["--find-links", str(tmp), "-r", str(requirements)]
    _run(command, downloads.check, tmp, 600)
    downloads.step()


def _check_path_length(root: Path) -> None:
    """Fail before the download when the files of the runtime cannot be created."""
    with tempfile.TemporaryDirectory(prefix=_STAGE_PREFIX, dir=root) as name:
        probe = Path(name) / "Lib" / "site-packages" / ("x" * _LONGEST_TORCH_PATH)
        try:
            probe.parent.mkdir(parents=True)
            probe.touch()
        except OSError as exc:
            raise SileroError(LONG_PATH) from exc


def _create_runtime(
    root: Path,
    target: str,
    lock: dict[str, Any],
    downloads: _Downloads,
    verify: Callable[[Path], None],
) -> str:
    """Build a runtime beside the active one, ``verify`` it and return its name."""
    generation = root / (_STAGE_PREFIX + uuid4().hex[:8])
    generation.mkdir(mode=0o700)
    try:
        source = lock["python"] if target == "windows" else None
        _create_interpreter(generation, source, downloads)
        _install_wheels(_exe(generation), _wheel_artifacts(lock, target), downloads)
        verify(generation)
        receipt = _tree_hash(generation, lock, downloads.check)
        (generation / _RECEIPT).write_text(receipt, encoding="ascii")
        downloads.check()
    except BaseException:
        shutil.rmtree(generation, ignore_errors=True)
        raise
    return generation.name


def _runtime_lock() -> dict[str, Any]:
    return json.loads(
        files("lindoma.tts").joinpath("assets", "silero-runtime.json").read_text("utf8")
    )


def _require_consent(package: SileroPackage, accepted: object) -> None:
    if accepted is not True:
        message = f"Для установки требуется согласие с лицензией Silero {package.licence}"
        raise ValueError(message)


def install(
    cache_dir: Path | str,
    package: SileroPackage = RU,
    *,
    accept_license: bool = False,
    transfer: Transfer = _NETWORK,
) -> Path:
    """Opt-in, staged install. Previous runtime/model survive all validation failures."""
    _require_consent(package, accept_license)
    target = _target_system()
    root = _private_dir(Path(cache_dir).absolute())
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    check = transfer.check
    lock = _runtime_lock()
    steps = len(package.files) + len(_wheel_artifacts(lock, target)) + 2
    model = file_path(root, package.model)
    with _exclusive(root), tempfile.TemporaryDirectory(prefix="stage-", dir=root) as name:
        check()
        _check_path_length(root)
        tmp = Path(name)
        downloads = _Downloads(tmp, steps, transfer)
        staged: dict[Path, Path] = {}
        for artifact in _package_artifacts(package):
            path = checked_cache_path(root, artifact.name)
            if download := _fetch_missing(path, artifact, downloads):
                staged[path] = download

        def verify(runtime: Path) -> None:
            pin = package.model
            arguments = [str(staged.get(model, model)), pin.sha256, str(pin.size)]
            _run([_exe(runtime), "-I", "-B", "-c", _SMOKE, *arguments], check, tmp, 180)
            check()

        pointer = tmp / "active.txt"
        active = _generation(root)
        # A damaged model does not need the dependencies (hundreds of MiB) again.
        if active is not None and _intact(active, lock, check):
            verify(active)
        else:
            created = _create_runtime(root, target, lock, downloads, verify)
            pointer.write_text(created, encoding="ascii")
        for path, download in staged.items():
            download.replace(path)
        if pointer.exists():
            pointer.replace(checked_cache_path(root, "active.txt"))
    if transfer.on_progress:
        transfer.on_progress(100, 0, 0)
    return model


def save_files(
    folder: Path,
    package: SileroPackage,
    target: str,
    *,
    accept_license: bool = False,
    transfer: Transfer = _NETWORK,
) -> None:
    """Fill a folder for install() on a computer without internet; nothing is executed."""
    _require_consent(package, accept_license)
    lock = _runtime_lock()
    artifacts = [*_package_artifacts(package), *_wheel_artifacts(lock, target)]
    if target == "windows":
        artifacts.append(_python_artifact(lock["python"]))
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="stage-", dir=folder) as tmp:
        downloads = _Downloads(Path(tmp), len(artifacts), transfer)
        for artifact in artifacts:
            path = folder / artifact.name
            if download := _fetch_missing(path, artifact, downloads):
                download.replace(path)
    notice = f"{package.title}: Silero Team, https://github.com/snakers4/silero-models\n"
    notice += f"{package.licence}: {package.licence_url}\n"
    (folder / f"{package.title} LICENSE.txt").write_text(notice, encoding="utf-8")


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
    parser.add_argument(
        "--from-folder", type=Path, metavar="FOLDER", help="Установить без сети из папки --save-to"
    )
    parser.add_argument(
        "--save-to",
        type=Path,
        metavar="FOLDER",
        help="Не устанавливать, а скачать файлы для компьютера без интернета",
    )
    parser.add_argument(
        "--system",
        choices=("windows", "linux"),
        default="windows",
        help="Система того компьютера, для --save-to",
    )
    args = parser.parse_args(argv)
    from lindoma.user_paths import UserDataPaths

    package = PACKAGES[args.package]
    up = UserDataPaths(args.portable, portable=args.portable is not None)
    try:
        if args.save_to:
            save_files(args.save_to, package, args.system, accept_license=args.accept_license)
            sys.stdout.write(f"{package.title}: файлы сохранены и проверены.\n")
            return 0
        install(
            up.cache_dir / "silero",
            package,
            accept_license=args.accept_license,
            transfer=Transfer(source=args.from_folder),
        )
    except (OSError, ValueError, RuntimeError, DownloadError, tarfile.TarError) as exc:
        parser.exit(1, f"Silero: {exc}\n")
    sys.stdout.write(f"{package.title}: установлен, проверен локальный синтез.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
