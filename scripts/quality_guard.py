#!/usr/bin/env python3
"""Fail when a pull request loosens the quality gates without human approval.

CI runs the copy from the target branch and only reads the proposed files through
git, so a pull request can neither edit this guard nor execute code in it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tomllib
from typing import Any

BASELINE = "quality-baseline.json"
PROTECTED = (
    ".githooks/",
    ".github/",
    ".secrets.baseline",
    "scripts/quality.py",
    "scripts/quality_guard.py",
)
# Files that would silently override the settings in pyproject.toml.
OVERRIDES = {
    ".bandit",
    ".ruff.toml",
    "pyrightconfig.json",
    "ruff.toml",
}


def git(*arguments: str) -> str:
    """Run git and return its output."""
    program = shutil.which("git") or "git"
    result = subprocess.run(
        [program, *arguments], capture_output=True, encoding="utf-8", check=True
    )
    return result.stdout


def read(revision: str, path: str) -> str:
    """Read a file at a revision; a missing file is empty."""
    if not git("ls-tree", "--name-only", revision, "--", path).strip():
        return ""
    return git("show", f"{revision}:{path}")


def tool_settings(revision: str) -> dict[str, Any]:
    """Read the tool settings and pinned tool versions."""
    project = tomllib.loads(read(revision, "pyproject.toml"))
    extras = project.get("project", {}).get("optional-dependencies", {})
    return {"tool": project.get("tool", {}), "quality": extras.get("quality")}


def grown_debt(base: str, head: str) -> list[str]:
    """List files whose accepted debt grew."""
    before = json.loads(read(base, BASELINE) or "{}")
    after = json.loads(read(head, BASELINE) or "{}")
    return [
        path
        for path, entries in after.items()
        if any(count > before.get(path, {}).get(key, 0) for key, count in entries.items())
    ]


def violations(base: str, head: str) -> list[str]:
    """Describe everything that needs human approval."""
    # Compare with the fork point: later changes of the target branch are not the author's.
    base = git("merge-base", base, head).strip()
    names = git("diff", "--name-only", "--no-renames", "-z", base, head).split("\0")
    found = [f"protected file changed: {name}" for name in names if name.startswith(PROTECTED)]
    found += [
        f"settings override changed: {name}"
        for name in names
        if name.rsplit("/", 1)[-1] in OVERRIDES or name.endswith("/pyproject.toml")
    ]
    if tool_settings(base) != tool_settings(head):
        found.append("tool settings changed: pyproject.toml")
    found += [f"accepted debt grew: {path}" for path in grown_debt(base, head)]
    return found


def main() -> int:
    """Compare the revisions given in the environment."""
    found = violations(os.environ["BASE_SHA"], os.environ["HEAD_SHA"])
    if not found:
        print("OK: quality gates are intact")
        return 0
    print("\n".join(found))
    if os.environ.get("APPROVED") == "true":
        print("Approved by a human through the label")
        return 0
    print("FAILED: a maintainer must review this and add the label 'quality-gate-approved'")
    return 1


if __name__ == "__main__":
    sys.exit(main())
