"""Local data-only Kokoro imports; no code or model execution during import."""
from __future__ import annotations

from typing import TYPE_CHECKING, cast
from numpy.typing import NDArray
from lindoma.core.model_transport import CancelCheck

if TYPE_CHECKING:
    from lindoma.voices.model import Voice

import hashlib
import io
import json
import re
import os
import shutil
import struct
import stat
import tempfile
import zipfile
from dataclasses import replace
from pathlib import Path

import numpy as np

from lindoma.core.standalone_onnx import validate
from lindoma.core.model_transport import checked_cache_path

KEY = re.compile(r"[abefhijpz][fm]_[a-z0-9_]{1,22}", re.ASCII)
ID = re.compile(r"userkokoro-([a-f0-9]{64})-([a-z0-9_]{4,25})", re.ASCII)
MODEL_MAX, STYLES_MAX = 600 << 20, 100 << 20


def _cache(cache_dir: Path | str | None) -> Path:
    from lindoma.user_paths import current
    return Path(cache_dir) if cache_dir is not None else current().kokoro_cache_dir


def _redirect(p: Path) -> bool:
    return p.is_symlink() or getattr(p, "is_junction", lambda: False)()


def _copy(source: Path | str, dest: Path, limit: int, check: CancelCheck | None) -> str:
    src = Path(source)
    if _redirect(src) or not src.is_file() or not 0 < src.stat().st_size <= limit:
        raise ValueError("Invalid Kokoro file or size")
    digest = hashlib.sha256()
    with src.open("rb") as f, dest.open("xb") as out:
        import os
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError("Expected regular Kokoro file")
        while chunk := f.read(1 << 20):
            if check:
                check()
            if out.tell() + len(chunk) > min(limit, info.st_size):
                raise ValueError("Kokoro file too large")
            out.write(chunk)
            digest.update(chunk)
        if out.tell() != info.st_size:
            raise ValueError("Incomplete Kokoro file")
    return digest.hexdigest()


def _normalize(a: NDArray[np.float32]) -> NDArray[np.float32]:
    if (a.shape not in ((510, 1, 256), (511, 1, 256), (512, 1, 256))
            or a.dtype.str != "<f4" or not np.isfinite(a).all()):
        raise ValueError("Expected finite float32 Kokoro style [510..512,1,256]")
    # kokoro-onnx accepts up to 510 phonemes, i.e. uses row 510 (0-based).
    return np.concatenate((a, a[-1:]), axis=0) if len(a) == 510 else a


def _array(raw: bytes) -> NDArray[np.float32]:
    f = io.BytesIO(raw)
    version = np.lib.format.read_magic(f)
    if version not in ((1, 0), (2, 0)):
        raise ValueError("Unsupported NPY version")
    reader = np.lib.format.read_array_header_1_0 if version == (1, 0) else np.lib.format.read_array_header_2_0
    shape, _, dtype = reader(f)
    if (shape not in ((510, 1, 256), (511, 1, 256), (512, 1, 256))
            or dtype.str != "<f4" or len(raw) != f.tell() + shape[0] * 1024):
        raise ValueError("Expected float32 Kokoro style [510..512,1,256]")
    return _normalize(cast(NDArray[np.float32], np.load(io.BytesIO(raw), allow_pickle=False)))


def _preflight_zip(path: Path | str) -> None:
    # Numpy archives need no archive comment or split/ZIP64 central directory.
    # Bound the actual central directory before zipfile allocates its records.
    with Path(path).open("rb") as f:
        size = f.seek(0, 2)
        if not 22 <= size <= STYLES_MAX:
            raise ValueError("Invalid Kokoro archive size")
        f.seek(-22, 2)
        sig, disk, first, n, total, length, offset, comment = struct.unpack("<4s4H2LH", f.read(22))
        if (sig != b"PK\x05\x06" or disk or first or n != total or not 1 <= n <= 128
                or comment or length > 65536 or offset + length != size - 22):
            raise ValueError("Invalid Kokoro central directory")
        f.seek(offset)
        directory = f.read(length)
        pos = 0
        for _ in range(n):
            if pos + 46 > length or directory[pos:pos+4] != b"PK\x01\x02":
                raise ValueError("Invalid Kokoro central directory")
            pos += 46 + sum(struct.unpack_from("<HHH", directory, pos + 28))
        if pos != length:
            raise ValueError("Invalid Kokoro central directory")


