"""Optional pinned Russian Kokoro v2 Q8 adapter; no runtime network."""
from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from typing import TYPE_CHECKING, Protocol, cast
from lindoma.core.model_transport import CancelCheck, ProgressCallback

if TYPE_CHECKING:
    from onnxruntime import InferenceSession


class Phonemizer(Protocol):
    def phonemize(self, text: list[str], *, strip: bool) -> list[str]: ...
import hashlib, io, math, os, re, tempfile, threading, wave
from pathlib import Path
from functools import lru_cache
import numpy as np
from lindoma.hardware import onnx_backend as hw
from lindoma.core.model_transport import checked_cache_path, stream_artifact, PIPER_ORIGINS
from lindoma.core.standalone_onnx import validate

REV='d649c57b239b18c4c384378127cbf01dba039bc1'
BASE='https://huggingface.co/zaakirio/kokoro-ru/resolve/'+REV+'/'
VOICE_IDS=tuple('kokoro_ru_'+x for x in ('sveta','masha','dima'))
GRAPHS={'shared':('onnx/model_quantized.onnx','03ab70fbd197ea249cca965cdda0cf76575c2cee45a30f673e67f42c830c69de'),'dima':('onnx/model_dima_quantized.onnx','e5bc91f0b15fa85886a82a4fb87e2345fc3de3e6025820a059dde215eb154071')}
STYLES={'sveta':'10df737d434a84a04e9de193ff5e9be8a4bbe4944706a236bb64dab317620508','masha':'627c261c34391d16f3b7b21a3aad73e289d97623a4eb5f125a8b7e7fe214b97a','dima':'e774e8859604164aa27c393fa4393c3a4ff2162d37911a39574551edbc801dcb'}
_LOCK=threading.Lock()
_FRONTEND_LOCK=threading.Lock()
STYLE_SIZE=510*256*4

# Exact LFS byte counts previously recorded in RC4's core/voice_pins.py.
GRAPH_BYTES = {"onnx/model_quantized.onnx": 138_285_043,
               "onnx/model_dima_quantized.onnx": 138_285_044}


def _asset_size(remote: str) -> int:
    return STYLE_SIZE if remote.endswith(".bin") else GRAPH_BYTES[remote]


def is_catalog_asset(url: str, size: int, digest: str) -> bool:
    """Authorize the larger transfer budget only for an exact managed asset."""
    return any((url, size, digest) == (BASE + remote, _asset_size(remote), pin)
               for voice_id in VOICE_IDS for remote, pin in _assets(voice_id))


def _assets(voice_id: str) -> tuple[tuple[str, str], tuple[str, str]]:
    if voice_id not in VOICE_IDS: raise ValueError('Unknown Kokoro-RU voice')
    n=voice_id.rsplit('_',1)[1]
    return (GRAPHS['dima' if n=='dima' else 'shared'],('voices/'+n+'.bin',STYLES[n]))

def _path(d: Path | str,remote: str) -> Path: return checked_cache_path(Path(d),'kokoro-ru-'+remote.split('/')[-1])

def _read(path: Path,sha: str) -> bytes:
    limit=STYLE_SIZE if path.suffix=='.bin' else 150*1024**2
    with path.open('rb') as f: data=f.read(limit+1)
    if len(data)>limit or hashlib.sha256(data).hexdigest()!=sha: raise ValueError('Kokoro-RU integrity check failed')
    if path.suffix=='.bin' and (len(data)!=STYLE_SIZE or not np.isfinite(np.frombuffer(data,dtype='<f4')).all()): raise ValueError('Invalid style')
    return data

@lru_cache(maxsize=32)
def _verified(path: Path,sha: str,identity: tuple[int, ...]) -> bool:
    if path.suffix == '.onnx':
        # The dedicated validator verifies SHA-256 on the same mapped graph;
        # only the two upstream Q8 pins are allowed the extra duration output.
        validate(path, engine='kokoro', pinned_kokoro_ru_sha256=sha)
    else:
        _read(path, sha)
    s=path.stat()
    if (s.st_dev,s.st_ino,s.st_size,s.st_ctime_ns,s.st_mtime_ns)!=identity:
        raise ValueError('Kokoro-RU artifact changed during validation')
    return True

def _ok(path: Path,sha: str) -> bool:
    try:
        s=path.stat(); return _verified(path,sha,(s.st_dev,s.st_ino,s.st_size,s.st_ctime_ns,s.st_mtime_ns))
    except (ValueError,OSError): return False

def ready(directory: Path | str,voice_id: str) -> bool:
    try: return all(_ok(_path(directory,n),s) for n,s in _assets(voice_id))
    except (ValueError,OSError): return False

