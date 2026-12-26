"""Offline catalog provenance. These URLs are documentation, not install manifests."""

import json
from dataclasses import dataclass
from pathlib import Path


def _cis_catalog_ids():
    # Keep metadata-only catalog views independent of optional synthesis libraries.
    try:
        index = json.loads(Path(__file__).with_name("voice_index.json").read_text(encoding="utf-8"))
        return frozenset(
            row["voice_id"]
            for row in index
            if row.get("engine") == "silero"
            and str(row.get("voice_id", "")).startswith("silero_cis_ru_")
        )
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return frozenset()


@dataclass(frozen=True)
class Source:
    key: str
    name: tuple[str, str]
    description: tuple[str, str]
    url: str
    voice_ids: frozenset[str]
    demo_url: str = ""
    reference_url: str = ""


UPSTREAM = "https://github.com/snakers4/silero-models"
REV = "d649c57b239b18c4c384378127cbf01dba039bc1"
SOURCES = (
    Source(
        "curated:silero",
        ("Silero Team · RU", "Silero Team · RU"),
        (
            "Официальный v5.6: один пакет на пять голосов. CC BY-NC-SA 4.0. Общее демо автора, не образец выбранного голоса.",
            "Official v5.6: one pack for five voices. CC BY-NC-SA 4.0. The publisher demo is not a sample of the selected voice.",
        ),
        UPSTREAM,
        frozenset("silero_ru_" + s for s in ("aidar", "baya", "kseniya", "xenia", "eugene")),
        "https://habr.com/ru/articles/1094196/",
    ),
    Source(
        "curated:kokoro-ru",
        ("Kokoro-RU · Hugging Face", "Kokoro-RU · Hugging Face"),
        (
            "Адаптация zaakirio, OpenRAIL. Света и Маша используют общую модель; у Димы отдельная модель.",
            "Adaptation by zaakirio, OpenRAIL. Sveta and Masha share a model; Dima uses a separate model.",
        ),
        "https://huggingface.co/zaakirio/kokoro-ru/tree/" + REV,
        frozenset({"kokoro_ru_sveta", "kokoro_ru_masha", "kokoro_ru_dima"}),
    ),
    Source(
        "curated:cis",
        ("Silero CIS Base · RU", "Silero CIS Base · RU"),
        (
            "Отдельный официальный пакет CIS Base. Ударения настраиваются отдельно от v5.6.",
            "Separate official CIS Base pack. Stress options are independent of v5.6.",
        ),
        UPSTREAM + "#v5-cis-base-models",
        _cis_catalog_ids(),
        reference_url="https://huggingface.co/adeshkin/silero-models-v5-cis-base-nostress/commit/5f1a14e56283816b18b77477fed9643884f29afb",
    ),
)
BY_KEY = {source.key: source for source in SOURCES}


def matches_origin(selected, origin, voice_id):
    source = BY_KEY.get(selected)
    if source is not None:
        return origin == "builtin" and voice_id in source.voice_ids
    return not selected or selected == origin
