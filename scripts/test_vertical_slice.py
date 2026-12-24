"""Step 2 - vertical slice: Piper TTS -> WAV bytes -> sound.

Run from the repo root:

    python scripts/test_vertical_slice.py

Script:
1. Initialises ``PiperEngine``.
2. Downloads the model for the selected Russian voice (if needed).
3. Synthesises a phrase and checks the result is a valid WAV.
4. Saves the WAV to a temp file and plays it through sounddevice.
"""

from __future__ import annotations

import io
import sys
import tempfile
import time
import wave
from pathlib import Path

# Allow running the script from a checkout without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from lindoma.tts.piper_engine import PiperEngine  # noqa: E402

TEST_TEXT = "Привет, это тест вертикального среза Lindoma"


def pick_voice(engine: PiperEngine) -> str:
    """Pick a voice: a local Russian one, else the first Russian in the catalog."""
    voices = engine.list_voices()
    local_ru = [v for v in voices if v.language == "ru" and v.is_local]
    if local_ru:
        return local_ru[0].id
    ru = [v for v in voices if v.language == "ru"]
    if not ru:
        raise SystemExit("В каталоге PIPER_VOICES нет русского голоса")
    return ru[0].id


def main() -> int:
    engine = PiperEngine()
    voice_id = pick_voice(engine)
    print(f"Движок: {engine.name} (id={engine.id}, локальный={not engine.is_cloud})")
    print(f"Голос: {voice_id}")
    print(f"Кэш моделей: {engine._cache_dir}")

    if not engine._is_model_downloaded(voice_id):
        print(f"Модель не найдена — скачиваю {voice_id} с HuggingFace ...")
        model_path = engine.ensure_voice(voice_id)
        print(f"Модель скачана: {model_path}")
    else:
        print("Модель уже скачана, пропускаю загрузку.")

    print("Начинаю синтез...")
    started = time.perf_counter()
    wav_bytes = engine.speak(TEST_TEXT, voice_id)
    elapsed = time.perf_counter() - started
    print(f"Синтез завершён за {elapsed:.2f} сек ({len(wav_bytes)} байт WAV)")

    # Check: the result is a valid WAV container.
    with wave.open(io.BytesIO(wav_bytes)) as wav:
        duration = wav.getnframes() / wav.getframerate()
        print(
            f"WAV проверен: {duration:.2f} сек, {wav.getframerate()} Hz, "
            f"{wav.getnchannels()} кан., {wav.getsampwidth() * 8} бит"
        )

    out_path = Path(tempfile.gettempdir()) / "lindoma_vertical_slice.wav"
    out_path.write_bytes(wav_bytes)
    print(f"Файл сохранён: {out_path}")

    print("Воспроизведение...")
    try:
        import sounddevice as sd
        import soundfile as sf

        data, sample_rate = sf.read(io.BytesIO(wav_bytes))
        sd.play(data, sample_rate)
        sd.wait()
        print("Воспроизведение завершено успешно.")
    except Exception as exc:  # noqa: BLE001 - no audio device, etc.
        print(f"Воспроизведение недоступно: {exc}")
        print(f"WAV-файл сохранён для прослушивания: {out_path}")
        print("Вертикальный срез ПРОВАЛЕН: синтез есть, но звук недоступен (exit 2).")
        return 2

    print("Вертикальный срез пройден: Piper → WAV-байты → звук.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
