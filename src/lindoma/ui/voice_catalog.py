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

from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Thread
from typing import Callable, Optional

from PyQt6.QtCore import QObject, Qt, pyqtSignal, QThread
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
    QVBoxLayout,
    QWidget,
)

from lindoma.core import audio_devices, voice_downloader
from lindoma.core.voice_downloader import (
    is_voice_installed,
    preview_path,
)
from lindoma.ui.safe_text import plain, tooltip

# Engine badge colours, shared with voice_picker for visual consistency.
ENGINE_COLORS = {
    "edge": "#0078d4",
    "piper": "#2ecc71",
    "kokoro": "#e74c3c",
    "azure": "#9b59b6",
    "elevenlabs": "#f39c12",
}

GRID_COLUMNS = 3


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
    download_url: Optional[str] = None
    is_local: bool = False
    tags: list[str] = field(default_factory=list)


def _parse_voice_id(voice_id: str) -> Optional[tuple[str, str, str, str]]:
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
        return voice_id
    if engine == "kokoro":
        return voice_id.split("_", 1)[-1].replace("_", " ").title() or voice_id
    # Edge ids look like ru-RU-SvetlanaNeural / en-US-JennyMultilingualNeural.
    core = voice_id.split("-")[-1] if "-" in voice_id else voice_id
    for suffix in ("MultilingualNeural", "ExpressiveNeural", "Neural", "HDEnable"):
        core = core.replace(suffix, "")
    core = core.strip("-").strip()
    return core.title() or voice_id


def preview_text(language: str) -> str:
    """The standard 3-5s demo phrase, localized by language."""
    lang = (language or "").lower()
    if lang.startswith("ru"):
        return "Привет, это тест голоса"
    return "Hello, this is a voice test"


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


def build_catalog_entries() -> list[CatalogVoice]:
    """Load the bundled index and mark which Piper voices are installed."""
    from lindoma.tts.kokoro_engine import KokoroEngine
    from lindoma.user_paths import current
    from lindoma.voices.index import load_voice_index

    kokoro_ready = KokoroEngine(current().kokoro_cache_dir)._is_model_downloaded()
    entries: list[CatalogVoice] = []
    for meta in load_voice_index():
        entry = catalog_voice_from_metadata(meta)
        if entry.engine == "piper":
            entry.is_local = is_voice_installed(entry.id)
        if entry.engine == "kokoro":
            entry.is_local = kokoro_ready
        entries.append(entry)
    return entries


def _default_player(audio: bytes) -> None:
    """Play preview audio on the resolved output device (best-effort)."""
    from lindoma.core import runtime

    runtime.play_wav(audio, volume=1.0, device=audio_devices.resolve_playback_device())


# ============================================
# Download worker thread
# ============================================

class _DownloadThread(QThread):
    """Cancellable, blocking transfer. Owned by the application, never by a card."""

    progress = pyqtSignal(object, float, float, float)  # key, percent, downloaded, total

    def __init__(self, key, download_url: str | None, parent: QObject) -> None:
        super().__init__(parent)
        self.key = key
        self.download_url = download_url
        self.error: str | None = None

    def _check_interrupted(self) -> None:
        if self.isInterruptionRequested():
            raise InterruptedError("загрузка отменена")

    def run(self) -> None:
        directory, voice_id = self.key
        try:
            voice_downloader.download_voice(
                voice_id,
                directory,
                self.download_url,
                on_progress=lambda p, d, t: self.progress.emit(self.key, p, d, t),
                check_cancelled=self._check_interrupted,
            )
            if not is_voice_installed(voice_id, directory):
                raise OSError("загрузка не сохранила модель и конфигурацию")
        except Exception as exc:  # noqa: BLE001 - surfaced to the card
            self.error = str(exc)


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

    def start(self, key: tuple[Path, str], url: str | None) -> bool:
        if self._closing or key in self._jobs:
            return False
        thread = _DownloadThread(key, url, self)
        self._jobs[key] = thread
        self._progress[key] = (0, 0, 0)
        thread.progress.connect(self._on_progress)
        thread.finished.connect(self._on_finished)
        thread.start()
        return True

    def snapshot(self, key: tuple[Path, str]) -> tuple[float, float, float] | None:
        return self._progress.get(key)

    def _on_progress(self, key, percent: float, downloaded: float, total: float) -> None:
        if key in self._jobs:
            self._progress[key] = (percent, downloaded, total)
            self.progress.emit(key, percent, downloaded, total)

    def _on_finished(self) -> None:
        thread = self.sender()
        key = thread.key
        self._jobs.pop(key, None)
        self._progress.pop(key, None)
        if not self._closing:
            self.completed.emit(key, thread.error)
            if thread.error is None:
                catalog_signals.voice_installed.emit(key[1])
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


