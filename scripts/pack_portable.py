#!/usr/bin/env python3
"""Детерминированная упаковка портативного бандла в zip.

Фиксированные mtime и отсортированные имена дают воспроизводимый SHA256:
пересборка бандла из того же тега в том же окружении + этот пакер = тот же хэш.

Использование: python scripts/pack_portable.py [dist/Lindoma-Portable] [out.zip]
"""
from __future__ import annotations

import pathlib
import sys
import zipfile

FIXED_MTIME = (1980, 1, 1, 0, 0, 0)
# Runtime-артефакты, не входящие в артефакт релиза: pyc вшивает mtime источника,
# cache/logs меняются между сборками — без их исключения zip не воспроизводим.
# pip console-script exe — это zip с mtime установки внутри, а RECORD хэширует их:
# оба плывут между сборками, поэтому тоже исключаем (вход бандла — lindoma.bat).
SKIP_PARTS = {"__pycache__", "cache", "logs"}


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


def pack(root: pathlib.Path, out: pathlib.Path) -> None:
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(root.rglob("*")):
            if p.is_file() and not _skip(p):
                zi = zipfile.ZipInfo(p.relative_to(root).as_posix(), date_time=FIXED_MTIME)
                zi.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(zi, p.read_bytes())


if __name__ == "__main__":
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "dist/Lindoma-Portable")
    out = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "dist/Lindoma-Portable-v0.4.1.zip")
    pack(root, out)
    print(f"packed {out} ({out.stat().st_size} bytes)")