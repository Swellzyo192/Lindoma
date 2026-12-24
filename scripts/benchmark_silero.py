"""Offline acceptance probe. Writes WAV/JSON only; NEVER opens an audio device.

Use the Lindoma interpreter: python scripts/benchmark_silero.py --help
"""

from __future__ import annotations

import argparse
import array
import io
import json
import math
import random
import sys
import time
import wave
from pathlib import Path

PHRASES = (
    "Доброе утро, ребята!",
    "Слышно меня?",
    "Я плачу за игру, а не плачу от обиды.",
    "Мы пришли в замок, но замок на воротах закрыт.",
    "У меня всё ещё нет ключа.",
    "В эфире уже 23 зрителя.",
    "Кто пришёл в 21:05?",
    "Поезд номер 42 прибыл.",
    "Спасибо за 150 рублей!",
    "Первое место: Котёнок_77.",
    "Успеем за полторы минуты?",
    "На стриме Twitch сегодня тихо.",
    "YouTube снова показывает чат.",
    "Пойдём в лес за ёлкой.",
    "Всё, друзья, идём дальше.",
    "Осталось пять минут.",
    "Кто-то прислал ссылку, но я её не открывал.",
    "Нет, мы ещё не закончили!",
    "Я выучил сорок строк.",
    "Сегодня 12 декабря.",
    "В коробке три яблока и пять груш.",
    "Ура! Получилось с третьей попытки.",
    "Завтра в восемь снова в эфир.",
    "Ну что, начнём?",
    "Лучше взять меч или щит?",
    "Вот это поворот!",
    "Я набрал 2,5 тысячи очков.",
    "Здесь две двери: синяя и красная.",
    "Кот Мурзик спит у окна.",
    "Алёна, скажи ещё раз.",
    "Пока-пока! До встречи.",
    "Привет, Max! Ты включил микрофон?",
    "Плеер поставили на паузу.",
    "Не забудь сохранить настройки.",
    "Громкость сто процентов? Нет, тише!",
    "Адрес в чате не пишите.",
    "Эта дорога ведёт к реке.",
    "Вижу три новых сообщения.",
    "А сегодня точно вторник?",
    "Хорошей игры всем!",
)


def read_pcm(wav):
    with wave.open(io.BytesIO(wav)) as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2 or not w.getnframes():
            raise ValueError("Ожидался непустой PCM16 mono WAV")
        pcm = array.array("h")
        pcm.frombytes(w.readframes(w.getnframes()))
        if sys.byteorder != "little":
            pcm.byteswap()
        return pcm, w.getframerate()


def listening_copy(wav):
    """Match RMS conservatively for subjective A/B; preserve peak headroom."""
    pcm, rate = read_pcm(wav)
    rms = math.sqrt(sum(x * x for x in pcm) / len(pcm))
    peak = max(map(abs, pcm))
    if not peak:
        raise ValueError("Движок вернул цифровую тишину")
    gain = min(3000 / rms, 30000 / peak)
    scaled = array.array("h", (round(x * gain) for x in pcm))
    if sys.byteorder != "little":
        scaled.byteswap()
    stream = io.BytesIO()
    with wave.open(stream, "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        w.writeframes(scaled.tobytes())
    return stream.getvalue()


def p95(values):
    return sorted(values)[math.ceil(0.95 * len(values)) - 1] if values else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="Новый каталог результатов")
    parser.add_argument("--portable", type=Path, help="Тот же корень, что у Lindoma --portable")
    parser.add_argument("--piper", action="store_true", help="Слепое A/B с уже установленной Irina")
    parser.add_argument(
        "--count",
        type=int,
        default=len(PHRASES),
        choices=range(5, len(PHRASES) + 1),
        metavar="5..40",
    )
    args = parser.parse_args()
    src = Path(__file__).resolve().parents[1] / "src"
    if (src / "lindoma").is_dir():
        sys.path.insert(0, str(src))
    from lindoma.tts.audio_utils import apply_audio_volume
    from lindoma.tts.silero_engine import SILERO_VOICE_IDS, SileroEngine
    from lindoma.user_paths import UserDataPaths, apply_user_paths

    if args.portable:
        apply_user_paths(UserDataPaths(args.portable, portable=True))
    engine = SileroEngine()
    if not engine.is_ready():
        parser.exit(2, "Silero не установлен в выбранном профиле. Установите пакет до проверки.\n")
    piper = None
    if args.piper:
        from lindoma.tts.piper_engine import PiperEngine

        piper = PiperEngine()
        if not piper._is_model_downloaded("ru_RU-irina-medium"):
            parser.exit(2, "Для A/B заранее установите Piper ru_RU-irina-medium.\n")
    args.out.mkdir(parents=True, exist_ok=False)
    results, key = [], {}
    randomizer = random.SystemRandom()
    try:
        for i, phrase in enumerate(PHRASES[: args.count]):
            engines = [(engine, SILERO_VOICE_IDS[i % len(SILERO_VOICE_IDS)])]
            if piper:
                engines.append((piper, "ru_RU-irina-medium"))
            randomizer.shuffle(engines)
            for letter, (backend, voice_id) in zip("AB", engines):
                start = time.perf_counter()
                raw = backend.speak(phrase, voice_id)
                latency = time.perf_counter() - start
                pcm, rate = read_pcm(raw)
                if i == 0:
                    muted, muted_rate = read_pcm(apply_audio_volume(raw, 0.0))
                    if rate != muted_rate or len(muted) != len(pcm) or any(muted):
                        raise RuntimeError("Нулевой цифровой регулятор не дал тишины")
                name = f"{i + 1:02d}-{letter}.wav"
                (args.out / name).write_bytes(listening_copy(raw))
                key[name] = voice_id
                results.append(
                    dict(
                        engine=backend.id,
                        phrase=i + 1,
                        cold=(i == 0),
                        wav_ready_s=latency,
                        duration_s=len(pcm) / rate,
                        rtf=latency * rate / len(pcm),
                    )
                )
    finally:
        engine.close()
    warm = [s for s in results if s["engine"] == "silero" and not s["cold"]]
    report = dict(
        cold=[r for r in results if r["cold"]],
        warm_p95_wav_ready_s=p95([r["wav_ready_s"] for r in warm]),
        warm_p95_rtf=p95([r["rtf"] for r in warm]),
        digital_mute="pass",
        note="Time to complete WAV, not to the playback device.",
        samples=results,
    )
    for name, value in (("metrics.json", report), ("blind-key.json", key)):
        (args.out / name).write_text(
            json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(f"Готово: {args.out}. Файлы WAV записаны без воспроизведения.")
    print("Откройте blind-key.json только после сравнения. Измерения: metrics.json.")


if __name__ == "__main__":
    main()