def _catalog_downloads() -> _CatalogDownloads:
    app = QApplication.instance()
    downloads = getattr(app, "_lindoma_catalog_downloads", None)
    if downloads is None:
        downloads = app._lindoma_catalog_downloads = _CatalogDownloads(app)
    return downloads


def _preview_audio(
    voice: CatalogVoice, previews_dir: Path | None, engine: Callable[[], object],
) -> bytes:
    cache = preview_path(voice.id, previews_dir)
    if cache.is_file():
        return cache.read_bytes()
    audio = engine().speak(preview_text(voice.language), voice.id)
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
        self._closing = Event()
        self._result.connect(self._finish)
        app.aboutToQuit.connect(self._closing.set)

    def start(
        self, key: Path, voice: CatalogVoice, previews_dir: Path | None,
        engine: Callable[[], object], player: Callable[[bytes], None],
    ) -> bool:
        if self.active is not None or self._closing.is_set():
            return False
        self.active = key

        def run() -> None:
            error = None
            try:
                audio = _preview_audio(voice, previews_dir, engine)
                if not self._closing.is_set():
                    player(audio)
            except Exception as exc:  # noqa: BLE001 - delivered to the Qt thread
                error = str(exc)
            if not self._closing.is_set():
                try:
                    self._result.emit(key, error)
                except RuntimeError:
                    # Qt application was destroyed while closing.
                    pass

        # SDK synthesis or audio playback may be non-cancellable; don't hold
        # application shutdown open. The worker captures no widget reference.
        Thread(target=run, daemon=True, name="lindoma-catalog-preview").start()
        return True

    def _finish(self, key: Path, error: str | None) -> None:
        self.active = None
        self.completed.emit(key, error)


def _catalog_previews() -> _CatalogPreviews:
    app = QApplication.instance()
    previews = getattr(app, "_lindoma_catalog_previews", None)
    if previews is None:
        previews = app._lindoma_catalog_previews = _CatalogPreviews(app)
    return previews


