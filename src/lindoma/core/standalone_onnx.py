"""Conservative admission check for standalone standard-domain ONNX weights.

Read protobuf *structure*, not string scans of raw weights. External tensors,
custom ops, local functions and training graphs aren't accepted. This is not a
claim that an arbitrary native inference graph is safe: trust the publisher.
"""

from __future__ import annotations

import mmap


def validate(path, *, engine="piper", pinned_kokoro=False):
    # ORT's bundled optimized operators may occur in the known release graph.
    # This option belongs ONLY to the caller that verified the release digest.
    if pinned_kokoro and engine != "kokoro":
        raise ValueError("Invalid pinned graph type")
    domains = (b"", b"ai.onnx", b"com.microsoft") if pinned_kokoro else (b"", b"ai.onnx")
    if engine not in ("piper", "kokoro"):
        raise ValueError("Unsupported ONNX engine")

    def invalid():
        raise ValueError(
            "Нужна автономная ONNX-модель без внешних тензоров и пользовательских операций."
        )

    with path.open("rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
        budget = 1_000_000
        inputs, outputs = set(), set()

        def vi(pos, end):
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
        child = {
            "model": {7: "graph", 8: "opset"},
            "graph": {1: "node", 5: "tensor", 15: "sparse"},
            "node": {5: "attr"},
            "attr": {
                5: "tensor",
                6: "graph",
                10: "tensor",
                11: "graph",
                22: "sparse",
                23: "sparse",
            },
            "sparse": {1: "tensor", 2: "tensor"},
        }

        def walk(kind, pos, end, depth):
            nonlocal budget
            if depth > 32:
                invalid()
            seen = set()
            while pos < end:
                budget -= 1
                if budget < 0:
                    invalid()
                tag, pos = vi(pos, end)
                field, wire = tag >> 3, tag & 7
                if not field or field > 536870911:
                    invalid()
                seen.add(field)
                if (kind == "model" and field in (20, 25)) or (kind == "tensor" and field == 13):
                    invalid()
                number = None
                if wire == 0:
                    number, nxt = vi(pos, end)
                    start = pos
                elif wire in (1, 5):
                    start = pos
                    nxt = pos + (8 if wire == 1 else 4)
                elif wire == 2:
                    n, start = vi(pos, end)
                    nxt = start + n
                else:
                    invalid()
                if nxt > end:
                    invalid()
                if kind == "tensor" and field == 14 and (wire != 0 or number != 0):
                    invalid()
                if (kind == "node" and field == 7) or (kind == "opset" and field == 1):
                    if (
                        wire != 2
                        or nxt - start > max(map(len, domains))
                        or data[start:nxt] not in domains
                    ):
                        invalid()
                if kind == "graph" and depth == 1 and field in (11, 12):
                    if wire != 2:
                        invalid()
                    walk("input" if field == 11 else "output", start, nxt, depth + 1)
                if kind in ("input", "output") and field == 1:
                    if wire != 2 or nxt - start > 128:
                        invalid()
                    (inputs if kind == "input" else outputs).add(data[start:nxt])
                kind2 = child.get(kind, {}).get(field)
                if kind2:
                    if wire != 2:
                        invalid()
                    walk(kind2, start, nxt, depth + 1)
                pos = nxt
            if kind == "model" and not {1, 7, 8} <= seen:
                invalid()
            if kind == "graph" and 1 not in seen:
                invalid()

        walk("model", 0, len(data), 0)
        if engine == "kokoro":
            if (
                inputs not in ({b"tokens", b"style", b"speed"}, {b"input_ids", b"style", b"speed"})
                or len(outputs) != 1
            ):
                raise ValueError("Expected standalone Kokoro tokens/style/speed ONNX graph")
        elif not {b"input", b"input_lengths", b"scales"} <= inputs or not outputs:
            raise ValueError(
                "ONNX не содержит ожидаемые входы Piper (input, input_lengths, scales)."
            )
