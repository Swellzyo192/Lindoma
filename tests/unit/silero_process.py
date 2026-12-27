"""A Silero engine whose process is a small script instead of the model."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from typing_extensions import override

from lindoma.tts.silero_engine import SileroEngine

if TYPE_CHECKING:
    from pathlib import Path

# Arguments: the first reply (a status, "exit" or "hang") and the loading time.
_SCRIPT = """
import io, json, struct, sys, time, wave
source, target = sys.stdin.buffer, sys.stdout.buffer
def reply(status, payload=b""):
    target.write(struct.pack(">BI", status, len(payload)) + payload)
    target.flush()
time.sleep(float(sys.argv[2]))
if sys.argv[1] == "exit":
    sys.exit(3)
if sys.argv[1] == "hang":
    time.sleep(60)
reply(int(sys.argv[1]))
if sys.argv[1] != "0":
    sys.exit(1)
while size := source.read(4):
    text = json.loads(source.read(struct.unpack(">I", size)[0]))["text"]
    if text == "сбой":
        sys.exit(3)
    if text == "зависание":
        time.sleep(60)
    if text == "ошибка":
        reply(3)
        continue
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        w.writeframes(bytes(480))
    reply(0, out.getvalue())
"""


class FakeSilero(SileroEngine):
    """Counts the processes it starts; ``first_reply`` and ``load_s`` apply to the next one."""

    def __init__(self, folder: Path) -> None:
        super().__init__(folder)
        self._script = folder / "worker.py"
        self._script.write_text(_SCRIPT, encoding="utf-8")
        self.first_reply = "0"
        self.load_s = 0.0
        self.starts = 0

    @override
    def is_ready(self) -> bool:
        return True

    @override
    def _command(self) -> list[str]:
        self.starts += 1
        arguments = [str(self._script), self.first_reply, str(self.load_s)]
        return [sys.executable, "-I", "-u", *arguments]
