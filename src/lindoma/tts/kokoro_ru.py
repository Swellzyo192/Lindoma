"""Optional pinned Russian Kokoro v2 Q8 adapter; no runtime network."""

from __future__ import annotations

import hashlib
import io
import math
import os
import re
import tempfile
import threading
import wave
from functools import lru_cache
from pathlib import Path

import numpy as np

from lindoma.core.model_transport import PIPER_ORIGINS, checked_cache_path, stream_artifact
from lindoma.core.standalone_onnx import validate
from lindoma.hardware import onnx_backend as hw

REV = "d649c57b239b18c4c384378127cbf01dba039bc1"
BASE = "https://huggingface.co/zaakirio/kokoro-ru/resolve/" + REV + "/"
VOICE_IDS = tuple("kokoro_ru_" + x for x in ("sveta", "masha", "dima"))
GRAPHS = {
    "shared": (
        "onnx/model_quantized.onnx",
        "03ab70fbd197ea249cca965cdda0cf76575c2cee45a30f673e67f42c830c69de",
    ),
    "dima": (
        "onnx/model_dima_quantized.onnx",
        "e5bc91f0b15fa85886a82a4fb87e2345fc3de3e6025820a059dde215eb154071",
    ),
}
STYLES = {
    "sveta": "10df737d434a84a04e9de193ff5e9be8a4bbe4944706a236bb64dab317620508",
    "masha": "627c261c34391d16f3b7b21a3aad73e289d97623a4eb5f125a8b7e7fe214b97a",
    "dima": "e774e8859604164aa27c393fa4393c3a4ff2162d37911a39574551edbc801dcb",
}
_LOCK = threading.Lock()
_FRONTEND_LOCK = threading.Lock()
STYLE_SIZE = 510 * 256 * 4


def _assets(voice_id):
    if voice_id not in VOICE_IDS:
        raise ValueError("Unknown Kokoro-RU voice")
    n = voice_id.rsplit("_", 1)[1]
    return (GRAPHS["dima" if n == "dima" else "shared"], ("voices/" + n + ".bin", STYLES[n]))


def _path(d, remote):
    return checked_cache_path(Path(d), "kokoro-ru-" + remote.split("/")[-1])


def _read(path, sha):
    limit = STYLE_SIZE if path.suffix == ".bin" else 150 * 1024**2
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit or hashlib.sha256(data).hexdigest() != sha:
        raise ValueError("Kokoro-RU integrity check failed")
    if path.suffix == ".bin" and (
        len(data) != STYLE_SIZE or not np.isfinite(np.frombuffer(data, dtype="<f4")).all()
    ):
        raise ValueError("Invalid style")
    return data


@lru_cache(maxsize=32)
def _verified(path, sha, identity):
    _read(path, sha)
    if path.suffix == ".onnx":
        validate(path, engine="kokoro", pinned_kokoro=True)
    s = path.stat()
    if (s.st_dev, s.st_ino, s.st_size, s.st_ctime_ns, s.st_mtime_ns) != identity:
        raise ValueError("Kokoro-RU artifact changed during validation")
    return True


def _ok(path, sha):
    try:
        s = path.stat()
        return _verified(path, sha, (s.st_dev, s.st_ino, s.st_size, s.st_ctime_ns, s.st_mtime_ns))
    except (ValueError, OSError):
        return False


def ready(directory, voice_id):
    try:
        return all(_ok(_path(directory, n), s) for n, s in _assets(voice_id))
    except (ValueError, OSError):
        return False