def _install_assets(directory: Path | str, assets: Iterable[tuple[str, str]], *, on_progress: ProgressCallback | None=None, check_cancelled: CancelCheck | None=None) -> tuple[Path, ...]:
    """Deduplicate shared graph downloads, stage every missing artifact before publication."""
    d=Path(directory)
    assets=tuple(dict.fromkeys(assets))
    paths=[_path(d,n) for n,_ in assets]
    d.mkdir(exist_ok=True,parents=True)
    total=len(assets)
    # Don't block another installer or cancellation indefinitely.
    while not _LOCK.acquire(timeout=.1):
        if check_cancelled: check_cancelled()
    try:
        with tempfile.TemporaryDirectory(dir=d) as td:
            staged: list[tuple[Path, Path]] = []
            for idx, ((remote,sha),dest) in enumerate(zip(assets,paths)):
                if check_cancelled: check_cancelled()
                if _ok(dest,sha):
                    if on_progress: on_progress(100.0*(idx+1)/total,0,0)
                    continue
                tmp=Path(td)/dest.name
                style=dest.suffix=='.bin'
                def report(p: float,done: float,size: float,idx: int=idx) -> None:
                    if on_progress: on_progress(100.0*(idx+p/100)/total,done,size)
                stream_artifact(BASE+remote,tmp,origins=PIPER_ORIGINS,
                                max_bytes=STYLE_SIZE if style else 150*1024**2,
                                expected_size=_asset_size(remote),
                                expected_sha256=sha,on_progress=report if on_progress else None,
                                check_cancelled=check_cancelled)
                if not _ok(tmp,sha):
                    raise ValueError('Invalid Kokoro-RU artifact')
                staged.append((tmp,dest))
            if check_cancelled: check_cancelled()
            # Existing valid assets were not staged. Roll back newly published
            # bytes if a filesystem error interrupts the bundle transaction.
            published: list[tuple[Path, Path]] = []
            try:
                for index,(tmp,dest) in enumerate(staged):
                    backup=Path(td)/f"previous-{index}"
                    if dest.exists():
                        os.replace(dest,backup)
                    try:
                        os.replace(tmp,dest)
                    except OSError:
                        if backup.exists(): os.replace(backup,dest)
                        raise
                    published.append((dest,backup))
            except OSError:
                for dest,backup in reversed(published):
                    if backup.exists(): os.replace(backup,dest)
                    else: dest.unlink(missing_ok=True)
                raise
            if on_progress: on_progress(100.0,0,0)
    finally:
        _LOCK.release()
    return tuple(paths)


def install(directory: Path | str,voice_id: str,*,on_progress: ProgressCallback | None=None,check_cancelled: CancelCheck | None=None) -> tuple[Path, ...]:
    return _install_assets(directory,_assets(voice_id),on_progress=on_progress,
                           check_cancelled=check_cancelled)


def install_pack(directory: Path | str, voice_ids: Iterable[str], *, on_progress: ProgressCallback | None=None, check_cancelled: CancelCheck | None=None) -> tuple[Path, ...]:
    """An explicit package install is limited to the exact managed RU siblings."""
    selected=tuple(voice_ids)
    if set(selected) != set(VOICE_IDS[:2]) or len(selected)!=2:
        if selected != (VOICE_IDS[2],):
            raise ValueError("Invalid Kokoro-RU package")
    assets=tuple(asset for voice_id in selected for asset in _assets(voice_id))
    return _install_assets(directory,assets,on_progress=on_progress,
                           check_cancelled=check_cancelled)

@lru_cache(maxsize=1)
def _frontend() -> Phonemizer:
    import espeakng_loader
    from phonemizer.backend import EspeakBackend
    from phonemizer.backend.espeak.wrapper import EspeakWrapper
    EspeakWrapper.set_library(espeakng_loader.get_library_path()); EspeakWrapper.set_data_path(espeakng_loader.get_data_path())
    return cast(Phonemizer, EspeakBackend(language='ru', preserve_punctuation=True, with_stress=True,
                         language_switch='remove-flags', tie='^'))


# eSpeak's tied affricates and several Russian phonemes are not represented
# literally in the Kokoro-RU token vocabulary. Use the model-compatible
# transcription, rather than silently dropping the sounds in chunks().
_PHONEME_MAP = (
    ("a^ɪ", "I"), ("a^ʊ", "W"), ("d^z", "ʣ"), ("d^ʒ", "ʤ"),
    ("e^ɪ", "A"), ("o^ʊ", "O"), ("ə^ʊ", "Q"), ("s^s", "S"),
    ("t^s", "ʦ"), ("t^ʃ", "ʧ"), ("ɔ^ɪ", "Y"), ("^", ""),
    ("-", ""), ('u"', "u"), ("ɭ", "l"), ("ɵ", "o"), ("ʑ", "ʒ"),
    ("ʐ", "ʒ"), ("ʧʲ", "ʧ"),
)
_PUNCTUATION = str.maketrans("«»[]{}", "“”()()")
_REDUCTION_VOWELS = frozenset("aɑoeiuyʌəɪɐɛɨ")
_REDUCED = frozenset("aɑoʌə")


