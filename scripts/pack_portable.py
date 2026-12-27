#!/usr/bin/env python3
"""Deterministic, fail-closed packaging of a fresh Lindoma release staging tree."""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import pathlib
import posixpath
import re
import stat
import subprocess
import sys
import tomllib
import zipfile

FIXED_MTIME = (1980, 1, 1, 0, 0, 0)
MANIFEST = "BUNDLE-MANIFEST.json"
TRIM_MANIFEST = "QT-TRIM.json"
SITE = "vendor/site-packages/"
ROOT_FILES = frozenset({
    "BUILD_INFO.json", MANIFEST, TRIM_MANIFEST, "DEPENDENCIES.json",
    "LICENSE", "THIRD-PARTY-NOTICES.md", "Lindoma.exe", "Lindoma.ico",
    "lindoma.bat", "setup_twitch.bat", "Build-Full-Silero.bat", "PORTABLE.md",
    "pyproject.toml", "TEST-BUILD.txt",
})
SCRIPT_FILES = frozenset({
    "setup_twitch.py", "benchmark_silero.py", "build_silero_offline_kit.py",
    "pack_portable.py", "portable_launcher.nsi", "build_launcher.py",
})
FACTORY_MODELS = {
    "kokoro-main": ("Kokoro-82M (main model)", "kokoro_main", 380, "https://huggingface.co/hexgrad/Kokoro-82M/resolve/main/kokoro-v1.0.onnx", "kokoro-v1.0"),
    "kokoro-voices": ("Kokoro voices.bin", "kokoro_voices", 15, "https://huggingface.co/hexgrad/Kokoro-82M/resolve/main/voices-v1.0.bin", "voices-v1.0"),
    "piper-ru-irina": ("Piper: Irina (Russian female)", "piper_voice", 20, "https://huggingface.co/rhasspy/piper-ru/resolve/main/ru_RU-irina_medium.onnx", "ru_RU-irina_medium"),
    "piper-en-lessac": ("Piper: Lessac (English male)", "piper_voice", 28, "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US-lessac/medium/en_US-lessac_medium.onnx", "en_US-lessac_medium"),
}


def _sensitive(p: pathlib.PurePath) -> bool:
    parts = [part.casefold() for part in p.parts]
    for part in parts:
        if part == ".env" or part.startswith(".env.") or part in {
            ".git", ".netrc", ".pypirc", "credentials.json", "credentials.toml",
            "secrets.json", "secrets.toml", "token.json", "tokens.json",
            "twitch_credentials.json", "twitch-tokens.json", "id_rsa", "id_ed25519",
            "lindoma-exe-smoke.json", "runtime.log",
        } or part.endswith((".key", ".pfx", ".p12", ".log", ".jsonl", ".lock", ".part")):
            return True
    return False


def _skip(p: pathlib.PurePath) -> bool:
    parts = p.parts
    if not parts:
        return False
    if _sensitive(p) or "__pycache__" in parts or p.suffix in {".pyc", ".pyo"}:
        return True
    if parts[0] in {"cache", "logs", "tests"}:
        return True
    return len(parts) >= 3 and parts[:3] == ("vendor", "site-packages", "bin")


def _staging_allowed(rel: str) -> bool:
    p = pathlib.PurePosixPath(rel)
    parts = p.parts
    if _skip(p):
        return False
    if len(parts) == 1:
        return rel in ROOT_FILES
    if rel == "models/manifest.json":
        return True
    if parts[0] == "docs":
        return len(parts) == 2 and p.suffix == ".md"
    if parts[0] == "scripts":
        return len(parts) == 2 and parts[1] in SCRIPT_FILES
    if parts[0] == "python":
        # The verified CPython embedded archive is flat; no user site-packages.
        return len(parts) == 2 and (
            p.suffix in {".exe", ".dll", ".pyd", ".zip", "._pth", ".txt"}
            or parts[1] == "LICENSE"
        )
    if rel == "src/lindoma/tts/assets/cmudict-v1.bin":
        return True
    if parts[:2] == ("src", "lindoma"):
        return p.suffix in {".py", ".json", ".png", ".ico", ".html", ".qss", ".svg", ".txt", ".wav", ".mp3"}
    return parts[:2] == ("vendor", "site-packages")


def _safe_parts(parts):
    if not parts or any(not part or part in {".", ".."} or
        any(char in part for char in ('\\', ':', '\x00')) or part.endswith((" ", "."))
        for part in parts):
        raise ValueError("Invalid portable file or directory name")
    for part in parts:
        if re.fullmatch(r"(?i)(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", part):
            raise ValueError("Reserved Windows portable filename")


def _bad_link(path):
    info = path.lstat()
    return (stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)
            or getattr(path, "is_junction", lambda: False)())


def _walk(root):
    root = pathlib.Path(root)
    if _bad_link(root) or not root.is_dir():
        raise ValueError("Portable root must be a regular directory")
    def visit(directory):
        for p in directory.iterdir():
            rel = p.relative_to(root)
            if _bad_link(p):
                raise ValueError(f"Non-regular portable entry: {rel}")
            if p.is_dir():
                yield from visit(p)
            elif p.is_file():
                yield rel.as_posix(), p
            else:
                raise ValueError(f"Non-regular portable entry: {rel}")
    return sorted(visit(root))


