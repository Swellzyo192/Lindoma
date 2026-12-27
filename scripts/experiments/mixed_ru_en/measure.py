"""Linux-only, offline fixture measurements with the exact official Silero v5.6 weights."""
from __future__ import annotations

import argparse
import ctypes
import errno
import hashlib
import io
import json
import math
import os
import resource
import socket
import sys
import time
import wave
import zlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "src"))
from lindoma.tts.mixed_ru_en import ASSET, Lexicon, adapt, checked_speech
from lindoma.core.message_filters import FilterSettings, MessageFilter
from lindoma.tts import silero_worker as sw

FIXTURES = (
    ("mixed", "го next game"),
    ("daily", "hello, thank you, good morning!"),
    ("latin", "see you tomorrow"),
    ("numeric", "у меня 120 FPS, 50%"),
    ("ru", "Привет, ёлка!"),
)
VOICE = "silero_ru_baya"


def offline() -> None:
    ld = ctypes.CDLL("libseccomp.so.2")
    ld.seccomp_init.argtypes = [ctypes.c_uint32]
    ld.seccomp_init.restype = ctypes.c_void_p
    ld.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    ld.seccomp_syscall_resolve_name.restype = ctypes.c_int
    ld.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    ld.seccomp_rule_add.restype = ctypes.c_int
    ld.seccomp_load.argtypes = [ctypes.c_void_p]
    ld.seccomp_load.restype = ctypes.c_int
    ld.seccomp_release.argtypes = [ctypes.c_void_p]
    ctx = ld.seccomp_init(0x7fff0000)
    if not ctx:
        raise RuntimeError("cannot create offline policy")
    try:
        for syscall in ("socket", "connect", "bind", "sendto", "sendmsg", "sendmmsg", "io_uring_setup"):
            nr = ld.seccomp_syscall_resolve_name(syscall.encode())
            if nr >= 0 and ld.seccomp_rule_add(ctx, 0x00050000 | errno.EPERM, nr, 0) != 0:
                raise RuntimeError("cannot enforce offline policy")
        if ld.seccomp_load(ctx) != 0:
            raise RuntimeError("cannot activate offline policy")
    finally:
        ld.seccomp_release(ctx)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM):
            raise RuntimeError("offline check failed")
    except PermissionError:
        pass
    sys.addaudithook(sw._offline)


def percentiles(values: list[float]) -> dict[str, float | int]:
    ordered = sorted(values)
    return {"n": len(values), "p50_ms": round(ordered[math.ceil(len(values) * .50) - 1], 4),
            "p95_ms": round(ordered[math.ceil(len(values) * .95) - 1], 4)}


def measure(path: Path) -> dict[str, object]:
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    opens = []
    for _ in range(20):
        t = time.perf_counter()
        lexicon = Lexicon()
        opens.append((time.perf_counter() - t) * 1000)
        del lexicon
    lex = Lexicon()
    after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    corpus = {
        "short": [text for _, text in FIXTURES],
        "near_500": [("water, morning, спасибо! " * 20).strip()],
        "near_1000": [("water, morning, спасибо! " * 40).strip()],
    }
    adapter: dict[str, object] = {}
    for size, texts in corpus.items():
        samples = []
        for _ in range(300):
            for text in texts:
                start = time.perf_counter()
                adapt(text, VOICE, lex, enabled=True)
                samples.append((time.perf_counter() - start) * 1000)
        adapter[size] = {"source_max": max(map(len, texts)), **percentiles(samples)}
    policy = MessageFilter(settings=FilterSettings(cooldown_seconds=0))
    def speech(text: str, voice: str = VOICE) -> str:
        return checked_speech(text, voice, lex, policy, enabled=True)

    os.environ["LINDOMA_SILERO_CPU_THREADS"] = "1"
    start = time.perf_counter()
    model, runtime, handle = sw._load(path, sw.OFFICIAL_SHA256, 147664410)
    prep_ms = 1000 * (time.perf_counter() - start)
    import torch
    torch.set_num_threads(1)

    def synth(text: str, voice: str, speed: float = 1.0) -> tuple[dict[str, float | str | bool], bytes]:
        torch.manual_seed(95)
        t0 = time.perf_counter()
        wav = sw._synthesize(model, runtime, {"speaker": voice, "text": text, "speed": speed})
        elapsed = (time.perf_counter() - t0) * 1000
        with wave.open(io.BytesIO(wav)) as audio:
            assert audio.getframerate() == 24000 and audio.getnchannels() == 1 and audio.getsampwidth() == 2
            pcm = audio.readframes(audio.getnframes())
            assert pcm and any(pcm)
            duration = audio.getnframes() / 24000
        return {"ms": round(elapsed, 2), "duration_s": round(duration, 4),
                "pcm_sha256": hashlib.sha256(pcm).hexdigest()}, pcm

    try:
        first, _ = synth("привет, ёлка", "baya")
        repeat, _ = synth("привет, ёлка", "baya")
        _, control = synth("го", "baya")
        rows = []
        for voice in sw.SPEAKERS:
            for label, raw in FIXTURES:
                result, pcm = synth(speech(raw, "silero_ru_" + voice), voice)
                if label == "mixed" and voice == "baya":
                    result["differs_from_ru_only_control"] = pcm != control
                rows.append({"voice": voice, "fixture": label, **result})
        prosody = [dict(speed=rate, **synth(speech(FIXTURES[0][1]), "baya", rate)[0]) for rate in (.8, 1.35)]
        matched_samples = []
        matched_hashes = 0
        for i in range(20):
            raw = FIXTURES[i % len(FIXTURES)][1]
            prepared = speech(raw)
            baseline, candidate = [], []
            for mode in ("adapted", "direct") if i % 2 else ("direct", "adapted"):
                start = time.perf_counter()
                _, pcm = synth(speech(raw) if mode == "adapted" else prepared, "baya")
                elapsed = (time.perf_counter() - start) * 1000
                (candidate if mode == "adapted" else baseline).append((pcm, elapsed))
            matched_hashes += baseline[0][0] == candidate[0][0]
            matched_samples.append(candidate[0][1] - baseline[0][1])
        return {"method": "Fixed fixtures, Linux CPU, seed 95, no native network sockets or playback.",
                "torch": torch.__version__, "threads": torch.get_num_threads(),
                "resource": {"bytes": ASSET.stat().st_size, "zlib_bytes": len(zlib.compress(ASSET.read_bytes(), 9)),
                             "cached_file_open": percentiles(opens), "peak_rss_delta_kib": after - before},
                "adapter": adapter, "model_ready_ms": round(prep_ms, 2),
                "first": first, "warm_repeat": repeat, "voices": rows, "prosody": prosody,
                "paired_equal_pcm": matched_hashes, "paired_count": len(matched_samples),
                "paired_increment_ms": percentiles(matched_samples)}
    finally:
        handle.close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("model", type=Path, help="Exact pinned official v5.6 RU model file")
    args = ap.parse_args()
    offline()
    print(json.dumps(measure(args.model), indent=2))


if __name__ == "__main__":
    main()
