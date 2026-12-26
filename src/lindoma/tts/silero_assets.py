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
from lindoma.tts.silero_offline_kit import (
    OfflineKitError,
    OfflineKitPlatformError,
    bundled_v56_kit,
    stage_kit,
)
from lindoma.tts.silero_worker import CIS_BYTES, CIS_SHA256, CIS_SPEAKERS, SPEAKERS

CIS_URL = "https://models.silero.ai/models/tts/ru/v5_cis_base_nostress.pt"
_STRESS_WHEEL = {
    "name": "silero_stress-1.5-py3-none-any.whl",
    "url": "https://files.pythonhosted.org/packages/d4/ca/e5af7cf4f85a1422824463ab885880f00ab39e0fe9589342eadfc98862de/silero_stress-1.5-py3-none-any.whl",
    "size": 38701152,
    "sha256": "408e333e67ebb407be656f32e8d5c46ad811c2598ebdbaed0e627ee980579e4a",
    "platform": "any",
}


def is_cis(voice_id):
    if voice_id is None or voice_id in tuple("silero_ru_" + s for s in SPEAKERS):
        return False
    if voice_id in tuple("silero_cis_" + s for s in CIS_SPEAKERS):
        return True
    raise ValueError("Unknown Silero voice ID")


def _runtime_lock(cis):
    lock = json.loads(
        files("lindoma.tts").joinpath("assets", "silero-runtime.json").read_text("utf8")
    )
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
    return {**lock, "runtime_backend": "cuda-cu132-v1", "wheels": wheels}


MODEL_URL = "https://models.silero.ai/models/tts/ru/v5_6_ru.pt"
# Independently published pin, not a publisher signature. Only official bytes
# matching this fingerprint can enter the built-in model slot (see docs/silero-supply.md).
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


