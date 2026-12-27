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
import zipfile
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, ClassVar, Protocol, TypedDict
from xml.sax.saxutils import escape

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from types import ModuleType

    class Tensor(Protocol):
        ndim: int

        def numel(self) -> int: ...
        def data_ptr(self) -> int: ...
        def detach(self) -> Tensor: ...
        def to(self, *args: object, **kwargs: object) -> Tensor: ...
        def nan_to_num(self) -> Tensor: ...
        def clamp_(self, low: float, high: float) -> Tensor: ...
        def mul_(self, value: float) -> Tensor: ...
        def round_(self) -> Tensor: ...
        def contiguous(self) -> Tensor: ...

    class ModelPart(Protocol):
        ext_alph: dict[str, dict[str, str]] | None

    class Model(Protocol):
        speakers: Sequence[str]
        packages: Sequence[ModelPart]

        def apply_tts(self, *, speaker: str, sample_rate: int, **text: str) -> Tensor: ...


class Request(TypedDict):
    text: object
    speaker: str
    speed: object


SPEAKERS = ("aidar", "baya", "kseniya", "xenia", "eugene")
SAMPLE_RATE = 24000
MAX_TEXT = 1000
# Every vowel can carry a stress mark.
MAX_MARKED_TEXT = 2 * MAX_TEXT
MAX_REQUEST = 8192
# 4 threads are 12-25% faster than 2, but take 40-75% more CPU time from a game.
THREADS = min(2, os.cpu_count() or 1)
MAX_WAV = 16 * 1024 * 1024

# The first byte of every reply. The first reply comes when the model is ready.
OK, DAMAGED, NO_MEMORY, PHRASE = range(4)
_SELF_CHECK = "Проверка."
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


class Accentor:
    """Puts "+" before the stressed vowels, which the CIS model needs in Slavic texts only."""

    _FILES: ClassVar[dict[str, str]] = {
        "ru": "accentor.pt",
        "ukr": "accentor-ukr.pt",
        "bel": "accentor-bel.pt",
    }

    def __init__(self, torch: ModuleType, wheel: BinaryIO) -> None:
        self._torch = torch
        self._wheel = zipfile.ZipFile(wheel)
        self._loaded: dict[str, Callable[[str], str]] = {}

    def mark(self, text: str, speaker: str) -> str:
        """Keep the marks that the text already has."""
        language = speaker.partition("_")[0]
        if language not in self._FILES:
            return text
        if language not in self._loaded:
            self._loaded[language] = self._load(language)
        return self._loaded[language](text)

    def _load(self, language: str) -> Callable[[str], str]:
        # silero_stress.load_accentor() does the same, but needs unpacked files and
        # limits torch to one thread.
        data = io.BytesIO(self._wheel.read(f"silero_stress/data/{self._FILES[language]}"))
        package = self._torch.package.PackageImporter(data)
        accentor = package.load_pickle("accentor_models", "accentor")
        if language == "ru":
            network = accentor.homosolver.model.bert
            embedding = network.embeddings.word_embeddings
        else:
            network = accentor.accentor.model
            embedding = network.embedding
        embedding.weight.data = network.scale * (embedding.weight.data - network.zero_point)
        return accentor


def _synthesize(
    model: Model, torch: ModuleType, request: Request, accentor: Accentor | None = None
) -> bytes:
    speaker = request["speaker"]
    text = request["text"]
    rate = request["speed"]
    if not (
        speaker in model.speakers
        and isinstance(text, str)
        and 0 < len(text) <= MAX_MARKED_TEXT
        and text.strip()
        and isinstance(rate, (int, float))
        and math.isfinite(rate)
        and 0.5 <= rate <= 2
    ):
        raise ValueError("invalid request")
    if accentor is not None:
        text = accentor.mark(text, speaker)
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
    # Here, because the Russian model and every accentor set 1 thread when they load.
    torch.set_num_threads(THREADS)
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


def _open_pinned(path: str, digest: str, size: str) -> BinaryIO:
    """Return the checked file; the caller loads from this handle, never from the path."""
    f = Path(path).open("rb")
    try:
        if (
            os.fstat(f.fileno()).st_size != int(size)
            or hashlib.file_digest(f, "sha256").hexdigest() != digest
        ):
            raise ValueError("model integrity")
        f.seek(0)
    except BaseException:
        f.close()
        raise
    return f


def _allow_foreign_letters(model: Model) -> None:
    """Replace the None of the Russian model, on which its SSML code fails."""
    for part in model.packages:
        part.ext_alph = part.ext_alph or {}


def _load(path: str, digest: str, size: str) -> tuple[Model, ModuleType, BinaryIO]:
    import torch

    f = _open_pinned(path, digest, size)
    try:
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


def _serve(response: BinaryIO, synthesize: Callable[[Request], bytes]) -> int:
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
            model, torch, _model_file = _load(*sys.argv[1:4])
            _allow_foreign_letters(model)
            accentor = Accentor(torch, _open_pinned(*sys.argv[4:])) if sys.argv[4:] else None
            synthesize = partial(_synthesize, model, torch, accentor=accentor)
            synthesize({"text": _SELF_CHECK, "speaker": model.speakers[0], "speed": 1})
        except _ERRORS as exc:
            _reply(response, _status(exc, DAMAGED))
            return 1
        _reply(response, OK)
        return _serve(response, synthesize)


if __name__ == "__main__":
    raise SystemExit(main())
