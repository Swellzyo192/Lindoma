"""Public identifiers of separately installed Russian Kokoro adaptations."""
from collections.abc import Iterator

RU_NAMES = {
    "kokoro_ru_sveta": ("Света", "Sveta"),
    "kokoro_ru_masha": ("Маша", "Masha"),
    "kokoro_ru_dima": ("Дима", "Dima"),
}


def index_entries(created_at: str) -> Iterator[dict[str, object]]:
    for voice_id in RU_NAMES:
        gender = "male" if voice_id == "kokoro_ru_dima" else "female"
        yield dict(voice_id=voice_id, engine="kokoro", language="ru", gender=gender,
                   quality="high", sample_rate=24000, license="OpenRAIL", preview_url=None,
                   download_url=None, download_size_mb=0.0,
                   tags=["kokoro", "local", "ru", "optional", "community"], created_at=created_at)
