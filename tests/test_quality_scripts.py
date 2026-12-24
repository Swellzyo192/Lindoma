"""The quality gate tolerates only known debt, and the guard notices loosened rules."""

from __future__ import annotations

import json
import os
import runpy
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
RULES = '[tool.ruff.lint]\nselect = ["ALL"]\n'
BASELINE = "quality-baseline.json"


class Repo:
    """A repository where the branch "proposal" forks from "main"."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.git("init", "-q", "-b", "main")
        self.commit({"pyproject.toml": RULES, BASELINE: '{"a.py": {"E1:x": 2}}'})
        self.git("branch", "proposal")

    def git(self, *arguments: str) -> None:
        identity = ("-c", "user.name=t", "-c", "user.email=t@example.com")
        program = shutil.which("git") or "git"
        subprocess.run([program, *identity, *arguments], cwd=self.root, check=True)

    def commit(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "--no-verify", "-m", "change")

    def guard(self, **environment: str) -> subprocess.CompletedProcess[str]:
        """Run the guard the way CI does."""
        revisions = {"BASE_SHA": "main", "HEAD_SHA": "proposal"}
        return subprocess.run(
            [sys.executable, str(SCRIPTS / "quality_guard.py")],
            cwd=self.root,
            env={**os.environ, **revisions, **environment},
            capture_output=True,
            encoding="utf-8",
            check=False,
        )


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path)


@pytest.mark.parametrize(
    "files",
    [
        {"src/new.py": "x = 1\n"},
        {BASELINE: '{"a.py": {"E1:x": 1}}'},
        {"pyproject.toml": '[project]\nname = "x"\n' + RULES},
    ],
)
def test_guard_accepts_harmless_changes(repo: Repo, files: dict[str, str]) -> None:
    repo.git("checkout", "-q", "proposal")
    repo.commit(files)
    result = repo.guard()
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ({BASELINE: '{"a.py": {"E1:x": 3}}'}, "accepted debt grew: a.py"),
        ({"pyproject.toml": "[tool.ruff.lint]\nselect = []\n"}, "tool settings changed"),
        ({"src/pyproject.toml": "[tool.ruff.lint]\nselect = []\n"}, "src/pyproject.toml"),
        ({"src/ruff.toml": "select = []\n"}, "settings override changed: src/ruff.toml"),
        ({"scripts/quality.py": ""}, "protected file changed: scripts/quality.py"),
    ],
)
def test_guard_stops_loosened_rules(repo: Repo, files: dict[str, str], message: str) -> None:
    repo.git("checkout", "-q", "proposal")
    repo.commit(files)
    result = repo.guard()
    assert result.returncode == 1
    assert message in result.stdout
    assert repo.guard(APPROVED="true").returncode == 0


def test_guard_ignores_later_changes_of_the_target_branch(repo: Repo) -> None:
    repo.commit({BASELINE: "{}", "pyproject.toml": RULES + 'ignore = ["D"]\n'})
    repo.git("checkout", "-q", "proposal")
    repo.commit({"src/new.py": "x = 1\n"})
    result = repo.guard()
    assert result.returncode == 0, result.stdout + result.stderr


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
