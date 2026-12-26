"""Data-only grouping for the catalog. No filesystem probes, Qt or synthesis dependencies."""
from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol, TypeVar

from lindoma.voices.kokoro_ru_catalog import RU_NAMES


class _CatalogRow(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def engine(self) -> str: ...


_RowT = TypeVar("_RowT", bound=_CatalogRow)

def _package_id(entry: _CatalogRow) -> str | None:
    if entry.engine == "silero":
        if entry.id.startswith("silero_ru_"):
            return "silero56"
        if entry.id.startswith("silero_cis_ru_"):
            return "silero_cis"
    if entry.engine == "kokoro" and entry.id in ("kokoro_ru_sveta", "kokoro_ru_masha"):
        return "kokoro_ru_shared"
    if entry.engine == "kokoro" and entry.id not in RU_NAMES and not entry.id.startswith("userkokoro-"):
        return "kokoro_stock"
    return None


def _group_rows(entries: Iterable[_RowT]) -> list[list[_RowT]]:
    """Filter by voice first; group the surviving rows before pagination."""
    groups: dict[tuple[str, str], list[_RowT]] = {}
    for entry in entries:
        pack = _package_id(entry)
        key = ("pack", pack) if pack else ("voice", entry.id)
        groups.setdefault(key, []).append(entry)
    return list(groups.values())


