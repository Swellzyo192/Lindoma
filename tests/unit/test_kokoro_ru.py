"""The Russian Kokoro voices: phonemes, model input and installation."""

from __future__ import annotations

import hashlib
import io
import struct
import wave
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest
from kokoro_onnx.config import DEFAULT_VOCAB

from lindoma.core import model_transport
from lindoma.core.voice_pins import KOKORO_RU_STYLES, PinnedFile
from lindoma.tts import kokoro_ru
from lindoma.tts.kokoro_engine import KokoroModelNotReady
from lindoma.voices.engines import ENGINES, engine_by_prefix

if TYPE_CHECKING:
    from pathlib import Path


class _Session:
    """Return one sample per token and keep the inputs."""

    def __init__(self, path: Path, providers: list[str]) -> None:
        assert path.is_file()
        assert providers == ["CPUExecutionProvider"]
        self.inputs: list[dict[str, Any]] = []

    def run(self, outputs: list[str], inputs: dict[str, Any]) -> list[Any]:
        assert outputs == ["waveform"]
        self.inputs.append(inputs)
        return [np.full((1, inputs["input_ids"].size), 0.5, np.float32)]


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> kokoro_ru.KokoroRuEngine:
    """Return an engine with small stand-ins for the five files and no real inference."""
    style = b"".join(struct.pack("<f", row) * 256 for row in range(510))
    contents = {file.url: b"model " + file.url.encode() for file in kokoro_ru._FILES}
    contents |= {file.url: style for file in KOKORO_RU_STYLES.values()}

    def small(file: PinnedFile) -> PinnedFile:
        body = contents[file.url]
        return PinnedFile(file.url, len(body), hashlib.sha256(body).hexdigest())

    styles = {voice: small(file) for voice, file in KOKORO_RU_STYLES.items()}
    models = small(kokoro_ru.KOKORO_RU_MODEL), small(kokoro_ru.KOKORO_RU_DIMA_MODEL)
    monkeypatch.setattr(kokoro_ru, "KOKORO_RU_STYLES", styles)
    monkeypatch.setattr(kokoro_ru, "KOKORO_RU_MODEL", models[0])
    monkeypatch.setattr(kokoro_ru, "KOKORO_RU_DIMA_MODEL", models[1])
    monkeypatch.setattr(kokoro_ru, "_FILES", (*styles.values(), *models))
    monkeypatch.setattr("onnxruntime.InferenceSession", _Session)

    def respond(url: str, origins: frozenset[str]) -> io.BytesIO:
        assert "huggingface.co" in origins
        return io.BytesIO(contents[url])

    monkeypatch.setattr(model_transport, "open_trusted", respond)
    return kokoro_ru.KokoroRuEngine(tmp_path)


def _phonemes(text: str) -> str:
    (ipa,) = kokoro_ru._espeak().phonemize([text], strip=True)
    return kokoro_ru.to_model_phonemes(ipa)


def test_hard_l_reaches_the_model() -> None:
    assert "ɭ" not in DEFAULT_VOCAB
    (raw,) = kokoro_ru._espeak().phonemize(["лук, стол, молоко"], strip=True)
    assert raw.count("ɭ") == 3
    assert _phonemes("лук, стол, молоко") == "lˈuk, stˈol, məlɐkˈo"


def test_every_russian_letter_maps_into_the_vocabulary() -> None:
    text = (
        "Съешь же ещё этих мягких французских булок, да выпей чаю! "
        "Цыплёнок учится (джаз)… Шестьдесят борщей, чувство, объезд; что-то: «ёлка»?"
    )
    phonemes = _phonemes(text.translate(kokoro_ru._PUNCTUATION))
    assert set(phonemes) <= set(DEFAULT_VOCAB)


