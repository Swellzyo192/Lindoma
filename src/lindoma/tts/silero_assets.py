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
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from importlib.resources import files
from pathlib import Path, PurePosixPath
from uuid import uuid4

from lindoma.core.model_transport import DownloadError, checked_cache_path, stream_artifact
from lindoma.tts.silero_offline_kit import bundled_v56_kit, stage_kit, OfflineKitError, OfflineKitPlatformError
from lindoma.tts.silero_worker import CIS_SPEAKERS, CIS_SHA256, CIS_BYTES, SPEAKERS

MODEL_URL = "https://models.silero.ai/models/tts/ru/v5_6_ru.pt"
# Independently published pin, not a publisher signature. Only official HTTPS bytes
# matching this fingerprint can ever be loaded (see docs/silero-supply.md).
MODEL_SHA256 = "04cc9b1d08ce38bcaa9d02c488d80d3e6806d17f7eaa7c95982f36a3cbf50b2e"
MODEL_BYTES = None  # upstream has no signed exact-size manifest; never infer a size
MODEL_MAX_BYTES = 500 * 1024**2
MODEL_ORIGINS = frozenset({"models.silero.ai"})
PYTHON_ORIGINS = frozenset(
    {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
)
TORCH_ORIGINS = frozenset({"download-r2.pytorch.org", "download.pytorch.org"})
PYPI_ORIGINS = frozenset({"files.pythonhosted.org"})
_STAGE_PREFIX = "runtime-"
_GENERATION = re.compile(r"runtime-[0-9a-f]{32}\Z")
_INSTALL_LOCK = threading.Lock()


CIS_URL = "https://models.silero.ai/models/tts/ru/v5_cis_base_nostress.pt"
_STRESS_WHEEL = {
    "name": "silero_stress-1.5-py3-none-any.whl",
    "url": "https://files.pythonhosted.org/packages/d4/ca/e5af7cf4f85a1422824463ab885880f00ab39e0fe9589342eadfc98862de/silero_stress-1.5-py3-none-any.whl",
    "size": 38701152, "sha256": "408e333e67ebb407be656f32e8d5c46ad811c2598ebdbaed0e627ee980579e4a",
    "platform": "any",
}


def is_cis(voice_id):
    if voice_id is None or voice_id in tuple("silero_ru_" + s for s in SPEAKERS):
        return False
    if voice_id in tuple("silero_cis_" + s for s in CIS_SPEAKERS):
        return True
    raise ValueError("Unknown Silero voice ID")


def _runtime_lock(cis):
    lock = json.loads(files("lindoma.tts").joinpath("assets", "silero-runtime.json").read_text("utf8"))
    if cis:
        lock["wheels"].append(_STRESS_WHEEL.copy())
    return lock


def _lock_for(cis, device):
    lock = _runtime_lock(cis)
    if device == "cpu":
        return lock
    if device != "cuda":
        raise ValueError("Unsupported Silero runtime")
    from lindoma.tts.silero_cuda_assets import CUDA_WHEEL
    replaced = 0
    wheels = []
    for item in lock["wheels"]:
        if item["name"].startswith("torch-") and item["platform"] == "windows":
            wheels.append(dict(CUDA_WHEEL))
            replaced += 1
        else:
            wheels.append(item)
    if replaced != 1:
        raise ValueError("Unexpected Torch runtime lock")
    return {**lock, "runtime_backend":"cuda-cu132-v1", "wheels":wheels}



def _is_redirect(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def _private_dir(path):
    if _is_redirect(path):
        raise ValueError("Silero cache/runtime directory must not be a link or junction")
    return path




def model_path(cache_dir, voice_id=None):
    return checked_cache_path(_private_dir(Path(cache_dir)), "v5_cis_base_nostress.pt" if is_cis(voice_id) else "v5_6_ru.pt")


def _profile_root(cache_dir, cis, device="cpu"):
    # Different private runtime and integrity receipt; untouched v5.6 need not reinstall.
    namespace = Path(cache_dir)/"cis-nostress-v1" if cis else Path(cache_dir)
    if device == "cuda":
        namespace = namespace / "cuda-cu132-v1"
    elif device != "cpu":
        raise ValueError("Unsupported Silero runtime")
    return _runtime_root(namespace)


def _profile_root(cache_dir, cis, device="cpu"):
    # Different private runtime and integrity receipt; untouched v5.6 need not reinstall.
    namespace = Path(cache_dir)/"cis-nostress-v1" if cis else Path(cache_dir)
    if device == "cuda":
        namespace = namespace / "cuda-cu132-v1"
    elif device != "cpu":
        raise ValueError("Unsupported Silero runtime")
    return _runtime_root(namespace)

def model_path(cache_dir):
    return checked_cache_path(_private_dir(Path(cache_dir)), "v5_6_ru.pt")


def _generation(cache_dir):
    pointer = checked_cache_path(_private_dir(cache_dir), "active.txt")
    try:
        with pointer.open("rb") as handle:
            name = handle.read(64).decode("ascii").strip()
    except (OSError, UnicodeError):
        name = ""
    if not _GENERATION.fullmatch(name):
        return None
    return _private_dir(cache_dir / name)


def _exe(runtime):
    if os.name == "nt":
        return runtime / "python.exe"
    return _private_dir(runtime / "bin") / "python"


def python_path(cache_dir):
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


def verify_model(path):
    path = Path(path)
    try:
        checked_cache_path(path.parent, path.name)
        with path.open("rb") as stream:
            st = os.fstat(stream.fileno())
            if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= MODEL_MAX_BYTES:
                return False
            return hashlib.file_digest(stream, "sha256").hexdigest() == MODEL_SHA256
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


def _run(args, check, cwd, timeout):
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
    with subprocess.Popen(
        args,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
    ) as proc:
        try:
            deadline = time.monotonic() + timeout
            while proc.poll() is None:
                check()
                if time.monotonic() >= deadline:
                    raise RuntimeError("Истекло время проверки локального пакета Silero")
                time.sleep(0.08)
            if proc.returncode:
                raise RuntimeError(
                    f"Не удалось подготовить локальный пакет Silero (код {proc.returncode})"
                )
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
    assert 0 < os.fstat(f.fileno()).st_size <= int(sys.argv[3])
    assert hashlib.file_digest(f, 'sha256').hexdigest() == sys.argv[2]
    f.seek(0)
    m = torch.package.PackageImporter(f).load_pickle('tts_models', 'model')
    m.to(torch.device('cpu'))
    with torch.inference_mode():
        audio = m.apply_tts(text='Проверка.', speaker='aidar', sample_rate=24000)
    assert audio.numel() > 0 and torch.isfinite(audio).all() and audio.abs().max().item() > 0
"""


_RECEIPT = "runtime-tree.sha256"


def _tree_hash(root, lock, check):
    """Repair integrity for accidental cache damage (not a same-user trust boundary)."""
    digest = hashlib.sha256(json.dumps(lock, sort_keys=True).encode())
    for directory, dirs, filenames in os.walk(root, followlinks=False, onerror=_raise):
        check()
        dirs[:] = sorted(n for n in dirs if n != "__pycache__")
        for name in sorted([*dirs, *filenames]):
            path = Path(directory) / name
            if path == root / _RECEIPT or path.suffix == ".pyc":
                continue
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


def _raise(error):
    raise error


def _intact(generation, lock, check):
    if generation is None or not generation.is_dir():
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


def install(cache_dir, *, accept_license=False, on_progress=None, check_cancelled=None):
    """Opt-in, staged install. Previous runtime/model survive all validation failures."""
    if accept_license is not True:
        raise ValueError("Для установки требуется согласие с лицензией Silero CC BY-NC-SA 4.0")
    machine = platform.machine().lower()
    target = "windows" if os.name == "nt" else "linux" if sys.platform == "linux" else ""
    if machine not in ("amd64", "x86_64") or not target or struct.calcsize("P") != 8:
        raise RuntimeError("Пакет Silero доступен для Windows x64 и Linux x86_64")
    if target == "linux" and (
        sys.version_info[:2] != (3, 12) or sys.implementation.name != "cpython"
    ):
        raise RuntimeError("Для изолированной среды Silero под Linux требуется CPython 3.12")
    root = _private_dir(Path(cache_dir).absolute())
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    check = check_cancelled or (lambda: None)
    lock = json.loads(
        files("lindoma.tts").joinpath("assets", "silero-runtime.json").read_text("utf8")
    )
    wheels = [w for w in lock["wheels"] if w["platform"] in (target, "any")]
    steps = len(wheels) + 4
    idx = 0

    def fetch(url, dest, origins, digest, size=None, limit=500 * 1024**2):
        nonlocal idx

        def report(pct, mb, total_mb):
            if on_progress:
                on_progress(100 * (idx + pct / 100) / steps, mb, total_mb)

        stream_artifact(
            url,
            dest,
            origins=origins,
            expected_sha256=digest,
            expected_size=size,
            max_bytes=limit,
            check_cancelled=check,
            on_progress=report,
        )
        idx += 1

    with _exclusive(root), tempfile.TemporaryDirectory(prefix="stage-", dir=root) as tmp:
        check()
        tmp = Path(tmp)
        stage_model = tmp / "model.pt"
        model = model_path(root)
        if not verify_model(model):
            fetch(MODEL_URL, stage_model, MODEL_ORIGINS, MODEL_SHA256, MODEL_BYTES, MODEL_MAX_BYTES)
        else:
            idx += 1
        chosen_model = stage_model if stage_model.exists() else model
        active = _generation(root)
        if _intact(active, lock, check):
            # Repair a corrupt model without re-downloading hundreds of MiB of
            # untouched dependencies. Never probe a runtime that failed its receipt.
            _run(
                [
                    _exe(active),
                    "-I",
                    "-B",
                    "-c",
                    _SMOKE,
                    str(chosen_model),
                    MODEL_SHA256,
                    str(MODEL_MAX_BYTES),
                ],
                check,
                tmp,
                180,
            )
            check()
            if chosen_model == stage_model:
                stage_model.replace(model_path(root))
            if on_progress:
                on_progress(100, 0, 0)
            return model
        generation = root / (_STAGE_PREFIX + uuid4().hex)
        generation.mkdir(mode=0o700)
        published = False
        try:
            if target == "windows":
                archive = tmp / "python.tar.gz"
                info = lock["python"]
                fetch(info["url"], archive, PYTHON_ORIGINS, info["sha256"], limit=60 * 1024**2)
                _unpack_python(archive, generation, check)
            else:
                import venv  # absent from some Windows embedded distributions

                venv.EnvBuilder(symlinks=False, with_pip=False).create(generation)
                idx += 1
            exe = _exe(generation)
            house = tmp / "wheels"
            house.mkdir()
            pins = []
            for item in wheels:
                pkg, version, *_ = item["name"].split("-")
                origins = TORCH_ORIGINS if pkg == "torch" else PYPI_ORIGINS
                check()
                fetch(item["url"], house / item["name"], origins, item["sha256"], item.get("size"))
                pins.append(f"{pkg}=={version} --hash=sha256:{item['sha256']}")
            req = tmp / "runtime.lock"
            req.write_text("\n".join(pins) + "\n", encoding="ascii")
            _run(
                [
                    exe,
                    "-I",
                    "-c",
                    _PIP_BOOTSTRAP,
                    "--isolated",
                    "install",
                    "--no-index",
                    "--no-deps",
                    "--no-input",
                    "--disable-pip-version-check",
                    "--no-compile",
                    "--require-hashes",
                    "--only-binary=:all:",
                    "--find-links",
                    str(house),
                    "-r",
                    str(req),
                ],
                check,
                tmp,
                600,
            )
            idx += 1
            _run(
                [exe, "-I", "-c", _SMOKE, str(chosen_model), MODEL_SHA256, str(MODEL_MAX_BYTES)],
                check,
                tmp,
                180,
            )
            check()
            tree = _tree_hash(generation, lock, check)
            (generation / _RECEIPT).write_text(tree, encoding="ascii")
            check()
            if chosen_model == stage_model:
                stage_model.replace(model_path(root))
            pointer = tmp / "active.txt"
            pointer.write_text(generation.name, encoding="ascii")
            pointer.replace(checked_cache_path(root, "active.txt"))
            published = True
            if on_progress:
                on_progress(100, 0, 0)
        finally:
            if not published:
                shutil.rmtree(generation, ignore_errors=True)
    return model_path(root)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Установка официальной модели Silero RU и отдельной CPU-среды"
    )
    parser.add_argument(
        "--accept-license",
        action="store_true",
        help="Принимаю CC BY-NC-SA 4.0 (некоммерческая модель)",
    )
    parser.add_argument("--portable", type=Path, metavar="ROOT")
    args = parser.parse_args(argv)
    from lindoma.user_paths import UserDataPaths

    up = UserDataPaths(args.portable, portable=args.portable is not None)
    try:
        install(up.cache_dir / "silero", accept_license=args.accept_license)
    except (OSError, ValueError, RuntimeError, DownloadError, tarfile.TarError) as exc:
        parser.exit(1, f"Silero: {exc}\n")
    print("Silero RU: установлен, проверен локальный синтез.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
