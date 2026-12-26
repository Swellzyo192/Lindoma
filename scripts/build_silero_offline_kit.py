"""Build the official Windows Silero v5.6 data kit without running its models or wheels."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from lindoma.core.model_transport import stream_artifact
from lindoma.tts import silero_assets as assets
from lindoma.user_paths import silero_cache_for

KIT = "silero-v56-offline"
PREFIX = "Lindoma-Portable-Silero-v56"
NOTICE = (
    "Silero v5.6 Russian TTS · Silero Team. Model weights: CC BY-NC-SA 4.0.\n"
    "https://github.com/snakers4/silero-models\nhttps://creativecommons.org/licenses/by-nc-sa/4.0/\n"
    "No commercial use under this licence. Bundled Python and wheels retain their own licences.\n"
)
MiB = 1024**2


@dataclass(frozen=True)
class Artifact:
    rel: str
    url: str
    digest: str
    size: int | None
    cap: int
    origins: frozenset


def artifacts():
    lock = assets._runtime_lock(False)
    py = lock["python"]
    rows = [
        Artifact(
            "v5_6_ru.pt",
            assets.MODEL_URL,
            assets.MODEL_SHA256,
            assets.MODEL_BYTES,
            assets.MODEL_MAX_BYTES,
            assets.MODEL_ORIGINS,
        ),
        Artifact(
            "python.tar.gz",
            py["url"],
            py["sha256"],
            py.get("size"),
            60 * MiB,
            assets.PYTHON_ORIGINS,
        ),
    ]
    for w in lock["wheels"]:
        if w["platform"] not in ("windows", "any"):
            continue
        name = w["name"]
        if not re.fullmatch(r"[a-zA-Z0-9._+\-]+\.whl", name):
            raise ValueError("Invalid locked wheel")
        rows.append(
            Artifact(
                "wheels/" + name,
                w["url"],
                w["sha256"],
                w.get("size"),
                500 * MiB,
                assets.TORCH_ORIGINS if name.startswith("torch-") else assets.PYPI_ORIGINS,
            )
        )
    if len(set(r.rel for r in rows)) != len(rows) or not all(
        re.fullmatch(r"[a-f0-9]{64}", r.digest) for r in rows
    ):
        raise ValueError("Invalid release lock")
    return rows


def ordinary(path, *, directory=False):
    st = path.lstat()
    if getattr(st, "st_file_attributes", 0) & 0x400 or not (
        stat.S_ISDIR if directory else stat.S_ISREG
    )(st.st_mode):
        raise ValueError("Unexpected link or special file")
    return st


def safe_parents(path):
    for p in reversed(path.absolute().parents):
        ordinary(p, directory=True)


def inspect(path, digest, cap, size=None, target=None):
    safe_parents(path)
    st = ordinary(path)
    if st.st_size > cap or (size is not None and st.st_size != size):
        raise ValueError("Unexpected file size")
    h = hashlib.sha256()
    n = 0
    fd = os.open(
        path,
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0),
    )
    with os.fdopen(fd, "rb") as f:
        if not os.path.samestat(st, os.fstat(fd)):
            raise ValueError("File changed before verification")
        while data := f.read(1024 * 1024):
            n += len(data)
            if n > min(cap, st.st_size):
                raise ValueError("File changed during verification")
            h.update(data)
            if target is not None:
                target.write(data)
    if n != st.st_size or h.hexdigest() != digest:
        raise ValueError("SHA-256 verification failed")
    return n


def verify_kit(kit, rows):
    safe_parents(kit)
    ordinary(kit, directory=True)
    ordinary(kit / "wheels", directory=True)
    expected = {r.rel for r in rows} | {"NOTICE.txt", "wheels"}
    if {p.relative_to(kit).as_posix() for p in kit.rglob("*")} != expected:
        raise ValueError("Kit has unknown or missing entries; original not changed")
    for r in rows:
        inspect(kit / r.rel, r.digest, r.cap, r.size)
    b = NOTICE.encode("utf8")
    inspect(kit / "NOTICE.txt", hashlib.sha256(b).hexdigest(), len(b), len(b))


def build_kit(kit, *, rows=None, sources=(), fetch=stream_artifact, allow_network=True):
    rows = artifacts() if rows is None else rows
    if kit.exists() or kit.is_symlink():
        verify_kit(kit, rows)
        return
    kit.parent.mkdir(parents=True, exist_ok=True)
    safe_parents(kit)
    cache = kit.parent / ".silero-verified-components"
    cache.mkdir(mode=0o700, exist_ok=True)
    ordinary(cache, directory=True)
    with tempfile.TemporaryDirectory(dir=kit.parent, prefix=".silero-stage-") as work:
        stage = Path(work) / KIT
        (stage / "wheels").mkdir(parents=True)
        for r in rows:
            print("Preparing", r.rel, flush=True)
            blob = cache / r.digest
            dst = stage / r.rel
            for candidate in (blob, *(sources if r.rel == "v5_6_ru.pt" else ())):
                try:
                    with dst.open("xb") as writer:
                        inspect(candidate, r.digest, r.cap, r.size, writer)
                    break
                except (FileNotFoundError, ValueError):
                    dst.unlink(missing_ok=True)
            else:
                if not allow_network:
                    raise PermissionError("Offline mode: missing verified component")
                fetch(
                    r.url,
                    dst,
                    origins=r.origins,
                    expected_sha256=r.digest,
                    expected_size=r.size,
                    max_bytes=r.cap,
                    pinned_runtime_transfer=True,
                )
                inspect(dst, r.digest, r.cap, r.size)
            if not blob.exists():
                try:
                    os.link(dst, blob)
                except (FileExistsError, OSError):
                    pass  # Cache optional; no unsafe overwrite or partial cache files.
        (stage / "NOTICE.txt").write_bytes(NOTICE.encode("utf8"))
        verify_kit(stage, rows)
        if kit.exists() or kit.is_symlink():
            raise FileExistsError("Kit already exists")
        stage.rename(kit)


def release_name(rel):
    if (
        not isinstance(rel, str)
        or any(ord(c) < 32 for c in rel)
        or any(c in rel for c in "\\:")
        or str(PurePosixPath(rel)) != rel
    ):
        return False
    parts = rel.split("/")
    if any(p in (".", "..", "") for p in parts):
        return False
    if len(parts) == 1:
        return rel in {
            "BUILD_INFO.json",
            "DEPENDENCIES.json",
            "LICENSE",
            "Lindoma.exe",
            "Lindoma.ico",
            "PORTABLE.md",
            "TEST-BUILD.txt",
            "lindoma.bat",
            "setup_twitch.bat",
            "pyproject.toml",
            "Build-Full-Silero.bat",
        }
    return (
        parts[0] in ("src", "vendor", "python", "docs", "scripts") or rel == "models/manifest.json"
    ) and not any(
        p.lower() in {".env", ".git", "__pycache__"} or p.endswith((".log", ".pyc", ".pyo"))
        for p in parts
    )


def make_zip(root, kit, destination, rows=None, base_zip=None):
    rows = rows if rows is not None else artifacts()
    verify_kit(kit, rows)
    manifest = root / "BUNDLE-MANIFEST.json"
    if ordinary(manifest).st_size > 8 * MiB:
        raise ValueError("Release manifest is too large")
    metadata = json.loads(manifest.read_bytes())
    original = metadata.get("files")
    if (
        metadata.get("schema") != 1
        or metadata.get("algorithm") != "sha256"
        or not isinstance(original, dict)
        or len(original) > 50000
    ):
        raise ValueError("Not a supported pristine Portable release")
    if not all(
        name in original
        for name in ("Lindoma.exe", "python/pythonw.exe", "src/lindoma/cli.py", "BUILD_INFO.json")
    ):
        raise ValueError("Base is not the Windows Portable release")
    # Read ONLY files named in the release inventory, never recursively copy a
    # running profile. Omit even manifest-listed config/settings and logs.
    selected = {k: v for k, v in original.items() if release_name(k)}
    # Optional independent inventory from the pristine downloaded base ZIP.
    # Do not read arbitrary unmanifested entries or extract that archive.
    if base_zip is not None:
        with zipfile.ZipFile(base_zip) as base:
            manifests = [
                i
                for i in base.infolist()
                if len(i.filename.split("/")) == 2 and i.filename.endswith("/BUNDLE-MANIFEST.json")
            ]
            if (
                len(manifests) != 1
                or manifests[0].file_size > 8 * MiB
                or json.loads(base.read(manifests[0])) != metadata
            ):
                raise ValueError("Selected ZIP does not match the extracted base release")

    components = {f"models/{KIT}/{r.rel}": r.digest for r in rows}
    components[f"models/{KIT}/NOTICE.txt"] = hashlib.sha256(NOTICE.encode()).hexdigest()
    marker = "SILERO-V56-OFFLINE"
    from dataclasses import asdict

    from lindoma.portable import LindomaSettings

    generated = {
        marker: b"",
        "config/settings.json": (json.dumps(asdict(LindomaSettings()), indent=2) + "\n").encode(
            "utf-8"
        ),
        "TEST-BUILD.txt": (
            "Full Windows portable test candidate. This ZIP physically includes the verified Silero v5.6 "
            "Russian model, isolated Python archive and Windows CPU wheels. No live credentials or settings. "
            "Local setup and successful runtime probe are still required before first synthesis.\n"
        ).encode("ascii"),
    }
    files = {
        **selected,
        **components,
        **{k: hashlib.sha256(b).hexdigest() for k, b in generated.items()},
    }
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("Output already exists")
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".silero-zip-") as tmp:
        staged = Path(tmp) / "candidate.zip"
        with zipfile.ZipFile(
            staged, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True
        ) as z:
            for rel, digest in sorted(files.items()):
                if rel in generated:
                    z.writestr(PREFIX + "/" + rel, generated[rel])
                    continue
                path = (
                    (kit / rel.partition(f"models/{KIT}/")[2]) if rel in components else root / rel
                )
                with z.open(f"{PREFIX}/{rel}", "w", force_zip64=True) as out:
                    inspect(path, digest, 600 * MiB, target=out)
            z.writestr(
                PREFIX + "/BUNDLE-MANIFEST.json",
                json.dumps({"schema": 1, "algorithm": "sha256", "files": files}, sort_keys=True),
            )
        if os.name == "nt":
            staged.rename(destination)  # On Windows rename never replaces an existing target.
        else:
            os.link(staged, destination)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--accept-license",
        action="store_true",
        help="Accept Silero CC BY-NC-SA 4.0 and download locked official files",
    )
    p.add_argument(
        "--model", type=Path, help="Optional previously downloaded official .pt; never executed"
    )
    p.add_argument(
        "--kit",
        type=Path,
        help="Reuse a previously built and verified offline kit folder without redownloading it",
    )
    p.add_argument(
        "--base-zip",
        type=Path,
        help="Optional pristine matching base ZIP to cross-check its original inventory",
    )
    p.add_argument(
        "--zip",
        action="store_true",
        help="Also write a complete fresh portable ZIP beside this folder",
    )
    args = p.parse_args(argv)
    if not args.accept_license:
        print(NOTICE)
        if input(
            "Prepare these official files and accept the model licence? [y/N]: "
        ).strip().lower() not in ("y", "yes", "да"):
            return 1
    try:
        from lindoma.core.privacy import offline_enabled

        shared = silero_cache_for()
        embedded = ROOT / "models" / KIT
        kit = args.kit or (embedded if embedded.exists() else shared / "offline-v56-kit")
        sources = ([args.model] if args.model else []) + [
            path / f
            for path in (shared, ROOT / "cache" / "silero")
            for f in ("v5_6_ru.pt", "pending-v5_6_ru.pt")
        ]
        if args.kit or kit == embedded:
            verify_kit(kit, artifacts())
        else:
            build_kit(
                kit,
                sources=sources,
                allow_network=not offline_enabled(ROOT / "config" / "settings.json"),
            )
        if args.zip:
            destination = ROOT.parent / (PREFIX + ".zip")
            make_zip(ROOT, kit, destination, base_zip=args.base_zip)
            print("Complete ZIP:", destination.name)
        print("Verified offline kit:", KIT)
        return 0
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
        print(
            "Kit build not completed:",
            type(exc).__name__,
            "(existing outputs not replaced).",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