@pytest.mark.parametrize(
    ("ipa", "expected"),
    [
        ("ʌknˈo", "ɐknˈo"),
        ("ɡʌɭʌvˈɑ", "ɡəlɐvˈɑ"),
        ("ut^ʃʲˈit^sˌʌ", "uʧˈiʦə"),
        ("dʲˈeɭa", "dʲˈelə"),
        ("jʌvlʲˈatʲ", "jɪvlʲˈatʲ"),
        ("bˈorɕ", "bˈorɕː"),
    ],
)
def test_unstressed_vowels_are_reduced(ipa: str, expected: str) -> None:
    assert kokoro_ru.to_model_phonemes(ipa) == expected


def test_word_without_vowels_is_kept() -> None:
    assert _phonemes("играю в доту") == "ɪɡrˈɑju v dˈotu"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("старый за́мок", "stˈɑryj zˈɑmək"),
        ("в за́мок, (замо́к)!", "v zˈɑmək, (zɐmˈok)!"),
        ("щаве́ль", "ɕːɐvʲˈel"),
        ("свёкла́", "svʲɪklˈɑ"),
        ("же́на", "ʒˈɛnə"),
        ("коне́чно", "kɐnʲˈeʃnə"),
        ("С́ША", "sɛʃɛˈɑ"),
    ],
)
def test_stress_marks_move_the_stress(text: str, expected: str) -> None:
    ipa = kokoro_ru.phonemize(kokoro_ru._espeak(), text)
    assert kokoro_ru.to_model_phonemes(ipa) == expected


def test_long_text_is_split_at_spaces() -> None:
    text = " ".join(["слово"] * 300)
    parts = kokoro_ru.split_phonemes(text)
    assert " ".join(parts) == text
    assert max(map(len, parts)) <= kokoro_ru.MAX_PHONEMES
    assert kokoro_ru.split_phonemes("а" * 511) == ["а" * 510, "а"]
    assert kokoro_ru.split_phonemes("") == []


def test_model_input(engine: kokoro_ru.KokoroRuEngine) -> None:
    with pytest.raises(KokoroModelNotReady):
        engine.speak("Привет", "kokoro_ru_sveta")
    engine.ensure_model()
    assert engine.is_ready()
    audio = engine.speak("Привет", "kokoro_ru_sveta", 9)
    assert engine._loaded is not None
    session: Any = engine._loaded[1]
    (inputs,) = session.inputs
    ids = inputs["input_ids"]
    assert (ids.dtype, ids[0, 0], ids[0, -1]) == (np.int64, 0, 0)
    assert inputs["style"].shape == (1, 256)
    assert inputs["style"][0, 0] == ids.size - 3
    assert (inputs["speed"].dtype, inputs["speed"].tolist()) == (np.float32, [2.0])
    with wave.open(io.BytesIO(audio)) as wav:
        assert (wav.getframerate(), wav.getnframes()) == (24000, ids.size)


def test_voices_of_one_model_share_the_session(engine: kokoro_ru.KokoroRuEngine) -> None:
    engine.ensure_model()
    sessions: list[object] = []
    for voice in ("sveta", "masha", "dima"):
        engine.speak("Да", f"kokoro_ru_{voice}")
        assert engine._loaded is not None
        sessions.append(engine._loaded[1])
    assert sessions[0] is sessions[1]
    assert sessions[1] is not sessions[2]


def test_damaged_model_is_not_loaded(engine: kokoro_ru.KokoroRuEngine, tmp_path: Path) -> None:
    engine.ensure_model()
    model = tmp_path / "model_quantized.onnx"
    content = model.read_bytes()
    model.write_bytes(content[::-1])
    with pytest.raises(KokoroModelNotReady):
        engine.speak("Привет", "kokoro_ru_sveta")
    engine.ensure_model()
    assert model.read_bytes() == content


def test_text_without_sounds_gives_an_empty_wav(engine: kokoro_ru.KokoroRuEngine) -> None:
    engine.ensure_model()
    with wave.open(io.BytesIO(engine.speak("", "kokoro_ru_dima"))) as wav:
        assert wav.getnframes() == 0


def test_voice_ids_belong_to_the_engine() -> None:
    assert engine_by_prefix("kokoro_ru_sveta") is ENGINES["kokoro_ru"]
    with pytest.raises(ValueError, match="Kokoro RU"):
        engine_by_prefix("kokoro_ru_unknown")
