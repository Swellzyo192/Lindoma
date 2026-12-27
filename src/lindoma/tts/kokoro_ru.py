"""Russian voices for the Kokoro model: huggingface.co/zaakirio/kokoro-ru.

``kokoro_onnx`` cannot run them: it drops the hard "л" (ɭ), which is not in the vocabulary,
and version 0.4.7 sends an integer speed to models with an ``input_ids`` input.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import numpy as np
from typing_extensions import override

from lindoma.core.model_transport import PIPER_ORIGINS, looks_installed, matches_digest
from lindoma.core.stress import ACUTE
from lindoma.core.voice_files import all_match, file_path, install_files
from lindoma.core.voice_pins import KOKORO_RU_DIMA_MODEL, KOKORO_RU_MODEL, KOKORO_RU_STYLES
from lindoma.tts._base_types import BaseEngine
from lindoma.tts.kokoro_engine import (
    MAX_SPEED,
    MIN_SPEED,
    SAMPLE_RATE,
    KokoroModelNotReady,
    pcm_wav,
    to_pcm,
)
from lindoma.user_paths import current
from lindoma.voices.model import Voice, VoiceGender, VoiceQuality, VoiceSource

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from numpy.typing import NDArray
    from phonemizer.backend import EspeakBackend

    from lindoma.core.voice_downloader import ProgressCallback
    from lindoma.core.voice_pins import PinnedFile

_FILES = (*KOKORO_RU_STYLES.values(), KOKORO_RU_MODEL, KOKORO_RU_DIMA_MODEL)
_MALE = "kokoro_ru_dima"
# One style vector for every length of the phoneme string.
MAX_PHONEMES = 510
_STYLE_SHAPE = (MAX_PHONEMES, 1, 256)

# The phonemes of eSpeak -> the vocabulary of the model, in the publisher's order.
_NORMALIZED = (
    ("a^ɪ", "I"),
    ("a^ʊ", "W"),
    ("d^z", "ʣ"),
    ("d^ʒ", "ʤ"),
    ("e^ɪ", "A"),
    ("o^ʊ", "O"),
    ("ə^ʊ", "Q"),
    ("s^s", "S"),
    ("t^s", "ʦ"),
    ("t^ʃ", "ʧ"),
    ("ɔ^ɪ", "Y"),
    ("^", ""),
    ("-", ""),
    ('u"', "u"),
    ("ɭ", "l"),
    ("ɵ", "o"),
    ("ʑ", "ʒ"),
    ("ʐ", "ʒ"),
    ("ʧʲ", "ʧ"),
)
_PUNCTUATION = str.maketrans("«»[]{}", "“”()()")
_VOWELS = frozenset("aɑoeiuyʌəɪɐɛɨ")
_REDUCED = frozenset("aɑoʌə")
_STRESSED = dict(zip("аеёиоуыэюя", "ɑeoiouyɛuɑ", strict=True))
_AFTER_HARD = {"i": "y", "e": "ɛ"}
_MARKED_WORD = re.compile(rf"(.*?(?<!\w)(\w+{ACUTE}\w*)|.+$)", re.DOTALL)
_SPACE_BEFORE_PUNCTUATION = re.compile(r" +(?=[,.;:!?…)”])")


def _reduce_word(word: str) -> str:
    """Weaken the unstressed "a" and "o", which eSpeak leaves almost full.

    ɐ stands at the start of the word and right before the stress, ɪ after a soft consonant,
    ə elsewhere.
    """
    primary = word.find("ˈ")
    vowels = [place for place, sound in enumerate(word) if sound in _VOWELS]
    if not vowels:  # a preposition: "в", "к", "с"
        return word
    # A secondary stress after the primary one is an eSpeak error in reflexive verbs.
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


def _normalize(ipa: str) -> str:
    for espeak, model in _NORMALIZED:
        ipa = ipa.replace(espeak, model)
    return ipa


def _move_stress(word: str, ipa: str) -> str:
    """Stress the vowel before the acute, which eSpeak ignores."""
    before = [letter for letter in word[: word.index(ACUTE)].lower() if letter in _STRESSED]
    sounds = list(_normalize(ipa))
    vowels = [sound for sound in sounds if sound in _VOWELS]
    if not before or len(vowels) != sum(letter in _STRESSED for letter in word.lower()):
        return ipa
    if sum(sound in _VOWELS for sound in ipa.partition("ˈ")[0]) == len(before) - 1:
        return ipa  # eSpeak agrees
    # An unstressed "е" sounds like "и".
    sounds = ["i" if sound == "e" else sound for sound in sounds if sound not in "ˈˌ"]
    place = [place for place, sound in enumerate(sounds) if sound in _VOWELS][len(before) - 1]
    vowel = _STRESSED[before[-1]]
    if place and sounds[place - 1] in "ʃʒʦ":
        vowel = _AFTER_HARD.get(vowel, vowel)
    sounds[place] = "ˈ" + vowel
    return "".join(sounds)


def phonemize(backend: EspeakBackend, text: str) -> str:
    """Return eSpeak phonemes that follow the stress marks of the text."""
    # A part ends with its marked word: eSpeak spells a preposition that stands last.
    # It gets no acutes, because it does not find such words in its dictionary.
    parts = _MARKED_WORD.findall(text)
    phonemes = backend.phonemize([part.replace(ACUTE, "") for part, _ in parts], strip=True)
    for place, (_, word) in enumerate(parts):
        if word:
            start, space, ipa = phonemes[place].rpartition(" ")
            phonemes[place] = start + space + _move_stress(word, ipa)
    return _SPACE_BEFORE_PUNCTUATION.sub("", " ".join(phonemes))


def to_model_phonemes(ipa: str) -> str:
    """Turn eSpeak phonemes with "^" ties into the ones the model was trained on."""
    ipa = _normalize(ipa)
    reduced = " ".join(_reduce_word(word) for word in ipa.split())
    return reduced.replace("ɕ", "ɕː")


def split_phonemes(phonemes: str) -> list[str]:
    """Cut the string at spaces into parts that the model accepts."""
    parts: list[str] = []
    while len(phonemes) > MAX_PHONEMES:
        cut = phonemes.rfind(" ", 1, MAX_PHONEMES + 1)
        cut = cut if cut > 0 else MAX_PHONEMES
        parts.append(phonemes[:cut])
        phonemes = phonemes[cut:].lstrip()
    return [*parts, phonemes] if phonemes else parts


def _espeak() -> EspeakBackend:
    import espeakng_loader
    from phonemizer.backend import EspeakBackend
    from phonemizer.backend.espeak.wrapper import EspeakWrapper

    EspeakWrapper.set_library(espeakng_loader.get_library_path())
    EspeakWrapper.set_data_path(espeakng_loader.get_data_path())
    return EspeakBackend(
        "ru",
        preserve_punctuation=True,
        with_stress=True,
        tie="^",
        language_switch="remove-flags",
    )


def _model_of(voice_id: str) -> PinnedFile:
    return KOKORO_RU_DIMA_MODEL if voice_id == _MALE else KOKORO_RU_MODEL


class _Model(Protocol):
    """The part of ``onnxruntime.InferenceSession`` in use; the original has no full types."""

    def run(self, outputs: list[str], inputs: dict[str, NDArray[Any]], /) -> Sequence[Any]: ...


class KokoroRuEngine(BaseEngine):
    """Three Russian voices; Sveta and Masha share a model."""

    def __init__(self, cache_dir: Path | str | None = None) -> None:
        self._cache_dir = Path(cache_dir) if cache_dir else current().cache_dir / "kokoro_ru"
        self._lock = threading.Lock()
        self._backend: EspeakBackend | None = None
        self._loaded: tuple[PinnedFile, _Model] | None = None

    @property
    @override
    def id(self) -> str:
        return "kokoro_ru"

    @property
    @override
    def name(self) -> str:
        return "Kokoro RU (local)"

    @property
    @override
    def is_cloud(self) -> bool:
        return False

    @property
    @override
    def ram_impact_mb(self) -> int:
        return 800

    def is_ready(self) -> bool:
        return all_match(self._cache_dir, _FILES, looks_installed)

    def ensure_model(
        self,
        *,
        on_progress: ProgressCallback | None = None,
        check_cancelled: Callable[[], None] | None = None,
    ) -> None:
        """Download the missing files of the package."""
        install_files(self._cache_dir, _FILES, PIPER_ORIGINS, on_progress, check_cancelled)

    def ensure_voice(self, voice_id: str) -> None:
        """Check that the voice exists and is installed; never download."""
        if voice_id not in KOKORO_RU_STYLES:
            message = f"Unknown Kokoro RU voice: {voice_id!r}"
            raise ValueError(message)
        if not self.is_ready():
            raise _not_ready()

    @override
    def list_voices(self) -> list[Voice]:
        installed = self.is_ready()
        return [
            Voice(
                id=voice_id,
                name=voice_id.removeprefix("kokoro_ru_").title(),
                source=VoiceSource.KOKORO_RU,
                language="ru",
                language_name="Русский",
                quality=VoiceQuality.HIGH,
                gender=VoiceGender.MALE if voice_id == _MALE else VoiceGender.FEMALE,
                is_local=installed,
                tags=("high", "neural"),
            )
            for voice_id in KOKORO_RU_STYLES
        ]

    @override
    def speak(self, text: str, voice_id: str, speed: float = 1.0) -> bytes:
        """Generate speech and return WAV bytes (16-bit PCM, 24 kHz mono)."""
        if speed <= 0:
            message = f"speed must be positive, got {speed}"
            raise ValueError(message)
        self.ensure_voice(voice_id)
        rate = np.array([min(MAX_SPEED, max(MIN_SPEED, speed))], np.float32)
        with self._lock:
            session = self._session(voice_id)
            style = np.fromfile(file_path(self._cache_dir, KOKORO_RU_STYLES[voice_id]), "<f4")
            style = style.reshape(_STYLE_SHAPE)
            pcm = b"".join(
                self._run(session, ids, style[len(ids) - 1], rate) for ids in self._tokens(text)
            )
        return pcm_wav(pcm, SAMPLE_RATE)

    def _tokens(self, text: str) -> list[list[int]]:
        from kokoro_onnx.config import DEFAULT_VOCAB

        if self._backend is None:
            self._backend = _espeak()
        ipa = phonemize(self._backend, text.translate(_PUNCTUATION))
        known = "".join(sound for sound in to_model_phonemes(ipa) if sound in DEFAULT_VOCAB)
        return [[DEFAULT_VOCAB[sound] for sound in part] for part in split_phonemes(known)]

    @staticmethod
    def _run(
        session: _Model,
        ids: list[int],
        style: NDArray[np.float32],
        speed: NDArray[np.float32],
    ) -> bytes:
        inputs = {"input_ids": np.array([[0, *ids, 0]], np.int64), "style": style, "speed": speed}
        return to_pcm(session.run(["waveform"], inputs)[0])

    def _session(self, voice_id: str) -> _Model:
        """Keep one model in memory; Dima's model replaces the one of Sveta and Masha."""
        model = _model_of(voice_id)
        if self._loaded is None or self._loaded[0] != model:
            if not all_match(self._cache_dir, (KOKORO_RU_STYLES[voice_id], model), matches_digest):
                raise _not_ready()
            from onnxruntime import InferenceSession

            self._loaded = None
            session = InferenceSession(
                file_path(self._cache_dir, model), providers=["CPUExecutionProvider"]
            )
            self._loaded = (model, session)
        return self._loaded[1]


def _not_ready() -> KokoroModelNotReady:
    return KokoroModelNotReady("Установите пакет Kokoro RU в каталоге голосов.")