def _entries(root, *, staging):
    seen = set()
    for rel, p in _walk(root):
        if staging and not _staging_allowed(rel):
            continue
        _safe_parts(pathlib.PurePosixPath(rel).parts)
        key = rel.casefold()
        if key in seen:
            raise ValueError("Case-insensitive portable filename collision")
        seen.add(key)
        if rel != MANIFEST:
            yield rel, p


def _fingerprints(root, *, staging):
    hashes = {}
    for rel, p in _entries(root, staging=staging):
        with p.open("rb") as stream:
            hashes[rel] = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"schema": 1, "algorithm": "sha256", "files": hashes}


def _factory(root):
    # A manually repacked, used profile must not publish credentials or URLs.
    if (root / "config/settings.json").exists():
        raise ValueError("Portable staging must not contain settings.json")
    if (root / "src/lindoma/tts/mixed_ru_en.py").is_file():
        assets = root / "src/lindoma/tts/assets"
        for name, expected in (
            ("cmudict-v1.bin", "595075318518c2893a50b878b74c538e9074147b5f5eab5df93572de3eabf3c8"),
            ("CMUDICT-LICENSE.txt", "bd4ce8e44170a5f9f481310ca85c51de3c4f851a65e679b40e603b143bd3542a"),
        ):
            path = assets / name
            if not path.is_file() or _bad_link(path):
                raise ValueError("Missing bundled pronunciation resource")
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    raise ValueError("Invalid bundled pronunciation resource")
    models = root / "models/manifest.json"
    expected = {"models": {key: dict(zip(
        ("name", "type", "size_mb", "url", "filename"), v
    ), id=key, installed=False, install_path="") for key, v in FACTORY_MODELS.items()},
                "last_check": None}
    if models.exists() and json.loads(models.read_bytes()) != expected:
        raise ValueError("Refusing to pack a non-factory model manifest")


def _clean_record(data: bytes) -> bytes:
    """Remove pip console-script stubs (also used by compatibility fixtures)."""
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    for row in csv.reader(io.StringIO(data.decode("utf-8"), newline="")):
        if row and re.fullmatch(r"(?:\.\./)+(?:bin|Scripts)/[^/]+", row[0].replace("\\", "/"), re.I):
            continue
        writer.writerow(row)
    return out.getvalue().encode("utf-8")


def _is_trimmed_path(rel):
    return rel.startswith(SITE + "PyQt6/") and not _sensitive(pathlib.PurePosixPath(rel))


def _record_bytes(root, record, shipped, removed):
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    covered = set()
    for row in csv.reader(io.StringIO(_clean_record(record.read_bytes()).decode("utf-8"), newline="")):
        if len(row) != 3:
            raise ValueError("Malformed wheel RECORD")
        name, digest, size = row
        normalized = name.replace("\\", "/")
        target = posixpath.normpath(SITE + normalized)
        # pip --target stages Piper's two data_files at site-packages root.
        if record.parent.name.startswith("piper_tts-") and normalized in {"../../COPYING", "../../CMakeLists.txt"}:
            target = SITE + normalized.rsplit("/", 1)[-1]
            name = normalized.rsplit("/", 1)[-1]
        if target not in shipped:
            if _skip(pathlib.PurePosixPath(target)) or target in removed:
                continue
            raise ValueError(f"Missing wheel RECORD artifact: {target}")
        if not target.startswith(SITE):
            raise ValueError("Unexpected wheel RECORD target")
        if target in covered:
            # The pinned Qt6 wheel lists its own empty RECORD row twice, once
            # with slash and once with backslash. Canonicalize this only.
            if target == record.relative_to(root).as_posix() and not digest and not size:
                continue
            raise ValueError("Duplicate wheel RECORD target")
        covered.add(target)
        if digest:
            if not digest.startswith("sha256=") or not size.isdecimal():
                raise ValueError("Unsupported wheel RECORD hash")
            p = root.joinpath(*pathlib.PurePosixPath(target).parts)
            with p.open("rb") as stream:
                raw = hashlib.file_digest(stream, "sha256").digest()
            expected = "sha256=" + base64.urlsafe_b64encode(raw).decode().rstrip("=")
            if expected != digest or p.stat().st_size != int(size):
                raise ValueError(f"Wheel RECORD hash mismatch: {target}")
        elif target != record.relative_to(root).as_posix():
            # A wheel RECORD row for RECORD itself has no digest.
            raise ValueError(f"Unexpected unhashed wheel artifact: {target}")
        writer.writerow((target.removeprefix(SITE), digest, size))
    if record.relative_to(root).as_posix() not in covered:
        raise ValueError("Wheel RECORD does not cover itself")
    return out.getvalue().encode("utf-8"), covered


