"""Private Silero CPU subprocess. Run as a file under the optional interpreter.

No imports from the host application. stdin/stdout use length-prefixed binary
frames, never shell commands or pickle messages. Only the pinned official upstream packages may execute here; this is not an OS sandbox.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from contextlib import AbstractContextManager
from typing import BinaryIO, Protocol, TypeAlias, TypedDict, cast


Accentor: TypeAlias = Callable[[str], str]


class AudioTensor(Protocol):
    @property
    def ndim(self) -> int: ...
    @property
    def is_cuda(self) -> bool: ...
    def numel(self) -> int: ...
    def detach(self) -> AudioTensor: ...
    def to(self, *args: object, **kwargs: object) -> AudioTensor: ...
    def isfinite(self) -> AudioTensor: ...
    def all(self) -> AudioTensor: ...
    def item(self) -> object: ...
    def clamp_(self, minimum: float, maximum: float) -> AudioTensor: ...
    def mul_(self, value: float) -> AudioTensor: ...
    def round_(self) -> AudioTensor: ...
    def contiguous(self) -> AudioTensor: ...
    def data_ptr(self) -> int: ...


class _CUDA(Protocol):
    def synchronize(self) -> None: ...


class TorchRuntime(Protocol):
    float32: object
    int16: object
    cuda: _CUDA
    Tensor: type[AudioTensor]
    def set_num_threads(self, count: int) -> None: ...
    def inference_mode(self) -> AbstractContextManager[object]: ...


class _RussianPackage(Protocol):
    ext_alph: dict[str, dict[str, str]] | None


class SileroModel(Protocol):
    speakers: Collection[str]
    def apply_tts(self, *, speaker: str, sample_rate: int,
                  text: str = ..., ssml_text: str = ...) -> AudioTensor: ...


class SpeechArguments(TypedDict, total=False):
    text: str
    ssml_text: str


class _DispatchSchema(Protocol):
    name: str


class DispatchFunction(Protocol):
    _schema: _DispatchSchema
    def __call__(self, *args: object, **kwargs: object) -> object: ...

import hashlib
import io
import json
import math
import os
import struct
import sys
import time
import wave
from pathlib import Path
from xml.sax.saxutils import escape

SPEAKERS = ("aidar", "baya", "kseniya", "xenia", "eugene")
CIS_SPEAKERS = tuple("ru_" + name for name in (
    "aigul albina alexandr alfia alfia2 bogdan dmitriy ekaterina vika gamat igor karina "
    "kejilgan kermen marat miyau nurgul oksana onaoy ramilia roman safarhuja saida sibday "
    "zara zhadyra zhazira zinaida eduard").split())
CIS_SHA256 = "0405777e332906f0644e08a680f7cfdc2137ea864090079c1fdd30a43c1b8761"
CIS_BYTES = 91685438
SAMPLE_RATE = 24000
MAX_TEXT = 1000
MAX_CIS_PROCESSED = 2 * MAX_TEXT
MAX_REQUEST = 8192
MAX_WAV = 16 * 1024 * 1024


# Error frames carry no payload. Numeric codes are an allowlist, not exception text.
STAGE_BY_STATUS = {5: "request", 6: "normalization", 7: "accent",
                   8: "model_input", 9: "model_system", 10: "audio", 11: "protocol",
                   13: "no_memory"}


class _RecoveredAudio(bytes):
    """Internal result marker, never constructed from request metadata."""


class _Stage(ValueError):
    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(STAGE_BY_STATUS[status])


def _memory_failure(exc: BaseException) -> bool:
    """Classify a local allocation failure without sending vendor error text.

    Some PyTorch allocators report memory exhaustion through RuntimeError,
    not MemoryError. Restrict textual classification to system exceptions.
    """
    import errno

    if isinstance(exc, MemoryError):
        return True
    if isinstance(exc, OSError):
        if exc.errno == errno.ENOMEM or getattr(exc, "winerror", None) in (8, 14, 1455):
            return True
    if not isinstance(exc, (RuntimeError, OSError)):
        return False
    message = str(exc).casefold()
    return any(sign in message for sign in (
        "out of memory", "can't allocate memory", "not enough memory",
        "paging file is too small", "winerror 1455",
    ))


def _read(stream: BinaryIO, n: int) -> bytes:
    data = bytearray()
    while len(data) < n:
        b = stream.read(n - len(data))
        if not b:
            raise EOFError
        data.extend(b)
    return bytes(data)


def write_all(stream: BinaryIO, payload: bytes) -> None:
    """Raw pipes may accept a prefix, in particular on interrupted writes."""
    view = memoryview(payload)
    while view:
        count = stream.write(view[:65536])
        if count is None or count <= 0:
            raise OSError("pipe closed")
        view = view[count:]


def _accent_text(text: str, accentor: Accentor) -> str:
    # Preserve authored/dictionary stress. Other spans retain contextual accenting.
    import re
    parts = re.split(r"(https?://[^\s]+|www\.[^\s]+|[@#][\w.+-]+|"
                     r"[А-Яа-яЁё]*\+[АЕЁИОУЫЭЮЯаеёиоуыэюя][А-Яа-яЁё]*)", text, flags=re.I)
    result = "".join(accentor(part) if i % 2 == 0 and re.search("[А-Яа-яЁё]", part)
                     else part for i, part in enumerate(parts))
    if not result.strip() or len(result) > 3 * MAX_TEXT:
        raise ValueError("invalid processed text")
    return result


def _synthesize(model: SileroModel, torch: TorchRuntime, request: object, allowed_speakers: Collection[str]=SPEAKERS, accentor: Accentor | None=None) -> bytes:
    if not isinstance(request, dict) or not {"speaker", "text", "speed"} <= request.keys():
        raise _Stage(5)
    data = cast(Mapping[str, object], request)
    speaker = data["speaker"]
    text = data["text"]
    rate = data["speed"]
    if not (speaker in allowed_speakers and isinstance(text, str) and 0 < len(text) <= (MAX_CIS_PROCESSED if speaker in CIS_SPEAKERS else MAX_TEXT)
            and text.strip() and isinstance(rate, (int, float))
            and not isinstance(rate, bool) and math.isfinite(rate) and 0.5 <= rate <= 2):
        raise _Stage(5)
    selected = cast(str, speaker)
    if speaker in CIS_SPEAKERS:
        mode = data.get("accent_mode", "auto")
        if mode not in ("auto", "premarked") or speaker not in model.speakers:
            raise _Stage(5)
        if mode == "auto":
            if accentor is None:
                raise _Stage(7)
            try:
                text = _accent_text(text, accentor)
            except Exception as exc:
                raise _Stage(13 if _memory_failure(exc) else 7) from None
    elif "accent_mode" in request:
        raise _Stage(5)
    # Chat is always data; don't allow untrusted users to supply SSML tags.
    # Upstream documents five named rate presets, not numeric percentages.
    named = min(((0.5, "x-slow"), (0.8, "slow"), (1.0, "medium"),
                 (1.35, "fast"), (2.0, "x-fast")), key=lambda p: abs(p[0] - rate))[1]
    markup: SpeechArguments = {"ssml_text": f'<speak><prosody rate="{named}">'
              + escape(text) + "</prosody></speak>"}
    # Nearest preset determines actual speed, including 0.94 -> medium.
    # Only for medium may we exchange the plain/escaped-SSML representation
    # without changing requested prosody. Never strip words or process user XML.
    kwargs: SpeechArguments = {"text": text} if named == "medium" else markup
    repaired = False
    # Pinned model and accentor loaders can reset this process-wide budget to one.
    torch.set_num_threads(_cpu_threads())
    with torch.inference_mode():
        try:
            audio = model.apply_tts(**kwargs, speaker=selected, sample_rate=SAMPLE_RATE)
        except (ValueError, IndexError, AssertionError, UnicodeError):
            retry = markup
            if named != "medium":
                alt = data.get("alternative")
                if (speaker in CIS_SPEAKERS or not isinstance(alt, str)
                        or not 0 < len(alt) <= MAX_TEXT or alt == text):
                    raise _Stage(8) from None
                retry = {"ssml_text": f'<speak><prosody rate="{named}">'
                         + escape(alt) + "</prosody></speak>"}
            try:
                audio = model.apply_tts(**retry, speaker=selected, sample_rate=SAMPLE_RATE)
                repaired = True
            except (ValueError, IndexError, AssertionError, UnicodeError):
                raise _Stage(8) from None
    try:
        wav = _encode_audio(audio, torch)
        return _RecoveredAudio(wav) if repaired else wav
    except Exception as exc:
        raise _Stage(13 if _memory_failure(exc) else 10) from None


def _encode_audio(audio: AudioTensor, torch: TorchRuntime) -> bytes:
    if getattr(audio, "ndim", None) != 1 or not 0 < audio.numel() <= (MAX_WAV - 44) // 2:
        raise ValueError("invalid audio length")
    # Construct explicit little-endian PCM without requiring NumPy in this
    # interpreter. The detached tensor owns contiguous native int16 storage.
    samples_float = audio.detach().to(device="cpu", dtype=torch.float32)
    if not samples_float.isfinite().all().item():
        raise ValueError("nonfinite audio")
    pcm = (samples_float.clamp_(-1, 1).mul_(32767).round_().to(torch.int16).contiguous())
    import ctypes
    data = ctypes.string_at(pcm.data_ptr(), 2 * pcm.numel())
    if not any(data):
        raise ValueError("silent audio")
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


OFFICIAL_SHA256 = "04cc9b1d08ce38bcaa9d02c488d80d3e6806d17f7eaa7c95982f36a3cbf50b2e"


def _cpu_threads() -> int:
    # The host constructs this private child environment explicitly. Probe mode
    # (installer) has no host plan and uses the old conservative upper bound.
    count = (getattr(os, "process_cpu_count", os.cpu_count)() or 1)
    raw = os.environ.get("LINDOMA_SILERO_CPU_THREADS")
    if raw is None:
        return min(4,count)
    if raw not in {str(n) for n in range(1,17)}:
        raise ValueError("Invalid Silero CPU thread setting")
    return min(int(raw),count)


def _load(path: Path | str, digest: str, size: int, max_size: int=500 * 1024 * 1024, *, device: str="cpu") -> tuple[SileroModel, TorchRuntime, BinaryIO]:
    # Hash the same open file we pass to the package importer; don't re-open
    # a path supplied by a chat user, Torch Hub, the environment or cwd.
    if digest not in (OFFICIAL_SHA256, CIS_SHA256) or (digest == CIS_SHA256 and size != CIS_BYTES):
        raise ValueError("unapproved Silero fingerprint")
    import torch

    if not digest or len(digest) != 64 or size < 0 or max_size <= 0:
        raise ValueError("missing trusted model fingerprint")
    if device not in ("cpu","cuda"):
        raise ValueError("Invalid compute device")
    if device == "cuda":
        if (str(torch.__version__) != "2.15.0+cu132" or torch.version.cuda != "13.2"
                or not torch.cuda.is_available()):
            raise RuntimeError("CUDA runtime or device unavailable")
        torch.cuda.set_device(0)
    torch.set_num_threads(_cpu_threads())
    f = Path(path).open("rb")
    try:
        actual = os.fstat(f.fileno()).st_size
        if (not 0 < actual <= max_size or (size and actual != size)
                or hashlib.file_digest(f, "sha256").hexdigest() != digest):
            raise ValueError("model integrity")
        f.seek(0)
        model = torch.package.PackageImporter(f).load_pickle("tts_models", "model")
        if digest == OFFICIAL_SHA256:
            # v5.6's SSML frontend calls .keys() on its optional foreign alphabet.
            for part in cast(Collection[_RussianPackage], model.packages):
                if part.ext_alph is None:
                    part.ext_alph = {}
        model.to(torch.device(device))
        return cast(SileroModel, model), cast(TorchRuntime, torch), f
    except BaseException:
        f.close()
        raise


def _offline(event: str, args: tuple[object, ...]) -> None:
    # Prevent accidental Python-level network traffic by the optional runtime.
    # This is NOT a native-code sandbox; only explicitly trusted packages may run.
    if event in ("socket.connect", "socket.bind", "socket.sendto", "socket.getaddrinfo"):
        raise PermissionError("offline synthesis")


def _cuda_sample(model: SileroModel, torch: TorchRuntime, speaker: str, allowed: Collection[str], accentor: Accentor | None) -> None:
    """Confirm model inference uses accelerator kernels, not just a GPU allocation.

    This explicit synthetic probe runs before the first real chat payload.
    If no model compute kernel is observed, this profile stays unavailable.
    """
    from torch.utils._python_dispatch import TorchDispatchMode
    from torch.utils._pytree import tree_leaves
    observed = False
    class DeviceCheck(TorchDispatchMode):
        def __torch_dispatch__(self, func: DispatchFunction, types: tuple[type[object], ...], args: tuple[object, ...]=(), kwargs: dict[str, object] | None=None) -> object:
            nonlocal observed
            kwargs = kwargs or {}
            name=func._schema.name
            # Copy, allocation and final tensor-to-CPU are not inference evidence.
            if (not observed and name.startswith(("aten::convolution","aten::_convolution",
                    "aten::cudnn_convolution","aten::mm","aten::bmm","aten::addmm","aten::linear",
                    "aten::matmul","aten::embedding","aten::native_layer_norm","aten::_scaled_dot_product"))
                    and any(isinstance(v,torch.Tensor) and v.is_cuda for v in tree_leaves((args,kwargs)))):
                observed=True
            return func(*args, **kwargs)
    with DeviceCheck():
        probe=_synthesize(model,torch,{"speaker":speaker,"speed":1.0,"text":"Проверка."},allowed,accentor)
    torch.cuda.synchronize()
    with wave.open(io.BytesIO(probe)) as output:
        if not observed or not any(output.readframes(output.getnframes())):
            raise RuntimeError("CUDA synthesis probe did not pass")


def main() -> int:
    sys.addaudithook(_offline)
    cis = sys.argv[2] == CIS_SHA256
    allowed = CIS_SPEAKERS if cis else SPEAKERS
    accentor = None
    mode = sys.argv[5:6]
    device = "cuda" if mode in (["--probe-cuda"],["--worker-cuda"]) else "cpu"
    if mode in (["--probe"],["--probe-cuda"]):
        model, torch, handle = _load(sys.argv[1],sys.argv[2],int(sys.argv[3]),int(sys.argv[4]),device=device)
        with handle:
            if cis:
                from silero_stress import load_accentor
                accentor = load_accentor()
                if not set(CIS_SPEAKERS).issubset(model.speakers):
                    raise ValueError("CIS speaker manifest differs")
            for speaker in sys.argv[6:]:
                if speaker not in allowed:
                    raise ValueError("unapproved speaker")
                if device == "cuda":
                    _cuda_sample(model,torch,speaker,allowed,accentor)
                    continue
                probe = _synthesize(model, torch, {"speaker": speaker, "speed": 1.0, "text": "Проверка."}, allowed, accentor)
                with wave.open(io.BytesIO(probe)) as wav:
                    if not any(wav.readframes(wav.getnframes())):
                        raise ValueError("silent Silero probe")
        return 0
    if os.name == "nt":
        # Explicitly avoid CRT newline translation in binary pipe frames.
        import msvcrt
        msvcrt.setmode(0, os.O_BINARY)
        msvcrt.setmode(1, os.O_BINARY)
    # Keep upstream prints (including native writes to fd 1) out of framing.
    with os.fdopen(os.dup(1), "wb", buffering=0) as response:
        os.dup2(2, 1)
        model: SileroModel | None = None
        loaded_ms: int | None
        load_started = time.monotonic()
        if device == "cuda":
            speaker = sys.argv[6] if len(sys.argv)==7 else ""
            if speaker not in allowed:
                return 2
            model,torch,_model_file=_load(sys.argv[1],sys.argv[2],int(sys.argv[3]),int(sys.argv[4]),device="cuda")
            loaded_ms = int(1000*(time.monotonic()-load_started))
            if cis:
                from silero_stress import load_accentor
                accentor=load_accentor()
                if not set(CIS_SPEAKERS).issubset(model.speakers):
                    raise ValueError("CIS speaker manifest differs")
            _cuda_sample(model,torch,speaker,allowed,accentor)
            write_all(response,b"SCG1")
            response.flush()
        while True:
            try:
                n, = struct.unpack(">I", _read(sys.stdin.buffer, 4))
                if not 0 < n <= MAX_REQUEST:
                    return 2
                try:
                    request = json.loads(_read(sys.stdin.buffer, n).decode("utf8"))
                except (ValueError, RecursionError):
                    write_all(response, struct.pack(">BI", 11, 0))
                    return 1
                if model is None:
                    load_started = time.monotonic()
                    model, torch, _model_file = _load(sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
                    loaded_ms = int(1000*(time.monotonic()-load_started))
                if loaded_ms is not None:
                    write_all(response, struct.pack(">BI", 3, loaded_ms))
                    loaded_ms = None
                if cis and isinstance(request, dict) and request.get("accent_mode", "auto") == "auto" and accentor is None:
                    try:
                        from silero_stress import load_accentor
                        accentor = load_accentor()
                    except Exception as exc:
                        status = 13 if _memory_failure(exc) else 7
                        write_all(response, struct.pack(">BI", status, 0))
                        if status == 13:
                            return 1
                        continue
                try:
                    payload = _synthesize(model, torch, request, allowed, accentor)
                except _Stage as exc:
                    write_all(response, struct.pack(">BI", exc.status, 0))
                    if exc.status in (9, 10, 11, 13):
                        return 1
                    continue
                except (ValueError, IndexError, AssertionError, UnicodeError):
                    # Only an isolated utterance error. Frame, model load,
                    # CUDA/runtime, memory and pipe failures remain fatal.
                    write_all(response, struct.pack(">BI", 2, 0))
                    continue
                write_all(response, struct.pack(">BI", 12 if isinstance(payload, _RecoveredAudio) else 0, len(payload)))
                write_all(response, payload)
            except EOFError:
                return 0
            except Exception as exc:
                # Do not echo chat text, paths, or exception messages.
                status = 13 if _memory_failure(exc) else 9
                write_all(response, struct.pack(">BI", status, 0))
                return 1


if __name__ == "__main__":
    raise SystemExit(main())
