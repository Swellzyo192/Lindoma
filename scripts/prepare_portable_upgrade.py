"""Prepare an offline portable upgrade next to, never over, a closed installation."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from zipfile import BadZipFile

from lindoma.portable.upgrade import prepare_candidate


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old", required=True, type=Path)
    parser.add_argument("--zip", required=True, type=Path)
    parser.add_argument("--sha256", required=True, help="Digest from the release notes.")
    parser.add_argument("--destination", required=True, type=Path, help="New sibling directory.")
    args = parser.parse_args()
    try:
        ready = prepare_candidate(args.old, args.zip, args.sha256, args.destination)
    except (OSError, TypeError, ValueError, BadZipFile) as exc:
        print(f"Upgrade stopped: {exc}", file=sys.stderr)
        return 1
    print(
        f"Ready: {ready}\nKeep the old folder for rollback. Sign in to Twitch again in the new one."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