def _reduce_word(word: str) -> str:
    """Optional experimental vowel reduction; never required for existing voices.

    Isolated consonants (Russian prepositions such as "к" and "в") and
    punctuation have no vowels and must pass unchanged.
    """
    vowels = [place for place, sound in enumerate(word) if sound in _REDUCTION_VOWELS]
    if not vowels:
        return word
    primary = word.find("ˈ")
    false_marks = {
        place for place, sound in enumerate(word) if sound == "ˌ" and 0 <= primary < place
    }
    stressed = {
        next((vowel for vowel in vowels if vowel > place), -1)
        for place, sound in enumerate(word)
        if sound in "ˈˌ" and place not in false_marks
    }
    sounds = list(word)
    for place, following in zip(vowels, [*vowels[1:], -1], strict=True):
        if place in stressed or word[place] not in _REDUCED:
            continue
        if place and word[place - 1] in "ʲj":
            sounds[place] = "ɪ"
        elif place == 0 or following in stressed:
            sounds[place] = "ɐ"
        else:
            sounds[place] = "ə"
    return "".join(sound for place, sound in enumerate(sounds) if place not in false_marks)


def to_model_phonemes(ipa: str, *, reduce_vowels: bool = False) -> str:
    """Use vocab-compatible phonemes while preserving the chosen stress frontend.

    Vowel reduction changes pronunciation and awaits a real listening test.
    It is intentionally not enabled by Runtime.wav.
    """
    for espeak, model in _PHONEME_MAP:
        ipa = ipa.replace(espeak, model)
    if reduce_vowels:
        ipa = " ".join(_reduce_word(word) for word in ipa.split())
    # Avoid doubling the explicit length mark if a frontend already used it.
    return re.sub(r"ɕ(?!ː)", "ɕː", ipa)


# Stock eSpeak ignores orthographic acute in some Russian words. Explicitly
# move the IPA stress mark only when orthographic/IPA nuclei align. This is a
# constrained local adapter, not the publisher's custom eSpeak dictionary/G2P.
_RU_VOWELS = "аеёиоуыэюя"
_IPA_VOWELS = frozenset("aɑæɐɒeɛəɜɞɘɚiɪɨɯoɔɵøœuʊʉyʏʌ")
_STRESSED_NUCLEI = dict(zip(_RU_VOWELS, ("a","e","o","i","o","u","ɨ","ɛ","u","a")))
_MARK_TOKEN = re.compile(r"https?://[^\s]+|www\.[^\s]+|[@#][\w.+-]+|(?<![\w+])[А-Яа-яЁё]*\+[АЕЁИОУЫЭЮЯаеёиоуыэюя][А-Яа-яЁё]*(?![\w+])", re.I)


def _marked_word_ipa(word: str, frontend: Phonemizer) -> str:
    bare = word.replace("+", "")
    stressed = sum(c.lower() in _RU_VOWELS for c in word[:word.index("+")])
    vowels = [c.lower() for c in bare if c.lower() in _RU_VOWELS]
    ipa = frontend.phonemize([bare], strip=True)[0].replace("ˈ", "").replace("ˌ", "")
    nuclei = [i for i,c in enumerate(ipa) if c in _IPA_VOWELS]
    if len(nuclei) != len(vowels) or stressed >= len(nuclei):
        raise ValueError("Cannot safely apply requested Kokoro-RU stress")
    pos = nuclei[stressed]
    # Preserve consonants, palatalization and punctuation; correct the stressed
    # vowel itself, since stock eSpeak may have reduced the wrong nucleus.
    return ipa[:pos] + "ˈ" + _STRESSED_NUCLEI[vowels[stressed]] + ipa[pos+1:]


def marked_ipa(text: str, frontend: Phonemizer) -> str:
    out: list[str] = []
    pos = 0
    for m in _MARK_TOKEN.finditer(text):
        if m.group().startswith(("@", "#")) or m.group().lower().startswith(("http://", "https://", "www.")):
            continue  # Keep protected spans in the ordinary phonemizer.
        part = text[pos:m.start()]
        if part.strip():
            phonemes = frontend.phonemize([part], strip=True)[0]
            if phonemes:
                out.append(phonemes)
        out.append(_marked_word_ipa(m.group(),frontend))
        pos = m.end()
    tail = text[pos:]
    if tail.strip():
        phonemes = frontend.phonemize([tail],strip=True)[0]
        if phonemes:
            out.append(phonemes)
    return " ".join(out)


