"""Conservative admission check for standalone standard-domain ONNX weights.

Read protobuf *structure*, not string scans of raw weights. External tensors,
custom ops, local functions and training graphs aren't accepted. This is not a
claim that an arbitrary native inference graph is safe: trust the publisher.
"""
from __future__ import annotations

from pathlib import Path
from typing import NoReturn

import hashlib
import mmap

# The exact official Kokoro-RU Q8 graphs expose durations in addition to
# waveform. This is a separate graph contract, not an exemption for imports.
_KOKORO_RU_SHA256 = frozenset({
    "03ab70fbd197ea249cca965cdda0cf76575c2cee45a30f673e67f42c830c69de",
    "e5bc91f0b15fa85886a82a4fb87e2345fc3de3e6025820a059dde215eb154071",
})


def validate(path: Path, *, engine: str="piper", pinned_kokoro: bool=False,
             pinned_kokoro_ru_sha256: str | None=None) -> None:
    # ORT's bundled optimized operators may occur in the known release graph.
    # The stock option belongs ONLY to a caller that verified the release digest.
    # The RU exception additionally verifies the exact approved hash on the
    # mapped bytes before inspecting the graph, and cannot admit custom files.
    pinned_ru = pinned_kokoro_ru_sha256 is not None
    if (pinned_kokoro or pinned_ru) and engine != "kokoro":
        raise ValueError("Invalid pinned graph type")
    if pinned_ru and pinned_kokoro_ru_sha256 not in _KOKORO_RU_SHA256:
        raise ValueError("Unapproved Kokoro-RU graph fingerprint")
    domains = (b"", b"ai.onnx", b"com.microsoft") if pinned_kokoro or pinned_ru else (b"", b"ai.onnx")
    if engine not in ("piper", "kokoro"):
        raise ValueError("Unsupported ONNX engine")
    def invalid() -> NoReturn:
        raise ValueError("Нужна автономная ONNX-модель без внешних тензоров и пользовательских операций.")

    with path.open('rb') as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if pinned_ru and (not 0 < len(data) <= 150 * 1024**2
                          or hashlib.sha256(data).hexdigest() != pinned_kokoro_ru_sha256):
            raise ValueError("Kokoro-RU graph fingerprint mismatch")
        budget = 1_000_000
        inputs: set[bytes] = set()
        outputs: set[bytes] = set()
        def vi(pos: int, end: int) -> tuple[int, int]:
            val = 0
            for shift in range(0, 70, 7):
                if pos >= end:
                    invalid()
                byte = data[pos]
                pos += 1
                val |= (byte & 127) << shift
                if byte < 128:
                    return val, pos
            invalid()

        # Fields that can contain nested TensorProto/GraphProto, including
        # tensor-valued attributes on nodes in nested control-flow graphs.
        child = {'model':{7:'graph',8:'opset'}, 'graph':{1:'node',5:'tensor',15:'sparse'},
                 'node':{5:'attr'}, 'attr':{5:'tensor',6:'graph',10:'tensor',11:'graph',
                                            22:'sparse',23:'sparse'},
                 'sparse':{1:'tensor',2:'tensor'}}
        def walk(kind: str, pos: int, end: int, depth: int) -> None:
            nonlocal budget
            if depth > 32:
                invalid()
            seen: set[int] = set()
            while pos < end:
                budget -= 1
                if budget < 0:
                    invalid()
                tag, pos = vi(pos, end)
                field, wire = tag>>3, tag & 7
                if not field or field > 536870911:
                    invalid()
                seen.add(field)
                if (kind == 'model' and field in (20,25)) or (kind=='tensor' and field==13):
                    invalid()
                number = None
                if wire==0:
                    number, nxt=vi(pos,end)
                    start=pos
                elif wire in (1,5):
                    start=pos
                    nxt=pos+(8 if wire==1 else 4)
                elif wire==2:
                    n,start=vi(pos,end)
                    nxt=start+n
                else:
                    invalid()
                if nxt>end: invalid()
                if kind=='tensor' and field==14 and (wire!=0 or number!=0): invalid()
                if ((kind=='node' and field==7) or (kind=='opset' and field==1)):
                    if wire!=2 or nxt-start>max(map(len, domains)) or data[start:nxt] not in domains:
                        invalid()
                if kind=='graph' and depth==1 and field in (11,12):
                    if wire!=2: invalid()
                    walk('input' if field==11 else 'output',start,nxt,depth+1)
                if kind in ('input','output') and field==1:
                    if wire!=2 or nxt-start>128: invalid()
                    (inputs if kind=='input' else outputs).add(data[start:nxt])
                kind2=child.get(kind,{}).get(field)
                if kind2:
                    if wire!=2: invalid()
                    walk(kind2,start,nxt,depth+1)
                pos=nxt
            if kind=='model' and not {1,7,8}<=seen: invalid()
            if kind=='graph' and 1 not in seen: invalid()
        walk('model',0,len(data),0)
        if pinned_ru:
            if inputs != {b"input_ids", b"style", b"speed"} or outputs != {b"waveform", b"duration"}:
                raise ValueError("Unexpected pinned Kokoro-RU graph signature")
        elif engine == "kokoro":
            if inputs not in ({b'tokens', b'style', b'speed'}, {b'input_ids', b'style', b'speed'}) or len(outputs) != 1:
                raise ValueError("Expected standalone Kokoro tokens/style/speed ONNX graph")
        elif not {b'input',b'input_lengths',b'scales'} <= inputs or not outputs:
            raise ValueError("ONNX не содержит ожидаемые входы Piper (input, input_lengths, scales).")
