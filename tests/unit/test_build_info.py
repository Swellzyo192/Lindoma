from __future__ import annotations

import json
from typing import TYPE_CHECKING

from lindoma import __version__, build_info
from lindoma.cli import main

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _write(path: Path, commit: str | None) -> None:
    path.write_text(json.dumps({"commit": commit, "version": __version__}), encoding="utf-8")


def test_version_names_the_commit_of_a_portable_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(build_info, "BUILD_INFO", tmp_path / "BUILD_INFO.json")
    _write(build_info.BUILD_INFO, "0123456789ab" + "c" * 28)

    assert main(["--version"]) == 0

    assert capsys.readouterr().out == f"Lindoma {__version__}\nBuild 0123456789ab\n"


def test_no_commit_without_git_or_outside_a_portable_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(build_info, "BUILD_INFO", tmp_path / "BUILD_INFO.json")
    assert build_info.build_commit() is None
    _write(build_info.BUILD_INFO, None)
    assert build_info.build_commit() is None

    assert main(["--version"]) == 0

    assert capsys.readouterr().out == f"Lindoma {__version__}\n"


def test_version_without_an_output_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdout", None)
    assert main(["--version"]) == 0
