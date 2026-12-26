"""Offline lexical stress via RUAccent's pinned character ONNX (not its context pipeline)."""
from __future__ import annotations

from typing import TYPE_CHECKING
from threading import Event
from lindoma.core.model_transport import ProgressCallback

if TYPE_CHECKING:
    from onnxruntime import InferenceSession

import hashlib
import os
from functools import lru_cache
from pathlib import Path
import re
import tempfile
import threading
import numpy as np

from lindoma.core.model_transport import checked_cache_path, stream_artifact, PIPER_ORIGINS
from lindoma.user_paths import current

REV = "b78ae5ea1e62beaf138bed1865cd8c3b0b5ca855"
URL = f"https://huggingface.co/ruaccent/accentuator/resolve/{REV}/nn/nn_accent/model.onnx"
SHA = "4e393144e45626f6f1062a0784ef06f921b97321a8e7b87ac2a09a892286500a"
SIZE = 803402
LOCK = threading.RLock()
# Index 12 is Cyrillic а in upstream nn_accent/vocab.txt (first 12 special/non-Russian).
VOCAB = {c: i for i,c in enumerate("абвгдежзийклмнопрстуфхцчшщъыьэюяё", 12)}
VOWELS = "аеёиоуыэюя"
_WORD = re.compile(r"[А-Яа-яЁё+\u0301]+")
_TOKEN = re.compile(r"https?://[^\s]+|www\.[^\s]+|[@#][\w.+-]+|(?<![\w+])[А-Яа-яЁё+\u0301]+(?![\w+])", re.I)
def _path(cache_dir: Path | str | None) -> Path:
    base = Path(cache_dir) if cache_dir is not None else current().cache_dir / "ruaccent"
    return checked_cache_path(base, "ruaccent-word-v1.onnx")

def _verified(path: Path) -> bytes:
    if path.stat().st_size != SIZE:
        raise ValueError("RUAccent model size mismatch")
    with path.open("rb") as stream:
        data = stream.read(SIZE + 1)
    if len(data) != SIZE or hashlib.sha256(data).hexdigest() != SHA:
        raise ValueError("RUAccent integrity check failed")
    return data

@lru_cache(maxsize=1)
def _session(path: Path, ident: tuple[int, ...]) -> tuple[InferenceSession, set[str]]:
    import onnxruntime as ort
    opt = ort.SessionOptions()
    opt.intra_op_num_threads = 1
    s = ort.InferenceSession(_verified(path), sess_options=opt, providers=["CPUExecutionProvider"])
    names = {i.name for i in s.get_inputs()}
    if not ({"input_ids"} <= names <= {"input_ids","attention_mask","token_type_ids"}) or [i.name for i in s.get_outputs()] != ["logits"]:
        raise ValueError("Unexpected RUAccent model interface")
    if not any(_word(w,s,names)==expected for w,expected in (
            ("молоко","молок+о"),("дорога","дор+ога"),("машина","маш+ина"),("работа","раб+ота"))):
        raise ValueError("RUAccent CPU stress probe failed")
    return s, names

def _load(cache_dir: Path | str | None) -> tuple[InferenceSession, set[str]]:
    path = _path(cache_dir)
    st = path.stat()
    return _session(path, (st.st_dev,st.st_ino,st.st_size,st.st_ctime_ns,st.st_mtime_ns))

def is_ready(cache_dir: Path | str | None=None) -> bool:
    try:
        _load(cache_dir)
        return True
    except Exception:
        return False

def install(cache_dir: Path | str | None=None, progress: ProgressCallback | None=None, cancel_event: Event | None=None) -> Path:
    path = _path(cache_dir)
    path.parent.mkdir(parents=True,exist_ok=True)
    def cancel() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("RUAccent installation cancelled")
    with LOCK:
        cancel()
        if is_ready(cache_dir):
            return path
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            target = Path(tmp)/path.name
            stream_artifact(URL,target,origins=PIPER_ORIGINS,max_bytes=SIZE,expected_size=SIZE,
                            expected_sha256=SHA,on_progress=progress,check_cancelled=cancel)
            _load(Path(tmp))
            cancel()
            os.replace(target,path)
    return path

def _word(word: str,session: InferenceSession,names: set[str]) -> str:
    low=word.lower()
    if len(low)>58 or "+" in low or "\u0301" in low or sum(c in VOWELS for c in low)<2:
        return word
    if "ё" in low:
        return word if low.count("ё") != 1 else word[:low.index("ё")]+"+"+word[low.index("ё"):]
    ids=np.asarray([[2,*(VOCAB[c] for c in low),3]],dtype=np.int64)
    feed={"input_ids":ids}
    if "attention_mask" in names: feed["attention_mask"]=np.ones_like(ids)
    if "token_type_ids" in names: feed["token_type_ids"]=np.zeros_like(ids)
    logits=np.asarray(session.run(["logits"],feed)[0])
    if logits.shape!=(1,len(word)+2,3) or not np.isfinite(logits).all(): raise ValueError("Invalid RUAccent prediction")
    scores=logits[0,1:-1]
    ps=np.exp(scores-scores.max(axis=1,keepdims=True))
    ps/=ps.sum(axis=1,keepdims=True)
    valid=[(p[1],i) for i,p in enumerate(ps) if low[i] in VOWELS and p.argmax()==1 and p[1]>=0.55]
    if not valid: return word
    i=max(valid)[1]
    return word[:i]+"+"+word[i:]

def accent(text: str,cache_dir: Path | str | None=None) -> str:
    if not isinstance(text,str) or len(text)>4096: raise ValueError("Invalid RUAccent text")
    session,names=_load(cache_dir)
    memo: dict[str, str] = {}
    def replace(match: re.Match[str]) -> str:
        word=match.group()
        if not _WORD.fullmatch(word): return word
        if word not in memo: memo[word]=_word(word,session,names)
        return memo[word]
    return _TOKEN.sub(replace,text)
