#!/usr/bin/env python3
"""Commit-guard: refuse when .env* or secrets are in the index.

Usage: scripts/check_staged.py (pre-commit hook).
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys

SECRET_RE = re.compile(
    r"^\s*(LINDOMA_TWITCH_(?:TOKEN|REFRESH_TOKEN)|TOKEN|OBS_PASSWORD|"
    r"CLIENT_SECRET|API_KEY|CLIENT_ID)\s*=\s*\S+",
    re.IGNORECASE,
)
ALLOWED = {".env.example"}


def git_executable() -> str:
    program = shutil.which("git")
    if program is None:
        message = "Git executable not found"
        raise FileNotFoundError(message)
    return program


def staged_files() -> list[str]:
    out = subprocess.run(
        [git_executable(), "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [name for name in out.split("\0") if name]


def main() -> int:
    bad: list[str] = []
    for f in staged_files():
        base = f.rsplit("/", 1)[-1].lower()
        if base.startswith(".env") and base not in ALLOWED:
            bad.append(f"file {f}")
            continue
        if base.startswith(".env"):
            continue
        content = subprocess.run(
            [git_executable(), "show", f":{f}"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        ).stdout
        for line in content.splitlines():
            if SECRET_RE.search(line) and not line.strip().startswith("#"):
                bad.append(f"secret-like line in {f}: {line.split('=')[0]}")
                break
    if bad:
        print("COMMIT-GUARD: отказано:", "; ".join(bad))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
