"""Small ONNX models for tests; the onnx package is not a dependency."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

PIPER_INPUTS = {"input": (2,), "input_lengths": (2,), "scales": (2,)}
KOKORO_INPUTS = {"tokens": (2,), "style": (1, 256), "speed": (2,)}


def _varint(number: int) -> bytes:
    head = b""
    while number > 127:
        head += bytes([number & 127 | 128])
        number >>= 7
    return head + bytes([number])


def _field(number: int, value: int | str | bytes) -> bytes:
    """Encode one protobuf field."""
    if isinstance(value, int):
        return _varint(number << 3) + _varint(value)
    content = value.encode() if isinstance(value, str) else value
    return _varint(number << 3 | 2) + _varint(len(content)) + content


def _tensor(name: str, shape: tuple[int, ...]) -> bytes:
    sizes = b"".join(_field(1, _field(1, size)) for size in shape)
    return _field(1, name) + _field(2, _field(1, _field(1, 1) + _field(2, sizes)))


def onnx_model(
    *,
    weights_file: str = "",
    domain: str = "",
    inputs: Mapping[str, tuple[int, ...]] = PIPER_INPUTS,
) -> bytes:
    """Build a model that copies its last input, or the weights, to the output."""
    *_others, last = inputs
    source = "weights" if weights_file else last
    node = _field(1, source) + _field(2, "output") + _field(4, "Identity") + _field(7, domain)
    graph = _field(1, node) + _field(2, "graph")
    if weights_file:
        location = _field(1, "location") + _field(2, weights_file)
        weights = _field(1, 2) + _field(2, 1) + _field(8, "weights")
        graph += _field(5, weights + _field(13, location) + _field(14, 1))
    for name, shape in inputs.items():
        graph += _field(11, _tensor(name, shape))
    graph += _field(12, _tensor("output", inputs[last]))
    model = _field(1, 8) + _field(7, graph) + _field(8, _field(2, 17))
    return model + (_field(8, _field(1, domain) + _field(2, 1)) if domain else b"")
