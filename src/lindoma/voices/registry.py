"""VoiceRegistry — unified search/filter across all TTS engine sources."""

from __future__ import annotations

from pathlib import Path
from typing import Optional, TYPE_CHECKING

from lindoma.user_paths import UserDataPaths
from lindoma.voices.model import Voice, VoiceFilter, VoiceSource, VoiceQuality, VoiceGender

if TYPE_CHECKING:
    from lindoma.tts.edge_engine import EdgeTTSEngine
    from lindoma.tts.piper_engine import PiperEngine
    from lindoma.tts.kokoro_engine import KokoroEngine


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

    def __init__(self, cache_dir: Path | str | None = None, user_paths=None):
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
        self._engines: dict[str, object] = {}

        # User preferences (persisted)
        self._favorites: list[str] = []  # voice_ids
        self._ratings: dict[str, float] = {}  # voice_id -> 1-5
        self._banned_words: list[str] = []
        self._profanity_filter: bool = True

        self._load_cache()

    def _default_cache(self) -> Path:
        return self._user_paths.registry_cache_dir

    def _get_engine(self, name: str) -> object:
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
            elif name == "kokoro":
                from lindoma.tts.kokoro_engine import KokoroEngine
                kokoro_dir = (
                    self._user_paths.kokoro_cache_dir if self._inject else self._cache_dir
                )
                self._engines["kokoro"] = KokoroEngine(kokoro_dir)
        return self._engines[name]

    def _load_cache(self):
        """Load user preferences from cache file."""
        if self._cache_file.exists():
            import json
            data = json.loads(self._cache_file.read_text())
            self._favorites = data.get("favorites", [])
            self._ratings = {k: float(v) for k, v in data.get("ratings", {}).items()}

    def _save_cache(self):
        """Save user preferences to cache file."""
        import json
        data = {
            "favorites": self._favorites,
            "ratings": {k: float(v) for k, v in self._ratings.items()},
        }
        self._cache_file.write_text(json.dumps(data, indent=2, ensure_ascii=False))

    @property
    def engines(self) -> dict[str, object]:
        return {
            "edge": self._get_engine("edge"),
            "piper": self._get_engine("piper"),
            "kokoro": self._get_engine("kokoro"),
        }

    @property
    def available_sources(self) -> list[VoiceSource]:
        """Which voice sources are available (experimental engines excluded)."""
        sources = []
        for name, engine in self.engines.items():
            if name in _EXPERIMENTAL_SOURCES:
                continue
            if engine.list_voices():
                sources.append(VoiceSource(name))
        return sources

    def get_all_voices(self) -> list[Voice]:
        """Get all voices from all non-experimental engines."""
        voices = []
        for name, engine in self.engines.items():
            if name in _EXPERIMENTAL_SOURCES:
                continue
            try:
                voices.extend(engine.list_voices())
            except Exception:
                pass
        return voices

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

    def favorite_voice(self, voice_id: str):
        """Add voice to favorites."""
        if voice_id not in self._favorites:
            self._favorites.append(voice_id)
            self._save_cache()

    def unfavorite_voice(self, voice_id: str):
        """Remove voice from favorites."""
        self._favorites = [v for v in self._favorites if v != voice_id]
        self._save_cache()

    def is_favorite(self, voice_id: str) -> bool:
        return voice_id in self._favorites

    def set_rating(self, voice_id: str, rating: float):
        """Set user rating 1-5 for a voice."""
        self._ratings[voice_id] = max(1.0, min(5.0, rating))
        self._save_cache()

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
    def profanity_filter(self, value: bool):
        self._profanity_filter = value

    @property
    def banned_words(self) -> list[str]:
        return self._banned_words

    @banned_words.setter
    def banned_words(self, words: list[str]):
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


def is_within_cache(cache_dir, path) -> bool:
    """Low-priority guard: a resolved voice path must stay inside the cache."""
    try:
        Path(path).resolve().relative_to(Path(cache_dir).resolve())
        return True
    except ValueError:
        return False
