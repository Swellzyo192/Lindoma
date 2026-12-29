"""VoiceCatalogWindow - LM Studio-style voice catalog.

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

import time
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from typing import TYPE_CHECKING, Any, cast

from PyQt6.QtCore import (
    QEvent,
    QObject,
    QSignalBlocker,
    Qt,
    QThread,
    QThreadPool,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from typing_extensions import override

from lindoma.core import own_kokoro, voice_downloader
from lindoma.core.community_voices import (
    CommunityVoice,
    community_voices,
    custom_name,
    install_community_voice,
)
from lindoma.core.voice_downloader import (
    is_voice_installed,
    preview_path,
)
from lindoma.core.voice_samples import has_sample, sample_wav
from lindoma.ui.community_dialog import CommunityDialog
from lindoma.ui.error_text import error_text
from lindoma.ui.i18n import tr
from lindoma.ui.languages import language_code, language_label, language_options
from lindoma.ui.pack_question import ask_install
from lindoma.ui.safe_text import plain, tooltip
from lindoma.ui.voice_packs import PACKS, VoicePack, pack_for
from lindoma.voices.engines import ENGINES

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from lindoma.tts._base_types import BaseEngine
    from lindoma.ui.voice_packs import Install

GENDERS = {
    "female": ("Женский", "Female"),
    "male": ("Мужской", "Male"),
    "neutral": ("Нейтральный", "Neutral"),
}
QUALITIES = {
    "low": ("Низкое", "Low"),
    "medium": ("Среднее", "Medium"),
    "high": ("Высокое", "High"),
    "premium": ("Премиум", "Premium"),
    "neural": ("Нейро", "Neural"),
}

PAGE_SIZE = 18
_TWO_COLUMNS_WIDTH = 820
_THREE_COLUMNS_WIDTH = 1400
# A model arrives in thousands of chunks and one redraw of a page takes 12-29 ms.
PROGRESS_INTERVAL = 0.2


class _CatalogSignals(QObject):
    """Module-level signal bus so an open simple-mode window can react."""

    voice_installed = pyqtSignal(str)
    voice_selected = pyqtSignal(str)


catalog_signals = _CatalogSignals()


@dataclass
class CatalogVoice:
    """One catalog row, distilled from a ``voice_index.json`` record."""

    id: str
    name: str
    engine: str
    language: str
    gender: str  # "male" | "female" | "neutral" | ""
    quality: str
    size_mb: float = 0.0
    download_url: str | None = None
    is_local: bool = False
    tags: list[str] = field(default_factory=list)
    origin: str = ""  # the page of a voice that the user added

    @property
    def is_available(self) -> bool:
        """True for a cloud voice and for an installed local one."""
        return self.is_local or ENGINES[self.engine].cloud

    @property
    def can_listen(self) -> bool:
        """True also for a voice that is not installed but has a published recording."""
        return self.is_available or has_sample(self.id)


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


def display_name(voice_id: str, engine: str) -> str:
    """Human-friendly card title for a voice id."""
    if engine == "piper":
        parsed = _parse_voice_id(voice_id)
        if parsed:
            return parsed[2].replace("_", " ").title() or voice_id
        return custom_name(voice_id) or voice_id
    prefix = ENGINES[engine].id_prefix
    if prefix:
        return voice_id.rpartition("_")[2].title()
    if engine == "kokoro":
        return voice_id.split("_", 1)[-1].replace("_", " ").title() or voice_id
    # Edge ids look like ru-RU-SvetlanaNeural or en-US-JennyMultilingualNeural.
    core = voice_id.rsplit("-", maxsplit=1)[-1] if "-" in voice_id else voice_id
    for suffix in ("MultilingualNeural", "ExpressiveNeural", "Neural", "HDEnable"):
        core = core.replace(suffix, "")
    core = core.strip("-").strip()
    return core.title() or voice_id


# A Silero CIS voice reads only the letters of its language.
_PREVIEW_TEXTS = {
    "ru": "Привет, это тест голоса",
    "az": "Salam, bu səs yoxlamasıdır",
    "ba": "Сәләм, был тауышты тикшереү",
    "be": "Прывітанне, гэта праверка голасу",
    "cv": "Салам, ку сасӑ тӗрӗслевӗ",
    "hy": "Բարև, սա ձայնի փորձարկում է",
    "ka": "გამარჯობა, ეს ხმის ტესტია",
    "kbd": "Сэлам",
    "kjh": "Изен",
    "kk": "Сәлем, бұл дауысты тексеру",
    "ky": "Салам, бул үндү текшерүү",
    "mdf": "Шумбрат",
    "myv": "Шумбрат",
    "sah": "Дорообо",
    "tg": "Салом, ин санҷиши овоз аст",
    "tt": "Сәлам, бу тавышны тикшерү",
    "udm": "Ӟеч буресь",
    "uk": "Привіт, це перевірка голосу",
    "uz": "Salom, bu ovoz sinovi",
    "xal": "Мендвт",
}


def preview_text(language: str) -> str:
    """The standard 3-5s demo phrase, localized by language."""
    return _PREVIEW_TEXTS.get(language_code(language), "Hello, this is a voice test")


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


def _community_entry(voice: CommunityVoice) -> CatalogVoice:
    return CatalogVoice(
        id=voice.id,
        name=voice.name,
        engine=voice.engine,
        language=voice.language,
        gender="",
        quality="",
        size_mb=voice.model_size / 1e6,
        origin=tr("Файл с этого компьютера", "A file from this computer")
        if voice.is_local_file
        else voice.url.removeprefix("https://").split("/", maxsplit=1)[0]
        if voice.is_from_site
        else f"huggingface.co/{voice.repository}",
    )


def _installed_entries(entries: Iterable[CatalogVoice], piper_dir: Path | None = None) -> set[str]:
    """Cold hashes may read hundreds of MiB; never run this on the Qt thread."""
    ready = {pack.engine for pack in PACKS.values() if pack.is_installed(pack.directory())}
    return {
        entry.id
        for entry in entries
        if entry.engine in ready
        or (entry.engine == "piper" and is_voice_installed(entry.id, piper_dir))
    }


def _label(labels: dict[str, tuple[str, str]], code: str) -> str:
    return tr(*labels[code]) if code in labels else code


def _pack_of(entry: CatalogVoice) -> VoicePack | None:
    """Own voices are not a part of the package of their engine."""
    return None if entry.origin else pack_for(entry.engine)


def _group_packages(entries: Iterable[CatalogVoice]) -> list[list[CatalogVoice]]:
    """Put the voices of one package together: they share one card and one download."""
    groups: dict[str, list[CatalogVoice]] = {}
    for entry in entries:
        pack = _pack_of(entry)
        groups.setdefault(pack.key if pack is not None else entry.id, []).append(entry)
    return list(groups.values())


class _CatalogScan(QObject):
    finished = pyqtSignal(object, object)


def build_catalog_entries(*, check_installed=True) -> list[CatalogVoice]:
    from lindoma.voices.index import load_voice_index

    entries = [catalog_voice_from_metadata(meta) for meta in load_voice_index()]
    if check_installed:
        installed = _installed_entries(entries)
        for entry in entries:
            entry.is_local = entry.id in installed
    return entries


def _pack_key(pack: VoicePack) -> tuple[Path, str]:
    return pack.directory().resolve(), pack.key


class _DownloadThread(QThread):
    """Cancellable, blocking transfer. Owned by the application, never by a card."""

    progress = pyqtSignal(object, float, float, float)  # key, percent, downloaded, total

    def __init__(self, key, download_url: str | None, parent: QObject) -> None:
        super().__init__(parent)
        self.key: tuple[Path, str] = key
        self.install: Install | None = None
        self.download_url = download_url
        self.error: str | None = None
        self._next_report = 0.0

    def _report(self, percent: float, downloaded: float, total: float) -> None:
        now = time.monotonic()
        if now >= self._next_report:
            self._next_report = now + PROGRESS_INTERVAL
            self.progress.emit(self.key, percent, downloaded, total)

    def _check_interrupted(self) -> None:
        if self.isInterruptionRequested():
            raise InterruptedError(tr("загрузка отменена", "the download is cancelled"))

    def run(self) -> None:
        directory, voice_id = self.key
        try:
            pack = PACKS.get(voice_id)
            if pack is not None:
                install = self.install or pack.install
                install(directory, self._report, self._check_interrupted)
                return
            custom = community_voices(directory).get(voice_id)
            if custom is not None:
                install_community_voice(custom, directory, self._report, self._check_interrupted)
            else:
                voice_downloader.download_voice(
                    voice_id,
                    directory,
                    self.download_url,
                    on_progress=self._report,
                    check_cancelled=self._check_interrupted,
                )
            if not is_voice_installed(voice_id, directory):
                self.error = tr(
                    "загрузка не сохранила модель и конфигурацию",
                    "the download did not save the model and its configuration",
                )
        except Exception as exc:  # noqa: BLE001 - surfaced to the card
            self.error = error_text(exc)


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
        app.aboutToQuit.connect(self._shutdown)

    @staticmethod
    def key(cache_dir: Path | None, voice_id: str) -> tuple[Path, str]:
        target = cache_dir if cache_dir is not None else voice_downloader.PIPER_CACHE_DIR
        return Path(target).resolve(), voice_id

    def start(self, key: tuple[Path, str], url: str | None, install: Install | None = None) -> bool:
        if self._closing or key in self._jobs:
            return False
        thread = _DownloadThread(key, url, self)
        thread.install = install
        self._jobs[key] = thread
        self._progress[key] = (0, 0, 0)
        thread.progress.connect(self._on_progress)
        thread.finished.connect(self._on_finished)
        thread.start()
        return True

    def cancel(self, key) -> bool:
        job = self._jobs.get(key)
        if job is None:
            return False
        job.requestInterruption()
        return True

    def snapshot(self, key: tuple[Path, str]) -> tuple[float, float, float] | None:
        return self._progress.get(key)

    def _on_progress(self, key, percent: float, downloaded: float, total: float) -> None:
        if key in self._jobs:
            self._progress[key] = (percent, downloaded, total)
            self.progress.emit(key, percent, downloaded, total)

    def _on_finished(self) -> None:
        thread = cast("_DownloadThread", self.sender())
        key = thread.key
        self._jobs.pop(key, None)
        self._progress.pop(key, None)
        if not self._closing:
            self.completed.emit(key, thread.error)
            if thread.error is None:
                pack = PACKS.get(key[1])
                catalog_signals.voice_installed.emit(pack.sample_voice if pack else key[1])
        thread.deleteLater()

    def _shutdown(self) -> None:
        self._closing = True
        threads = list(self._jobs.values())
        for thread in threads:
            thread.requestInterruption()
        # Socket operations have a timeout and each chunk checks interruption.
        # Let the workers finish cleanup before Qt destroys application children.
        for thread in threads:
            thread.wait()


def request_catalog_shutdown() -> bool:
    """Request cancellation once; polling this from closeEvent never waits."""
    manager = getattr(QApplication.instance(), "_lindoma_catalog_downloads", None)
    if manager is None:
        return True
    if not manager._jobs:
        manager._closing = False
        return True
    manager._closing = True
    for worker in tuple(manager._jobs.values()):
        worker.requestInterruption()
    return False


def _catalog_downloads() -> _CatalogDownloads:
    app = QApplication.instance()
    downloads = getattr(app, "_lindoma_catalog_downloads", None)
    if downloads is None:
        downloads = app._lindoma_catalog_downloads = _CatalogDownloads(app)
    return downloads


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


def _install_first() -> str:
    return tr("Сначала установите голос в каталоге.", "Install the voice in the catalog first.")


def _sample_audio(
    voice: CatalogVoice, previews_dir: Path | None, cancel_event: Event | None
) -> bytes:
    if not has_sample(voice.id):
        raise RuntimeError(_install_first())

    def check_cancelled() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError(tr("остановлено", "stopped"))

    return sample_wav(voice.id, previews_dir or voice_downloader.PREVIEWS_DIR, check_cancelled)


def _preview_audio(
    voice: CatalogVoice,
    previews_dir: Path | None,
    engine: Callable[[], Any],
    cancel_event: Event | None = None,
) -> bytes:
    if not voice.is_available:
        return _sample_audio(voice, previews_dir, cancel_event)
    cache = preview_path(voice.id, previews_dir)
    if cache.is_file() and cache.stat().st_size <= _MAX_PREVIEW_BYTES:
        with cache.open("rb") as handle:
            cached = handle.read(_MAX_PREVIEW_BYTES + 1)
        if _valid_preview(cached):
            return cached
    preview_engine = engine()
    own_process = ENGINES[voice.engine].own_process
    try:
        kw = {"cancel_event": cancel_event} if own_process and cancel_event is not None else {}
        audio: bytes = preview_engine.speak(preview_text(voice.language), voice.id, **kw)
    finally:
        if own_process:
            preview_engine.close()
    if not _valid_preview(audio):
        message = tr("движок вернул неверный звук", "the engine returned invalid audio")
        raise ValueError(message)
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError(tr("остановлено", "stopped"))
    _store_preview(cache, audio)
    return audio


def _store_preview(cache: Path, audio: bytes) -> None:
    cache.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=cache.parent, prefix=".preview-") as work:
        staged = Path(work) / cache.name
        staged.write_bytes(audio)
        staged.replace(cache)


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
        self._cancellable_engine = None
        app.aboutToQuit.connect(self._shutdown)

    def _shutdown(self):
        self._closing.set()
        self.cancel(self.active)

    def cancel(self, key):
        if key is None or self.active != key:
            return
        self._cancel.set()
        engine = self._cancellable_engine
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
                    if ENGINES[voice.engine].own_process:
                        self._cancellable_engine = instance
                    return instance

                audio = _preview_audio(voice, previews_dir, preview_engine, cancel)
                if not cancel.is_set() and not self._closing.is_set():
                    if player is None:
                        self.output.play(audio, cancel)
                    else:
                        player(audio)
            except Exception as exc:  # noqa: BLE001 - delivered to the Qt thread
                error = error_text(exc)
            if not self._closing.is_set():
                try:
                    self._result.emit(
                        key, tr("остановлено", "stopped") if cancel.is_set() else error
                    )
                except RuntimeError:
                    # Qt application was destroyed while closing.
                    pass

        # Synthesis or playback may not be cancellable, so it must not hold up shutdown.
        Thread(target=run, daemon=True, name="lindoma-catalog-preview").start()
        return True

    def _finish(self, key: Path, error: str | None) -> None:
        self.active = None
        self.surface = None
        self._cancellable_engine = None
        self.output.finish(self)
        self.completed.emit(key, error)


def _catalog_previews() -> _CatalogPreviews:
    app = QApplication.instance()
    previews = getattr(app, "_lindoma_catalog_previews", None)
    if previews is None:
        previews = app._lindoma_catalog_previews = _CatalogPreviews(app)
    return previews


def _build_preview_engine(engine: str, piper_dir: Path | None) -> BaseEngine:
    return ENGINES[engine].create(piper_dir if engine == "piper" else None)


class VoiceCatalogCard(QFrame):
    """A single voice card: name, flags, preview, download/cloud, installed."""

    voice_installed = pyqtSignal(str)
    voice_selected = pyqtSignal(str)

    def __init__(
        self,
        voice: CatalogVoice,
        *,
        package: Sequence[CatalogVoice] = (),
        piper_engine=None,
        edge_engine=None,
        kokoro_engine=None,
        silero_engine=None,
        player: Callable[[bytes], None] | None = None,
        cache_dir: Path | None = None,
        previews_dir: Path | None = None,
        parent: QWidget | None = None,
        notify_download: bool = True,
    ) -> None:
        super().__init__(parent)
        self._voice = voice
        self._package = list(package) or [voice]
        self._pack = _pack_of(voice)
        self._piper_engine = piper_engine
        self._edge_engine = edge_engine
        self._kokoro_engine = kokoro_engine
        self._silero_engine = silero_engine
        self._player = player
        self._cache_dir = cache_dir
        self._previews_dir = previews_dir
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
            self._status_label.setText(tr("подготовка превью…", "preparing the preview…"))
        self._sync_cancel()
        if not ENGINES[self._voice.engine].cloud:
            self._downloads.progress.connect(self._on_job_progress)
            self._downloads.completed.connect(self._on_job_completed)
            self._restore_download()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        layout.addLayout(self._build_header())
        self._voice_box = self._build_voice_box()
        self._voice_box.setVisible(self._is_shared)
        layout.addWidget(self._voice_box)
        layout.addLayout(self._build_flags())
        self._build_state(layout)
        layout.addLayout(self._build_actions())
        self._cancel_btn = QPushButton()
        self._cancel_btn.setProperty("role", "subtle")
        self._cancel_btn.clicked.connect(self._cancel_activity)
        self._cancel_btn.hide()
        layout.addWidget(self._cancel_btn)
        self._show_availability()

    @property
    def _is_shared(self) -> bool:
        return len(self._package) > 1

    def _build_header(self) -> QHBoxLayout:
        header = QHBoxLayout()
        title = ENGINES[self._voice.engine].title if self._is_shared else self._voice.name
        self._name_label = plain(QLabel(title))
        self._name_label.setObjectName("voice_card_name")
        self._name_label.setProperty("role", "heading")
        self._name_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        header.addWidget(self._name_label, 1)
        self._installed_label = QLabel("")
        self._installed_label.setObjectName("voice_card_installed")
        self._installed_label.setStyleSheet("font-size: 15px;")
        header.addWidget(self._installed_label)
        return header

    def _build_voice_box(self) -> QComboBox:
        box = QComboBox()
        box.setAccessibleName(tr("Голос пакета", "Voice of the package"))
        for voice in self._package:
            details = (language_label(voice.language), _label(GENDERS, voice.gender))
            box.addItem(" · ".join((voice.name, *filter(None, details))))
        box.currentIndexChanged.connect(self._on_voice_changed)
        return box

    def _build_flags(self) -> QHBoxLayout:
        flags = QHBoxLayout()
        flags.setSpacing(4)
        engine = ENGINES[self._voice.engine]
        flags.addWidget(self._badge(engine.title.upper(), engine.color))
        count = len(self._package)
        texts = (
            [tr(f"Голосов: {count}", f"Voices: {count}")]
            if self._is_shared
            else [
                language_label(self._voice.language),
                _label(GENDERS, self._voice.gender),
                _label(QUALITIES, self._voice.quality),
            ]
        )
        for text in filter(None, texts):
            flags.addWidget(self._badge(text))
        flags.addStretch(1)
        return flags

    def _build_state(self, layout: QVBoxLayout) -> None:
        self._size_label = QLabel("")
        self._size_label.setObjectName("voice_card_size")
        self._size_label.setProperty("role", "muted")
        if self._voice.engine == "piper" and self._voice.size_mb > 0:
            self._size_label.setText(
                tr(f"{self._voice.size_mb:.1f} МБ", f"{self._voice.size_mb:.1f} MB")
            )
        else:
            self._size_label.hide()
        layout.addWidget(self._size_label)

        self._progress = QProgressBar()
        self._progress.setObjectName("voice_card_progress")
        self._progress.setRange(0, 100)
        self._progress.setValue(0)
        self._progress.setTextVisible(True)
        self._progress.hide()
        layout.addWidget(self._progress)

        self._status_label = plain(QLabel(""))
        self._status_label.setObjectName("voice_card_status")
        self._status_label.setProperty("role", "muted")
        self._status_label.setWordWrap(True)
        self._status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self._status_label)

    def _build_actions(self) -> QHBoxLayout:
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
            tooltip(tr("Выбрать этот голос для озвучки", "Use this voice for the stream"))
        )
        self._select_btn.clicked.connect(self._on_select)
        actions.addWidget(self._select_btn)

        self._cloud_badge = QLabel(tr("Облако", "Cloud"))
        self._cloud_badge.setObjectName("voice_card_cloud")
        self._cloud_badge.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._cloud_badge.setProperty("role", "voiceChip")
        actions.addWidget(self._cloud_badge)
        actions.addStretch(1)
        return actions

    def _show_availability(self) -> None:
        cloud = ENGINES[self._voice.engine].cloud
        self._cloud_badge.setVisible(cloud)
        self._download_btn.setVisible(not cloud)
        pack = self._pack
        if pack is not None:
            self._download_btn.setText(self._install_text(pack))
            self._download_btn.setToolTip(tr(*pack.tooltip))
            self._status_label.setText(pack.notice)
        elif self._voice.origin:
            self._status_label.setText(self._voice.origin)
        self._show_listening()
        self._select_btn.setVisible(self._voice.is_available)

    def _show_listening(self) -> None:
        self._preview_btn.setEnabled(self._voice.can_listen)
        if self._voice.is_available:
            text = tr("Прослушать голос", "Listen to the voice")
        elif self._voice.can_listen:
            text = tr(
                "Скачать и послушать опубликованную запись голоса",
                "Download and play a published recording of the voice",
            )
        else:
            text = _install_first()
        self._preview_btn.setToolTip(text)

    def _install_text(self, pack: VoicePack) -> str:
        if self._voice.is_local and pack.repair_button is not None:
            return tr(*pack.repair_button)
        return tr(*pack.button)

    @property
    def _can_download(self) -> bool:
        if not self._voice.is_local:
            return not ENGINES[self._voice.engine].cloud
        return self._pack is not None and self._pack.repair_button is not None

    def _badge(self, text: str, color: str | None = None) -> QLabel:
        label = plain(QLabel(text))
        label.setObjectName("voice_card_badge")
        label.setProperty("role", "voiceChip")
        if color:
            label.setStyleSheet(f"border-left: 3px solid {color};")
        return label

    @property
    def voice(self) -> CatalogVoice:
        return self._voice

    def _refresh_installed(self) -> None:
        self._installed_label.setText("✅" if self._voice.is_local else "")
        self._download_btn.setVisible(self._can_download)

    def _on_voice_changed(self, index: int) -> None:
        self._voice = self._package[index]
        self._show_listening()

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

    def ensure_preview_audio(self) -> bytes:
        """Return cached preview WAV or generate it, without playing."""
        return _preview_audio(self._voice, self._previews_dir, self._engine_factory())

    def _preview_key(self) -> Path:
        return preview_path(self._voice.id, self._previews_dir).resolve()

    def _on_preview(self) -> None:
        if not self._voice.can_listen:
            self._status_label.setText(_install_first())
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
                    "The preview is not available during a session.",
                )
                if self._previews.output.streaming
                else tr("Другое превью уже выполняется.", "Another preview is running.")
            )
            return
        self._preview_btn.setEnabled(False)
        self._status_label.setText(tr("подготовка превью…", "preparing the preview…"))
        self._sync_cancel()

    def _sync_cancel(self) -> None:
        downloading = self._downloads.snapshot(self._download_key()) is not None
        playing = self._previews.active == self._preview_key()
        self._cancel_btn.setVisible(playing or downloading)
        self._voice_box.setEnabled(not playing)
        self._cancel_btn.setText(
            tr("Отменить загрузку", "Cancel the download")
            if downloading
            else tr("Остановить прослушивание", "Stop the preview")
        )

    def _cancel_activity(self):
        if self._downloads.cancel(self._download_key()):
            self._status_label.setText(tr("Отмена загрузки…", "Cancelling the download…"))
        else:
            self._previews.cancel(self._preview_key())
            self._status_label.setText(tr("Остановка прослушивания…", "Stopping the preview…"))

    def _on_preview_completed(self, key: Path, error: str | None) -> None:
        if key != self._preview_key():
            return
        self._preview_btn.setEnabled(True)
        self._status_label.setText(
            tr("Прослушивание завершено", "The preview is over")
            if error is None
            else tr(f"превью: {error}", f"preview: {error}")
        )
        self._sync_cancel()

    def _download_key(self) -> tuple[Path, str]:
        if self._pack is not None:
            return _pack_key(self._pack)
        return self._downloads.key(self._cache_dir, self._voice.id)

    def _on_download(self) -> None:
        if not self._can_download:
            return
        pack = self._pack
        install = None
        if pack is not None and self._downloads.snapshot(self._download_key()) is None:
            install = ask_install(self, pack)
            if install is None:
                return
        self._downloads.start(self._download_key(), self._voice.download_url, install)
        self._restore_download()

    def _restore_download(self) -> None:
        progress = self._downloads.snapshot(self._download_key())
        if progress is None:
            return
        self._download_btn.setEnabled(False)
        self._progress.show()
        self._status_label.setText(tr("загрузка…", "downloading…"))
        self._sync_cancel()
        if any(progress):
            self._on_progress(*progress)

    def _on_job_progress(self, key, percent: float, downloaded: float, total: float) -> None:
        if key == self._download_key():
            self._restore_download()

    def _on_job_completed(self, key, error: str | None) -> None:
        if key != self._download_key():
            return
        self._sync_cancel()
        if error is not None:
            self._on_download_failed(error)
        else:
            self._on_downloaded(notify=self._notify_download)

    def _on_progress(self, percent: float, downloaded_mb: float, total_mb: float) -> None:
        self._progress.setValue(int(percent))
        unit = tr("МБ", "MB")
        if total_mb > 0:
            self._status_label.setText(
                f"{percent:.0f}% · {downloaded_mb:.1f}/{total_mb:.1f} {unit}"
            )
        else:
            self._status_label.setText(f"{downloaded_mb:.1f} {unit}")

    def _on_downloaded(self, *, notify: bool = True) -> None:
        for voice in self._package:
            voice.is_local = True
        self._refresh_installed()
        if self._pack is not None:
            self._download_btn.setEnabled(True)
            self._download_btn.setText(self._install_text(self._pack))
        self._progress.hide()
        self._select_btn.show()
        self._show_listening()
        self._status_label.setText(tr("установлен", "installed"))
        if notify:
            self.voice_installed.emit(self._voice.id)

    def _on_download_failed(self, message: str) -> None:
        self._download_btn.setEnabled(True)
        self._progress.hide()
        self._status_label.setText(tr(f"ошибка: {message}", f"error: {message}"))

    def _on_select(self) -> None:
        """The user picked this voice — announce it so the dropdown follows."""
        self.voice_selected.emit(self._voice.id)


class VoiceCatalogWindow(QMainWindow):
    """Filterable grid of every voice in the index."""

    voice_installed = pyqtSignal(str)
    voice_selected = pyqtSignal(str)
    voices_changed = pyqtSignal()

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
        self._grid_timer = QTimer(self)
        self._grid_timer.setSingleShot(True)
        self._grid_timer.timeout.connect(self._fit_grid)
        self._entries = (
            entries if entries is not None else build_catalog_entries(check_installed=False)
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

        self.setWindowTitle(tr("Lindoma — каталог голосов", "Lindoma — voice catalog"))
        self.resize(980, 640)
        self._build_ui()
        self._apply_filters()

        if entries is None:
            self._entries = self._community_entries() + self._entries
            self._fill_languages()
            self._start_install_scan()

        # Seed the user-facing index copy (best-effort, never fatal).
        try:
            voice_downloader.ensure_voice_index_copy()
        except Exception:  # noqa: BLE001
            pass

    def _start_install_scan(self) -> None:
        """Check the installed voices off the GUI thread; no card works before the result."""
        self._scan = scan = _CatalogScan()
        scan.finished.connect(self._receive_install_scan)
        models, directory = tuple(self._entries), self._cache_dir
        self._scroll.setEnabled(False)
        self._retry_scan.hide()
        self._count_label.setText(
            tr("Проверяем установленные голоса…", "Checking the installed voices…")
        )

        def verify() -> None:
            try:
                installed = _installed_entries(models, directory)
            except OSError:
                message = tr(
                    "Не удалось проверить установленные голоса.",
                    "Could not check the installed voices.",
                )
                scan.finished.emit(set(), message)
            else:
                scan.finished.emit(installed, None)

        pool = QThreadPool.globalInstance()
        if pool is not None:
            pool.start(verify)

    def _receive_install_scan(self, installed, error):
        for entry in self._entries:
            if entry.id in installed:
                entry.is_local = True
        self._scroll.setEnabled(True)
        self._apply_filters(reset_page=False)
        if error:
            self._count_label.setText(error)
            self._retry_scan.show()

    def _build_ui(self) -> None:
        central = QWidget()
        central.setProperty("role", "surface")
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        layout.addLayout(self._build_header())
        layout.addLayout(self._build_filters())

        layout.addLayout(self._build_pager())

        self._scroll = QScrollArea()
        self._scroll.setObjectName("voice_catalog_scroll")
        self._scroll.setWidgetResizable(True)
        viewport = self._scroll.viewport()
        if viewport is not None:
            viewport.setProperty("role", "surface")
        self._grid_container = QWidget()
        self._grid_container.setProperty("role", "surface")
        self._grid = QGridLayout(self._grid_container)
        self._grid.setSpacing(8)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._scroll.setWidget(self._grid_container)
        if viewport is not None:
            viewport.installEventFilter(self)
        self._grid_container.installEventFilter(self)
        layout.addWidget(self._scroll, 1)

    def _build_pager(self) -> QHBoxLayout:
        self._count_label = QLabel("")
        self._count_label.setProperty("role", "muted")
        self._count_label.setWordWrap(True)
        pager = QHBoxLayout()
        pager.addWidget(self._count_label, 1)
        self._retry_scan = QPushButton(tr("Повторить", "Try again"))
        self._retry_scan.clicked.connect(self._start_install_scan)
        self._retry_scan.hide()
        pager.addWidget(self._retry_scan)
        self._page_label = QLabel()
        self._previous = QPushButton(tr("Назад", "Back"))
        self._next = QPushButton(tr("Далее", "Next"))
        for btn, delta in ((self._previous, -1), (self._next, 1)):
            btn.setProperty("role", "subtle")
            btn.clicked.connect(lambda _checked=False, d=delta: self._turn_page(d))
        pager.addWidget(self._previous)
        pager.addWidget(self._page_label)
        pager.addWidget(self._next)
        return pager

    def _build_header(self) -> QHBoxLayout:
        heading = QLabel(tr("Каталог голосов", "Voice catalog"))
        heading.setProperty("role", "heading")
        community = QPushButton(tr("Свои голоса…", "Your voices…"))
        community.setProperty("role", "subtle")
        community.clicked.connect(self._open_community)
        header = QHBoxLayout()
        header.addWidget(heading, 1)
        header.addWidget(community)
        return header

    def _build_filters(self) -> QVBoxLayout:
        wrapper = QVBoxLayout()
        search_row = QHBoxLayout()
        self._filter_grid = QGridLayout()
        self._filter_grid.setSpacing(6)

        self._search = QLineEdit()
        self._search.setObjectName("voice_catalog_search")
        self._search.setPlaceholderText(tr("Поиск по имени…", "Search by name…"))
        self._search.textChanged.connect(lambda _text: self._apply_filters())
        search_row.addWidget(self._search, 1)

        self._engine_combo = QComboBox()
        self._engine_combo.setObjectName("voice_catalog_engine")
        self._engine_combo.setAccessibleName(tr("Движок", "Engine"))
        self._fill_combo(
            self._engine_combo,
            [(spec.title, spec.name) for spec in ENGINES.values()],
        )
        self._engine_combo.currentIndexChanged.connect(lambda _i: self._apply_filters())

        self._language_combo = QComboBox()
        self._language_combo.setObjectName("voice_catalog_language")
        self._language_combo.setAccessibleName(tr("Язык", "Language"))
        self._fill_languages()
        self._language_combo.currentIndexChanged.connect(lambda _i: self._apply_filters())

        self._gender_combo = QComboBox()
        self._gender_combo.setObjectName("voice_catalog_gender")
        genders = sorted({e.gender for e in self._entries if e.gender})
        self._gender_combo.setAccessibleName(tr("Тембр", "Gender"))
        self._fill_combo(self._gender_combo, [(_label(GENDERS, g), g) for g in genders])
        self._gender_combo.currentIndexChanged.connect(lambda _i: self._apply_filters())

        self._quality_combo = QComboBox()
        self._quality_combo.setObjectName("voice_catalog_quality")
        qualities = sorted({e.quality for e in self._entries if e.quality})
        self._quality_combo.setAccessibleName(tr("Качество", "Quality"))
        self._fill_combo(self._quality_combo, [(_label(QUALITIES, q), q) for q in qualities])
        self._quality_combo.currentIndexChanged.connect(lambda _i: self._apply_filters())

        self._reset = QPushButton(tr("Сбросить", "Reset"))
        self._reset.setProperty("role", "subtle")
        self._reset.clicked.connect(self._reset_filters)
        search_row.addWidget(self._reset)
        wrapper.addLayout(search_row)
        self._place_filters(4)
        wrapper.addLayout(self._filter_grid)
        return wrapper

    def _fill_languages(self) -> None:
        languages = sorted({entry.language for entry in self._entries if entry.language})
        with QSignalBlocker(self._language_combo):
            self._language_combo.clear()
            self._fill_combo(self._language_combo, language_options(languages))

    def _community_directory(self) -> Path:
        return self._cache_dir or voice_downloader.PIPER_CACHE_DIR

    def _community_entries(self) -> list[CatalogVoice]:
        directory = self._community_directory()
        ready = {voice.id for voice in own_kokoro.installed_voices(directory, with_package=True)}
        entries: list[CatalogVoice] = []
        for voice in community_voices(directory).values():
            entry = _community_entry(voice)
            entry.is_local = voice.id in ready or is_voice_installed(voice.id, directory)
            # A damaged copy of a file cannot be downloaded again.
            if entry.is_local or not voice.is_local_file:
                entries.append(entry)
        return entries

    def _open_community(self) -> None:
        dialog = CommunityDialog(self._community_directory(), self)
        dialog.changed.connect(self._reload_community)
        dialog.exec()
        dialog.deleteLater()

    def _reload_community(self) -> None:
        """Show the added voices first: they are what the user is looking for."""
        self._entries = self._community_entries() + [
            entry for entry in self._entries if not entry.origin
        ]
        self._fill_languages()
        self._reset_filters()
        self.voices_changed.emit()

    def _place_filters(self, columns: int) -> None:
        boxes = (
            self._engine_combo,
            self._language_combo,
            self._gender_combo,
            self._quality_combo,
        )
        for index, box in enumerate(boxes):
            self._filter_grid.addWidget(box, *divmod(index, columns))

    def _reset_filters(self):
        controls = [
            self._search,
            self._engine_combo,
            self._language_combo,
            self._gender_combo,
            self._quality_combo,
        ]
        for ctl in controls:
            ctl.blockSignals(True)
        try:
            self._search.clear()
            for ctl in controls[1:]:
                ctl.setCurrentIndex(0)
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
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(6)
        combo.addItem(combo.accessibleName() + tr(": все", ": all"), None)
        for label, data in options:
            combo.addItem(label, data)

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
        if language and entry.language != language:
            return False
        if gender and entry.gender != gender:
            return False
        if quality and entry.quality != quality:
            return False
        if query:
            haystack = f"{entry.name} {entry.id}".lower()
            if query not in haystack:
                return False
        return True

    def _apply_filters(self, *, reset_page=True) -> None:
        query = self._search.text().strip().lower()
        engine = self._engine_combo.currentData()
        language = self._language_combo.currentData()
        gender = self._gender_combo.currentData()
        quality = self._quality_combo.currentData()

        matches = [
            entry
            for entry in self._entries
            if self._matches(entry, query, engine, language, gender, quality)
        ]
        groups = _group_packages(matches)
        pages = (len(groups) + PAGE_SIZE - 1) // PAGE_SIZE
        self._page = 0 if reset_page else max(0, min(self._page, pages - 1))
        self._rebuild_grid(groups[self._page * PAGE_SIZE : (self._page + 1) * PAGE_SIZE])
        self._page_label.setText(f"{self._page + 1} / {pages}" if pages else "")
        self._previous.setEnabled(self._page > 0)
        self._next.setEnabled(self._page + 1 < pages)
        self._count_label.setText(
            tr(f"Найдено голосов: {len(matches)}", f"Voices found: {len(matches)}")
            if matches
            else tr("Нет совпадений. Сбросьте фильтры.", "No matches. Reset the filters.")
        )
        self._reset.setEnabled(bool(query or engine or language or gender or quality))

    def _rebuild_grid(self, groups: list[list[CatalogVoice]]) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._cards = []
        for index, group in enumerate(groups):
            card = VoiceCatalogCard(
                group[0],
                package=group,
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
        self._grid_timer.start(0)

    def closeEvent(self, event):
        # Transfers outlive their windows; previews must not.
        previews = _catalog_previews()
        if getattr(previews, "surface", None) is self:
            previews.cancel(previews.active)
        super().closeEvent(event)

    @override
    def eventFilter(self, watched: QObject | None, event: QEvent | None) -> bool:
        if event is not None:
            if watched is self._scroll.viewport() and event.type() == QEvent.Type.Resize:
                self._fit_grid()
            elif watched is self._grid_container and event.type() == QEvent.Type.LayoutRequest:
                self._grid_timer.start(0)
        return super().eventFilter(watched, event)

    def _fitting_columns(self, width: int) -> int:
        preferred = 3 if width >= _THREE_COLUMNS_WIDTH else 2 if width >= _TWO_COLUMNS_WIDTH else 1
        widths = [max(card.minimumWidth(), card.minimumSizeHint().width()) for card in self._cards]
        spacing = self._grid.horizontalSpacing()
        for columns in range(preferred, 1, -1):
            used = min(columns, len(widths))
            needed = sum(max(widths[col::columns]) for col in range(used))
            if needed + max(0, used - 1) * spacing <= width:
                return columns
        return 1

    def _fit_grid(self) -> None:
        viewport = self._scroll.viewport()
        if viewport is None:
            return
        margins = self._grid.contentsMargins()
        width = viewport.width() - margins.left() - margins.right()
        scrollbar = self._scroll.verticalScrollBar()
        if scrollbar is not None and not scrollbar.isVisible():
            # Reserve space so a new vertical scrollbar cannot undo this fit.
            width -= scrollbar.sizeHint().width()
        cols = self._fitting_columns(width)
        if cols == self._grid_columns:
            return
        self._grid_columns = cols
        self._place_filters(2 if cols == 1 else 4)
        for card in self._cards:
            self._grid.removeWidget(card)
        for index, card in enumerate(self._cards):
            row, col = divmod(index, cols)
            self._grid.addWidget(card, row, col)

    def _on_catalog_download_completed(self, key: tuple[Path, str], error: str | None) -> None:
        pack = PACKS.get(key[1])
        if pack is not None and error is None and key == _pack_key(pack):
            for entry in self._entries:
                if entry.engine == pack.engine:
                    entry.is_local = True
            self.voice_installed.emit(pack.sample_voice)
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

    def card_count(self) -> int:
        return len(self._cards)

    def cards(self) -> list[VoiceCatalogCard]:
        return list(self._cards)
