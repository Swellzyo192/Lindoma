"""Private Silero CPU subprocess. Run as a file under the optional interpreter.

No imports from the host application. stdin/stdout use length-prefixed binary
frames, never shell commands or pickle messages. Only the pinned upstream
torch.package artifact is trusted to execute code in this process.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import struct
import sys
import wave
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO
from xml.sax.saxutils import escape

if TYPE_CHECKING:
    from collections.abc import Callable

SPEAKERS = ("aidar", "baya", "kseniya", "xenia", "eugene")
SAMPLE_RATE = 24000
MAX_TEXT = 1000
MAX_REQUEST = 8192
MAX_WAV = 16 * 1024 * 1024

# The first byte of every reply. The first reply comes when the model is ready.
OK, DAMAGED, NO_MEMORY, PHRASE = range(4)
_SELF_CHECK = {"text": "Проверка.", "speaker": "baya", "speed": 1}
# Linux, Windows, and a Windows page file too small to load the torch libraries.
_NO_MEMORY_SIGNS = ("can't allocate memory", "not enough memory", "WinError 1455")
# What torch and the model can raise; anything else ends the process.
_ERRORS = (
    ArithmeticError,
    AssertionError,
    AttributeError,
    ImportError,
    LookupError,
    MemoryError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
)


def _read(stream, n):
    data = bytearray()
    while len(data) < n:
        b = stream.read(n - len(data))
        if not b:
            raise EOFError
        data.extend(b)
    return bytes(data)


def write_all(stream, payload):
    """Raw pipes may accept a prefix, in particular on interrupted writes."""
    view = memoryview(payload)
    while view:
        count = stream.write(view[:65536])
        if count is None or count <= 0:
            raise OSError("pipe closed")
        view = view[count:]


def _synthesize(model, torch, request):
    speaker = request["speaker"]
    text = request["text"]
    rate = request["speed"]
    if not (
        speaker in SPEAKERS
        and isinstance(text, str)
        and 0 < len(text) <= MAX_TEXT
        and text.strip()
        and isinstance(rate, (int, float))
        and math.isfinite(rate)
        and 0.5 <= rate <= 2
    ):
        raise ValueError("invalid request")
    # Chat is always data; don't allow untrusted users to supply SSML tags.
    # Upstream documents five named rate presets, not numeric percentages.
    if float(rate) == 1:
        kwargs = {"text": text}
    else:
        named = min(
            ((0.5, "x-slow"), (0.8, "slow"), (1.0, "medium"), (1.35, "fast"), (2.0, "x-fast")),
            key=lambda p: abs(p[0] - rate),
        )[1]
        kwargs = {
            "ssml_text": f'<speak><prosody rate="{named}">' + escape(text) + "</prosody></speak>"
        }
    with torch.inference_mode():
        audio = model.apply_tts(**kwargs, speaker=speaker, sample_rate=SAMPLE_RATE)
    if getattr(audio, "ndim", None) != 1 or not 0 < audio.numel() <= (MAX_WAV - 44) // 2:
        raise ValueError("invalid audio length")
    # Construct explicit little-endian PCM without requiring NumPy in this
    # interpreter. The detached tensor owns contiguous native int16 storage.
    pcm = (
        audio.detach()
        .to(device="cpu", dtype=torch.float32)
        .nan_to_num()
        .clamp_(-1, 1)
        .mul_(32767)
        .round_()
        .to(torch.int16)
        .contiguous()
    )
    import ctypes

    data = ctypes.string_at(pcm.data_ptr(), 2 * pcm.numel())
    if sys.byteorder != "little":
        import array

        samples = array.array("h")
        samples.frombytes(data)
        samples.byteswap()
        data = samples.tobytes()
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        w.writeframes(data)
    return out.getvalue()


def _load(path, digest, size, max_size=500 * 1024 * 1024):
    # Hash the same open file we pass to the package importer; don't re-open
    # a path supplied by a chat user, Torch Hub, the environment or cwd.
    import torch

    if not digest or len(digest) != 64 or size < 0 or max_size <= 0:
        raise ValueError("missing trusted model fingerprint")
    torch.set_num_threads(min(4, os.cpu_count() or 1))
    f = Path(path).open("rb")
    try:
        actual = os.fstat(f.fileno()).st_size
        if (
            not 0 < actual <= max_size
            or (size and actual != size)
            or hashlib.file_digest(f, "sha256").hexdigest() != digest
        ):
            raise ValueError("model integrity")
        f.seek(0)
        model = torch.package.PackageImporter(f).load_pickle("tts_models", "model")
        model.to(torch.device("cpu"))
        return model, torch, f
    except BaseException:
        f.close()
        raise


def _offline(event, args):
    # Prevent accidental Python-level network traffic by the optional runtime.
    # This is NOT a native-code sandbox; only pinned trusted packages may run.
    if event in ("socket.connect", "socket.bind", "socket.sendto", "socket.getaddrinfo"):
        raise PermissionError("offline synthesis")


def _reply(response: BinaryIO, status: int, payload: bytes = b"") -> None:
    write_all(response, struct.pack(">BI", status, len(payload)) + payload)


def _status(exc: Exception, other: int) -> int:
    """Tell a lack of memory, which torch reports only in the text, from other failures."""
    text = str(exc)
    if isinstance(exc, MemoryError) or any(sign in text for sign in _NO_MEMORY_SIGNS):
        return NO_MEMORY
    return other


def _serve(response: BinaryIO, synthesize: Callable[[object], bytes]) -> int:
    while True:
        try:
            (n,) = struct.unpack(">I", _read(sys.stdin.buffer, 4))
            if not 0 < n <= MAX_REQUEST:
                return 2
            request = json.loads(_read(sys.stdin.buffer, n).decode("utf8"))
            payload = synthesize(request)
        except EOFError:
            return 0
        except _ERRORS as exc:
            status = _status(exc, PHRASE)
            _reply(response, status)
            if status == NO_MEMORY:
                return 1
        else:
            _reply(response, OK, payload)


def main() -> int:
    """Load the model, check it with a phrase nobody hears, then answer the requests."""
    sys.addaudithook(_offline)
    if os.name == "nt":
        # Explicitly avoid CRT newline translation in binary pipe frames.
        import msvcrt

        msvcrt.setmode(0, os.O_BINARY)
        msvcrt.setmode(1, os.O_BINARY)
    # Keep upstream prints (including native writes to fd 1) out of framing.
    # A reply never carries chat text, paths or exception messages.
    with os.fdopen(os.dup(1), "wb", buffering=0) as response:
        os.dup2(2, 1)
        try:
            model, torch, _model_file = _load(
                sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
            )
            synthesize = partial(_synthesize, model, torch)
            synthesize(_SELF_CHECK)
        except _ERRORS as exc:
            _reply(response, _status(exc, DAMAGED))
            return 1
        _reply(response, OK)
        return _serve(response, synthesize)


if __name__ == "__main__":
    raise SystemExit(main())
