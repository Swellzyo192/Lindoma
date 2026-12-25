"""Low-trio: .env is read as utf-8-sig — BOM does not corrupt the first line."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest

from lindoma.core.env import load_env_file, read_private_env_text

if TYPE_CHECKING:
    from pathlib import Path


def test_load_env_file_reads_utf8_sig_bom(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_bytes("\ufeffLINDOMA_BOM_KEY=1\n".encode("utf-8"))
    monkeypatch.delenv("LINDOMA_BOM_KEY", raising=False)
    load_env_file(tmp_path / ".env")
    assert os.environ.get("LINDOMA_BOM_KEY") == "1"


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps the sign-in in the vault")
def test_file_replaced_while_it_is_opened_is_still_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = tmp_path / ".env"
    profile.write_text("OLD=1", encoding="utf-8")
    renewed = tmp_path / "renewed"
    renewed.write_text("NEW=1", encoding="utf-8")
    fstat = os.fstat

    def replace_first(fd: int) -> os.stat_result:
        if renewed.exists():
            renewed.replace(profile)
        return fstat(fd)

    monkeypatch.setattr(os, "fstat", replace_first)
    assert read_private_env_text(profile) == "OLD=1"
    assert read_private_env_text(profile) == "NEW=1"