def _install_assets(directory, assets, *, on_progress=None, check_cancelled=None):
    """Deduplicate shared graph downloads, stage every missing artifact before publication."""
    d = Path(directory)
    assets = tuple(dict.fromkeys(assets))
    paths = [_path(d, n) for n, _ in assets]
    d.mkdir(exist_ok=True, parents=True)
    total = len(assets)
    # Don't block another installer or cancellation indefinitely.
    while not _LOCK.acquire(timeout=0.1):
        if check_cancelled:
            check_cancelled()
    try:
        with tempfile.TemporaryDirectory(dir=d) as td:
            staged = []
            for idx, ((remote, sha), dest) in enumerate(zip(assets, paths)):
                if check_cancelled:
                    check_cancelled()
                if _ok(dest, sha):
                    if on_progress:
                        on_progress(100.0 * (idx + 1) / total, 0, 0)
                    continue
                tmp = Path(td) / dest.name
                style = dest.suffix == ".bin"

                def report(p, done, size, idx=idx):
                    if on_progress:
                        on_progress(100.0 * (idx + p / 100) / total, done, size)

                stream_artifact(
                    BASE + remote,
                    tmp,
                    origins=PIPER_ORIGINS,
                    max_bytes=STYLE_SIZE if style else 150 * 1024**2,
                    expected_size=STYLE_SIZE if style else None,
                    expected_sha256=sha,
                    on_progress=report if on_progress else None,
                    check_cancelled=check_cancelled,
                )
                if not _ok(tmp, sha):
                    raise ValueError("Invalid Kokoro-RU artifact")
                staged.append((tmp, dest))
            if check_cancelled:
                check_cancelled()
            # Existing valid assets were not staged. Roll back newly published
            # bytes if a filesystem error interrupts the bundle transaction.
            published = []
            try:
                for index, (tmp, dest) in enumerate(staged):
                    backup = Path(td) / f"previous-{index}"
                    if dest.exists():
                        os.replace(dest, backup)
                    try:
                        os.replace(tmp, dest)
                    except OSError:
                        if backup.exists():
                            os.replace(backup, dest)
                        raise
                    published.append((dest, backup))
            except OSError:
                for dest, backup in reversed(published):
                    if backup.exists():
                        os.replace(backup, dest)
                    else:
                        dest.unlink(missing_ok=True)
                raise
            if on_progress:
                on_progress(100.0, 0, 0)
    finally:
        _LOCK.release()
    return tuple(paths)


def install(directory, voice_id, *, on_progress=None, check_cancelled=None):
    return _install_assets(
        directory, _assets(voice_id), on_progress=on_progress, check_cancelled=check_cancelled
    )


def install_pack(directory, voice_ids, *, on_progress=None, check_cancelled=None):
    """An explicit package install is limited to the exact managed RU siblings."""
    selected = tuple(voice_ids)
    if set(selected) != set(VOICE_IDS[:2]) or len(selected) != 2:
        if selected != (VOICE_IDS[2],):
            raise ValueError("Invalid Kokoro-RU package")
    assets = tuple(asset for voice_id in selected for asset in _assets(voice_id))
    return _install_assets(
        directory, assets, on_progress=on_progress, check_cancelled=check_cancelled
    )


@lru_cache(maxsize=1)
def _frontend():
    import espeakng_loader
    from phonemizer.backend import EspeakBackend
    from phonemizer.backend.espeak.wrapper import EspeakWrapper

    EspeakWrapper.set_library(espeakng_loader.get_library_path())
    EspeakWrapper.set_data_path(espeakng_loader.get_data_path())
    return EspeakBackend(
        language="ru", preserve_punctuation=True, with_stress=True, language_switch="remove-flags"
    )


# Stock eSpeak ignores orthographic acute in some Russian words. Explicitly
# move the IPA stress mark only when orthographic/IPA nuclei align. This is a
# constrained local adapter, not the publisher's custom eSpeak dictionary/G2P.
_RU_VOWELS = "аеёиоуыэюя"
_IPA_VOWELS = frozenset("aɑæɐɒeɛəɜɞɘɚiɪɨɯoɔɵøœuʊʉyʏʌ")
_STRESSED_NUCLEI = dict(zip(_RU_VOWELS, ("a", "e", "o", "i", "o", "u", "ɨ", "ɛ", "u", "a")))
_MARK_TOKEN = re.compile(
    r"https?://[^\s]+|www\.[^\s]+|[@#][\w.+-]+|(?<![\w+])[А-Яа-яЁё]*\+[АЕЁИОУЫЭЮЯаеёиоуыэюя][А-Яа-яЁё]*(?![\w+])",
    re.IGNORECASE,
)


