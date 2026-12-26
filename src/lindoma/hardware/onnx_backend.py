"""Use only installed ONNX providers, never fetch DLLs or change global defaults."""
from __future__ import annotations

from functools import lru_cache
import logging
from os import PathLike
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from onnxruntime import InferenceSession
    from lindoma.hardware.performance import Plan

from lindoma.user_paths import current

_EP = {"cpu": "CPUExecutionProvider", "cuda": "CUDAExecutionProvider", "directml": "DmlExecutionProvider"}
# Static opset 13 model: z = MatMul(x, y), two 2x2 float inputs and one output.
_PROBE = bytes.fromhex("08073a590a110a01780a017912017a22064d61744d756c120570726f62655a130a0178120e0a0c080112080a0208020a0208025a130a0179120e0a0c080112080a0208020a02080262130a017a120e0a0c080112080a0208020a0208024202100d")

def _session(ort: ModuleType, source: str | bytes | PathLike[str],
             device: str, threads: int) -> InferenceSession:
    from lindoma.hardware.performance import PerformanceUnavailable
    if device not in _EP:
        raise PerformanceUnavailable("Unknown ONNX device")
    gpu = device != "cpu"
    options = ort.SessionOptions()
    options.intra_op_num_threads = int(threads)
    options.inter_op_num_threads = 1
    if gpu:
        if current().portable:
            raise PerformanceUnavailable("The pinned Windows portable ONNX runtime is CPU-only")
        options.add_session_config_entry("session.disable_cpu_ep_fallback", "1")
    if device == "directml":
        options.enable_mem_pattern = False
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    try:
        session = ort.InferenceSession(source, sess_options=options, providers=[_EP[device]])
        if gpu:
            session.disable_fallback()
            if session.get_providers()[:1] != [_EP[device]]:
                raise PerformanceUnavailable("GPU provider did not initialize")
        return session
    except Exception as exc:
        if not gpu: raise
        raise PerformanceUnavailable("Selected ONNX GPU cannot run this model without CPU fallback") from exc

@lru_cache(maxsize=4)
def _probed(ort: ModuleType) -> tuple[str, ...]:
    import numpy as np
    found = ["cpu"]
    listed = set(ort.get_available_providers()) if hasattr(ort, "get_available_providers") else set()
    for device in ("cuda", "directml"):
        if _EP[device] not in listed: continue
        try:
            s = _session(ort, _PROBE, device, 1)
            a = np.array([[1,2],[3,4]],dtype=np.float32)
            actual = s.run(["z"], {"x":a,"y":a})[0]
            if np.array_equal(actual, [[7,10],[15,22]]) and s.get_providers()[:1] == [_EP[device]]:
                found.append(device)
        except Exception:
            pass
    return tuple(found)

def available_devices() -> tuple[str, ...]:
    """GPU capability in a user-managed install. Portable intentionally ships CPU only."""
    if current().portable:
        return ("cpu",)
    try:
        import onnxruntime as ort
    except ImportError:
        return ()
    if not hasattr(ort, "get_available_providers"): return ("cpu",)
    return _probed(ort)

def plan_for(engine: str) -> Plan:
    from lindoma.core.settings_store import read_settings
    from lindoma.hardware.performance import get_preference, resolve
    settings = read_settings(current().settings_file)
    devices = () if get_preference(engine,settings).mode == "cpu" else available_devices()
    return resolve(engine,available=devices,settings=settings)

def create_session(source: str | bytes | PathLike[str], plan: Plan) -> InferenceSession:
    import onnxruntime as ort
    from lindoma.hardware.performance import PerformanceUnavailable
    try:
        return _session(ort, source, plan.device, plan.threads)
    except PerformanceUnavailable:
        if plan.reason != "verified_accelerator" or plan.device == "cpu":
            raise
        # A tiny runtime probe is not proof every operator in this voice works.
        # Only Auto may select CPU here. Never retry a manual GPU request.
        logging.getLogger(__name__).warning("ONNX Auto: model unsupported on %s; using CPU", plan.device)
        return _session(ort,source,"cpu",plan.threads)

def key(plan: Plan) -> tuple[str, int, str]:
    return (plan.device, plan.threads, plan.reason)