def _styles(src: Path, original: Path, out: Path, check: CancelCheck | None) -> list[str]:
    # A standalone .npy or raw .bin voice must have its exact Kokoro speaker key.
    suffix = original.suffix.lower()
    if suffix == ".npy" or (suffix == ".bin" and not zipfile.is_zipfile(src)):
        if not KEY.fullmatch(original.stem) or src.stat().st_size > 600000:
            raise ValueError("Name standalone Kokoro styles like af_test.npy or af_test.bin")
        raw = src.read_bytes()
        if suffix == ".npy":
            array = _array(raw)
        else:
            if len(raw) not in tuple(n * 1024 for n in (510, 511, 512)):
                raise ValueError("Invalid raw Kokoro style size")
            array = _normalize(np.frombuffer(raw, dtype="<f4").reshape(-1, 1, 256))
        with zipfile.ZipFile(out, "w") as dst:
            with dst.open(zipfile.ZipInfo(original.stem + ".npy"), "w") as target:
                np.lib.format.write_array(target, array, allow_pickle=False)
        return [original.stem]
    if suffix not in (".npz", ".bin"):
        raise ValueError("Expected Kokoro .npz, .bin or .npy styles")
    _preflight_zip(src)
    keys: list[str] = []
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(out, "w") as dst:
        members = z.infolist()
        if not 1 <= len(members) <= 128:
            raise ValueError("Expected 1..128 styles")
        for item in sorted(members, key=lambda x: x.filename):
            if check:
                check()
            name = item.filename.removesuffix(".npy")
            if (not KEY.fullmatch(name) or item.filename != name + ".npy" or name in keys
                    or item.file_size > 600000 or item.compress_type not in
                    (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError("Invalid or duplicate Kokoro style")
            with z.open(item) as f:
                arr = _array(f.read(600001))
            with dst.open(zipfile.ZipInfo(item.filename), "w") as target:
                np.lib.format.write_array(target, arr, allow_pickle=False)
            keys.append(name)
    return keys


def _root(cache: Path) -> Path:
    root = cache / "custom-packs"
    if _redirect(cache) or _redirect(root) or root.resolve().parent != cache.resolve():
        raise ValueError("Invalid Kokoro cache")
    return root


def _hash(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _digest(model: Path, styles: Path) -> str:
    return hashlib.sha256((_hash(model) + _hash(styles)).encode("ascii")).hexdigest()


def import_kokoro_pack(model_path: Path | str | None, styles_path: Path | str, *, check_cancelled: CancelCheck | None=None, cache_dir: Path | str | None=None) -> list[str]:
    """Import one compatible ONNX/styles pair or styles for installed official ONNX."""
    from lindoma.core.settings_store import _writer_lock
    from lindoma.tts.kokoro_engine import MODEL_FILENAME
    cache = _cache(cache_dir)
    root = _root(cache)
    root.mkdir(exist_ok=True, parents=True)
    model = Path(model_path) if model_path else checked_cache_path(cache, MODEL_FILENAME)
    if model.suffix.lower() != ".onnx":
        raise ValueError("Select Kokoro .onnx")
    with _writer_lock(root / "import"):
        return _import_locked(root, model, Path(styles_path), not model_path, check_cancelled)


IMPORT_BUDGET = 1536 << 20


def _import_locked(root: Path, model: Path, styles_path: Path, official: bool, check_cancelled: CancelCheck | None) -> list[str]:
    from lindoma.tts.kokoro_engine import MODEL_BYTES, MODEL_SHA256
    sizes: list[int] = []
    for path, cap in ((model, MODEL_MAX), (styles_path, STYLES_MAX)):
        st = path.lstat()
        if _redirect(path) or not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= cap:
            raise ValueError("Invalid Kokoro file or size")
        sizes.append(st.st_size)
    # Reserve normalized output (up to 128 bounded styles), both staging
    # copies and filesystem overhead. Include abandoned staging directories.
    needed = sum(sizes) + (70 << 20)
    used = 0
    for parent, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(parent) / name
            if _redirect(path):
                raise ValueError("Invalid Kokoro cache entry")
            used += path.lstat().st_size
    if used + needed > IMPORT_BUDGET or shutil.disk_usage(root).free < needed + (32 << 20):
        raise ValueError("Kokoro import exceeds cache quota or available disk space")
    if official and sizes[0] != MODEL_BYTES:
        raise ValueError("Install the official Kokoro model or select a local ONNX")
    with tempfile.TemporaryDirectory(dir=root, prefix=".import-") as stage:
        pack = Path(stage) / "pack"
        pack.mkdir()
        mh = _copy(model, pack / "model.onnx", sizes[0], check_cancelled)
        if official and mh != MODEL_SHA256:
            raise ValueError("Official Kokoro model checksum mismatch")
        validate(pack / "model.onnx", engine="kokoro", pinned_kokoro=(mh == MODEL_SHA256))
        src = pack / "selected"
        _copy(styles_path, src, sizes[1], check_cancelled)
        voices = pack / "styles.npz"
        try:
            keys = _styles(src, Path(styles_path), voices, check_cancelled)
        except (zipfile.BadZipFile, EOFError) as exc:
            raise ValueError("Invalid Kokoro style archive") from exc
        src.unlink(missing_ok=True)
        digest = hashlib.sha256((mh + _hash(voices)).encode("ascii")).hexdigest()
        (pack / "voices.json").write_text(json.dumps(keys), encoding="ascii")
        if check_cancelled:
            check_cancelled()
        final = root / digest
        try:
            pack.rename(final)
        except OSError:
            if not final.is_dir() or _redirect(final):
                raise
            if _keys(final) != keys or _digest(final / "model.onnx", final / "styles.npz") != digest:
                raise ValueError("Corrupt existing Kokoro pack")
        return [f"userkokoro-{digest}-{key}" for key in keys]


def _keys(pack: Path) -> list[str]:
    try:
        if _redirect(pack) or not pack.is_dir() or not re.fullmatch("[0-9a-f]{64}", pack.name):
            return []
        for n, cap in (("model.onnx", MODEL_MAX), ("styles.npz", STYLES_MAX), ("voices.json", 8192)):
            p = checked_cache_path(pack, n)
            if _redirect(p) or not p.is_file() or not 0 < p.stat().st_size <= cap:
                return []
        keys = json.loads((pack / "voices.json").read_text(encoding="ascii"))
        if (isinstance(keys, list) and 1 <= len(keys) <= 128
                and all(isinstance(k, str) and KEY.fullmatch(k) for k in keys)
                and len(set(keys)) == len(keys)):
            return cast(list[str], keys)
    except (OSError, ValueError, RecursionError):
        pass
    return []


def verify_cached_styles(path: Path | str) -> set[str]:
    """Do not infer from a manually replaced or malformed cache archive."""
    _preflight_zip(path)
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        if not 1 <= len(members) <= 128:
            raise ValueError("Invalid Kokoro style inventory")
        keys: set[str] = set()
        for item in members:
            name = item.filename.removesuffix(".npy")
            if (not KEY.fullmatch(name) or item.filename != name + ".npy" or name in keys
                    or item.file_size > 600000 or item.compress_type not in
                    (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError("Invalid Kokoro style archive")
            with archive.open(item) as f:
                _array(f.read(600001))
            keys.add(name)
        return keys

def resolve(voice_id: str, cache_dir: Path | str | None=None) -> tuple[Path, Path, str]:
    match = ID.fullmatch(voice_id)
    if not match:
        raise ValueError("Unknown custom Kokoro voice")
    digest, key = match.groups()
    pack = _root(_cache(cache_dir)) / digest
    if key not in _keys(pack):
        raise ValueError("Unknown custom Kokoro voice")
    return pack / "model.onnx", pack / "styles.npz", key


def list_custom_voices(cache_dir: Path | str | None=None) -> list[Voice]:
    from lindoma.tts.kokoro_engine import _build_kokoro_voice
    try:
        root = _root(_cache(cache_dir))
        if not root.is_dir():
            return []
        return [replace(_build_kokoro_voice(k, True), id=f"userkokoro-{p.name}-{k}",
                        name=f"{k} · {p.name[:8]}", tags=("local-custom", "neural"))
                for p in sorted(root.iterdir()) for k in _keys(p)]
    except (OSError, ValueError):
        return []