def _is_redirect(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def _private_dir(path):
    if _is_redirect(path):
        raise ValueError("Silero cache/runtime directory must not be a link or junction")
    return path


def model_path(cache_dir, voice_id=None):
    return checked_cache_path(
        _private_dir(Path(cache_dir)),
        "v5_cis_base_nostress.pt" if is_cis(voice_id) else "v5_6_ru.pt",
    )


def _profile_root(cache_dir, cis, device="cpu"):
    # Different private runtime and integrity receipt; untouched v5.6 need not reinstall.
    namespace = Path(cache_dir) / "cis-nostress-v1" if cis else Path(cache_dir)
    if device == "cuda":
        namespace = namespace / "cuda-cu132-v1"
    elif device != "cpu":
        raise ValueError("Unsupported Silero runtime")
    return _runtime_root(namespace)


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


def _runtime_root(cache_dir):
    # Never execute from a movable portable ZIP. Store the executable AND its
    # installation receipt in a profile-private location. Existing caches need repair.
    home = Path.home()
    base = home / ("AppData/Local" if os.name == "nt" else ".local/share")
    key = hashlib.sha256(os.fsencode(str(Path(cache_dir).absolute()))).hexdigest()
    root = base / "Lindoma-Silero" / key
    for part in (base / "Lindoma-Silero", root):
        _private_dir(part)
        if os.name != "nt" and part.exists():
            st = part.stat()
            if st.st_uid != os.getuid() or st.st_mode & 0o022:
                raise ValueError("Unsafe Silero runtime directory")
    return root


def verified_python(cache_dir, voice_id=None, *, device="cpu", check_cancelled=None):
    cis = is_cis(voice_id)
    root = _profile_root(cache_dir, cis, device)
    generation = _generation(root)
    lock = _lock_for(cis, device)
    if not _intact(generation, lock, check_cancelled or (lambda: None)):
        raise ValueError("Silero runtime integrity check failed; reinstall the optional runtime")
    return _exe(generation)


def python_path(cache_dir, voice_id=None, *, device="cpu"):
    """Fixed private executable, never guesses a system executable on PATH."""
    cache_dir = _profile_root(cache_dir, is_cis(voice_id), device)
    generation = _generation(cache_dir)
    if generation is None:
        # Nonexistent name is for diagnostics only; never execute an uncommitted runtime.
        return cache_dir / "active.txt" / ("python.exe" if os.name == "nt" else "python")
    path = _exe(generation)
    if _is_redirect(path):
        raise ValueError("Silero worker must not be a link")
    return path


def verify_model(path, voice_id=None):
    cis = is_cis(voice_id)
    path = Path(path)
    try:
        checked_cache_path(path.parent, path.name)
        with path.open("rb") as stream:
            st = os.fstat(stream.fileno())
            if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= MODEL_MAX_BYTES:
                return False
            return (not cis or st.st_size == CIS_BYTES) and hashlib.file_digest(
                stream, "sha256"
            ).hexdigest() == (CIS_SHA256 if cis else MODEL_SHA256)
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
        TEMP=str(cwd),
        TMP=str(cwd),
        TMPDIR=str(cwd),
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    check()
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

_SMOKE = """import hashlib, os, sys
def offline(event, args):
    if event in ("socket.connect","socket.bind","socket.sendto","socket.getaddrinfo"):
        raise PermissionError("offline synthesis")
sys.addaudithook(offline)
import torch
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
        dirs[:] = sorted(dirs)
        for name in sorted([*dirs, *filenames]):
            path = Path(directory) / name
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
                content = hashlib.sha256()
                with path.open("rb") as f:
                    while data := f.read(1024 * 1024):
                        check()
                        content.update(data)
                digest.update(content.digest())
            else:
                raise ValueError("Unexpected special file in Silero runtime")
    return digest.hexdigest()


def _raise(error):
    raise error


def _receipt_digest(generation):
    if generation is not None and generation.is_dir():
        receipt = checked_cache_path(generation.parent, generation.name + ".sha256")
        if not receipt.is_file() or receipt.stat().st_size != 64:
            return None
        with receipt.open("rb") as stream:
            value = stream.read(65)
        if re.fullmatch(b"[a-f0-9]{64}", value):
            return value.decode("ascii")
    return None


def has_runtime_receipt(cache_dir, voice_id, *, device="cpu"):
    """Cheap catalog readiness hint only; verified_python hashes the tree before launch."""
    try:
        generation = _generation(_profile_root(cache_dir, is_cis(voice_id), device))
        return _receipt_digest(generation) is not None
    except (OSError, ValueError):
        return False


def _intact(generation, lock, check):
    try:
        expected = _receipt_digest(generation)
        return expected is not None and _tree_hash(generation, lock, check) == expected
    except (OSError, UnicodeError, ValueError):
        return False


def _install_target():
    return "windows" if os.name == "nt" else "linux" if sys.platform == "linux" else ""


def install_cuda(
    cache_dir,
    *,
    accept_license=False,
    voice_id=None,
    on_progress=None,
    check_cancelled=None,
    on_stage=None,
):
    """Explicit, separate Windows GPU installer; never called by synthesis or Auto."""
    return install(
        cache_dir,
        accept_license=accept_license,
        voice_id=voice_id,
        on_progress=on_progress,
        check_cancelled=check_cancelled,
        on_stage=on_stage,
        _device="cuda",
    )


def install(
    cache_dir,
    *,
    accept_license=False,
    on_progress=None,
    check_cancelled=None,
    voice_id=None,
    on_stage=None,
    local_model=None,
    legacy_cache=None,
    offline_kit=None,
    _device="cpu",
):
    """Opt-in, staged install. Previous runtime/model survive all validation failures."""
    cis = is_cis(voice_id)
    if accept_license is not True:
        raise ValueError(
            "Для установки требуется согласие с лицензией Silero "
            + ("MIT" if cis else "CC BY-NC-SA 4.0")
        )
    if _device not in ("cpu", "cuda") or (_device == "cuda" and offline_kit is not None):
        raise ValueError("Unsupported Silero runtime")
    if offline_kit is None and not cis and _device == "cpu":
        offline_kit = bundled_v56_kit()
    if offline_kit is not None and (cis or local_model is not None):
        raise OfflineKitError(
            "Local kit is a complete Silero v5.6 package; do not combine other sources"
        )
    machine = platform.machine().lower()
    target = _install_target()
    if _device == "cuda" and target != "windows":
        raise ValueError("Silero CUDA runtime requires Windows x64")
    if offline_kit is not None and (
        target != "windows" or machine not in ("amd64", "x86_64") or struct.calcsize("P") != 8
    ):
        raise OfflineKitPlatformError("The included Silero v5.6 CPU runtime requires Windows x64")
    if machine not in ("amd64", "x86_64") or not target or struct.calcsize("P") != 8:
        raise RuntimeError("Пакет Silero доступен для Windows x64 и Linux x86_64")
    if target == "linux" and (
        sys.version_info[:2] != (3, 12) or sys.implementation.name != "cpython"
    ):
        raise RuntimeError("Для изолированной среды Silero под Linux требуется CPython 3.12")
    root = _private_dir(Path(cache_dir).absolute())
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    check = check_cancelled or (lambda: None)
    lock = _lock_for(cis, _device)
    wheels = [w for w in lock["wheels"] if w["platform"] in (target, "any")]
    steps = len(wheels) + 4
    idx = 0

    def stage(code, component=""):
        check()
        if on_stage is not None:
            on_stage(code, component)
        if on_progress is not None:
            on_progress(min(99, 100 * idx / steps), 0, 0)

    offline_sources = {}

    def fetch(url, dest, origins, digest, size=None, limit=500 * 1024**2):
        nonlocal idx

        def report(pct, mb, total_mb):
            if on_progress:
                on_progress(100 * (idx + pct / 100) / steps, mb, total_mb)

        if offline_kit is not None:
            # Only private, verified input copies. Missing component is terminal:
            # no network, system Python, external script or caller-provided mirror.
            source = offline_sources.get(url)
            if source is None:
                raise OfflineKitError("Required verified offline component is missing")
            check()
            source.replace(dest)
        else:
            stream_artifact(
                url,
                dest,
                origins=origins,
                expected_sha256=digest,
                expected_size=size,
                max_bytes=limit,
                check_cancelled=check,
                on_progress=report,
                pinned_runtime_transfer=True,
            )
        idx += 1

    runtime_root = _profile_root(root, cis, _device)
    runtime_root.mkdir(parents=True, mode=0o700, exist_ok=True)
    # Share the previous private CPU lock: both runtimes use the same validated
    # model/pending slot and must not race each other or older CPU installers.
    lock_root = _profile_root(root, cis)
    lock_root.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (
        _exclusive(lock_root),
        tempfile.TemporaryDirectory(prefix="stage-", dir=runtime_root) as tmp,
        tempfile.TemporaryDirectory(prefix="stage-", dir=root) as model_tmp,
    ):
        check()
        tmp = Path(tmp)
        stage_model = Path(model_tmp) / "model.pt"
        model = model_path(root, voice_id)
        stage("verify", model.name)
        # Pending bytes are never a readiness marker or an executable entry point.
        # Publish only after probing a digest-verified model and private runtime.
        pending = checked_cache_path(root, "pending-" + model.name)
        if (
            offline_kit is None
            and local_model is None
            and not cis
            and legacy_cache is not None
            and Path(legacy_cache).absolute() != root
        ):
            candidate = Path(legacy_cache).absolute() / model.name
            if not verify_model(model, voice_id) and verify_model(candidate, voice_id):
                local_model = candidate
        if offline_kit is not None:
            offline_sources = stage_kit(
                offline_kit,
                tmp,
                stage_model,
                lock,
                model_name=model.name,
                model_digest=MODEL_SHA256,
                model_size=MODEL_BYTES,
                model_limit=MODEL_MAX_BYTES,
                check=check,
                component=stage,
            )
            chosen_model = stage_model
            idx += 1
        elif local_model is not None:
            _copy_pinned_model(local_model, stage_model, voice_id, check)
            stage_model.replace(pending)
            chosen_model = pending
            idx += 1
        elif verify_model(model, voice_id):
            chosen_model = model
            idx += 1
        elif verify_model(pending, voice_id):
            chosen_model = pending
            idx += 1
        else:
            stage("model", model.name)
            fetch(
                CIS_URL if cis else MODEL_URL,
                stage_model,
                MODEL_ORIGINS,
                CIS_SHA256 if cis else MODEL_SHA256,
                CIS_BYTES if cis else MODEL_BYTES,
                MODEL_MAX_BYTES,
            )
            check()
            stage_model.replace(pending)
            chosen_model = pending

        def probe(exe):
            stage("probe", model.name)
            if _device == "cuda":
                speaker = (
                    voice_id.removeprefix("silero_cis_")
                    if cis
                    else (voice_id or "silero_ru_aidar").removeprefix("silero_ru_")
                )
                cmd = [
                    exe,
                    "-I",
                    "-B",
                    str(Path(__file__).with_name("silero_worker.py").resolve()),
                    str(chosen_model),
                    CIS_SHA256 if cis else MODEL_SHA256,
                    str(CIS_BYTES if cis else MODEL_BYTES or 0),
                    str(CIS_BYTES if cis else MODEL_MAX_BYTES),
                    "--probe-cuda",
                    speaker,
                ]
            elif cis:
                cmd = [
                    exe,
                    "-I",
                    "-B",
                    str(Path(__file__).with_name("silero_worker.py").resolve()),
                    str(chosen_model),
                    CIS_SHA256,
                    str(CIS_BYTES),
                    str(CIS_BYTES),
                    "--probe",
                    voice_id.removeprefix("silero_cis_"),
                ]
            else:
                cmd = [
                    exe,
                    "-I",
                    "-B",
                    "-c",
                    _SMOKE,
                    str(chosen_model),
                    MODEL_SHA256,
                    str(MODEL_MAX_BYTES),
                ]
            _run(cmd, check, tmp, 180)

        runtime_label = "CUDA runtime" if _device == "cuda" else "CPU runtime"
        stage("verify", runtime_label)
        active = _generation(runtime_root)
        if _intact(active, lock, check):
            # Repair a corrupt model without re-downloading hundreds of MiB of
            # untouched dependencies. Never probe a runtime that failed its receipt.
            probe(_exe(active))
            check()
            stage("publish")
            if chosen_model in (pending, stage_model):
                chosen_model.replace(model_path(root, voice_id))
            if on_progress:
                on_progress(100, 0, 0)
            return model
        if _device == "cuda":
            from lindoma.tts.silero_cuda_assets import require_cuda_space, validate_cuda_wheel

            require_cuda_space(runtime_root)
        generation = runtime_root / (_STAGE_PREFIX + uuid4().hex)
        generation.mkdir(mode=0o700)
        published = False
        try:
            if target == "windows":
                archive = tmp / "python.tar.gz"
                info = lock["python"]
                stage("runtime", "CPython")
                fetch(info["url"], archive, PYTHON_ORIGINS, info["sha256"], limit=60 * 1024**2)
                stage("unpack", "CPython")
                _unpack_python(archive, generation, check)
            else:
                import venv  # absent from some Windows embedded distributions

                stage("install", "CPython")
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
                stage("wheel", pkg)
                cuda_torch = _device == "cuda" and pkg == "torch"
                fetch(
                    item["url"],
                    house / item["name"],
                    origins,
                    item["sha256"],
                    item.get("size"),
                    limit=item["size"] if cuda_torch else 500 * 1024**2,
                )
                if cuda_torch:
                    stage("verify", "torch CUDA")
                    validate_cuda_wheel(house / item["name"], check_cancelled=check)
                pins.append(f"{pkg}=={version} --hash=sha256:{item['sha256']}")
            req = tmp / "runtime.lock"
            req.write_text("\n".join(pins) + "\n", encoding="ascii")
            stage("install", "PyTorch CUDA" if _device == "cuda" else "PyTorch CPU")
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
                    "--no-cache-dir",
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
                1200 if _device == "cuda" else 600,
            )
            if _device == "cuda":
                _run(
                    [
                        exe,
                        "-I",
                        "-B",
                        "-c",
                        _PIP_BOOTSTRAP,
                        "--isolated",
                        "--disable-pip-version-check",
                        "check",
                    ],
                    check,
                    tmp,
                    180,
                )
            idx += 1
            probe(exe)
            check()
            stage("verify", runtime_label)
            tree = _tree_hash(generation, lock, check)
            with (runtime_root / (generation.name + ".sha256")).open(
                "x", encoding="ascii"
            ) as receipt:
                receipt.write(tree)
            check()
            stage("publish")
            if chosen_model in (pending, stage_model):
                chosen_model.replace(model_path(root, voice_id))
            pointer = tmp / "active.txt"
            pointer.write_text(generation.name, encoding="ascii")
            pointer.replace(checked_cache_path(runtime_root, "active.txt"))
            published = True
            if on_progress:
                on_progress(100, 0, 0)
        finally:
            if not published:
                shutil.rmtree(generation, ignore_errors=True)
    return model_path(root, voice_id)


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
    parser.add_argument(
        "--offline-kit",
        type=Path,
        help="Activate a complete local Windows x64 v5.6 kit (no network)",
    )
    args = parser.parse_args(argv)
    from lindoma.user_paths import UserDataPaths, silero_cache_for

    up = UserDataPaths(args.portable, portable=args.portable is not None)
    try:
        install(
            silero_cache_for(paths=up),
            accept_license=args.accept_license,
            legacy_cache=up.cache_dir / "silero",
            offline_kit=args.offline_kit if args.offline_kit is not None else bundled_v56_kit(up),
        )
    except (OSError, ValueError, RuntimeError, DownloadError, tarfile.TarError) as exc:
        parser.exit(1, f"Silero: {exc}\n")
    print("Silero RU: установлен, проверен локальный синтез.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


class InvalidLocalModel(ValueError):
    """Sanitized GUI diagnostic; do not disclose the selected local path."""

    code = "invalid_local"


def _copy_pinned_model(source, staged, voice_id, check):
    cis = is_cis(voice_id)
    src = Path(source)
    if (
        str(src).startswith(("//", chr(92) * 2))
        or src.suffix.lower() != ".pt"
        or _is_redirect(src)
        or not src.is_file()
    ):
        raise InvalidLocalModel("Выберите обычный локальный файл модели Silero .pt")
    digest = hashlib.sha256()
    size = 0
    check()
    try:
        with src.open("rb") as reader, staged.open("xb") as writer:
            metadata = os.fstat(reader.fileno())
            if (
                not stat.S_ISREG(metadata.st_mode)
                or not 0 < metadata.st_size <= MODEL_MAX_BYTES
                or (cis and metadata.st_size != CIS_BYTES)
            ):
                raise InvalidLocalModel("Недопустимый размер файла Silero")
            while chunk := reader.read(1024 * 1024):
                check()
                size += len(chunk)
                if size > MODEL_MAX_BYTES:
                    raise InvalidLocalModel("Файл Silero слишком велик")
                digest.update(chunk)
                writer.write(chunk)
    except OSError as exc:
        if isinstance(exc, InterruptedError):
            raise
        raise InvalidLocalModel("Не удалось прочитать или подготовить файл Silero") from None
    if size != metadata.st_size or digest.hexdigest() != (CIS_SHA256 if cis else MODEL_SHA256):
        raise InvalidLocalModel("Файл не совпадает с проверенной моделью Silero")
    check()


def import_local_model(
    cache_dir, source, *, accept_license=False, check_cancelled=None, voice_id=None
):
    """Stage an exact official model without network or execution; never create a runtime receipt."""
    cis = is_cis(voice_id)
    if accept_license is not True:
        raise ValueError(
            "Для импорта требуется согласие с лицензией Silero "
            + ("MIT" if cis else "CC BY-NC-SA 4.0")
        )
    root = _private_dir(Path(cache_dir).absolute())
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    check = check_cancelled or (lambda: None)
    with _exclusive(root), tempfile.TemporaryDirectory(prefix="stage-", dir=root) as tmp:
        staged = Path(tmp) / "model.pt"
        _copy_pinned_model(source, staged, voice_id, check)
        destination = model_path(root, voice_id)
        if not verify_model(destination, voice_id):
            staged.replace(destination)
        return destination


def custom_records(cache_dir):
    """Legacy portable trust receipts are untrusted and never activated."""
    return {}


def import_trusted_package(
    cache_dir, source, speakers, *, trust_executable=False, check_cancelled=None
):
    """Fail closed: torch.package deserialization executes arbitrary Python."""
    raise ValueError("Only the fingerprint-pinned official Silero RU package is supported.")