def _marked_word_ipa(word, frontend):
    bare = word.replace("+", "")
    stressed = sum(c.lower() in _RU_VOWELS for c in word[: word.index("+")])
    vowels = [c.lower() for c in bare if c.lower() in _RU_VOWELS]
    ipa = frontend.phonemize([bare], strip=True)[0].replace("ˈ", "").replace("ˌ", "")
    nuclei = [i for i, c in enumerate(ipa) if c in _IPA_VOWELS]
    if len(nuclei) != len(vowels) or stressed >= len(nuclei):
        raise ValueError("Cannot safely apply requested Kokoro-RU stress")
    pos = nuclei[stressed]
    # Preserve consonants, palatalization and punctuation; correct the stressed
    # vowel itself, since stock eSpeak may have reduced the wrong nucleus.
    return ipa[:pos] + "ˈ" + _STRESSED_NUCLEI[vowels[stressed]] + ipa[pos + 1 :]


def marked_ipa(text, frontend):
    out = []
    pos = 0
    for m in _MARK_TOKEN.finditer(text):
        if m.group().startswith(("@", "#")) or m.group().lower().startswith(
            ("http://", "https://", "www.")
        ):
            continue  # Keep protected spans in the ordinary phonemizer.
        part = text[pos : m.start()]
        if part.strip():
            phonemes = frontend.phonemize([part], strip=True)[0]
            if phonemes:
                out.append(phonemes)
        out.append(_marked_word_ipa(m.group(), frontend))
        pos = m.end()
    tail = text[pos:]
    if tail.strip():
        phonemes = frontend.phonemize([tail], strip=True)[0]
        if phonemes:
            out.append(phonemes)
    return " ".join(out)


def chunks(ipa, vocab):
    seq = [vocab[c] for c in ipa if c in vocab]
    while seq:
        k = min(510, len(seq))
        if len(seq) > 510 and vocab.get(" ") in seq[:k]:
            k = max(i for i, t in enumerate(seq[:k], 1) if t == vocab[" "])
        yield seq[:k]
        seq = seq[k:]


class Runtime:
    def __init__(self):
        self.lock = threading.Lock()
        self.session = None
        self.sha = None

    def wav(self, directory, voice_id, text, speed):
        if not isinstance(text, str) or not text.strip() or len(text) > 4096:
            raise ValueError("Invalid text length")
        if not math.isfinite(speed) or not 0.5 <= speed <= 2:
            raise ValueError("Invalid speed")
        (g, gs), (s, ss) = _assets(voice_id)
        gp = _path(directory, g)
        sp = _path(directory, s)
        if not ready(directory, voice_id):
            raise ValueError("Kokoro-RU voice not installed")
        from kokoro_onnx.config import DEFAULT_VOCAB

        plan = hw.plan_for("kokoro")
        with self.lock:
            if self.sha != (gs, hw.key(plan)):
                session = hw.create_session(_read(gp, gs), plan)
                if {v.name for v in session.get_inputs()} != {"input_ids", "style", "speed"} or {
                    v.name for v in session.get_outputs()
                } != {"waveform"}:
                    raise ValueError("Unexpected Kokoro-RU inputs")
                self.session = session
                self.sha = (gs, hw.key(plan))
            style = np.frombuffer(_read(sp, ss), dtype="<f4").reshape(510, 256)
            with _FRONTEND_LOCK:
                from lindoma.tts.accent_config import prepare_kokoro

                marked, mode = prepare_kokoro(text)
                frontend = _frontend()
                ipa = (
                    frontend.phonemize([text], strip=True)[0]
                    if mode == "espeak"
                    else marked_ipa(marked, frontend)
                )
            pcm = []
            samples = 0
            for ids in chunks(ipa, DEFAULT_VOCAB):
                args = {
                    "input_ids": np.array([[0, *ids, 0]], dtype=np.int64),
                    "style": style[len(ids) - 1 : len(ids)],
                    "speed": np.array([speed], dtype=np.float32),
                }
                data = np.asarray(
                    self.session.run(["waveform"], args)[0], dtype=np.float32
                ).reshape(-1)
                samples += data.size
                if not data.size or samples > 24000 * 600 or not np.isfinite(data).all():
                    raise ValueError("Invalid model audio")
                pcm.append((np.clip(data, -1, 1) * 32767).astype("<i2").tobytes())
            if not pcm:
                raise ValueError("No Russian phonemes")
            out = io.BytesIO()
            with wave.open(out, "wb") as wav:
                wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                wav.writeframes(b"".join(pcm))
            return out.getvalue()