def _finalize_records(root, entries, *, rewrite):
    shipped = set(entries)
    removed = set()
    if TRIM_MANIFEST in shipped:
        info = json.loads(entries[TRIM_MANIFEST].read_bytes())
        if set(info) != {"schema", "removed"} or info["schema"] != 1 or not isinstance(info["removed"], dict):
            raise ValueError("Invalid Qt trim inventory")
        for rel, digest in info["removed"].items():
            if not _is_trimmed_path(rel) or rel in shipped or not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise ValueError("Invalid Qt trim entry")
            removed.add(rel)
    covered = set()
    for rel, p in entries.items():
        if rel.startswith(SITE) and p.name == "RECORD" and p.parent.name.endswith(".dist-info"):
            clean, files = _record_bytes(root, p, shipped, removed)
            if covered & files:
                raise ValueError("Overlapping wheel RECORD ownership")
            covered |= files
            if p.read_bytes() != clean:
                if rewrite:
                    p.write_bytes(clean)
                else:
                    raise ValueError("Wheel RECORD has not been finalized")
    missing = {p for p in shipped if p.startswith(SITE)} - covered
    if missing:
        raise ValueError(f"Unrecorded vendored artifact: {sorted(missing)[0]}")


def prepare_bundle_manifest(root: pathlib.Path):
    root = pathlib.Path(root)
    target = root / MANIFEST
    entries = dict(_entries(root, staging=True))
    _factory(root)
    _finalize_records(root, entries, rewrite=True)
    target.write_bytes((json.dumps(_fingerprints(root, staging=True), ensure_ascii=True,
                                  separators=(",", ":"), sort_keys=True) + "\n").encode("ascii"))
    return target


def verify_bundle_manifest(root: pathlib.Path):
    root = pathlib.Path(root)
    target = root / MANIFEST
    if not target.is_file() or _bad_link(target):
        raise ValueError("Missing or invalid portable manifest")
    if json.loads(target.read_bytes()) != _fingerprints(root, staging=False):
        raise ValueError("Portable manifest does not match the extracted files")


def verify_release_layout(root: pathlib.Path):
    """Pristine base release, not user data or a separate verified offline kit."""
    verify_bundle_manifest(root)
    entries = dict(_entries(root, staging=False))
    if any(not _staging_allowed(name) for name in entries):
        raise ValueError("Portable archive contains a non-release file")
    _factory(root)
    _finalize_records(root, entries, rewrite=False)


def pack(root: pathlib.Path, out: pathlib.Path, *, prefix: str = "") -> None:
    root, out = pathlib.Path(root), pathlib.Path(out)
    if out.resolve().is_relative_to(root.resolve()):
        raise ValueError("Archive output must not be inside staging")
    if prefix:
        _safe_parts((prefix,))
        if "/" in prefix:
            raise ValueError("Portable prefix must be one directory")
    target = prepare_bundle_manifest(root)
    manifest = json.loads(target.read_bytes())
    files = {**manifest["files"], MANIFEST: hashlib.sha256(target.read_bytes()).hexdigest()}
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, expected in sorted(files.items()):
            path = root.joinpath(*pathlib.PurePosixPath(rel).parts)
            if _bad_link(path):
                raise ValueError("Portable file changed during pack")
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError(f"Portable file changed during pack: {rel}")
            zi = zipfile.ZipInfo(f"{prefix}/{rel}" if prefix else rel, date_time=FIXED_MTIME)
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, data)


def source_digest(root: pathlib.Path) -> str:
    """Fingerprint only regular app files, independently of Git."""
    digest = hashlib.sha256()
    for rel, path in _walk(root):
        if _skip(pathlib.PurePosixPath(rel)):
            continue
        digest.update(rel.encode("utf-8") + b"\0")
        with path.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


def write_build_info(root: pathlib.Path, *, source_root: pathlib.Path | None = None,
                     variant: str = "full") -> None:
    source_root = source_root if source_root is not None else root.resolve().parents[1]
    if variant not in {"full", "compact"}:
        raise ValueError("Invalid portable variant")
    commit = None
    if (source_root / ".git").exists():
        try:
            result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=source_root,
                                    capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            pass
        else:
            value = result.stdout.strip()
            if result.returncode == 0 and re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", value):
                commit = value
    version = tomllib.loads((source_root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+(?:(?:a|b|rc)\d*)?", version):
        raise ValueError("Invalid project version")
    app_digest = source_digest(root / "src/lindoma")
    init = root / "src/lindoma/__init__.py"
    if init.is_file():
        value = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', init.read_text(encoding="utf-8"), re.M)
        if value is None or value.group(1) != version:
            raise ValueError("App version does not match pyproject")
    (root / "BUILD_INFO.json").write_text(json.dumps({
        "commit": commit, "version": version, "source_sha256": app_digest,
        "variant": variant,
    }) + "\n", encoding="utf-8")


def main() -> int:
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "dist/Lindoma-Portable")
    out = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "dist/Lindoma-Portable.zip")
    write_build_info(root)
    pack(root, out)
    print(f"packed {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
