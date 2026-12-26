"""Pinned optional Windows x64 CPython 3.12 CUDA 13.2 wheel; no import/exec/network."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import zipfile
from email.parser import BytesParser
from pathlib import Path

CUDA_NAME = "torch-2.15.0+cu132-cp312-cp312-win_amd64.whl"
CUDA_URL = (
    "https://download-r2.pytorch.org/whl/cu132/torch-2.15.0%2Bcu132-cp312-cp312-win_amd64.whl"
)
CUDA_SHA256 = "14424b1514fc10a8a2352710234869c9af86a9223b582c3767b7512ec038f979"
CUDA_SIZE = 2108273925
CUDA_METADATA_SHA256 = "72d667b4f0f35bec11f5cff20d9cfe0b778089b1723502237f896d38ac066af0"
CUDA_EXPANDED = 3107414639
CUDA_WHEEL = dict(
    name=CUDA_NAME, url=CUDA_URL, sha256=CUDA_SHA256, size=CUDA_SIZE, platform="windows"
)
CUDA_ORIGINS = frozenset({"download-r2.pytorch.org", "download.pytorch.org"})
# Download + possible staging/installation copies + interpreter, other wheels and headroom.
CUDA_FREE_BYTES = CUDA_SIZE + 2 * CUDA_EXPANDED + 1024**3
_PREFIX = "torch-2.15.0+cu132.dist-info/"
_DEPS = frozenset(
    (
        "filelock",
        "typing-extensions>=4.13.0",
        "setuptools>=77.0.3",
        "sympy>=1.13.3",
        "networkx>=2.5.1",
        "jinja2",
        "fsspec>=0.8.5",
        'optree>=0.13.0; extra == "optree"',
        'opt-einsum>=3.3; extra == "opt-einsum"',
        'pyyaml; extra == "pyyaml"',
    )
)
_DLLS = frozenset(
    "torch/lib/" + name + ".dll"
    for name in ("torch_cuda", "c10_cuda", "cudart64_13", "cudnn64_9", "cublas64_13")
)


def require_cuda_space(path):
    where = Path(path).absolute()
    while not where.exists() and where != where.parent:
        where = where.parent
    if shutil.disk_usage(where).free < CUDA_FREE_BYTES:
        raise OSError("Insufficient free disk space for Silero CUDA (at least 9 GiB required)")


def _one(msg, key, value):
    return msg.get_all(key) == [value]


def validate_cuda_wheel(path, *, check_cancelled=None):
    """Revalidate bytes in private staging just before using pip; never import the wheel."""
    path = Path(path)
    if path.name != CUDA_NAME or path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        raise ValueError("Unexpected CUDA wheel path")
    check = check_cancelled or (lambda: None)
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Unexpected CUDA wheel type")
    with path.open("rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size != CUDA_SIZE:
            raise ValueError("Unexpected CUDA wheel size")
        digest = hashlib.sha256()
        while True:
            check()
            chunk = f.read(1024**2)
            if not chunk:
                break
            digest.update(chunk)
        if digest.hexdigest() != CUDA_SHA256:
            raise ValueError("CUDA wheel checksum mismatch")
        try:
            with zipfile.ZipFile(f) as z:
                entries = z.infolist()
                names = {x.filename for x in entries}
                if (
                    len(entries) > 16000
                    or len({n.casefold() for n in names}) != len(entries)
                    or sum(x.file_size for x in entries) > CUDA_EXPANDED
                    or not names >= _DLLS
                ):
                    raise ValueError("Invalid CUDA wheel directory")
                metas = {
                    n
                    for n in names
                    if n.casefold().endswith((".dist-info/metadata", ".dist-info/wheel"))
                }
                if metas != {_PREFIX + "METADATA", _PREFIX + "WHEEL"}:
                    raise ValueError("Unexpected CUDA dist-info entries")

                def header(name, limit):
                    info = z.getinfo(_PREFIX + name)
                    if not 0 < info.file_size <= limit or info.flag_bits & 1:
                        raise ValueError("Unexpected CUDA metadata size")
                    data = z.read(info)
                    if (
                        name == "METADATA"
                        and hashlib.sha256(data).hexdigest() != CUDA_METADATA_SHA256
                    ):
                        raise ValueError("CUDA METADATA checksum mismatch")
                    return BytesParser().parsebytes(data, headersonly=True)

                meta, wh = header("METADATA", 256 * 1024), header("WHEEL", 4096)
                deps = meta.get_all("Requires-Dist", [])
                if (
                    not _one(meta, "Name", "torch")
                    or not _one(meta, "Version", "2.15.0+cu132")
                    or not _one(meta, "Requires-Python", ">=3.11")
                    or len(deps) != len(_DEPS)
                    or set(deps) != _DEPS
                    or not _one(wh, "Tag", "cp312-cp312-win_amd64")
                    or not _one(wh, "Root-Is-Purelib", "false")
                ):
                    raise ValueError("Unexpected CUDA wheel metadata")
        except zipfile.BadZipFile as exc:
            raise ValueError("Invalid CUDA wheel") from exc
    check()
    return path