def _build_preview_engine(engine: str, cache_dir: Path | None):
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
    raise ValueError(f"неподдерживаемый движок: {engine}")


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
        player: Optional[Callable[[bytes], None]] = None,
        cache_dir: Optional[Path] = None,
        previews_dir: Optional[Path] = None,
        on_installed: Optional[Callable[[str], None]] = None,
        parent: Optional[QWidget] = None,
        notify_download: bool = True,
    ) -> None:
        super().__init__(parent)
        self._voice = voice
        self._piper_engine = piper_engine
        self._edge_engine = edge_engine
        self._kokoro_engine = kokoro_engine
        self._player = player or _default_player
        self._cache_dir = cache_dir
        self._previews_dir = previews_dir
        self._on_installed = on_installed
        self._downloads = _catalog_downloads()
        self._notify_download = notify_download
        self._previews = _catalog_previews()
        self.setObjectName("voice_catalog_card")
        self._build()
        self._refresh_installed()
        self._previews.completed.connect(self._on_preview_completed)
        if self._previews.active == self._preview_key():
            self._preview_btn.setEnabled(False)
            self._status_label.setText("подготовка превью…")
        if self._voice.engine == "piper":
            self._downloads.progress.connect(self._on_job_progress)
            self._downloads.completed.connect(self._on_job_completed)
            self._restore_download()

    # -- construction ------------------------------------------------------

    def _build(self) -> None:
        self.setStyleSheet(
            """
            QFrame#voice_catalog_card {
                background-color: #2b2b2b;
                border: 1px solid #3a3a3a;
                border-radius: 8px;
            }
            QLabel#voice_card_name { font-size: 16px; font-weight: 600; color: #ffffff; }
            QLabel#voice_card_badge {
                font-size: 11px; color: #ffffff;
                padding: 1px 6px; border-radius: 4px; background-color: #3a3a3a;
            }
            QLabel#voice_card_status { font-size: 11px; color: #a0a0a0; }
            QPushButton#voice_card_preview, QPushButton#voice_card_download {
                font-size: 12px; padding: 4px 10px; border-radius: 4px;
            }
            QProgressBar {
                border: 1px solid #3a3a3a; border-radius: 4px;
                text-align: center; font-size: 10px; height: 14px;
            }
            QProgressBar::chunk { background-color: #0078d4; border-radius: 3px; }
            """
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        # Header: name + installed indicator.
        header = QHBoxLayout()
        self._name_label = plain(QLabel(self._voice.name))
        self._name_label.setObjectName("voice_card_name")
        header.addWidget(self._name_label, 1)
        self._installed_label = QLabel("")
        self._installed_label.setObjectName("voice_card_installed")
        self._installed_label.setStyleSheet("font-size: 15px;")
        header.addWidget(self._installed_label)
        layout.addLayout(header)

        # Flags row: engine / language / gender / quality badges.
        flags = QHBoxLayout()
        flags.setSpacing(4)
        flags.addWidget(self._badge(self._voice.engine.upper(), ENGINE_COLORS.get(self._voice.engine, "#808080")))
        if self._voice.language:
            flags.addWidget(self._badge(self._voice.language))
        if self._voice.gender:
            flags.addWidget(self._badge(self._voice.gender))
        if self._voice.quality:
            flags.addWidget(self._badge(self._voice.quality))
        flags.addStretch(1)
        layout.addLayout(flags)

        # Size (Piper only).
        self._size_label = QLabel("")
        self._size_label.setObjectName("voice_card_size")
        self._size_label.setStyleSheet("font-size: 11px; color: #a0a0a0;")
        if self._voice.engine == "piper" and self._voice.size_mb > 0:
            self._size_label.setText(f"{self._voice.size_mb:.1f} МБ")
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
        self._status_label.setObjectName("voice_card_status")
        layout.addWidget(self._status_label)

        # Actions: preview + download/cloud.
        actions = QHBoxLayout()
        actions.setSpacing(6)
        self._preview_btn = QPushButton("▶️ Preview")
        self._preview_btn.setObjectName("voice_card_preview")
        self._preview_btn.clicked.connect(self._on_preview)
        actions.addWidget(self._preview_btn)

        self._download_btn = QPushButton("Download")
        self._download_btn.setObjectName("voice_card_download")
        self._download_btn.clicked.connect(self._on_download)
        actions.addWidget(self._download_btn)

        self._select_btn = QPushButton("Selected")
        self._select_btn.setObjectName("voice_card_select")
        self._select_btn.setToolTip(tooltip("Выбрать этот голос в простом режиме"))
        self._select_btn.clicked.connect(self._on_select)
        actions.addWidget(self._select_btn)

        self._cloud_badge = QLabel("Cloud ☁️")
        self._cloud_badge.setObjectName("voice_card_cloud")
        self._cloud_badge.setStyleSheet(
            "font-size: 11px; color: #ffffff; padding: 2px 8px; border-radius: 4px;"
            f" background-color: {ENGINE_COLORS['edge']};"
        )
        actions.addWidget(self._cloud_badge)
        actions.addStretch(1)
        layout.addLayout(actions)

        if self._voice.engine == "edge":
            self._download_btn.hide()
            self._cloud_badge.show()
        else:
            self._cloud_badge.hide()
        if self._voice.engine != "piper":
            self._download_btn.hide()
        # Kokoro prepares its shared model on first use; no per-voice download.
        self._select_btn.setVisible(
            self._voice.engine in ("edge", "kokoro") or self._voice.is_local
        )

    def _badge(self, text: str, color: Optional[str] = None) -> QLabel:
        label = plain(QLabel(text))
        label.setObjectName("voice_card_badge")
        if color:
            label.setStyleSheet(
                f"font-size: 11px; color: #ffffff; padding: 1px 6px;"
                f" border-radius: 4px; background-color: {color};"
            )
        return label

    # -- installed state ---------------------------------------------------

    @property
    def voice(self) -> CatalogVoice:
        return self._voice

    def _refresh_installed(self) -> None:
        if self._voice.is_local:
            self._installed_label.setText("✅")
            self._download_btn.hide()
        else:
            self._installed_label.setText("")
            if self._voice.engine == "piper":
                self._download_btn.show()

    # -- preview -----------------------------------------------------------

    def _engine_factory(self) -> Callable[[], object]:
        injected = {
            "piper": self._piper_engine,
            "kokoro": self._kokoro_engine,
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
        if not self._previews.start(
            self._preview_key(), self._voice, self._previews_dir,
            self._engine_factory(), self._player,
        ):
            self._status_label.setText("другое превью уже выполняется")
            return
        self._preview_btn.setEnabled(False)
        self._status_label.setText("подготовка превью…")

    def _on_preview_completed(self, key: Path, error: str | None) -> None:
        if key != self._preview_key():
            return
        self._preview_btn.setEnabled(True)
        self._status_label.setText("превью" if error is None else f"превью: {error}")

    # -- download ----------------------------------------------------------

    def _download_key(self) -> tuple[Path, str]:
        return self._downloads.key(self._cache_dir, self._voice.id)

    def _on_download(self) -> None:
        if self._voice.engine != "piper" or self._voice.is_local:
            return
        self._downloads.start(self._download_key(), self._voice.download_url)
        self._restore_download()

    def _restore_download(self) -> None:
        progress = self._downloads.snapshot(self._download_key())
        if progress is None:
            return
        self._download_btn.setEnabled(False)
        self._progress.show()
        self._status_label.setText("загрузка…")
        if any(progress):
            self._on_progress(*progress)

    def _on_job_progress(self, key, percent: float, downloaded: float, total: float) -> None:
        if key == self._download_key():
            self._restore_download()

    def _on_job_completed(self, key, error: str | None) -> None:
        if key != self._download_key():
            return
        if error is not None:
            self._on_download_failed(error)
        else:
            self._on_downloaded(notify=self._notify_download)

    def _on_progress(self, percent: float, downloaded_mb: float, total_mb: float) -> None:
        self._progress.setValue(int(percent))
        if total_mb > 0:
            self._status_label.setText(f"{percent:.0f}% · {downloaded_mb:.1f}/{total_mb:.1f} МБ")
        else:
            self._status_label.setText(f"{downloaded_mb:.1f} МБ")

    def _on_downloaded(self, *, notify: bool = True) -> None:
        self._voice.is_local = True
        self._installed_label.setText("✅")
        self._download_btn.hide()
        self._progress.hide()
        self._select_btn.show()
        self._status_label.setText("установлен")
        if notify:
            if self._on_installed is not None:
                self._on_installed(self._voice.id)
            self.voice_installed.emit(self._voice.id)

    def _on_download_failed(self, message: str) -> None:
        self._download_btn.setEnabled(True)
        self._progress.hide()
        self._status_label.setText(f"ошибка: {message}")

    def _on_select(self) -> None:
        """The user picked this voice — announce it so the dropdown follows."""
        self.voice_selected.emit(self._voice.id)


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
        entries: Optional[list[CatalogVoice]] = None,
        piper_engine=None,
        edge_engine=None,
        kokoro_engine=None,
        player: Optional[Callable[[bytes], None]] = None,
        cache_dir: Optional[Path] = None,
        previews_dir: Optional[Path] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._entries = entries if entries is not None else build_catalog_entries()
        self._piper_engine = piper_engine
        self._edge_engine = edge_engine
        self._kokoro_engine = kokoro_engine
        self._player = player
        self._cache_dir = cache_dir
        self._previews_dir = previews_dir
        self._cards: list[VoiceCatalogCard] = []
        self._downloads = _catalog_downloads()
        self._downloads.completed.connect(self._on_catalog_download_completed)

        self.setWindowTitle("Lindoma — каталог голосов")
        self.resize(980, 640)
        self._build_ui()
        self._apply_filters()

        # Seed the user-facing index copy (best-effort, never fatal).
        try:
            voice_downloader.ensure_voice_index_copy()
        except Exception:  # noqa: BLE001
            pass

    # -- construction ------------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        layout.addLayout(self._build_filters())

        # Count + scrollable grid.
        self._count_label = QLabel("")
        self._count_label.setStyleSheet("color: #a0a0a0; font-size: 12px;")
        layout.addWidget(self._count_label)

        self._scroll = QScrollArea()
        self._scroll.setObjectName("voice_catalog_scroll")
        self._scroll.setWidgetResizable(True)
        self._grid_container = QWidget()
        self._grid = QGridLayout(self._grid_container)
        self._grid.setSpacing(8)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._scroll.setWidget(self._grid_container)
        layout.addWidget(self._scroll, 1)

    def _build_filters(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.setSpacing(6)

        self._search = QLineEdit()
        self._search.setObjectName("voice_catalog_search")
        self._search.setPlaceholderText("Поиск по имени…")
        self._search.textChanged.connect(lambda _text: self._apply_filters())
        bar.addWidget(self._search, 2)

        self._engine_combo = QComboBox()
        self._engine_combo.setObjectName("voice_catalog_engine")
        self._fill_combo(self._engine_combo, [("Piper", "piper"), ("Edge", "edge"), ("Kokoro", "kokoro")])
        self._engine_combo.currentIndexChanged.connect(lambda _i: self._apply_filters())
        bar.addWidget(self._engine_combo)

        self._language_combo = QComboBox()
        self._language_combo.setObjectName("voice_catalog_language")
        languages = sorted({e.language for e in self._entries if e.language})
        self._fill_combo(self._language_combo, [(lang, lang) for lang in languages])
        self._language_combo.currentIndexChanged.connect(lambda _i: self._apply_filters())
        bar.addWidget(self._language_combo)

        self._gender_combo = QComboBox()
        self._gender_combo.setObjectName("voice_catalog_gender")
        genders = sorted({e.gender for e in self._entries if e.gender})
        self._fill_combo(self._gender_combo, [(g, g) for g in genders])
        self._gender_combo.currentIndexChanged.connect(lambda _i: self._apply_filters())
        bar.addWidget(self._gender_combo)

        self._quality_combo = QComboBox()
        self._quality_combo.setObjectName("voice_catalog_quality")
        qualities = sorted({e.quality for e in self._entries if e.quality})
        self._fill_combo(self._quality_combo, [(q, q) for q in qualities])
        self._quality_combo.currentIndexChanged.connect(lambda _i: self._apply_filters())
        bar.addWidget(self._quality_combo)

        return bar

    @staticmethod
    def _fill_combo(combo: QComboBox, options: list[tuple[str, str]]) -> None:
        combo.addItem("все", None)
        for label, data in options:
            combo.addItem(label, data)

    # -- filtering ---------------------------------------------------------

    def _matches(
        self,
        entry: CatalogVoice,
        query: str,
        engine: Optional[str],
        language: Optional[str],
        gender: Optional[str],
        quality: Optional[str],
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

    def _apply_filters(self) -> None:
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
        self._rebuild_grid(matches)
        hint = ""
        if not matches and (engine or language):
            have = (
                sorted({e.engine for e in self._entries if e.language == language})
                if language
                else []
            )
            if engine and language and engine not in have:
                hint = f" — у движка {engine} нет языка {language}; есть: {', '.join(have) or 'нет'}"
            else:
                hint = " — ничего не найдено"
        self._count_label.setText(f"{len(matches)} голосов{hint}")

    def _rebuild_grid(self, matches: list[CatalogVoice]) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._cards = []
        for index, entry in enumerate(matches):
            card = VoiceCatalogCard(
                entry,
                piper_engine=self._piper_engine,
                edge_engine=self._edge_engine,
                kokoro_engine=self._kokoro_engine,
                player=self._player,
                cache_dir=self._cache_dir,
                previews_dir=self._previews_dir,
                parent=self._grid_container,
                notify_download=False,
            )
            card.voice_installed.connect(self._on_voice_installed)
            card.voice_selected.connect(self._on_voice_selected)
            row, col = divmod(index, GRID_COLUMNS)
            self._grid.addWidget(card, row, col)
            self._cards.append(card)

    # -- installed callback ------------------------------------------------

    def _on_catalog_download_completed(self, key, error: str | None) -> None:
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