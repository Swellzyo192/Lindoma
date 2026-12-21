#!/usr/bin/env python3
"""Детерминированная упаковка портативного бандла в zip.

Фиксированные mtime, отсортированные имена и фиксированный уровень сжатия
дают воспроизводимый SHA256: пересборка бандла из того же тега в том же
окружении + этот пакер = тот же хэш. BUILD_INFO.json внутри архива связывает
артефакт с коммитом сборки (без timestamp — иначе хэш поплывёт).

Использование: python scripts/pack_portable.py [dist/Lindoma-Portable] [out.zip]
"""
from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys
import zipfile

FIXED_MTIME = (1980, 1, 1, 0, 0, 0)
# Runtime-артефакты, не входящие в артефакт релиза: pyc вшивает mtime источника,
# cache/logs меняются между сборками — без их исключения zip не воспроизводим.
# pip console-script exe — это zip с mtime установки внутри, а RECORD хэширует их:
# оба плывут между сборками, поэтому тоже исключаем (вход бандла — lindoma.bat).


def _skip(p: pathlib.Path) -> bool:
    parts = p.parts
    # __pycache__ вшита mtime источника — везде.
    if "__pycache__" in parts:
        return True
    # Рантайм-каталоги бандла лежат в КОРНЕ; каталоги с именем logs/cache
    # внутри пакетов (opentelemetry/logs и т.п.) трогать нельзя.
    if parts and parts[0] in ("cache", "logs"):
        return True
    # Исключаем ТОЛЬКО каталог console-скриптов верхнего уровня
    # (…/site-packages/bin/*.exe — pip-заглушки с mtime установки внутри).
    # Qt6/bin и прочие bin внутри пакетов ОБЯЗАНЫ оставаться в архиве.
    if "site-packages" in parts:
        i = parts.index("site-packages")
        if i + 1 < len(parts) and parts[i + 1] == "bin":
            return True
    return False


def _clean_record(data: bytes) -> bytes:
    """RECORD держит хэши поставленных файлов; строки про консольные скрипты
    (site-packages/bin/*.exe) описывают НЕпоставляемые файлы — вычищаем их,
    чтобы RECORD оставался честным и не хэшировал то, чего в архиве нет."""
    keep = [l for l in data.decode("utf-8", "replace").splitlines()
            if not re.match(r"\.\./\.\./bin/[^,]+\.exe,", l.strip())]
    return ("\n".join(keep) + "\n").encode("utf-8")


def pack(root: pathlib.Path, out: pathlib.Path) -> None:
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(root.rglob("*")):
            if p.is_file() and not _skip(p):
                rel = p.relative_to(root).as_posix()
                data = p.read_bytes()
                if rel.endswith("RECORD"):
                    data = _clean_record(data)
                zi = zipfile.ZipInfo(rel, date_time=FIXED_MTIME)
                zi.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(zi, data)


def write_build_info(root: Path) -> None:
    """BUILD_INFO.json в корне бандла: commit сборки + версия (без timestamp)."""
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root.parents[1],
                            capture_output=True, text=True).stdout.strip()
    pyproject = (root.parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'version = "([^"]+)"', pyproject)
    (root / "BUILD_INFO.json").write_text(
        json.dumps({"commit": commit, "version": m.group(1) if m else "?"}) + "\n",
        encoding="utf-8")


def main() -> int:
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "dist/Lindoma-Portable")
    out = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "dist/Lindoma-Portable.zip")
    write_build_info(root)
    pack(root, out)
    print(f"packed {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())