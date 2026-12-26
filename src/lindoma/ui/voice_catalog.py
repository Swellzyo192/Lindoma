"""VoiceCatalogWindow - LM Studio-style voice catalog (step 8).

A separate window opened from the main window's "Voice catalog" button. It
lists every voice from ``voice_index.json`` (Piper, Kokoro, and Edge) as a grid of cards,
each with name, flags (language / engine / gender / quality), a Preview button,
a Download button (Piper) or a Cloud badge (Edge), an installed indicator and
the model size. Filters on top: name search, engine, language, gender, quality.

Preview plays a short standard phrase (cached under
``~/.cache/lindoma/previews/{voice_id}.wav``); Download streams the Piper model
into ``~/.cache/lindoma/piper/`` with a live progress bar. After a successful
download the card flips to a check mark and a module-level ``voice_installed``
signal lets any open simple-mode window refresh its voice dropdown automatically.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Thread
from typing import Optional

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from lindoma.core import voice_downloader
from lindoma.core.download_job import DownloadMailbox
from lindoma.core.voice_downloader import (
    is_voice_installed,
    preview_path,
)
from lindoma.hardware.performance import PerformanceUnavailable
from lindoma.ui.catalog_errors import install_failure_text
from lindoma.ui.i18n import tr
from lindoma.ui.language_filter import LanguageFilter, accepts, universal
from lindoma.ui.safe_text import plain, tooltip
from lindoma.ui.window_geometry import fit_initial

# Engine badge colours, shared with voice_picker for visual consistency.
ENGINE_COLORS = {
    "edge": "#0078d4",
    "piper": "#2ecc71",
    "kokoro": "#e74c3c",
    "silero": "#4c6cb9",
    "azure": "#9b59b6",
    "elevenlabs": "#f39c12",
}

GENDER_LABELS = {
    "female": ("Женский", "Female"),
    "male": ("Мужской", "Male"),
    "neutral": ("Нейтральный", "Neutral"),
}
QUALITY_LABELS = {
    "low": ("Низкое", "Low"),
    "medium": ("Среднее", "Medium"),
    "high": ("Высокое", "High"),
    "premium": ("Премиум", "Premium"),
    "neural": ("Нейро", "Neural"),
}

from lindoma.ui.languages import language_label


def _label(labels, key):
    pair = labels.get(key)
    return tr(*pair) if pair else key


GRID_COLUMNS = 3
PAGE_SIZE = 18


# ============================================
# Cross-window signal
# ============================================


class _CatalogSignals(QObject):
    """Module-level signal bus so an open simple-mode window can react."""

    voice_installed = pyqtSignal(str)  # voice_id
    voice_selected = pyqtSignal(str)  # voice_id — picked via a card's Selected button


catalog_signals = _CatalogSignals()


# ============================================
# Catalog entry model
# ============================================


@dataclass
class CatalogVoice:
    """One catalog row, distilled from a ``voice_index.json`` record."""

    id: str
    name: str
    engine: str  # "piper" | "kokoro" | "edge"
    language: str
    gender: str  # "male" | "female" | "neutral" | ""
    quality: str
    size_mb: float = 0.0
    download_url: str | None = None
    is_local: bool = False
    tags: list[str] = field(default_factory=list)


def _parse_voice_id(voice_id: str) -> tuple[str, str, str, str] | None:
    """Split ``ru_RU-irina-medium`` into (lang_family, lang_code, name, quality)."""
    if "_" not in voice_id or "-" not in voice_id:
        return None
    lang, rest = voice_id.split("-", 1)
    if "_" not in lang or "-" not in rest:
        return None
    name, quality = rest.rsplit("-", 1)
    if not name or not quality:
        return None
    return lang.split("_")[0], lang, name, quality


from lindoma.voices.curated_sources import BY_KEY, SOURCES, matches_origin
from lindoma.voices.kokoro_ru_catalog import RU_NAMES


def display_name(voice_id: str, engine: str) -> str:
    """Human-friendly card title for a voice id."""
    if voice_id in RU_NAMES:
        return tr(*RU_NAMES[voice_id])
    if engine == "piper":
        parsed = _parse_voice_id(voice_id)
        if parsed:
            return parsed[2].replace("_", " ").title() or voice_id
        return voice_id
    if engine == "silero":
        return voice_id.removeprefix("silero_cis_ru_").removeprefix("silero_ru_").title()
    if engine == "kokoro":
        return voice_id.split("_", 1)[-1].replace("_", " ").title() or voice_id
    # Edge ids look like ru-RU-SvetlanaNeural / en-US-JennyMultilingualNeural.
    core = voice_id.rsplit("-", maxsplit=1)[-1] if "-" in voice_id else voice_id
    for suffix in ("MultilingualNeural", "ExpressiveNeural", "Neural", "HDEnable"):
        core = core.replace(suffix, "")
    core = core.strip("-").strip()
    return core.title() or voice_id


def preview_text(language: str) -> str:
    """The standard 3-5s demo phrase, localized by language."""
    lang = (language or "").lower().split("-")[0].split("_")[0]
    return {
        "ru": "Привет, это тест голоса",
        "de": "Guten Abend! Eine neue Nachricht ist im Chat.",
        "fr": "Bonsoir ! Un nouveau message est arrivé dans le chat.",
        "it": "Buonasera! È arrivato un nuovo messaggio in chat.",
        "es": "¡Buenas tardes! Hay un mensaje nuevo en el chat.",
        "pt": "Boa noite! Chegou uma nova mensagem no chat.",
        "nl": "Goedenavond! Er is een nieuw bericht in de chat.",
        "ja": "こんばんは。新しいメッセージが届きました。",
        "zh": "晚上好！聊天窗口里有一条新消息。",
        "hi": "नमस्ते! चैट में एक नया संदेश आया है।",
    }.get(lang, "Hello, this is a voice test")


def catalog_voice_from_metadata(meta) -> CatalogVoice:
    """Build a :class:`CatalogVoice` from a ``VoiceMetadata`` index record."""
    engine = getattr(meta, "engine", "piper")
    voice_id = getattr(meta, "voice_id", "")
    return CatalogVoice(
        id=voice_id,
        name=display_name(voice_id, engine),
        engine=engine,
        language=getattr(meta, "language", "") or "",
        gender=getattr(meta, "gender", "") or "",
        quality=getattr(meta, "quality", "") or "",
        size_mb=float(getattr(meta, "download_size_mb", 0.0) or 0.0),
        download_url=getattr(meta, "download_url", None),
        is_local=False,
        tags=list(getattr(meta, "tags", []) or []),
    )


def _installed_entries(entries, piper_dir=None):
    """Cold hashes may read hundreds of MiB; never run this on the Qt thread."""
    from lindoma.tts import kokoro_ru
    from lindoma.tts.kokoro_engine import KokoroEngine
    from lindoma.tts.silero_engine import SileroEngine
    from lindoma.user_paths import current

    silero_engine = SileroEngine()
    silero = silero_engine.is_ready()
    cis_id = next((e.id for e in entries if e.id.startswith("silero_cis_ru_")), None)
    cis_ready = cis_id is not None and silero_engine.is_ready(cis_id)
    kokoro = KokoroEngine(current().kokoro_cache_dir).is_ready()
    return {
        entry.id
        for entry in entries
        if (entry.engine == "piper" and is_voice_installed(entry.id, piper_dir))
        or (entry.id.startswith(("userkokoro-", "silero_custom_")) and entry.is_local)
        or (
            entry.engine == "silero"
            and not entry.id.startswith("silero_custom_")
            and (cis_ready if entry.id.startswith("silero_cis_ru_") else silero)
        )
        or (entry.id in RU_NAMES and kokoro_ru.ready(current().kokoro_cache_dir, entry.id))
        or (
            entry.engine == "kokoro"
            and entry.id not in RU_NAMES
            and not entry.id.startswith("userkokoro-")
            and kokoro
        )
    }


class _CatalogScan(QObject):
    finished = pyqtSignal(object, object)


def _community_entries(cache_dir=None):
    from lindoma.core.community_voices import records

    rows = records(cache_dir)
    entries = [
        CatalogVoice(
            id=vid,
            name=row["name"],
            engine="piper",
            language=row["language"],
            gender="",
            quality="standard",
            size_mb=(row.get("model", {}).get("bytes", 0) or row.get("model_size", 0)) / 1_000_000,
            tags=[row["origin"]],
        )
        for vid, row in rows.items()
    ]
    from lindoma.tts.custom_kokoro import list_custom_voices
    from lindoma.tts.silero_engine import SileroEngine

    try:
        extra = SileroEngine().list_voices()
    except (OSError, ValueError):
        extra = []
    for engine, voices in (("kokoro", list_custom_voices()), ("silero", extra)):
        for voice in voices:
            if voice.id.startswith(("userkokoro-", "silero_custom_")):
                entries.append(
                    CatalogVoice(
                        id=voice.id,
                        name=voice.name,
                        engine=engine,
                        language=voice.language,
                        gender=getattr(voice.gender, "value", "") or "",
                        quality="standard",
                        is_local=voice.is_local,
                        tags=["local"],
                    )
                )
    return entries


def build_catalog_entries(*, check_installed=True, cache_dir=None) -> list[CatalogVoice]:
    from lindoma.voices.index import load_voice_index

    entries = [catalog_voice_from_metadata(meta) for meta in load_voice_index()]
    entries.extend(_community_entries(cache_dir))
    if check_installed:
        installed = _installed_entries(entries, cache_dir)
        for entry in entries:
            entry.is_local = entry.id in installed
    return entries


# ============================================
# Download worker thread
# ============================================

_KOKORO_PACK = "@kokoro-v1.0"


def _kokoro_pack_key():
    from lindoma.user_paths import current

    return current().kokoro_cache_dir.resolve(), _KOKORO_PACK


_CIS_PACK = "@silero-cis-base-ru"
_SILERO_PACK = "@silero-v5.6-ru"


def _silero_pack_key(cis=False) -> tuple[Path, str]:
    from lindoma.user_paths import silero_cache_for

    return (
        silero_cache_for("silero_cis_ru_aigul" if cis else None).absolute(),
        _CIS_PACK if cis else _SILERO_PACK,
    )


_KOKORO_RU_SHARED_PACK = "@kokoro-ru-shared"
_KOKORO_RU_DIMA_PACK = "@kokoro-ru-dima"  # accepted alias; UI keeps the single-voice key


class _DownloadThread(DownloadMailbox):
    """Plain daemon worker: never targets a QObject, even on forced application exit.

    Chunk callbacks overwrite one immutable snapshot. Qt samples it, not the
    reverse. A slow or suspended event loop cannot accumulate progress events.
    """

    def __init__(self, key, download_url: str | None, parent=None) -> None:
        super().__init__()
        self.key = key
        self.download_url = download_url
        self.local_model = None
        self.offline_kit = None
        from lindoma.core.logger import get_logger

        self._diagnostic_log = get_logger("catalog_install")
        voice_id = key[1]
        self._package_type = {
            _SILERO_PACK: "silero_v56",
            _CIS_PACK: "silero_cis",
            _KOKORO_PACK: "kokoro",
            _KOKORO_RU_SHARED_PACK: "kokoro_ru_shared",
            "kokoro_ru_sveta": "kokoro_ru_shared",
            "kokoro_ru_masha": "kokoro_ru_shared",
            "kokoro_ru_dima": "kokoro_ru_dima",
        }.get(voice_id, "community" if voice_id.startswith("userpiper-") else "piper")
        self._last_diagnostic = 0.0
        self._failure_meta = {}

    def _entry(self):
        self._diagnostic_log.log("catalog_install_started", package=self._package_type)
        try:
            super()._entry()
        finally:
            outcome = (
                "ok"
                if self.error is None
                else "cancelled"
                if self.isInterruptionRequested()
                else "error"
            )
            self._diagnostic_log.log(
                "catalog_install_finished",
                package=self._package_type,
                outcome=outcome,
                **self._failure_meta,
            )

    def _on_stage(self, stage, component):
        super()._on_stage(stage, component)
        if stage in {
            "verify",
            "model",
            "probe",
            "publish",
            "runtime",
            "unpack",
            "install",
            "wheel",
        }:
            self._diagnostic_log.log(
                "catalog_install_stage", package=self._package_type, stage=stage
            )

    def _on_progress(self, percent, downloaded, total):
        super()._on_progress(percent, downloaded, total)
        from time import monotonic

        now = monotonic()
        if now - self._last_diagnostic >= 10:
            self._last_diagnostic = now
            self._diagnostic_log.log(
                "catalog_install_progress",
                package=self._package_type,
                percent=round(float(percent), 2),
                downloaded_mb=round(float(downloaded), 2),
                total_mb=round(float(total), 2),
            )

    def _check_interrupted(self) -> None:
        if self.isInterruptionRequested():
            raise InterruptedError(tr("загрузка отменена", "Download cancelled"))

    def run(self) -> None:
        directory, voice_id = self.key
        try:
            self._check_interrupted()
            if voice_id == _KOKORO_RU_SHARED_PACK:
                from lindoma.tts import kokoro_ru

                voices = ("kokoro_ru_sveta", "kokoro_ru_masha")
                kokoro_ru.install_pack(
                    directory,
                    voices,
                    on_progress=self._on_progress,
                    check_cancelled=self._check_interrupted,
                )
                if not all(kokoro_ru.ready(directory, v) for v in voices):
                    raise OSError(tr("Пакет Kokoro RU не готов", "Kokoro RU pack is not ready"))
                return
            if voice_id in RU_NAMES:
                from lindoma.tts import kokoro_ru

                kokoro_ru.install(
                    directory,
                    voice_id,
                    on_progress=self._on_progress,
                    check_cancelled=self._check_interrupted,
                )
                if not kokoro_ru.ready(directory, voice_id):
                    raise OSError(tr("Голос Kokoro RU не готов", "Kokoro RU voice is not ready"))
                return
            if voice_id == _KOKORO_PACK:
                from lindoma.tts.kokoro_engine import KokoroEngine

                KokoroEngine(directory).ensure_model(
                    on_progress=self._on_progress,
                    check_cancelled=self._check_interrupted,
                )
                return
            if voice_id in (_SILERO_PACK, _CIS_PACK):
                from lindoma.tts.silero_assets import install
                from lindoma.tts.silero_engine import CIS_VOICE_IDS, SileroEngine

                options = {"voice_id": next(iter(CIS_VOICE_IDS))} if voice_id == _CIS_PACK else {}
                if voice_id == _SILERO_PACK and directory == _silero_pack_key()[0]:
                    from lindoma.user_paths import current

                    profile = current()
                    if profile.portable:
                        # Only the active bundle's known legacy location, never sibling profiles.
                        options["legacy_cache"] = profile.cache_dir / "silero"
                if self.offline_kit is not None:
                    options["offline_kit"] = self.offline_kit
                if self.local_model is not None:
                    options["local_model"] = self.local_model
                install(
                    directory,
                    accept_license=True,
                    on_stage=self._on_stage,
                    **options,
                    on_progress=self._on_progress,
                    check_cancelled=self._check_interrupted,
                )
                if not SileroEngine(directory).is_ready(
                    **({"voice_id": options["voice_id"]} if "voice_id" in options else {})
                ):
                    raise OSError(
                        tr(
                            "пакет Silero не готов после установки",
                            "Silero package is not ready after installation",
                        )
                    )
                return
            if voice_id.startswith("userpiper-"):
                from lindoma.core.community_voices import install_remote

                install_remote(
                    directory,
                    voice_id,
                    check=self._check_interrupted,
                    on_progress=self._on_progress,
                )
                return
            voice_downloader.download_voice(
                voice_id,
                directory,
                self.download_url,
                on_progress=self._on_progress,
                check_cancelled=self._check_interrupted,
            )
            if not is_voice_installed(voice_id, directory):
                raise OSError(
                    tr(
                        "загрузка не сохранила модель и конфигурацию",
                        "Download did not save both model and configuration",
                    )
                )
        except Exception as exc:  # noqa: BLE001 - surfaced to the card
            from lindoma.core.install_failure import HOSTS, STAGES, failure_code

            code = failure_code(exc)
            _, stage_info = self.snapshot()
            stage = stage_info[0] if stage_info and stage_info[0] in STAGES else None
            self._failure_meta = {"error_code": code}
            if stage:
                self._failure_meta["stage"] = stage
            host = getattr(exc, "host", None)
            if isinstance(host, str) and host in HOSTS:
                self._failure_meta["host"] = host
            attempts = getattr(exc, "attempts", None)
            if type(attempts) is int and 1 <= attempts <= 2:
                self._failure_meta["attempt"] = attempts
            if code == "cancelled":
                # Cancellation is reported verbatim; no diagnostic framing.
                self.error = str(exc).strip()
                return
            self.error = install_failure_text(code, stage, host if isinstance(host, str) else None)
            # Friend behavior: surface the underlying reason too (tests pin
            # messages like "connection lost"), after the fixed diagnostic.
            detail = str(exc).strip()
            if detail and detail not in self.error:
                self.error = f"{self.error} ({detail})"


class _CatalogDownloads(QObject):
    """Keep downloads alive across filters and catalog-window instances.

    All bookkeeping and widget notifications happen on the application thread.
    A transfer is keyed by both its destination and the voice id.
    """

    progress = pyqtSignal(object, float, float, float)
    completed = pyqtSignal(object, object)  # key, optional error

    def __init__(self, app: QApplication) -> None:
        super().__init__(app)
        self._jobs: dict[tuple[Path, str], _DownloadThread] = {}
        self._progress: dict[tuple[Path, str], tuple[float, float, float]] = {}
        self._closing = False
        self._close_started = None
        self._stages = {}
        self._results = {}  # session-only, recently completed package keys
        from PyQt6.QtCore import QTimer

        self._timer = QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._poll)
        app.aboutToQuit.connect(self._shutdown)

    @staticmethod
    def key(cache_dir: Path | None, voice_id: str) -> tuple[Path, str]:
        target = cache_dir if cache_dir is not None else voice_downloader.PIPER_CACHE_DIR
        return Path(target).resolve(), voice_id

    def start(
        self, key: tuple[Path, str], url: str | None, *, local_model=None, offline_kit=None
    ) -> bool:
        if offline_kit is not None and (key[1] != _SILERO_PACK or local_model is not None):
            return False
        if local_model is not None and key[1] not in (_SILERO_PACK, _CIS_PACK):
            return False
        if key[1] in ("kokoro_ru_sveta", "kokoro_ru_masha"):
            key = (key[0], _KOKORO_RU_SHARED_PACK)
        elif key[1] == _KOKORO_RU_DIMA_PACK:
            key = (key[0], "kokoro_ru_dima")
        if self._closing or key in self._jobs:
            return False
        self._results.pop(key, None)
        thread = _DownloadThread(key, url, self)
        if offline_kit is not None:
            thread.offline_kit = Path(offline_kit)
        if local_model is not None:
            thread.local_model = Path(local_model)
        self._jobs[key] = thread
        self._progress[key] = (0, 0, 0)
        try:
            thread.start()
        except RuntimeError:
            self._jobs.pop(key, None)
            self._progress.pop(key, None)
            error = tr("Не удалось запустить загрузку", "Could not start the download")
            self._remember(key, error)
            self.completed.emit(key, error)
            return False
        if not self._timer.isActive():
            self._timer.start()
        return True

    def cancel(self, key) -> bool:
        job = self._jobs.get(key)
        if job is None:
            return False
        job.requestInterruption()
        return True

    def snapshot(self, key: tuple[Path, str]) -> tuple[float, float, float] | None:
        return self._progress.get(key)

    def stage(self, key):
        return self._stages.get(key)

    def last_result(self, key):
        """None if unknown; otherwise (succeeded, safe error or None)."""
        return self._results.get(key)

    def _remember(self, key, error):
        self._results.pop(key, None)
        self._results[key] = (error is None, error)
        if len(self._results) > 64:
            del self._results[next(iter(self._results))]

    def _poll(self):
        for key, job in tuple(self._jobs.items()):
            # Acquire terminal flag first so a finished worker's last update cannot be lost.
            finished = job._done.is_set()
            progress, stage = job.snapshot()
            if self._progress.get(key) != progress or self._stages.get(key) != stage:
                self._progress[key] = progress
                self._stages[key] = stage
                if not self._closing:
                    self.progress.emit(key, *progress)
            if not finished:
                continue
            self._jobs.pop(key, None)
            self._progress.pop(key, None)
            self._stages.pop(key, None)
            self._remember(key, job.error)
            if not self._closing:
                self.completed.emit(key, job.error)
                if job.error is None:
                    catalog_signals.voice_installed.emit(
                        {
                            _CIS_PACK: min(
                                BY_KEY["curated:cis"].voice_ids, default="silero_cis_ru_aigul"
                            ),
                            _SILERO_PACK: "silero_ru_aidar",
                            _KOKORO_PACK: "af_heart",
                            _KOKORO_RU_SHARED_PACK: "kokoro_ru_sveta",
                        }.get(key[1], key[1])
                    )
        if not self._jobs:
            self._timer.stop()

    def _shutdown(self):
        self._closing = True
        self._timer.stop()
        # Never block the application thread on TLS, antivirus, DNS or subprocess I/O.
        for job in tuple(self._jobs.values()):
            job.requestInterruption()


def request_catalog_shutdown() -> bool:
    """Request cancellation once; polling this from closeEvent never waits."""
    manager = getattr(QApplication.instance(), "_lindoma_catalog_downloads", None)
    if manager is None:
        return True
    if not manager._jobs:
        manager._closing = False
        manager._close_started = None
        return True
    import time

    manager._closing = True
    if manager._close_started is None:
        manager._close_started = time.monotonic()
    for worker in tuple(manager._jobs.values()):
        worker.requestInterruption()
    return time.monotonic() - manager._close_started >= 2.0


def _catalog_downloads() -> _CatalogDownloads:
    app = QApplication.instance()
    downloads = getattr(app, "_lindoma_catalog_downloads", None)
    if downloads is None:
        downloads = app._lindoma_catalog_downloads = _CatalogDownloads(app)
    return downloads


# Bound both encoded bytes and decoded duration before reusing a cache file.
_MAX_PREVIEW_BYTES = 4 * 1024 * 1024


def _valid_preview(data: bytes) -> bool:
    import io
    import wave

    if not 44 <= len(data) <= _MAX_PREVIEW_BYTES:
        return False
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            channels, width, rate, frames, encoding, _ = wav.getparams()
            if not (
                encoding == "NONE"
                and channels in (1, 2)
                and width in (1, 2, 3, 4)
                and 8000 <= rate <= 96000
                and 0 < frames <= rate * 30
            ):
                return False
            expected = frames * channels * width
            return expected <= len(data) and len(wav.readframes(frames)) == expected
    except (ValueError, EOFError, OSError, wave.Error):
        return False


def _preview_audio(
    voice: CatalogVoice,
    previews_dir: Path | None,
    engine: Callable[[], object],
    cancel_event: Event | None = None,
) -> bytes:
    if voice.engine in ("piper", "kokoro", "silero") and not voice.is_local:
        from lindoma.voices.builtin_demos import lookup, read_demo

        demo = lookup(voice.engine, voice.id)
        if demo is None:
            raise RuntimeError(
                tr(
                    "У этого голоса нет опубликованного демо. Установите голос для синтеза.",
                    "There is no published demo for this voice. Install the voice to synthesize speech.",
                )
            )
        audio = read_demo(demo, preview_path(voice.id, previews_dir).parent, cancel_event)
        if not _valid_preview(audio):
            raise ValueError(tr("Некорректная демозапись", "Invalid demo recording"))
        return audio
    cache = preview_path(voice.id, previews_dir)
    if cache.is_file() and cache.stat().st_size <= _MAX_PREVIEW_BYTES:
        with cache.open("rb") as handle:
            cached = handle.read(_MAX_PREVIEW_BYTES + 1)
        if _valid_preview(cached):
            return cached
    preview_engine = engine()
    try:
        kw = (
            {"cancel_event": cancel_event}
            if voice.engine == "silero" and cancel_event is not None
            else {}
        )
        audio = preview_engine.speak(preview_text(voice.language), voice.id, **kw)
    finally:
        if voice.engine == "silero":
            preview_engine.close()
    if not _valid_preview(audio):
        raise ValueError(
            tr(
                "Движок вернул некорректное WAV-превью.",
                "The engine returned an invalid WAV preview.",
            )
        )
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError(tr("остановлено", "Stopped"))
    cache.parent.mkdir(parents=True, exist_ok=True)
    from tempfile import NamedTemporaryFile

    with NamedTemporaryFile(dir=cache.parent, prefix=cache.stem + ".", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(audio)
        except Exception:
            handle.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(cache)
    finally:
        temporary.unlink(missing_ok=True)
    return audio


class _CatalogPreviews(QObject):
    """Run a single preview off the Qt thread, independent of card lifetime."""

    completed = pyqtSignal(object, object)
    _result = pyqtSignal(object, object)

    def __init__(self, app: QApplication) -> None:
        super().__init__(app)
        self.active: Path | None = None
        from lindoma.ui.preview_controller import preview_controller

        self.output = preview_controller()
        self._closing = Event()
        self._cancel = Event()
        self._result.connect(self._finish)
        self._silero_engine = None
        app.aboutToQuit.connect(self._shutdown)

    def _shutdown(self):
        self._closing.set()
        self.cancel(self.active)

    def cancel(self, key):
        if key is None or self.active != key:
            return
        self._cancel.set()
        engine = self._silero_engine
        if engine is not None:
            engine.cancel()

    def start(
        self,
        key: Path,
        voice: CatalogVoice,
        previews_dir: Path | None,
        engine: Callable[[], object],
        player: Callable[[bytes], None] | None,
        surface=None,
    ) -> bool:
        if self.active is not None or self._closing.is_set():
            return False
        cancel = self.output.begin(self, lambda: self.cancel(self.active))
        if cancel is None:
            return False
        self.active = key
        self.surface = surface
        self._cancel = cancel

        def run() -> None:
            error = None
            try:

                def preview_engine():
                    instance = engine()
                    if voice.engine == "silero":
                        self._silero_engine = instance
                    return instance

                audio = _preview_audio(voice, previews_dir, preview_engine, cancel)
                if not cancel.is_set() and not self._closing.is_set():
                    if player is None:
                        self.output.play(audio, cancel)
                    else:
                        player(audio)
            except PerformanceUnavailable:
                error = tr(
                    "Выбранное вычислительное устройство недоступно. Проверьте Настройки → Производительность.",
                    "The selected compute device is unavailable. Check Settings → Performance.",
                )
            except Exception as exc:  # noqa: BLE001 - delivered to the Qt thread
                if voice.engine == "silero":
                    from lindoma.tts.silero_engine import SileroWorkerError
                    from lindoma.ui.silero_status import log_silero_failure, silero_failure_message

                    if isinstance(exc, SileroWorkerError):
                        log_silero_failure(exc, "preview")
                    error = (
                        silero_failure_message(exc)
                        if isinstance(exc, SileroWorkerError)
                        else tr(
                            "Не удалось воспроизвести пример Silero. Проверьте голос и аудиовыход.",
                            "Could not play the Silero preview. Check the voice and output.",
                        )
                    )
                else:
                    error = str(exc)
            if not self._closing.is_set():
                try:
                    self._result.emit(
                        key, tr("остановлено", "Stopped") if cancel.is_set() else error
                    )
                except RuntimeError:
                    # Qt application was destroyed while closing.
                    pass

        # SDK synthesis or audio playback may be non-cancellable; don't hold
        # application shutdown open. The worker captures no widget reference.
        Thread(target=run, daemon=True, name="lindoma-catalog-preview").start()
        return True

    def _finish(self, key: Path, error: str | None) -> None:
        self.active = None
        self.surface = None
        self._silero_engine = None
        self.output.finish(self)
        self.completed.emit(key, error)


def _catalog_previews() -> _CatalogPreviews:
    app = QApplication.instance()
    previews = getattr(app, "_lindoma_catalog_previews", None)
    if previews is None:
        previews = app._lindoma_catalog_previews = _CatalogPreviews(app)
    return previews


def _build_preview_engine(engine: str, cache_dir: Path | None):
    if engine == "silero":
        from lindoma.tts.silero_engine import SileroEngine

        return SileroEngine()
    if engine == "piper":
        from lindoma.tts.piper_engine import PiperEngine

        return PiperEngine(cache_dir)
    if engine == "kokoro":
        from lindoma.tts.kokoro_engine import KokoroEngine

        # Kokoro uses its own shared model cache, never the Piper cache.
        return KokoroEngine()
    if engine == "edge":
        from lindoma.tts.edge_engine import EdgeTTSEngine

        return EdgeTTSEngine()
    raise ValueError(tr("неподдерживаемый движок: {0}", "Unsupported engine: {0}").format(engine))


# ============================================
# Card
# ============================================


class VoiceCatalogCard(QFrame):
    """A single voice card: name, flags, preview, download/cloud, installed."""

    voice_installed = pyqtSignal(str)  # voice_id — a Piper model finished downloading
    voice_selected = pyqtSignal(str)  # voice_id — the Selected button was clicked

    def __init__(
        self,
        voice: CatalogVoice,
        *,
        piper_engine=None,
        edge_engine=None,
        kokoro_engine=None,
        silero_engine=None,
        player: Callable[[bytes], None] | None = None,
        cache_dir: Path | None = None,
        previews_dir: Path | None = None,
        on_installed: Callable[[str], None] | None = None,
        parent: QWidget | None = None,
        notify_download: bool = True,
    ) -> None:
        super().__init__(parent)
        self._voice = voice
        self._piper_engine = piper_engine
        self._edge_engine = edge_engine
        self._kokoro_engine = kokoro_engine
        self._silero_engine = silero_engine
        self._player = player
        self._cache_dir = cache_dir
        self._previews_dir = previews_dir
        self._on_installed = on_installed
        self._downloads = _catalog_downloads()
        self._notify_download = notify_download
        self._previews = _catalog_previews()
        self.setObjectName("voice_catalog_card")
        self.setProperty("role", "card")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self._build()
        self._refresh_installed()
        self._previews.completed.connect(self._on_preview_completed)
        if self._previews.active == self._preview_key():
            self._preview_btn.setEnabled(False)
            self._status_label.setText(tr("подготовка превью…", "Preparing preview…"))
        self._sync_cancel()
        if self._voice.engine in ("piper", "silero", "kokoro"):
            self._transfer_key = self._download_key()
            self._downloads.progress.connect(self._on_job_progress)
            self._downloads.completed.connect(self._on_job_completed)
            self._restore_download()

    # -- construction ------------------------------------------------------

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        # Header: name + installed indicator.
        header = QHBoxLayout()
        self._name_label = plain(QLabel(self._voice.name))
        self._name_label.setObjectName("voice_card_name")
        self._name_label.setWordWrap(True)
        self._name_label.setMinimumWidth(0)
        self._name_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._name_label.setToolTip(tooltip(self._voice.name))
        self._name_label.setProperty("role", "heading")
        header.addWidget(self._name_label, 1)
        self._installed_label = QLabel("")
        self._installed_label.setObjectName("voice_card_installed")
        self._installed_label.setStyleSheet("font-size: 15px;")
        header.addWidget(self._installed_label)
        layout.addLayout(header)

        # Flags row: engine / language / gender / quality badges.
        flags = QHBoxLayout()
        flags.setSpacing(4)
        flags.addWidget(
            self._badge(
                self._voice.engine.upper(), ENGINE_COLORS.get(self._voice.engine, "#808080")
            )
        )
        if self._voice.language:
            flags.addWidget(
                self._badge(
                    "ENG + RU"
                    if universal(self._voice.id, self._voice.engine)
                    else language_label(self._voice.language)
                )
            )
        if self._voice.gender:
            flags.addWidget(self._badge(_label(GENDER_LABELS, self._voice.gender)))
        if self._voice.quality:
            flags.addWidget(self._badge(_label(QUALITY_LABELS, self._voice.quality)))
        flags.addStretch(1)
        layout.addLayout(flags)

        # Size (Piper only).
        self._size_label = QLabel("")
        self._size_label.setObjectName("voice_card_size")
        self._size_label.setProperty("role", "muted")
        if self._voice.engine == "piper" and self._voice.size_mb > 0:
            self._size_label.setText(tr("{0:.1f} МБ", "{0:.1f} MB").format(self._voice.size_mb))
        else:
            self._size_label.hide()
        layout.addWidget(self._size_label)

        # Progress bar (hidden until a download starts).
        self._progress = QProgressBar()
        self._progress.setObjectName("voice_card_progress")
        self._progress.setRange(0, 100)
        self._progress.setValue(0)
        self._progress.setTextVisible(True)
        self._progress.hide()
        layout.addWidget(self._progress)

        # Status line.
        self._status_label = plain(QLabel(""))
        self._status_label.setWordWrap(True)
        self._status_label.setObjectName("voice_card_status")
        self._status_label.setProperty("role", "muted")
        layout.addWidget(self._status_label)

        # Actions: preview + download/cloud.
        actions = QHBoxLayout()
        actions.setSpacing(6)
        self._preview_btn = QPushButton(tr("Послушать", "Listen"))
        self._preview_btn.setObjectName("voice_card_preview")
        self._preview_btn.clicked.connect(self._on_preview)
        actions.addWidget(self._preview_btn)

        self._download_btn = QPushButton(tr("Скачать", "Download"))
        self._download_btn.setObjectName("voice_card_download")
        self._download_btn.clicked.connect(self._on_download)
        actions.addWidget(self._download_btn)

        self._select_btn = QPushButton(tr("Выбрать", "Select"))
        self._select_btn.setObjectName("voice_card_select")
        self._select_btn.setProperty("role", "accent")
        self._select_btn.setToolTip(
            tooltip(tr("Выбрать этот голос в простом режиме", "Select this voice in Simple mode"))
        )
        self._select_btn.clicked.connect(self._on_select)
        actions.addWidget(self._select_btn)

        self._cloud_badge = QLabel(tr("Облако", "Cloud"))
        self._cloud_badge.setObjectName("voice_card_cloud")
        self._cloud_badge.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._cloud_badge.setProperty("role", "voiceChip")
        actions.addWidget(self._cloud_badge)
        actions.addStretch(1)
        layout.addLayout(actions)
        self._cancel_btn = QPushButton(tr("Остановить прослушивание", "Stop preview"))
        self._cancel_btn.setProperty("role", "subtle")
        self._cancel_btn.clicked.connect(self._cancel_activity)
        self._cancel_btn.hide()
        layout.addWidget(self._cancel_btn)

        if self._voice.engine == "edge":
            self._download_btn.hide()
            self._cloud_badge.show()
        else:
            self._cloud_badge.hide()
        if self._voice.engine not in ("piper", "silero", "kokoro"):
            self._download_btn.hide()
        if self._voice.engine == "silero" and not self._voice.id.startswith("silero_custom_"):
            self._download_btn.setText(
                tr("Проверить и восстановить", "Verify and repair")
                if self._voice.is_local
                else tr("Установить Silero RU", "Install Silero RU")
            )
            self._download_btn.setToolTip(
                tr(
                    "Общий пакет пяти русских голосов и отдельная среда CPU",
                    "Shared package for five Russian voices and a separate CPU runtime",
                )
            )
            self._status_label.setText("Silero v5.6 RU · CC BY-NC-SA 4.0")
        if self._voice.id.startswith("silero_cis_ru_"):
            self._download_btn.setText(
                tr("Проверить и восстановить", "Verify and repair")
                if self._voice.is_local
                else tr("Установить CIS Base", "Install CIS Base")
            )
            self._download_btn.setToolTip(
                tr(
                    "Один пакет для всех русских голосов CIS",
                    "Shared pack for the Russian CIS voices",
                )
            )
            self._status_label.setText("Silero CIS Base · RU · MIT")
        if self._voice.id in RU_NAMES:
            self._download_btn.setText(tr("Установить голос Kokoro RU", "Install Kokoro RU voice"))
            self._download_btn.setToolTip(
                tr(
                    "Отдельная русская модель, не входит в базовый Kokoro",
                    "Separate Russian adaptation, not part of stock Kokoro",
                )
            )
            self._status_label.setText("Kokoro RU · OpenRAIL")
        elif self._voice.engine == "kokoro":
            self._download_btn.setText(tr("Установить пакет Kokoro", "Install Kokoro package"))
            self._download_btn.setToolTip(
                tr(
                    "Пакет стандартных голосов Kokoro (без Kokoro RU): 337,4 МиБ",
                    "Stock Kokoro package (not Kokoro RU): 337.4 MiB",
                )
            )
        self._sync_voice_actions()

    def _sync_voice_actions(self):
        self._preview_btn.setEnabled(True)
        self._preview_btn.setText(tr("Послушать", "Listen"))
        self._preview_btn.setToolTip(tr("Прослушать выбранный голос", "Preview selected voice"))
        if self._voice.engine in ("piper", "kokoro", "silero") and not self._voice.is_local:
            from lindoma.voices.builtin_demos import lookup

            demo = lookup(self._voice.engine, self._voice.id)
            self._preview_btn.setEnabled(demo is not None)
            if demo is None:
                self._preview_btn.setText(tr("Нет демо", "No demo"))
                self._preview_btn.setToolTip(
                    tr(
                        "Для этого голоса нет записи. Установите голос для прослушивания.",
                        "This voice has no recording. Install the voice to preview it.",
                    )
                )
            elif demo.mode == "bundled":
                self._preview_btn.setText(tr("Демо · офлайн", "Demo · offline"))
                self._preview_btn.setToolTip(
                    tr(
                        "Прослушать встроенную запись этого голоса без установки модели",
                        "Play the bundled recording without installing the model",
                    )
                )
            else:
                self._preview_btn.setText(tr("Демо с сайта", "Online demo"))
                self._preview_btn.setToolTip(
                    (
                        tr(
                            "Запись автора Kokoro-RU (другой фонемайзер, результат может отличаться)",
                            "Kokoro-RU publisher recording (different phonemizer; results may vary)",
                        )
                        if self._voice.id in RU_NAMES
                        else tr(
                            "Запись LiteRT Community (другой движок исполнения)",
                            "LiteRT Community recording (different runtime)",
                        )
                        if self._voice.engine == "kokoro"
                        else tr("Запись издателя Piper", "Piper publisher recording")
                    )
                    + tr(
                        " · {0:.0f} КиБ. При первом прослушивании нужен интернет, затем запись доступна из кэша. Модель не скачивается.",
                        " · {0:.0f} KiB. Internet is required the first time; the recording is then cached. The model will not be downloaded.",
                    ).format(demo.size / 1024)
                )
        self._select_btn.setVisible(self._voice.engine == "edge" or self._voice.is_local)

    def _badge(self, text: str, color: str | None = None) -> QLabel:
        label = plain(QLabel(text))
        label.setObjectName("voice_card_badge")
        label.setProperty("role", "voiceChip")
        if color:
            label.setStyleSheet(f"border-left: 3px solid {color};")
        return label

    # -- installed state ---------------------------------------------------

    @property
    def voice(self) -> CatalogVoice:
        return self._voice

    def _refresh_installed(self) -> None:
        if self._voice.id.startswith(("userkokoro-", "silero_custom_")):
            self._installed_label.setText("✅" if self._voice.is_local else "")
            self._download_btn.hide()
            return
        if self._voice.is_local:
            self._installed_label.setText("✅")
            self._download_btn.setVisible(self._voice.engine == "silero")
        else:
            self._installed_label.setText("")
            if self._voice.engine in ("piper", "silero", "kokoro"):
                self._download_btn.show()

    # -- preview -----------------------------------------------------------

    def _engine_factory(self) -> Callable[[], object]:
        injected = {
            "piper": self._piper_engine,
            "kokoro": self._kokoro_engine,
            "silero": self._silero_engine,
            "edge": self._edge_engine,
        }.get(self._voice.engine)
        if injected is not None:
            return lambda: injected
        kind, cache_dir = self._voice.engine, self._cache_dir
        return lambda: _build_preview_engine(kind, cache_dir)

    def _engine_for(self):
        return self._engine_factory()()

    def ensure_preview_audio(self) -> bytes:
        """Return cached preview WAV or generate it, without playing."""
        return _preview_audio(self._voice, self._previews_dir, self._engine_factory())

    def _preview_key(self) -> Path:
        return preview_path(self._voice.id, self._previews_dir).resolve()

    def _on_preview(self) -> None:
        if self._voice.engine in ("piper", "kokoro", "silero") and not self._voice.is_local:
            from lindoma.voices.builtin_demos import lookup

            if lookup(self._voice.engine, self._voice.id) is None:
                self._status_label.setText(
                    tr(
                        "Нет демозаписи этого голоса. Установите модель для синтеза.",
                        "There is no demo recording for this voice. Install the model to synthesize speech.",
                    )
                )
                return
        if not self._previews.start(
            self._preview_key(),
            self._voice,
            self._previews_dir,
            self._engine_factory(),
            self._player,
            self.window(),
        ):
            self._status_label.setText(
                tr(
                    "Во время сессии предпрослушивание недоступно.",
                    "Preview is unavailable during a session.",
                )
                if self._previews.output.streaming
                else tr("Другое превью уже выполняется.", "Another preview is already playing.")
            )
            return
        self._preview_btn.setEnabled(False)
        self._status_label.setText(tr("подготовка превью…", "Preparing preview…"))
        self._sync_cancel()

    def _sync_cancel(self):
        key = getattr(self, "_transfer_key", None) or self._download_key()
        downloading = self._downloads.snapshot(key) is not None
        playing = self._previews.active == self._preview_key()
        self._cancel_btn.setVisible(playing or downloading)
        self._cancel_btn.setText(
            tr("Отменить загрузку", "Cancel download")
            if downloading
            else tr("Остановить прослушивание", "Stop preview")
        )

    def _cancel_activity(self):
        if self._downloads.cancel(self._download_key()):
            self._status_label.setText(tr("Отмена загрузки…", "Cancelling download…"))
        else:
            self._previews.cancel(self._preview_key())
            self._status_label.setText(tr("Остановка прослушивания…", "Stopping preview…"))

    def _on_preview_completed(self, key: Path, error: str | None) -> None:
        if key != self._preview_key():
            return
        self._preview_btn.setEnabled(True)
        self._status_label.setText(
            tr("Прослушивание завершено", "Preview finished")
            if error is None
            else tr("превью: {0}", "Preview: {0}").format(error)
        )
        self._sync_cancel()
        if (
            self._voice.engine in ("piper", "kokoro", "silero")
            and self._downloads.snapshot(self._transfer_key) is not None
        ):
            self._restore_download()

    # -- download ----------------------------------------------------------

    def _download_key(self) -> tuple[Path, str]:
        if self._voice.id.startswith(("userkokoro-", "silero_custom_")):
            return self._downloads.key(self._cache_dir, self._voice.id)
        if self._voice.id in ("kokoro_ru_sveta", "kokoro_ru_masha"):
            return _kokoro_pack_key()[0], _KOKORO_RU_SHARED_PACK
        if self._voice.id in RU_NAMES:
            return _kokoro_pack_key()[0], self._voice.id
        if self._voice.engine == "kokoro":
            return _kokoro_pack_key()
        if self._voice.engine == "silero":
            return _silero_pack_key(cis=self._voice.id.startswith("silero_cis_ru_"))
        return self._downloads.key(self._cache_dir, self._voice.id)

    def _on_download(self) -> None:
        if self._voice.id.startswith(("userkokoro-", "silero_custom_")):
            return  # Imported packages are never downloaded or repaired remotely.
        if self._voice.engine not in ("piper", "silero", "kokoro") or (
            self._voice.engine in ("piper", "kokoro") and self._voice.is_local
        ):
            return
        if (
            self._voice.id.startswith("userpiper-")
            and self._downloads.snapshot(self._download_key()) is None
        ):
            site = (
                self._voice.tags[0]
                if self._voice.tags
                else tr("подключённого каталога", "the connected catalog")
            )
            answer = QMessageBox.question(
                self,
                tr("Установка стороннего голоса", "Install third-party voice"),
                tr(
                    "Скачать модель Piper ({0:.1f} МБ) с {1}? Проверьте лицензию и устанавливайте только доверенные модели.",
                    "Download the Piper model ({0:.1f} MB) from {1}? Check the license and install only trusted models.",
                ).format(self._voice.size_mb, site),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        if self._voice.id in RU_NAMES and self._downloads.snapshot(self._download_key()) is None:
            answer = QMessageBox.question(
                self,
                tr("Установка Kokoro RU", "Install Kokoro RU"),
                tr(
                    "Скачать русскую адаптацию для голоса {0}? Модель занимает около 138 МБ плюс 0,52 МБ на голос. Использование ограничено лицензией OpenRAIL. Света и Маша используют общие веса; Дима требует отдельные веса. Акцентор при необходимости устанавливается отдельно в Настройки → Ударения. Принять условия OpenRAIL и установить?",
                    "Download the Russian adaptation for {0}? The model uses about 138 MB plus 0.52 MB per voice and is subject to OpenRAIL use restrictions. Sveta and Masha share weights; Dima needs separate weights. If needed, install the stress frontend separately under Settings → Stress. Accept the OpenRAIL terms and install?",
                ).format(display_name(self._voice.id, "kokoro"))
                + "\nhttps://huggingface.co/zaakirio/kokoro-ru",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        elif (
            self._voice.engine == "kokoro"
            and self._downloads.snapshot(self._download_key()) is None
        ):
            answer = QMessageBox.question(
                self,
                tr("Установка Kokoro", "Install Kokoro"),
                tr(
                    "Скачать общий пакет стандартных голосов Kokoro (без Kokoro RU) (353 746 785 байт, 337,4 МиБ)? После установки они будут работать офлайн.",
                    "Download the shared package for stock Kokoro voices (not Kokoro RU) (353,746,785 bytes, 337.4 MiB)? Once installed, the voices will work offline.",
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        if (
            self._voice.id.startswith("silero_cis_ru_")
            and self._downloads.snapshot(self._download_key()) is None
        ):
            from lindoma.core.privacy import offline_enabled

            if offline_enabled():
                self._status_label.setText(
                    tr(
                        "Автономный режим: загрузка запрещена.",
                        "Offline mode: downloads are blocked.",
                    )
                )
                return
            answer = QMessageBox.question(
                self,
                tr("Установка CIS Base", "Install CIS Base"),
                tr(
                    "Скачать официальный пакет Silero CIS Base (MIT), Silero Stress и среду CPU? Это отдельная модель, не v5.6. Принять условия MIT и установить?",
                    "Download the official Silero CIS Base pack (MIT), Silero Stress and CPU runtime? This is separate from v5.6. Accept the MIT terms and install?",
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        elif (
            self._voice.engine == "silero"
            and self._downloads.snapshot(self._download_key()) is None
        ):
            answer = QMessageBox.question(
                self,
                tr("Установка Silero v5.6 RU", "Install Silero v5.6 RU"),
                tr(
                    "Пакет пяти голосов и среда PyTorch CPU хранятся вне папки Portable у текущего пользователя и доступны обновлениям Lindoma. На другом ПК потребуется отдельная установка. Модель Silero распространяется по CC BY-NC-SA 4.0: только некоммерческое использование, с указанием авторства и сохранением лицензии для производных. Для монетизированных трансляций могут потребоваться отдельные права. Принять условия и установить?",
                    "The five voices and PyTorch CPU runtime are stored outside the Portable folder for this OS user and reused across Lindoma updates. Another PC needs its own installation. The Silero model uses CC BY-NC-SA 4.0: noncommercial use only, with attribution and the same license for derivatives. Monetized streams may require separate rights. Accept these terms and install?",
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._downloads.start(self._download_key(), self._voice.download_url)
        self._restore_download()

    def _restore_download(self) -> None:
        progress = self._downloads.snapshot(self._transfer_key)
        if progress is None:
            return
        self._download_btn.setEnabled(False)
        self._progress.show()
        self._status_label.setText(tr("загрузка…", "Downloading…"))
        self._sync_cancel()
        if any(progress) or getattr(self._downloads, "stage", lambda key: None)(self._transfer_key):
            self._on_progress(*progress)

    def _on_job_progress(self, key, percent: float, downloaded: float, total: float) -> None:
        if key == self._transfer_key:
            if self._progress.isHidden():
                self._restore_download()
            else:
                self._on_progress(percent, downloaded, total)

    def _on_job_completed(self, key, error: str | None) -> None:
        if key != self._transfer_key:
            return
        self._sync_cancel()
        if error is not None:
            self._on_download_failed(error)
        else:
            self._on_downloaded(notify=self._notify_download)

    def _on_progress(self, percent: float, downloaded_mb: float, total_mb: float) -> None:
        self._progress.setValue(int(percent))
        if total_mb > 0:
            self._status_label.setText(
                tr("{0:.0f}% · {1:.1f}/{2:.1f} МБ", "{0:.0f}% · {1:.1f}/{2:.1f} MB").format(
                    percent, downloaded_mb, total_mb
                )
            )
        else:
            self._status_label.setText(tr("{0:.1f} МБ", "{0:.1f} MB").format(downloaded_mb))

    def _on_downloaded(self, *, notify: bool = True) -> None:
        self._voice.is_local = True
        self._installed_label.setText("✅")
        self._download_btn.setVisible(self._voice.engine == "silero")
        if self._voice.engine == "silero":
            self._download_btn.setEnabled(True)
            self._download_btn.setText(tr("Проверить и восстановить", "Verify and repair"))
        self._progress.hide()
        self._select_btn.show()
        self._preview_btn.setEnabled(True)
        self._preview_btn.setText(tr("Послушать", "Listen"))
        self._preview_btn.setToolTip(tr("Прослушать голос", "Preview voice"))
        self._status_label.setText(tr("установлен", "Installed"))
        if notify:
            if self._on_installed is not None:
                self._on_installed(self._voice.id)
            self.voice_installed.emit(self._voice.id)

    def _on_download_failed(self, message: str) -> None:
        self._download_btn.setText(tr("Повторить установку", "Retry installation"))
        self._download_btn.setEnabled(True)
        self._progress.hide()
        self._status_label.setText(tr("ошибка: {0}", "Error: {0}").format(message))

    def _on_select(self) -> None:
        """The user picked this voice — announce it so the dropdown follows."""
        self.voice_selected.emit(self._voice.id)


from lindoma.voices.catalog_groups import _group_rows, _package_id


class VoicePackageCard(VoiceCatalogCard):
    """One transfer subscription, progress bar and action set per shared pack."""

    def __init__(self, members, **kwargs):
        self.members = tuple(members)
        self._offline_kit = None
        if _package_id(members[0]) == "silero56":
            from lindoma.tts.silero_assets import bundled_v56_kit

            self._offline_kit = bundled_v56_kit()
        self._is_expanded = False
        super().__init__(members[0], **kwargs)
        self.setObjectName("voice_package_card")
        titles = {
            "silero56": "Silero v5.6 RU",
            "silero_cis": "Silero CIS Base · RU",
            "kokoro_ru_shared": "Kokoro RU · " + tr("Света и Маша", "Sveta and Masha"),
            "kokoro_stock": "Kokoro · " + tr("основной пакет", "stock package"),
        }
        self._name_label.setText(titles[_package_id(members[0])])
        # Engine/locale flags from a single member would mislabel a multilingual pack.
        flags = self.layout().itemAt(1).layout()
        for i in range(flags.count()):
            chip = flags.itemAt(i).widget()
            if chip is not None:
                chip.hide()
        self.toggle = QPushButton(tr("Голоса ({0})", "Voices ({0})").format(len(members)))
        self.toggle.setCheckable(True)
        self.toggle.setToolTip(
            tr("Развернуть или свернуть список голосов", "Expand or collapse the voice list")
        )
        self.toggle.setObjectName("package-voices-toggle")
        self.selector = QComboBox()
        self.selector.setObjectName("package-voice-picker")
        self.selector.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.selector.setMinimumContentsLength(10)
        self.selector.setAccessibleName(tr("Голос из пакета", "Voice in package"))
        for voice in self.members:
            self.selector.addItem(f"{voice.name} · {voice.language} · {voice.id}", voice.id)
        self.layout().insertWidget(2, self.toggle)
        self.layout().insertWidget(3, self.selector)
        self.selector.setToolTip(tooltip(self.selector.currentText()))
        self.selector.currentIndexChanged.connect(self._choose_member)
        self.toggle.toggled.connect(self._expand)
        if self._offline_kit is not None:
            hint = QLabel(
                tr(
                    "Пакет в комплекте. Модель и среда проверяются и устанавливаются локально, без сети. Синтез доступен после активации.",
                    "Included in Portable. The model and runtime are verified and installed locally, without a network connection. Activate before synthesis.",
                )
            )
            hint.setWordWrap(True)
            self.layout().insertWidget(2, hint)
            self._kit_terms = QCheckBox(tr("Принимаю CC BY-NC-SA 4.0", "I accept CC BY-NC-SA 4.0"))
            self._kit_terms.setObjectName("silero-offline-license")
            self._kit_terms.setToolTip(
                tr(
                    "Некоммерческое использование, указание авторства и сохранение лицензии. Для монетизированных трансляций могут потребоваться отдельные права.",
                    "Noncommercial use, attribution and share-alike. Monetized streams may require separate rights.",
                )
            )
            self.layout().insertWidget(3, self._kit_terms)
            self._kit_terms.toggled.connect(self._sync_kit_action)
            self._download_btn.setText(
                tr("Проверить без сети", "Verify offline")
                if self._voice.is_local
                else tr("Активировать без сети", "Activate offline")
            )
            self._sync_kit_action()
        elif _package_id(self._voice) in ("silero56", "silero_cis"):
            self.local_model_button = QPushButton(
                tr(
                    "Импорт ранее скачанной модели (.pt)",
                    "Import a previously downloaded model (.pt)",
                )
            )
            self.local_model_button.setProperty("role", "subtle")
            self.local_model_button.setToolTip(
                tr(
                    "Только если у вас уже есть официальный файл. Для обычной установки нажмите основную кнопку.",
                    "Only if you already have the official file. Otherwise use the main install button.",
                )
            )
            self.local_model_button.setObjectName("silero-local-model")
            self.local_model_button.clicked.connect(self._pick_official_model)
            self.layout().addWidget(self.local_model_button)
            self.local_model_button.setEnabled(self._downloads.snapshot(self._transfer_key) is None)
        # Friend behavior: single-voice packages (e.g. local kokoro stock)
        # behave like a plain card — select/preview visible immediately.
        # Multi-voice packages start collapsed (candidate feature).
        self._expand(len(self.members) == 1)
        result = self._downloads.last_result(self._transfer_key)
        if (
            result is not None
            and not result[0]
            and self._downloads.snapshot(self._transfer_key) is None
        ):
            self._on_download_failed(
                result[1] or tr("Установка не завершена", "Install did not finish")
            )

    def _sync_cancel(self):
        super()._sync_cancel()
        if (
            self._offline_kit is not None
            and self._downloads.snapshot(self._download_key()) is not None
        ):
            self._cancel_btn.setText(tr("Отменить активацию", "Cancel activation"))

    def _sync_kit_action(self, *_):
        if not hasattr(self, "_kit_terms"):
            return
        idle = self._downloads.snapshot(self._transfer_key) is None
        self._kit_terms.setEnabled(idle)
        self._download_btn.setEnabled(idle and self._kit_terms.isChecked())

    def _pick_official_model(self):
        if self._downloads.snapshot(self._transfer_key) is not None:
            return
        from lindoma.tts.silero_assets import CIS_URL, MODEL_URL

        cis = _package_id(self._voice) == "silero_cis"
        url = CIS_URL if cis else MODEL_URL
        terms = "MIT" if cis else "CC BY-NC-SA 4.0"
        intro = tr(
            "Источник: {url}\nЛицензия модели: {terms}. Выберите уже скачанный официальный файл. Lindoma проверит его контрольную сумму перед использованием; другие .pt не принимаются. Для установки среды Python и PyTorch может понадобиться интернет. Принять условия и выбрать файл?",
            "Source: {url}\nModel license: {terms}. Choose the previously downloaded official file. Lindoma checks its pinned hash before use; other .pt files are rejected. The Python and PyTorch runtime may still require an internet connection. Accept these terms and choose a file?",
        ).format(url=url, terms=terms)
        if not cis:
            intro += tr(
                "\nМожно выбрать cache/silero/v5_6_ru.pt из старой распакованной версии. Модель будет сохранена вне Portable для будущих обновлений. Только некоммерческое использование; для монетизированных трансляций могут требоваться отдельные права.",
                "\nYou can select cache/silero/v5_6_ru.pt from an older unpacked release. The model will be stored outside Portable for future updates. Noncommercial use only; monetized streams may require separate rights.",
            )
        if (
            QMessageBox.question(
                self,
                tr("Официальная модель Silero", "Official Silero model"),
                intro,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        name, _ = QFileDialog.getOpenFileName(
            self, tr("Файл официальной модели", "Official model file"), "", "Silero (*.pt)"
        )
        if not name:
            return
        self._downloads.start(self._transfer_key, None, local_model=Path(name))
        self._restore_download()

    def _restore_download(self):
        super()._restore_download()
        self._sync_kit_action()
        if self._offline_kit is not None and self._downloads.snapshot(self._transfer_key) == (
            0,
            0,
            0,
        ):
            self._status_label.setText(tr("Проверяем комплект…", "Checking bundled files…"))

        if hasattr(self, "local_model_button"):
            self.local_model_button.setEnabled(self._downloads.snapshot(self._transfer_key) is None)

    def _on_job_completed(self, key, error):
        super()._on_job_completed(key, error)
        if key == self._transfer_key:
            self._sync_kit_action()
        if key == self._transfer_key and hasattr(self, "local_model_button"):
            self.local_model_button.setEnabled(True)

    def _download_key(self):
        if _package_id(self._voice) == "kokoro_ru_shared":
            return _kokoro_pack_key()[0], _KOKORO_RU_SHARED_PACK
        return super()._download_key()

    def _refresh_installed(self):
        if self._voice.is_local:
            # Friend behavior: a locally-available voice needs no download
            # button (only Silero voices keep one for re-install).
            self._download_btn.setVisible(self._voice.engine == "silero")
            return super()._refresh_installed()
        super()._refresh_installed()
        if self._voice.engine == "kokoro":
            self._download_btn.show()
            self._download_btn.setText(
                tr("Установить / восстановить пакет", "Install / repair pack")
            )
            if _package_id(self._voice) == "kokoro_ru_shared":
                self._download_btn.setToolTip(
                    tr(
                        "Общие веса и два стиля: Света и Маша",
                        "Shared weights and both styles: Sveta and Masha",
                    )
                )
                self._status_label.setText("Kokoro RU · OpenRAIL")
                self._installed_label.clear()  # A filtered/partial style is not proof of the complete pack.

    def _on_download(self):
        pack = _package_id(self._voice)
        if self._offline_kit is not None:
            if (
                self._downloads.snapshot(self._transfer_key) is not None
                or not self._kit_terms.isChecked()
            ):
                return None
            # Retain this exact route even if the user moves/deletes the kit before the worker starts.
            self._downloads.start(self._transfer_key, None, offline_kit=self._offline_kit)
            self._restore_download()
            return None
        if pack not in ("kokoro_stock", "kokoro_ru_shared"):
            return super()._on_download()
        if self._downloads.snapshot(self._transfer_key) is not None:
            self._restore_download()
            return None
        from lindoma.core.privacy import offline_enabled

        if offline_enabled():
            self._status_label.setText(
                tr("Автономный режим: загрузка запрещена.", "Offline mode: downloads are blocked.")
            )
            return None
        message = (
            tr(
                "Скачать или проверить общую модель (~138 МБ) и оба стиля Светы и Маши (~0,52 МБ каждый)? Действуют ограничения OpenRAIL. Принять и продолжить?",
                "Install or verify the shared model (~138 MB) and both Sveta and Masha styles (~0.52 MB each)? OpenRAIL use restrictions apply. Accept and continue?",
            )
            if pack == "kokoro_ru_shared"
            else tr(
                "Скачать или проверить пакет стандартных голосов Kokoro (337,4 МиБ)? Русская адаптация устанавливается отдельно.",
                "Install or verify the stock Kokoro package (337.4 MiB)? The Russian adaptation is separate.",
            )
        )
        if (
            QMessageBox.question(
                self,
                tr("Установка пакета", "Install package"),
                message,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return None
        self._downloads.start(self._transfer_key, self._voice.download_url)
        self._restore_download()

    def _on_progress(self, percent, downloaded_mb, total_mb):
        self._progress.setValue(int(percent))
        label = tr("Пакет: {0:.0f}%", "Pack: {0:.0f}%").format(percent)
        stage = getattr(self._downloads, "stage", lambda key: None)(self._transfer_key)
        if stage:
            translations = {
                "download": ("Загрузка", "Downloading"),
                "verify": ("Проверка", "Verifying"),
                "extract": ("Распаковка", "Extracting"),
                "install": ("Установка", "Installing"),
                "probe": ("Проверка запуска", "Checking runtime"),
                "model": ("Модель", "Model"),
                "runtime": ("Среда исполнения", "Runtime"),
                "wheel": ("Зависимость", "Dependency"),
                "unpack": ("Распаковка", "Unpacking"),
                "publish": ("Сохранение", "Finishing"),
            }
            if stage[0] in translations:
                label += " · " + tr(*translations[stage[0]])
            if stage[1]:
                label += " · " + str(stage[1])[:96]
        if total_mb:
            label += tr(" · файл: {0:.1f}/{1:.1f} МиБ", " · file: {0:.1f}/{1:.1f} MiB").format(
                downloaded_mb, total_mb
            )
        self._status_label.setText(label)

    def _expand(self, open_):
        self._is_expanded = open_
        self.selector.setVisible(open_)
        self._preview_btn.setVisible(open_)
        self._select_btn.setVisible(open_ and self._voice.is_local)

    def _choose_member(self, index):
        if not 0 <= index < len(self.members):
            return
        if self._previews.active == self._preview_key():
            self._previews.cancel(self._preview_key())
        self._voice = self.members[index]
        self.selector.setToolTip(tooltip(self.selector.currentText()))
        self._sync_voice_actions()
        self._expand(self._is_expanded)
        self._sync_cancel()

    def _on_download_failed(self, message):
        super()._on_download_failed(message)
        if self._offline_kit is not None:
            self._download_btn.setText(tr("Повторить без сети", "Retry offline"))
            self._sync_kit_action()

    def _on_downloaded(self, *, notify=True):
        for item in self.members:
            item.is_local = True
        super()._on_downloaded(notify=notify)
        if self._offline_kit is not None:
            self._download_btn.setText(tr("Проверить без сети", "Verify offline"))
        self._expand(self._is_expanded)
        if self._voice.engine == "kokoro":
            self._download_btn.setVisible(True)
            self._download_btn.setEnabled(True)
            self._download_btn.setText(tr("Проверить и восстановить", "Verify and repair"))


# ============================================
# Window
# ============================================


class VoiceCatalogWindow(QMainWindow):
    """Filterable grid of every voice in the index."""

    voice_installed = pyqtSignal(str)  # voice_id — a Piper model finished downloading
    voice_selected = pyqtSignal(str)  # voice_id — the Selected button was clicked

    def __init__(
        self,
        *,
        entries: list[CatalogVoice] | None = None,
        piper_engine=None,
        edge_engine=None,
        kokoro_engine=None,
        silero_engine=None,
        player: Callable[[bytes], None] | None = None,
        cache_dir: Path | None = None,
        previews_dir: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._page = 0
        self._grid_columns = 2
        self._entries = (
            entries
            if entries is not None
            else build_catalog_entries(check_installed=False, cache_dir=cache_dir)
        )
        self._piper_engine = piper_engine
        self._edge_engine = edge_engine
        self._kokoro_engine = kokoro_engine
        self._silero_engine = silero_engine
        self._player = player
        self._cache_dir = cache_dir
        self._previews_dir = previews_dir
        self._cards: list[VoiceCatalogCard] = []
        self._downloads = _catalog_downloads()
        self._downloads.completed.connect(self._on_catalog_download_completed)

        self.setWindowTitle(tr("Lindoma — каталог голосов", "Lindoma — Voice catalog"))
        fit_initial(self, 980, 700)
        self._build_ui()
        self._apply_filters()

        if entries is None:
            # Show the shell immediately; no install or preview before verification.
            self._scan = scan = _CatalogScan()
            scan.finished.connect(self._receive_install_scan)
            models, directory = tuple(self._entries), self._cache_dir
            self._scroll.setEnabled(False)
            self._count_label.setText(
                tr("Проверяем установленные голоса…", "Checking installed voices…")
            )

            def verify():
                try:
                    installed = _installed_entries(models, directory)
                except Exception:
                    scan.finished.emit(
                        set(),
                        tr(
                            "Не удалось проверить установленные голоса.",
                            "Could not check installed voices.",
                        ),
                    )
                else:
                    scan.finished.emit(installed, None)

            from PyQt6.QtCore import QThreadPool

            QThreadPool.globalInstance().start(verify)

        # Seed the user-facing index copy (best-effort, never fatal).
        try:
            voice_downloader.ensure_voice_index_copy()
        except Exception:  # noqa: BLE001
            pass

    def _receive_install_scan(self, installed, error):
        # A concurrent explicit install may already have marked entries ready.
        for entry in self._entries:
            if entry.id in installed:
                entry.is_local = True
        self._scroll.setEnabled(True)
        self._apply_filters(reset_page=False)
        if error:
            self._count_label.setText(error)

    # -- construction ------------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget()
        central.setProperty("role", "surface")
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        heading = QLabel(tr("Каталог голосов", "Voice catalog"))
        heading.setProperty("role", "heading")
        heading_row = QHBoxLayout()
        layout.addWidget(heading)
        self._origin_combo = QComboBox()
        self._origin_combo.setObjectName("voice_catalog_origin")
        self._origin_combo.setAccessibleName(tr("Источник", "Source"))
        self._origin_combo.setMaximumWidth(250)
        self._origin_combo.setToolTip(
            tr(
                "Выберите встроенный источник голосов или свой каталог",
                "Select an integrated voice source or your own catalog",
            )
        )
        self._fill_origins()
        self._origin_combo.currentIndexChanged.connect(lambda _: self._apply_filters())
        self._origin_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._origin_combo.setMinimumContentsLength(8)
        heading_row.addWidget(self._origin_combo, 1)
        self._community_btn = QPushButton(
            tr("Свои каталоги и файлы…", "Custom catalogs and files…")
        )
        self._community_btn.setObjectName("voice_catalog_community")
        self._community_btn.clicked.connect(self._open_community)
        heading_row.addWidget(self._community_btn)
        layout.addLayout(heading_row)
        self._source_info = QLabel()
        self._source_info.setObjectName("voice_catalog_source_info")
        self._source_info.setWordWrap(True)
        self._source_info.setTextFormat(Qt.TextFormat.PlainText)
        self._source_info.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self._source_info.hide()
        layout.addWidget(self._source_info)
        layout.addLayout(self._build_filters())

        # Count + scrollable grid.
        self._count_label = QLabel("")
        self._count_label.setProperty("role", "muted")
        pager = QHBoxLayout()
        pager.addWidget(self._count_label, 1)
        self._page_label = QLabel()
        self._previous = QPushButton(tr("Назад", "Back"))
        self._next = QPushButton(tr("Далее", "Next"))
        for btn, delta in ((self._previous, -1), (self._next, 1)):
            btn.setProperty("role", "subtle")
            btn.clicked.connect(lambda _checked=False, d=delta: self._turn_page(d))
        pager.addWidget(self._previous)
        pager.addWidget(self._page_label)
        pager.addWidget(self._next)
        layout.addLayout(pager)

        self._scroll = QScrollArea()
        self._scroll.setObjectName("voice_catalog_scroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.viewport().setProperty("role", "surface")
        self._grid_container = QWidget()
        self._grid_container.setProperty("role", "surface")
        self._grid = QGridLayout(self._grid_container)
        self._grid.setSpacing(8)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._scroll.setWidget(self._grid_container)
        layout.addWidget(self._scroll, 1)

    @staticmethod
    def _origin(entry):
        return (
            entry.tags[0]
            if entry.id.startswith(("userpiper-", "userkokoro-", "silero_custom_")) and entry.tags
            else "builtin"
        )

    def _fill_origins(self):
        combo = self._origin_combo
        saved = combo.currentData()
        combo.blockSignals(True)
        try:
            combo.clear()
            labels = {
                "builtin": tr("Встроенный каталог", "Built-in catalog"),
                "local": tr("Локальный импорт", "Local import"),
            }
            self._fill_combo(
                combo,
                [(labels.get(o, o), o) for o in sorted({self._origin(e) for e in self._entries})],
            )
            for source in SOURCES:
                combo.addItem(tr(*source.name), source.key)
            combo.setCurrentIndex(max(0, combo.findData(saved)))
        finally:
            combo.blockSignals(False)

    def _open_community(self):
        from lindoma.ui.community_catalog import CommunityDialog

        if not getattr(self, "_community_dialog", None):
            self._community_dialog = CommunityDialog(self._cache_dir, self)
            self._community_dialog.changed.connect(self._refresh_community)
        self._community_dialog.open()

    def _refresh_community(self, installed_ids):
        # Never turn a source URL into an automatic model download.
        old_ready = {e.id for e in self._entries if e.is_local}
        self._entries = [
            e
            for e in self._entries
            if not e.id.startswith(("userpiper-", "userkokoro-", "silero_custom_"))
        ]
        additions = _community_entries(self._cache_dir)
        for e in additions:
            if e.id.startswith("userpiper-"):
                e.is_local = e.is_local or e.id in old_ready or e.id in installed_ids
        self._entries.extend(additions)
        if "silero_ru_aidar" in installed_ids:
            for e in self._entries:
                if e.id.startswith("silero_ru_"):
                    e.is_local = True
        self._fill_origins()
        self._language_combo.set_options(
            (e.language for e in self._entries),
            any(universal(e.id, e.engine) for e in self._entries),
        )
        if additions and self._quality_combo.findData("standard") < 0:
            self._quality_combo.addItem(tr("Стандартное", "Standard"), "standard")
        self._apply_filters()
        if installed_ids:
            # One notification refreshes the entire installed-voice snapshot.
            self._on_voice_installed(installed_ids[-1])

    def _build_filters(self) -> QVBoxLayout:
        wrapper = QVBoxLayout()
        search_row = QHBoxLayout()
        bar = QGridLayout()
        bar.setSpacing(6)

        self._search = QLineEdit()
        self._search.setObjectName("voice_catalog_search")
        self._search.setAccessibleName(
            tr("Поиск по голосам и пакетам", "Search voices and packages")
        )
        self._search.setClearButtonEnabled(True)
        self._search.setPlaceholderText(tr("Голос, ID или пакет…", "Voice, ID or package…"))
        self._search.textChanged.connect(lambda _text: self._apply_filters())
        search_row.addWidget(self._search, 1)

        self._engine_combo = QComboBox()
        self._engine_combo.setObjectName("voice_catalog_engine")
        self._engine_combo.setAccessibleName(tr("Движок", "Engine"))
        self._fill_combo(
            self._engine_combo,
            [("Piper", "piper"), ("Edge", "edge"), ("Kokoro", "kokoro"), ("Silero RU", "silero")],
        )
        self._engine_combo.currentIndexChanged.connect(lambda _i: self._apply_filters())
        bar.addWidget(self._engine_combo, 0, 0)

        self._language_combo = LanguageFilter()
        self._language_combo.setObjectName("voice_catalog_language")
        languages = sorted({e.language for e in self._entries if e.language})
        self._language_combo.setAccessibleName(tr("Язык", "Language"))
        self._language_combo.set_options(
            languages, any(universal(e.id, e.engine) for e in self._entries)
        )
        self._language_combo.changed.connect(lambda: self._apply_filters())
        bar.addWidget(self._language_combo, 0, 1)

        self._gender_combo = QComboBox()
        self._gender_combo.setObjectName("voice_catalog_gender")
        genders = sorted({e.gender for e in self._entries if e.gender})
        self._gender_combo.setAccessibleName(tr("Тембр", "Timbre"))
        self._fill_combo(self._gender_combo, [(_label(GENDER_LABELS, g), g) for g in genders])
        self._gender_combo.currentIndexChanged.connect(lambda _i: self._apply_filters())
        bar.addWidget(self._gender_combo, 1, 0)

        self._quality_combo = QComboBox()
        self._quality_combo.setObjectName("voice_catalog_quality")
        qualities = sorted({e.quality for e in self._entries if e.quality})
        self._quality_combo.setAccessibleName(tr("Качество", "Quality"))
        self._fill_combo(self._quality_combo, [(_label(QUALITY_LABELS, q), q) for q in qualities])
        self._quality_combo.currentIndexChanged.connect(lambda _i: self._apply_filters())
        bar.addWidget(self._quality_combo, 1, 1)

        self._reset = QPushButton(tr("Сбросить", "Reset"))
        self._reset.setProperty("role", "subtle")
        self._reset.clicked.connect(self._reset_filters)
        search_row.addWidget(self._reset)
        wrapper.addLayout(search_row)
        wrapper.addLayout(bar)
        return wrapper

    def _reset_filters(self):
        controls = [
            self._search,
            self._engine_combo,
            self._language_combo,
            self._gender_combo,
            self._quality_combo,
            self._origin_combo,
        ]
        for ctl in controls:
            ctl.blockSignals(True)
        try:
            self._search.clear()
            for ctl in controls[1:]:
                ctl.reset_languages() if ctl is self._language_combo else ctl.setCurrentIndex(0)
        finally:
            for ctl in controls:
                ctl.blockSignals(False)
        self._apply_filters()

    def _turn_page(self, delta):
        self._page += delta
        self._apply_filters(reset_page=False)
        self._scroll.verticalScrollBar().setValue(0)

    @staticmethod
    def _fill_combo(combo: QComboBox, options: list[tuple[str, str]]) -> None:
        combo.addItem(combo.accessibleName() + tr(": все", ": all"), None)
        for label, data in options:
            combo.addItem(label, data)

    # -- filtering ---------------------------------------------------------

    def _matches(
        self,
        entry: CatalogVoice,
        query: str,
        engine: str | None,
        language: str | None,
        gender: str | None,
        quality: str | None,
    ) -> bool:
        if engine and entry.engine != engine:
            return False
        if language and not accepts(
            {language} if isinstance(language, str) else language,
            entry.language,
            entry.id,
            entry.engine,
        ):
            return False
        if gender and entry.gender != gender:
            return False
        if quality and entry.quality != quality:
            return False
        if query:
            pack = _package_id(entry)
            aliases = {
                "silero56": "silero v5.6 ru силеро 5.6",
                "silero_cis": "silero cis base силеро снг",
                "kokoro_ru_shared": "kokoro ru кокоро ру",
                "kokoro_stock": "kokoro stock кокоро основной",
            }.get(pack, "")
            haystack = " ".join(
                (entry.name, entry.id, entry.engine, aliases, *RU_NAMES.get(entry.id, ()))
            ).casefold()
            if not all(token in haystack for token in query.casefold().split()):
                return False
        return True

    def show_cis_pack(self):
        self._search.clear()
        for combo in (
            self._engine_combo,
            self._language_combo,
            self._gender_combo,
            self._quality_combo,
        ):
            combo.reset_languages() if combo is self._language_combo else combo.setCurrentIndex(0)
        self._origin_combo.setCurrentIndex(self._origin_combo.findData("curated:cis"))

    def _apply_filters(self, *, reset_page=True) -> None:
        query = self._search.text().strip().lower()
        engine = self._engine_combo.currentData()
        language = self._language_combo.selected
        gender = self._gender_combo.currentData()
        quality = self._quality_combo.currentData()

        origin = self._origin_combo.currentData()
        source = BY_KEY.get(origin)
        self._source_info.setVisible(source is not None)
        self._source_info.setText(
            "\n".join(
                filter(
                    None,
                    (
                        tr(*source.description),
                        source.url,
                        (tr("Демо автора: ", "Publisher demo: ") + source.demo_url)
                        if source.demo_url
                        else "",
                        (
                            tr(
                                "Зеркало для справки (не импорт): ",
                                "Reference mirror (not importable): ",
                            )
                            + source.reference_url
                        )
                        if source.reference_url
                        else "",
                    ),
                )
            )
            if source
            else ""
        )
        matches = [
            entry
            for entry in self._entries
            if matches_origin(origin, self._origin(entry), entry.id)
            and self._matches(entry, query, engine, language, gender, quality)
        ]
        groups = _group_rows(matches)
        # Only transfer-packaged subscriptions (silero packs, shared Russian
        # Kokoro builds) stay grouped; stock Kokoro voices expand back to
        # per-entry rows because the decline-then-install flows pin separate
        # per-voice progress and cancel handles for them.
        packaged = {"silero56", "silero_cis", "kokoro_ru_shared"}
        flat = []
        for members in groups:
            if _package_id(members[0]) in packaged:
                flat.append(members)
            else:
                flat.extend([member] for member in members)
        groups = flat
        pages = (len(groups) + PAGE_SIZE - 1) // PAGE_SIZE
        self._page = 0 if reset_page else max(0, min(self._page, pages - 1))
        self._rebuild_grid(groups[self._page * PAGE_SIZE : (self._page + 1) * PAGE_SIZE])
        self._page_label.setText(f"{self._page + 1} / {pages}" if pages else "")
        self._previous.setEnabled(self._page > 0)
        self._next.setEnabled(self._page + 1 < pages)
        pack_count = sum(_package_id(group[0]) is not None for group in groups)
        if pack_count:
            count = tr(
                "Голосов: {0} · общих пакетов: {1}", "Voices: {0} · shared packages: {1}"
            ).format(len(matches), pack_count)
        elif matches:
            count = tr("Найдено: {0}", "Found: {0}").format(len(matches))
        else:
            count = tr("Нет совпадений. Сбросьте фильтры.", "No matches. Reset the filters.")
        self._count_label.setText(count)
        if source and not source.voice_ids:
            self._count_label.setText(
                tr(
                    "Справочный источник: установка недоступна.",
                    "Reference only: installation unavailable.",
                )
            )
        self._reset.setEnabled(bool(query or engine or language or gender or quality or origin))

    def _rebuild_grid(self, groups: list[list[CatalogVoice]]) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._cards = []
        # Only transfer-packaged subscriptions (silero packs, shared Russian
        # Kokoro builds) get one card per pack. Stock Kokoro voices stay
        # per-entry: both decline-then-install flows pin separate per-voice
        # progress and cancel handles for them.
        packaged = {"silero56", "silero_cis", "kokoro_ru_shared"}
        for index, members in enumerate(groups):
            grouped = _package_id(members[0]) in packaged
            cls = VoicePackageCard if grouped else VoiceCatalogCard
            card = cls(
                members if grouped else members[0],
                piper_engine=self._piper_engine,
                edge_engine=self._edge_engine,
                kokoro_engine=self._kokoro_engine,
                silero_engine=self._silero_engine,
                player=self._player,
                cache_dir=self._cache_dir,
                previews_dir=self._previews_dir,
                parent=self._grid_container,
                notify_download=False,
            )
            card.voice_installed.connect(self._on_voice_installed)
            card.voice_selected.connect(self._on_voice_selected)
            row, col = divmod(index, self._grid_columns)
            self._grid.addWidget(card, row, col)
            self._cards.append(card)

    def closeEvent(self, event):
        # Transfers outlive their windows; auditioning should not.
        previews = _catalog_previews()
        if getattr(previews, "surface", None) is self:
            previews.cancel(previews.active)
        super().closeEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "_grid"):
            return
        cols = 3 if self.width() >= 1400 else 2 if self.width() >= 820 else 1
        if cols == self._grid_columns:
            return
        self._grid_columns = cols
        for card in self._cards:
            self._grid.removeWidget(card)
        for index, card in enumerate(self._cards):
            row, col = divmod(index, cols)
            self._grid.addWidget(card, row, col)

    # -- installed callback ------------------------------------------------

    def _on_catalog_download_completed(self, key, error: str | None) -> None:
        if error is None and key == (_kokoro_pack_key()[0], _KOKORO_RU_SHARED_PACK):
            for entry in self._entries:
                if _package_id(entry) == "kokoro_ru_shared":
                    entry.is_local = True
            self.voice_installed.emit("kokoro_ru_sveta")
            return
        if error is None and key[1] in RU_NAMES and key[0] == _kokoro_pack_key()[0]:
            self._on_voice_installed(key[1], announce=False)
            return
        if key == _kokoro_pack_key() and error is None:
            for entry in self._entries:
                if (
                    entry.engine == "kokoro"
                    and entry.id not in RU_NAMES
                    and not entry.id.startswith("userkokoro-")
                ):
                    entry.is_local = True
            self.voice_installed.emit("af_heart")
            return
        if error is None and key in (_silero_pack_key(), _silero_pack_key(cis=True)):
            cis = key[1] == _CIS_PACK
            prefix = "silero_cis_ru_" if cis else "silero_ru_"
            # Shares one pack: update even the entries hidden by the current filter.
            for entry in self._entries:
                if entry.engine == "silero" and entry.id.startswith(prefix):
                    entry.is_local = True
            self.voice_installed.emit("silero_cis_ru_aigul" if cis else "silero_ru_aidar")
            return
        voice_id = key[1]
        if (
            error is None
            and key == self._downloads.key(self._cache_dir, voice_id)
            and any(entry.id == voice_id and entry.engine == "piper" for entry in self._entries)
        ):
            self._on_voice_installed(voice_id, announce=False)

    def _on_voice_installed(self, voice_id: str, *, announce: bool = True) -> None:
        for entry in self._entries:
            if entry.id == voice_id:
                entry.is_local = True
        if announce:
            catalog_signals.voice_installed.emit(voice_id)
        self.voice_installed.emit(voice_id)

    def _on_voice_selected(self, voice_id: str) -> None:
        """A card's Selected button was clicked — re-emit for the main window."""
        catalog_signals.voice_selected.emit(voice_id)
        self.voice_selected.emit(voice_id)

    # -- test helpers ------------------------------------------------------

    def card_count(self) -> int:
        return len(self._cards)

    def cards(self) -> list[VoiceCatalogCard]:
        return list(self._cards)
