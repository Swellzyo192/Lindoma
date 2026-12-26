"""The quality gate tolerates only known debt."""

from __future__ import annotations

import json
import runpy
import shutil
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
BASELINE = "quality-baseline.json"


@pytest.fixture
def quality(tmp_path: Path) -> dict[str, Any]:
    """Load the gate as the script of a temporary repository."""
    script = tmp_path / "scripts/quality.py"
    script.parent.mkdir()
    shutil.copy(SCRIPTS / "quality.py", script)
    (tmp_path / "a.py").write_text("first\nsecond\nthird\n", encoding="utf-8")
    return runpy.run_path(str(script))


def test_gate_reports_only_what_exceeds_the_accepted_debt(quality: dict[str, Any]) -> None:
    finding, compare = quality["Finding"], quality["compare"]
    known = finding("a.py", 1, "E1", "problem")
    [(path, key)] = quality["fingerprints"]([known])
    accepted = {path: {key: 1}}
    quality["save"](accepted)

    assert compare([known]) == ([], accepted)
    assert compare([]) == ([], {})  # fixed debt has to leave the list
    other = finding("a.py", 2, "E1", "problem")
    assert compare([known, other]) == ([other], accepted)
    assert compare([known, known])[0] == [known, known]


def test_gate_compares_metrics_by_value(quality: dict[str, Any]) -> None:
    finding, compare = quality["Finding"], quality["compare"]
    before = finding("a.py", 1, "C901", "too complex (12 > 10)")
    [(path, key)] = quality["fingerprints"]([before])
    quality["save"]({path: {key: 12}})

    worse = finding("a.py", 1, "C901", "too complex (13 > 10)")
    better = finding("a.py", 1, "C901", "too complex (11 > 10)")
    assert compare([worse])[0] == [worse]
    assert compare([better]) == ([], {path: {key: 11}})


@pytest.mark.parametrize("rule", ["secret", "syntax", "format"])
def test_gate_never_tolerates_some_rules(quality: dict[str, Any], rule: str) -> None:
    item = quality["Finding"]("a.py", 1, rule, "problem")
    [(path, key)] = quality["fingerprints"]([item])
    quality["save"]({path: {key: 1}})
    assert quality["compare"]([item])[0] == [item]


def test_gate_file_is_stable_json(quality: dict[str, Any], tmp_path: Path) -> None:
    quality["save"]({"b.py": {"E2:y": 1}, "a.py": {"E1:x": 1}})
    text = (tmp_path / BASELINE).read_text(encoding="utf-8")
    assert list(json.loads(text)) == ["a.py", "b.py"]


def test_staged_files_are_checked_without_the_rest(
    quality: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    quality["run"]("git", "init", "-q")
    quality["run"]("git", "add", "a.py")
    (tmp_path / "later.py").write_text("x = 1  # noqa\n", encoding="utf-8")
    command = quality["command_staged"]

    def found_nothing(*_paths: str) -> list[object]:
        return []

    for name in ("check_ruff", "check_format", "check_secrets"):
        monkeypatch.setitem(command.__globals__, name, found_nothing)

    assert command() == 0
    (tmp_path / "a.py").write_text("x = 1  # noqa\n", encoding="utf-8")
    assert command() == 1
