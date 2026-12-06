"""ШАГ 2 — вертикальный срез: Piper TTS → WAV-байты → звук.

Запуск из корня репозитория:

    python scripts/test_vertical_slice.py

Скрипт:
1. Инициализирует ``PiperEngine``.
2. Скачивает (при необходимости) модель выбранного русского голоса.
3. Синтезирует фразу и проверяет, что результат — корректный WAV.
4. Сохраняет WAV во временный файл и воспроизводит его через sounddevice.
"""

from __future__ import annotations

import io
import sys
import tempfile
import time
import wave
from pathlib import Path

# Позволять запускать скрипт из checkout без установки пакета.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voxforge.tts.piper_engine import PiperEngine  # noqa: E402

TEST_TEXT = "Привет, это тест вертикального среза VoxForge"


def pick_voice(engine: PiperEngine) -> str:
    """Выбрать голос: локальный русский, иначе первый русский из каталога."""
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

    # Проверка: результат — валидный WAV-контейнер.
    with wave.open(io.BytesIO(wav_bytes)) as wav:
        duration = wav.getnframes() / wav.getframerate()
        print(
            f"WAV проверен: {duration:.2f} сек, {wav.getframerate()} Hz, "
            f"{wav.getnchannels()} кан., {wav.getsampwidth() * 8} бит"
        )

    out_path = Path(tempfile.gettempdir()) / "voxforge_vertical_slice.wav"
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
    except Exception as exc:  # noqa: BLE001 — нет аудиоустройства и т.п.
        print(f"Воспроизведение недоступно: {exc}")
        print(f"WAV-файл сохранён для прослушивания: {out_path}")
        print("Вертикальный срез ПРОВАЛЕН: синтез есть, но звук недоступен (exit 2).")
        return 2

    print("Вертикальный срез пройден: Piper → WAV-байты → звук.")
    return 0


if __name__ == "__main__":
    sys.exit(main())