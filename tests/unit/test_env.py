"""Low-trio: .env is read as utf-8-sig — BOM does not corrupt the first line."""

import os

from lindoma.core.env import load_env_file


def test_load_env_file_reads_utf8_sig_bom(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_bytes("\ufeffLINDOMA_BOM_KEY=1\n".encode("utf-8"))
    monkeypatch.delenv("LINDOMA_BOM_KEY", raising=False)
    load_env_file(tmp_path / ".env")
    assert os.environ.get("LINDOMA_BOM_KEY") == "1"
