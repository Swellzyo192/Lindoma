#!/usr/bin/env python3
"""Commit-guard: отказ, если в индексе есть .env* или секреты.

Использование: scripts/check_staged.py  (вызывается pre-commit hook'ом).
Exit 1 = в индексе запрещённые файлы/значения.
"""
from __future__ import annotations

import re
import subprocess
import sys

SECRET_RE = re.compile(
    r"^\s*(LINDOMA_TWITCH_TOKEN|TOKEN|CLIENT_ID)\s*=\s*\S+", re.IGNORECASE)
ALLOWED = {".env.example"}


def staged_files() -> list[str]:
    out = subprocess.run(["git", "diff", "--cached", "--name-only"],
                         capture_output=True, text=True, check=True).stdout
    return [l for l in out.splitlines() if l.strip()]


def main() -> int:
    bad = []
    for f in staged_files():
        base = f.rsplit("/", 1)[-1]
        if base.startswith(".env") and base not in ALLOWED:
            bad.append(f"file {f}")
            continue
        if base.startswith(".env"):
            continue
        content = subprocess.run(["git", "show", f":{f}"],
                                 capture_output=True, text=True).stdout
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