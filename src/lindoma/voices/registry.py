"""VoiceRegistry — unified search/filter across all TTS engine sources."""

from __future__ import annotations

import threading
from pathlib import Path
from collections.abc import Callable, Iterator, Mapping
from typing import Literal, TYPE_CHECKING, cast, overload

from lindoma.core.settings_store import read_settings, update_settings
from lindoma.user_paths import UserDataPaths
from lindoma.voices.index import load_voice_index
from lindoma.voices.model import Voice, VoiceFilter, VoiceSource

if TYPE_CHECKING:
    from lindoma.tts.edge_engine import EdgeTTSEngine
    from lindoma.tts._base_types import BaseEngine


# Engines whose voices are NOT listed in the catalog / simple mode because the
# engine is experimental or not fully implemented. They stay in ``engines``
# (used for hardware recommendations) but are filtered out of the voice
# listings so the catalog only ever shows proven engines.
# Kokoro was experimental (a stub CLI) until step B4 made it a real engine via
# kokoro-onnx; it now ships real voices and is back in the catalog.
_EXPERIMENTAL_SOURCES: set[str] = set()


class VoiceRegistry:
    """Central registry for all voices from all engines.
    
    Manages discovery, caching, filtering, and user preferences.
    """

    def __init__(self, cache_dir: Path | str | None = None,
                 user_paths: UserDataPaths | None = None) -> None:
        # G2: a UserDataPaths object is the preferred source of truth. When one
        # is injected (portable mode), every engine cache resolves under it; the
        # legacy ``cache_dir`` only pins the registry's own voice_cache.json and
        # keeps the pre-G2 engine wiring for callers that pass no user_paths.
        self._inject = user_paths is not None
        self._user_paths = user_paths if user_paths is not None else UserDataPaths()
        self._cache_dir = (
            Path(cache_dir) if cache_dir else self._user_paths.registry_cache_dir
        )
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._cache_file = self._cache_dir / "voice_cache.json"

        # Engine instances (lazily created)
        self._engines: dict[str, BaseEngine] = {}
        self._edge_seed: list[Voice] | None = None
        self._refresh_lock = threading.Lock()
        self._refresh_started = False
        self._refresh_done = threading.Event()
        self._refresh_changed = False

        # User preferences (persisted)
        self._favorites: list[str] = []  # voice_ids
        self._ratings: dict[str, float] = {}  # voice_id -> 1-5
        self._banned_words: list[str] = []
        self._profanity_filter: bool = True

        self._preferences_lock = threading.RLock()
        self._load_cache()

    def _default_cache(self) -> Path:
        return self._user_paths.registry_cache_dir

    @overload
    def _get_engine(self, name: Literal["edge"]) -> EdgeTTSEngine: ...

    @overload
    def _get_engine(self, name: str) -> BaseEngine: ...

    def _get_engine(self, name: str) -> BaseEngine:
        """Lazy engine loader to break circular import."""
        if name not in self._engines:
            if name == "edge":
                from lindoma.tts.edge_engine import EdgeTTSEngine
                edge_dir = self._user_paths.edge_cache_dir if self._inject else None
                self._engines["edge"] = EdgeTTSEngine(cache_dir=edge_dir)
            elif name == "piper":
                from lindoma.tts.piper_engine import PiperEngine
                piper_dir = (
                    self._user_paths.piper_cache_dir if self._inject else self._cache_dir
                )
                self._engines["piper"] = PiperEngine(piper_dir)
            elif name == "silero":
                from lindoma.tts.silero_engine import SileroEngine
                self._engines["silero"] = SileroEngine(user_paths=self._user_paths) if self._inject else SileroEngine()
            elif name == "kokoro":
                from lindoma.tts.kokoro_engine import KokoroEngine
                kokoro_dir = (
                    self._user_paths.kokoro_cache_dir if self._inject else self._cache_dir
                )
                self._engines["kokoro"] = KokoroEngine(kokoro_dir)
        return self._engines[name]

    def _load_cache(self) -> None:
        """Load user preferences from cache file."""
        data = read_settings(self._cache_file)
        self._favorites, self._ratings = self._preferences(data)

    @staticmethod
    def _preferences(data: Mapping[str, object]) -> tuple[list[str], dict[str, float]]:
        saved = []
        scores = {}
        favorites = data.get("favorites")
        if isinstance(favorites, list):
            saved = list(dict.fromkeys(v for v in favorites if isinstance(v, str) and v))
        ratings = data.get("ratings")
        if isinstance(ratings, dict):
            for voice_id, value in ratings.items():
                if not voice_id or type(value) not in (int, float, str):
                    continue
                try:
                    score = float(value)
                except (ValueError, OverflowError):
                    continue
                if 1 <= score <= 5:
                    scores[voice_id] = score
        return saved, scores

    def _save_cache(self, mutate: Callable[[list[str], dict[str, float]], None] | None = None) -> None:
        """Merge against current disk preferences; publish memory only on success."""
        with self._preferences_lock:
            committed = None
            def write(data: dict[str, object]) -> None:
                nonlocal committed
                favorites, ratings = self._preferences(data)
                if mutate is not None:
                    mutate(favorites, ratings)
                data.update(favorites=favorites, ratings=ratings)
                committed = favorites, ratings
            update_settings(self._cache_file, write)
            # update_settings executes write synchronously before returning.
            self._favorites, self._ratings = cast(tuple[list[str], dict[str, float]], committed)

    @property
    def engines(self) -> dict[str, BaseEngine]:
        return {
            "edge": self._get_engine("edge"),
            "piper": self._get_engine("piper"),
            "kokoro": self._get_engine("kokoro"),
            "silero": self._get_engine("silero"),
        }

    def _local_edge_voices(self, engine: EdgeTTSEngine) -> list[Voice]:
        cached = engine.cached_voices()
        if cached is not None:
            return cached
        if self._edge_seed is None:
            self._edge_seed = [
                voice
                for entry in load_voice_index()
                if entry.engine == "edge"
                if (voice := engine._map_voice(
                    {"ShortName": entry.voice_id, "Gender": entry.gender}
                )) is not None
            ]
        return list(self._edge_seed)

    def _catalog_by_source(self) -> Iterator[tuple[VoiceSource, list[Voice]]]:
        for name in ("edge", "piper", "kokoro", "silero"):
            if name in _EXPERIMENTAL_SOURCES:
                continue
            try:
                engine = self._get_engine(name)
                voices = self._local_edge_voices(cast("EdgeTTSEngine", engine)) if name == "edge" else engine.list_voices()
            except Exception:
                # A missing optional engine/cache must not block other sources.
                continue
            if voices:
                yield VoiceSource(name), voices

    @property
    def available_sources(self) -> list[VoiceSource]:
        """Sources discoverable without a network request."""
        return [source for source, _ in self._catalog_by_source()]

    def get_all_voices(self) -> list[Voice]:
        """Return the latest local catalog snapshot, never blocking on network."""
        return [voice for _, voices in self._catalog_by_source() for voice in voices]

    def start_edge_refresh(self) -> threading.Event:
        """Start one best-effort refresh; the event reports terminal completion."""
        with self._refresh_lock:
            if self._refresh_started:
                return self._refresh_done
            self._refresh_started = True

            def refresh() -> None:
                try:
                    engine = self._get_engine("edge")
                    self._refresh_changed = bool(engine.refresh_voices())
                except Exception:
                    # Keep the previous snapshot, including the bundled seed.
                    self._refresh_changed = False
                finally:
                    self._refresh_done.set()

            threading.Thread(target=refresh, name="edge-catalog-refresh", daemon=True).start()
            return self._refresh_done

    @property
    def edge_catalog_refreshed(self) -> bool:
        """True only after a background refresh produced a nonempty snapshot."""
        return self._refresh_done.is_set() and self._refresh_changed

    def filter_voices(self, filter_: VoiceFilter | None = None) -> list[Voice]:
        """Filter and sort the voice library."""
        voices = self.get_all_voices()

        if filter_:
            # Apply filters
            if filter_.language:
                lang = filter_.language.lower()
                voices = [v for v in voices if v.language == lang]
            
            if filter_.source:
                voices = [v for v in voices if v.source == filter_.source]
            
            if filter_.quality:
                voices = [v for v in voices if v.quality == filter_.quality]
            
            if filter_.gender:
                voices = [v for v in voices if v.gender == filter_.gender]
            
            if filter_.query:
                q = filter_.query.lower()
                voices = [v for v in voices if q in v.name.lower() or q in v.tags]
            
            if filter_.show_local_only:
                voices = [v for v in voices if v.is_local]

        # Apply sorting
        sort_key = {
            "popularity": lambda v: v.popularity + (self._ratings.get(v.id, 0) / 5 * 0.2),
            "rating": lambda v: self._ratings.get(v.id, 0) / 5,
            "name": lambda v: v.name.lower(),
            "downloads": lambda v: v.download_size_mb,
        }
        if filter_:
            key_fn = sort_key.get(filter_.sort, sort_key["popularity"])
            reverse = filter_.sort in ("popularity", "rating", "downloads")
            voices.sort(key=key_fn, reverse=reverse)
        else:
            # Default sort by popularity
            key_fn = sort_key["popularity"]
            voices.sort(key=key_fn, reverse=True)

        return voices

    def favorite_voice(self, voice_id: str) -> None:
        """Add voice to favorites."""
        def add(favorites: list[str], ratings: dict[str, float]) -> None:
            if voice_id not in favorites:
                favorites.append(voice_id)
        self._save_cache(add)

    def unfavorite_voice(self, voice_id: str) -> None:
        """Remove voice from favorites."""
        def remove(favorites: list[str], ratings: dict[str, float]) -> None:
            if voice_id in favorites:
                favorites.remove(voice_id)
        self._save_cache(remove)

    def is_favorite(self, voice_id: str) -> bool:
        return voice_id in self._favorites

    def set_rating(self, voice_id: str, rating: float) -> None:
        """Set user rating 1-5 for a voice."""
        score = max(1.0, min(5.0, rating))
        self._save_cache(lambda favorites, ratings: ratings.update({voice_id: score}))

    def get_rating(self, voice_id: str) -> float:
        return self._ratings.get(voice_id, 0.0)

    def get_favorites(self) -> list[Voice]:
        """Get favorite voices."""
        all_voices = self.get_all_voices()
        return [v for v in all_voices if v.id in self._favorites]

    def get_voices_by_language(self, language: str) -> list[Voice]:
        """Get all voices for a specific language."""
        lang = language.lower()
        return [v for v in self.get_all_voices() if v.language == lang]

    def get_voices_by_source(self, source: VoiceSource) -> list[Voice]:
        """Get all voices from a specific source."""
        return [v for v in self.get_all_voices() if v.source == source]

    def get_voice_by_id(self, voice_id: str) -> Voice | None:
        """Get a single voice by ID."""
        for v in self.get_all_voices():
            if v.id == voice_id:
                return v
        return None

    @property
    def languages(self) -> list[str]:
        """Get unique languages from all voices."""
        langs = {}
        for v in self.get_all_voices():
            langs[v.language] = v.language_name
        return sorted(langs.keys())

    @property
    def language_names(self) -> dict[str, str]:
        """Map of language_code -> display name."""
        return {v.language: v.language_name for v in self.get_all_voices()}

    @property
    def profanity_filter(self) -> bool:
        return self._profanity_filter

    @profanity_filter.setter
    def profanity_filter(self, value: bool) -> None:
        self._profanity_filter = value

    @property
    def banned_words(self) -> list[str]:
        return self._banned_words

    @banned_words.setter
    def banned_words(self, words: list[str]) -> None:
        self._banned_words = words
        self._save_cache()

    def check_profanity(self, text: str) -> bool:
        """Check if text contains profanity or banned words."""
        if not self._profanity_filter:
            return False
        text_lower = text.lower()
        return any(word.lower() in text_lower for word in self._banned_words)

    def check_banned_words(self, text: str) -> list[str]:
        """Return list of banned words found in text."""
        if not self._profanity_filter:
            return []
        found = []
        text_lower = text.lower()
        for word in self._banned_words:
            if word.lower() in text_lower:
                found.append(word)
        return found


def is_within_cache(cache_dir: Path | str, path: Path | str) -> bool:
    """Low-priority guard: a resolved voice path must stay inside the cache."""
    try:
        Path(path).resolve().relative_to(Path(cache_dir).resolve())
        return True
    except ValueError:
        return False
