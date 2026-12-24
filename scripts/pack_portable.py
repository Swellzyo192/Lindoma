#!/usr/bin/env python3
"""Deterministic packing of the portable bundle into a zip.

Fixed mtime, sorted entries, fixed compression; BUILD_INFO.json with the commit.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
import subprocess
import sys
import zipfile

FIXED_MTIME = (1980, 1, 1, 0, 0, 0)
# Runtime artifacts not part of the release artifact: pyc embeds source mtime,
# cache/logs change between builds — without excluding them the zip is not reproducible.
# pip console-script exe is a zip with install mtime inside, and RECORD hashes them:
# both drift between builds, so exclude them too (bundle entry is lindoma.bat).


def _skip(p: pathlib.Path) -> bool:
    parts = p.parts
    # __pycache__ embeds source mtime — everywhere.
    if "__pycache__" in parts:
        return True
    # Bundle runtime directories sit at the ROOT; directories named logs/cache
    # inside packages (opentelemetry/logs etc.) must not be touched.
    if parts and parts[0] in ("cache", "logs"):
        return True
    # Exclude ONLY the top-level console-script directory
    # (…/site-packages/bin/*.exe — pip stubs with install mtime inside).
    # Qt6/bin and other bin inside packages MUST stay in the archive.
    if "site-packages" in parts:
        i = parts.index("site-packages")
        if i + 1 < len(parts) and parts[i + 1] == "bin":
            return True
    return False


def _clean_record(data: bytes) -> bytes:
    """RECORD keeps hashes of shipped files; lines about console scripts
    (site-packages/bin/*) are removed because those exes are not shipped.
    """
    keep = [
        l
        for l in data.decode("utf-8", "replace").splitlines()
        if not re.match(r"\.\./\.\./bin/[^,]+\.exe,", l.strip())
    ]
    return ("\n".join(keep) + "\n").encode("utf-8")


def pack(root: pathlib.Path, out: pathlib.Path, *, prefix: str = "") -> None:
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(root.rglob("*")):
            if p.is_file() and not _skip(p):
                rel = p.relative_to(root).as_posix()
                data = p.read_bytes()
                if rel.endswith("RECORD"):
                    data = _clean_record(data)
                zi = zipfile.ZipInfo(f"{prefix}/{rel}" if prefix else rel, date_time=FIXED_MTIME)
                zi.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(zi, data)


def source_digest(root: pathlib.Path) -> str:
    """Fingerprint the bundled application tree, independently of Git."""
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()):
        rel = path.relative_to(root)
        if path.is_file() and not _skip(rel) and path.suffix not in {".pyc", ".pyo"}:
            digest.update(rel.as_posix().encode("utf-8") + b"\0")
            with path.open("rb") as stream:
                digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


def write_build_info(root: pathlib.Path, *, source_root: pathlib.Path | None = None) -> None:
    """Record the bundled source fingerprint even when Git is unavailable."""
    source_root = source_root if source_root is not None else root.resolve().parents[1]
    commit = None
    if (source_root / ".git").exists():
        try:
            result = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=source_root,
                capture_output=True,
                text=True,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        else:
            value = result.stdout.strip()
            if result.returncode == 0 and re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", value):
                commit = value
    pyproject = (source_root / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.MULTILINE)
    if m is None:
        raise ValueError("Missing version in pyproject.toml")
    (root / "BUILD_INFO.json").write_text(
        json.dumps(
            {
                "commit": commit,
                "version": m.group(1),
                "source_sha256": source_digest(root / "src" / "lindoma"),
            }
        )
        + "\n",
        encoding="utf-8",
    )


def main() -> int:
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "dist/Lindoma-Portable")
    out = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "dist/Lindoma-Portable.zip")
    write_build_info(root)
    pack(root, out)
    print(f"packed {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
