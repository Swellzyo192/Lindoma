"""30+ min E2E run with live chat, portable root and master volume 0.01.

Deliberately NOT part of the product: a harness for the stabilisation step.
Writes a start/stop marker file so the operator can watch progress, and keeps
the runtime log inside the portable root (that is the thing under test).
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from lindoma.core.env import load_env_file  # noqa: E402
from lindoma.core.runtime import SimpleModeController  # noqa: E402
from lindoma.user_paths import UserDataPaths, apply_user_paths  # noqa: E402

MARKER = Path(os.environ.get("E2E_MARKER", REPO / "e2e_run.log"))


def note(text: str) -> None:
    stamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    line = f"[{stamp}] {text}"
    print(line, flush=True)
    with MARKER.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", required=True)
    ap.add_argument("--voice", default="ru-RU-SvetlanaNeural")
    ap.add_argument("--minutes", type=float, default=32.0)
    ap.add_argument("--root", required=True)
    ap.add_argument("--volume", type=float, default=0.01)
    args = ap.parse_args()

    root = Path(args.root)
    paths = UserDataPaths(root=root, portable=True)
    apply_user_paths(paths)
    # Service script: explicit path to repo-.env on purpose — the resolver's
    # independent lookup is not needed here (resolver watches ~/.env and portable root).
    load_env_file(REPO / ".env")
    os.environ.setdefault("LINDOMA_LOG_LEVEL", "INFO")

    note(
        f"run start channel={args.channel} voice={args.voice} "
        f"volume={args.volume} minutes={args.minutes} root={root}"
    )
    note(f"log_dir={paths.log_dir}")

    controller = SimpleModeController()
    controller.set_volume(args.volume)  # master volume for the whole run
    note(f"volume set to {controller._volume}")

    started = time.monotonic()
    controller.start(channel=args.channel, voice_id=args.voice)
    note("controller started")

    try:
        while time.monotonic() - started < args.minutes * 60:
            time.sleep(10)
            note(
                f"alive t={int(time.monotonic() - started)}s "
                f"pending={len(controller.pending_messages)}"
            )
    except KeyboardInterrupt:
        note("interrupted by operator")
    finally:
        stopped = time.monotonic() - started
        controller.stop()
        controller.set_volume(1.0)  # back to default, per the step spec
        note(f"run stop duration_s={int(stopped)} volume_restored=1.0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
