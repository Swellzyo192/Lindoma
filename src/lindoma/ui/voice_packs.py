"""Models that serve many voices and are installed as one package."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from lindoma.tts.silero_errors import DAMAGED, SileroError
from lindoma.ui.error_text import error_text
from lindoma.user_paths import current
from lindoma.voices.engines import ENGINES

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from lindoma.core.voice_downloader import ProgressCallback

    Install = Callable[[Path, ProgressCallback, Callable[[], None]], None]


@dataclass(frozen=True)
class VoicePack:
    """One package: how to install it and what its cards say."""

    key: str
    engine: str
    sample_voice: str  # announced after the installation so that lists refresh
    install: Install
    is_installed: Callable[[Path], bool]
    # Texts are (ru, en).
    button: tuple[str, str]
    tooltip: tuple[str, str]
    question_title: tuple[str, str]
    question: tuple[str, str]
    notice: str = ""
    # install() from a folder prepared on another computer, without the network.
    install_from: Callable[[Path, Path, ProgressCallback, Callable[[], None]], None] | None = None
    # Set when an installed package can be checked and installed again.
    repair_button: tuple[str, str] | None = None

    def directory(self) -> Path:
        """Return the package folder of the active profile."""
        return ENGINES[self.engine].cache_dir(current())


def _install_kokoro(
    directory: Path, on_progress: ProgressCallback, check_cancelled: Callable[[], None]
) -> None:
    from lindoma.tts.kokoro_engine import KokoroEngine

    KokoroEngine(directory).ensure_model(on_progress=on_progress, check_cancelled=check_cancelled)


def _kokoro_installed(directory: Path) -> bool:
    from lindoma.tts.kokoro_engine import KokoroEngine

    return KokoroEngine(directory).is_ready()


def _install_kokoro_ru(
    directory: Path, on_progress: ProgressCallback, check_cancelled: Callable[[], None]
) -> None:
    from lindoma.tts.kokoro_ru import KokoroRuEngine

    KokoroRuEngine(directory).ensure_model(on_progress=on_progress, check_cancelled=check_cancelled)


def _kokoro_ru_installed(directory: Path) -> bool:
    from lindoma.tts.kokoro_ru import KokoroRuEngine

    return KokoroRuEngine(directory).is_ready()


def _silero_installed(directory: Path) -> bool:
    from lindoma.tts.silero_engine import SileroEngine

    return SileroEngine(directory).is_ready()


def _silero_cis_installed(directory: Path) -> bool:
    from lindoma.tts.silero_cis import SileroCisEngine

    return SileroCisEngine(directory).is_ready()


# By the key in silero_assets.PACKAGES.
_SILERO_INSTALLED = {"ru": _silero_installed, "cis": _silero_cis_installed}


def _install_silero_package(
    name: str,
    source: Path | None,
    directory: Path,
    on_progress: ProgressCallback,
    check_cancelled: Callable[[], None],
) -> None:
    from lindoma.tts.silero_assets import PACKAGES, Transfer, install

    try:
        install(
            directory,
            PACKAGES[name],
            accept_license=True,  # the question of the pack
            transfer=Transfer(on_progress, check_cancelled, source),
        )
    except SileroError as exc:
        # The card shows the text of the error.
        raise RuntimeError(error_text(exc)) from exc
    if not _SILERO_INSTALLED[name](directory):
        raise RuntimeError(error_text(SileroError(DAMAGED)))


KOKORO_PACK = VoicePack(
    key="@kokoro-v1.0",
    engine="kokoro",
    sample_voice="af_heart",
    install=_install_kokoro,
    is_installed=_kokoro_installed,
    button=("Установить пакет Kokoro", "Install Kokoro"),
    tooltip=(
        "Общий пакет всех голосов Kokoro: 337,4 МиБ",
        "One package for all Kokoro voices: 337.4 MiB",
    ),
    question_title=("Установка Kokoro", "Kokoro installation"),
    question=(
        (
            "Скачать общий пакет для всех голосов Kokoro (353 746 785 байт, "
            "337,4 МиБ)? После установки они будут работать офлайн."
        ),
        (
            "Download one package for all Kokoro voices (353,746,785 bytes, "
            "337.4 MiB)? After the installation they work offline."
        ),
    ),
)
KOKORO_RU_PACK = VoicePack(
    key="@kokoro-ru-v2",
    engine="kokoro_ru",
    sample_voice="kokoro_ru_sveta",
    install=_install_kokoro_ru,
    is_installed=_kokoro_ru_installed,
    button=("Установить Kokoro RU", "Install Kokoro RU"),
    tooltip=(
        "Русские голоса Света, Маша и Дима: 265,3 МиБ",
        "The Russian voices Sveta, Masha and Dima: 265.3 MiB",
    ),
    question_title=("Установка Kokoro RU", "Kokoro RU installation"),
    question=(
        (
            "Скачать три русских голоса (265,3 МиБ)? После установки они работают офлайн. "
            "Автор распространяет их по лицензии OpenRAIL: её ограничения на использование "
            "действуют и для вас. Описание: huggingface.co/zaakirio/kokoro-ru"
        ),
        (
            "Download three Russian voices (265.3 MiB)? After the installation they work "
            "offline. The author distributes them under OpenRAIL: its use restrictions apply "
            "to you as well. Description: huggingface.co/zaakirio/kokoro-ru"
        ),
    ),
    notice="zaakirio/kokoro-ru · OpenRAIL",
)
SILERO_PACK = VoicePack(
    key="@silero-v5.6-ru",
    engine="silero",
    sample_voice="silero_ru_aidar",
    install=partial(_install_silero_package, "ru", None),
    install_from=partial(_install_silero_package, "ru"),
    is_installed=_silero_installed,
    button=("Установить Silero RU", "Install Silero RU"),
    tooltip=(
        "Общий пакет пяти русских голосов и отдельная среда CPU",
        "One package of five Russian voices and a separate CPU runtime",
    ),
    question_title=("Установка Silero v5.6 RU", "Silero v5.6 RU installation"),
    question=(
        (
            "Будут скачаны общий пакет пяти голосов и отдельная среда PyTorch CPU. "
            "Модель Silero распространяется по CC BY-NC-SA 4.0: только некоммерческое "
            "использование, с указанием авторства и сохранением лицензии для производных. "
            "Для монетизированных трансляций могут потребоваться отдельные права. "
            "Принять условия и установить?"
        ),
        (
            "A package of five voices and a separate PyTorch CPU runtime will be downloaded. "
            "The Silero model is licensed under CC BY-NC-SA 4.0: non-commercial use only, with "
            "attribution, and derivatives keep the licence. Monetised streams may need separate "
            "rights. Accept the terms and install?"
        ),
    ),
    notice="Silero v5.6 RU · CC BY-NC-SA 4.0",
    repair_button=("Восстановить", "Repair"),
)
SILERO_CIS_PACK = VoicePack(
    key="@silero-v5-cis",
    engine="silero_cis",
    sample_voice="silero_cis_kaz_zhadyra",
    install=partial(_install_silero_package, "cis", None),
    install_from=partial(_install_silero_package, "cis"),
    is_installed=_silero_cis_installed,
    button=("Установить Silero CIS", "Install Silero CIS"),
    tooltip=(
        "60 голосов для 20 языков: 124,3 МиБ и среда CPU, общая с Silero RU",
        "60 voices for 20 languages: 124.3 MiB and the CPU runtime shared with Silero RU",
    ),
    question_title=("Установка Silero CIS", "Silero CIS installation"),
    question=(
        (
            "Скачать голоса для 20 языков, включая русский, украинский, белорусский, казахский, "
            "татарский, узбекский, армянский и грузинский (124,3 МиБ)? Если Silero RU не "
            "установлен, будет скачана и отдельная среда PyTorch CPU. После установки голоса "
            "работают офлайн. Лицензия модели MIT разрешает и коммерческое использование. "
            "Цифры голоса читают только по-русски, на других языках пропускают."
        ),
        (
            "Download voices for 20 languages, including Russian, Ukrainian, Belarusian, Kazakh, "
            "Tatar, Uzbek, Armenian and Georgian (124.3 MiB)? Without Silero RU a separate "
            "PyTorch CPU runtime is downloaded as well. After the installation the voices work "
            "offline. The MIT licence of the model allows commercial use too. "
            "The voices read digits in Russian only and skip them in other languages."
        ),
    ),
    notice="Silero v5 CIS Base · MIT",
    repair_button=("Восстановить", "Repair"),
)
PACKS = {pack.key: pack for pack in (KOKORO_PACK, KOKORO_RU_PACK, SILERO_PACK, SILERO_CIS_PACK)}


def pack_for(engine: str) -> VoicePack | None:
    """Return the package that brings the voices of the engine."""
    return next((pack for pack in PACKS.values() if pack.engine == engine), None)