def chunks(ipa: str,vocab: Mapping[str, int]) -> Iterator[list[int]]:
    seq=[vocab[c] for c in ipa if c in vocab]
    while seq:
        k=min(510,len(seq))
        if len(seq)>510 and vocab.get(' ') in seq[:k]: k=max(i for i,t in enumerate(seq[:k],1) if t==vocab[' '])
        yield seq[:k]; seq=seq[k:]

def _check_session_signature(session: InferenceSession) -> None:
    """Check the actual approved graph's typed ORT interface.

    Durations are auxiliary model output. Inference explicitly requests only
    waveform, never treats the integer durations as PCM, and does not widen
    the contract of stock Kokoro or user-imported models.
    """
    inputs = {v.name: v for v in session.get_inputs()}
    outputs = {v.name: v for v in session.get_outputs()}
    if set(inputs) != {"input_ids", "style", "speed"} or set(outputs) != {"waveform", "duration"}:
        raise ValueError("Unexpected Kokoro-RU graph interface")
    tokens, style, speed = (inputs[name] for name in ("input_ids", "style", "speed"))
    waveform, duration = (outputs[name] for name in ("waveform", "duration"))
    if (tokens.type != "tensor(int64)" or len(tokens.shape) != 2
            or style.type != "tensor(float)" or len(style.shape) != 2 or style.shape[1] != 256
            or speed.type != "tensor(float)" or len(speed.shape) != 1
            or waveform.type != "tensor(float)" or len(waveform.shape) != 1
            or duration.type != "tensor(int64)" or len(duration.shape) != 1):
        raise ValueError("Unexpected Kokoro-RU graph tensor metadata")


class Runtime:
    def __init__(self) -> None:
        self.lock=threading.Lock()
        self.session: InferenceSession | None = None
        self.sha: tuple[str, tuple[str, int, str]] | None = None
    def wav(self,directory: Path | str,voice_id: str,text: str,speed: float) -> bytes:
        if not isinstance(text,str) or not text.strip() or len(text)>4096: raise ValueError('Invalid text length')
        if not math.isfinite(speed) or not .5<=speed<=2: raise ValueError('Invalid speed')
        (g,gs),(s,ss)=_assets(voice_id); gp=_path(directory,g); sp=_path(directory,s)
        if not ready(directory,voice_id): raise ValueError('Kokoro-RU voice not installed')
        from kokoro_onnx.config import DEFAULT_VOCAB
        plan=hw.plan_for("kokoro")
        with self.lock:
            if self.sha!=(gs,hw.key(plan)):
                session=cast("InferenceSession", hw.create_session(_read(gp,gs),plan))
                _check_session_signature(session)
                self.session=session; self.sha=(gs,hw.key(plan))
            style=np.frombuffer(_read(sp,ss),dtype='<f4').reshape(510,256)
            with _FRONTEND_LOCK:
                from lindoma.tts.accent_config import prepare_kokoro
                marked,mode=prepare_kokoro(text)
                frontend=_frontend()
                ipa=(frontend.phonemize([text.translate(_PUNCTUATION)], strip=True)[0]
                     if mode=="espeak" else marked_ipa(marked.translate(_PUNCTUATION), frontend))
            pcm: list[bytes] = []; samples=0
            for ids in chunks(to_model_phonemes(ipa), DEFAULT_VOCAB):
                args={'input_ids':np.array([[0,*ids,0]],dtype=np.int64),'style':style[len(ids)-1:len(ids)],'speed':np.array([speed],dtype=np.float32)}
                data=np.asarray(cast("InferenceSession", self.session).run(['waveform'],args)[0],dtype=np.float32).reshape(-1); samples+=data.size
                if not data.size or samples>24000*600 or not np.isfinite(data).all(): raise ValueError('Invalid model audio')
                pcm.append((np.clip(data,-1,1)*32767).astype('<i2').tobytes())
            if not pcm: raise ValueError('No Russian phonemes')
            raw = b''.join(pcm)
            # Do not mark an utterance as played when the model returned only
            # digital silence. User volume is applied later by playback.
            if not any(raw): raise ValueError('Silent Kokoro-RU audio')
            out=io.BytesIO()
            with wave.open(out,'wb') as wav:
                wav.setparams((1,2,24000,0,'NONE','not compressed'))
                wav.writeframes(raw)
            return out.getvalue()
