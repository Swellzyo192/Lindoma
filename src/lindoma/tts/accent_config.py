"""Profile-local, data-only Russian pronunciation settings.

No network or model imports during settings/catalog reads. Existing Kokoro-RU
profiles retain their original eSpeak frontend until the user chooses Auto.
"""
from __future__ import annotations

from typing import cast

import re
from collections.abc import Mapping
from pathlib import Path
from lindoma.core.settings_store import read_settings, update_settings
from lindoma.user_paths import current

MODES = ("auto", "silero_stress", "ruaccent", "dictionary", "manual", "espeak")
PROFILES = ("silero_cis", "kokoro_ru")
_ALLOWED = {
    "silero_cis": ("auto", "silero_stress", "ruaccent", "dictionary", "manual"),
    "kokoro_ru": ("auto", "ruaccent", "dictionary", "manual", "espeak"),
}
_DEFAULT = {"silero_cis": "auto", "kokoro_ru": "espeak"}
_AUTO = {"silero_cis": "silero_stress", "kokoro_ru": "ruaccent"}
_VOWELS = "аеёиоуыэюяАЕЁИОУЫЭЮЯ"
_WORD = re.compile(r"[А-Яа-яЁё]{1,64}\Z")
_MARKED = re.compile(r"[А-Яа-яЁё+]{1,65}\Z")
# Marked Russian words only. URLs, usernames and non-Cyrillic tokens are inert.
_TOKEN = re.compile(r"https?://[^\s]+|www\.[^\s]+|[@#][\w.+-]+|(?<![\w+])[А-Яа-яЁё+]+(?![\w+])", re.I)
_ACUTE = re.compile(r"([" + _VOWELS + r"])\u0301")
MAX_DICTIONARY_ENTRIES = 256


class AccentNotReadyError(RuntimeError):
    """Selected frontend is unavailable; never substitute a different one."""


def _snapshot(settings: object=None) -> Mapping[str, object]:
    if settings is None:
        return read_settings(current().settings_file)
    return cast(Mapping[str, object], settings) if isinstance(settings, Mapping) else {}


def allowed_modes(profile: str) -> tuple[str, ...]:
    if profile not in _ALLOWED:
        raise ValueError("Unknown pronunciation profile")
    return _ALLOWED[profile]


def get_mode(profile: str, settings: Mapping[str, object] | None=None) -> str:
    allowed = allowed_modes(profile)
    modes = _snapshot(settings).get("accent_modes")
    value = cast(Mapping[object, object], modes).get(profile) if isinstance(modes, Mapping) else None
    return value if isinstance(value, str) and value in allowed else _DEFAULT[profile]


def effective_mode(profile: str, settings: Mapping[str, object] | None=None) -> str:
    mode = get_mode(profile, settings)
    return _AUTO[profile] if mode == "auto" else mode


def set_mode(profile: str, mode: str, settings_path: Path | str | None=None) -> None:
    if mode not in allowed_modes(profile):
        raise ValueError("Unsupported accent mode")
    def mutate(data: dict[str, object]) -> None:
        modes = data.get("accent_modes")
        modes = dict(cast(Mapping[object, object], modes)) if isinstance(modes, Mapping) else {}
        modes[profile] = mode
        data["accent_modes"] = modes
    update_settings(Path(settings_path) if settings_path is not None else current().settings_file, mutate)


def normalize_marks(text: str) -> str:
    """Convert Unicode acute to the CIS prefix convention, preserve literal +."""
    return _ACUTE.sub(r"+\1", text)


def _identity(text: str) -> str:
    return text.casefold().replace("ё", "е").replace("+", "")


class DictionaryEntryError(ValueError):
    """Invalid entry; the argument is a fixed reason, never the supplied text."""


class DictionaryChangedError(ValueError):
    """The saved dictionary no longer matches the editor's snapshot."""


def validate_dictionary(mapping: object) -> dict[str, str]:
    if not isinstance(mapping, Mapping) or len(cast(Mapping[object, object], mapping)) > MAX_DICTIONARY_ENTRIES:
        raise ValueError("Dictionary must contain at most 256 word entries")
    result: dict[str, str] = {}
    for raw, value in cast(Mapping[object, object], mapping).items():
        if not isinstance(raw, str) or not isinstance(value, str):
            raise ValueError("Dictionary entries must be strings")
        key, value = raw.strip(), normalize_marks(value.strip())
        if not _WORD.fullmatch(key):
            raise DictionaryEntryError("word")
        if (not _MARKED.fullmatch(value) or value.count("+") != 1
                or not re.search(r"\+[" + _VOWELS + "]", value)):
            raise DictionaryEntryError("mark")
        if _identity(key) != _identity(value):
            raise DictionaryEntryError("mismatch")
        key = key.casefold()
        if key in result:
            raise ValueError("Duplicate dictionary entry")
        result[key] = value.casefold()
    return result


def get_dictionary(settings: Mapping[str, object] | None=None, *, strict: bool = False) -> dict[str, str]:
    if strict:
        source = read_settings(current().settings_file, strict=True) if settings is None else settings
        return validate_dictionary(source.get("accent_dictionary", {}))
    try:
        return validate_dictionary(_snapshot(settings).get("accent_dictionary", {}))
    except ValueError:
        return {}


def set_dictionary(mapping: object, settings_path: Path | str | None=None, *,
                   previous: Mapping[str, str] | None = None) -> None:
    validated = validate_dictionary(mapping)

    def mutate(data: dict[str, object]) -> None:
        if previous is not None:
            try:
                saved = get_dictionary(data, strict=True)
            except ValueError as exc:
                raise DictionaryChangedError from exc
            if previous != saved:
                raise DictionaryChangedError
        data["accent_dictionary"] = validated

    update_settings(Path(settings_path) if settings_path is not None else current().settings_file, mutate)


def _case_like(marked: str, original: str) -> str:
    chars = iter(original)
    return "".join("+" if ch == "+" else (ch.upper() if next(chars).isupper() else ch)
                   for ch in marked)


def apply_dictionary(text: str, dictionary: Mapping[str, str]) -> str:
    """User-specified explicit stress always wins; no arbitrary regex or code."""
    def substitute(match: re.Match[str]) -> str:
        word = match.group()
        if not _WORD.fullmatch(word):
            return word
        marked = dictionary.get(word.casefold())
        return _case_like(marked, word) if marked is not None else word
    return _TOKEN.sub(substitute, normalize_marks(text))


def preserve_explicit_marks(original: str, processed: str) -> str:
    """Restore marked word positions only with a one-to-one lexical match.

    Accentors may correct ё; do not silently accept rewording or token loss.
    """
    before = list(_TOKEN.finditer(original))
    after = list(_TOKEN.finditer(processed))
    if len(before) != len(after) or any(_identity(a.group()) != _identity(b.group())
                                       for a, b in zip(before, after)):
        raise AccentNotReadyError("Accent frontend changed the input tokens")
    replacements: list[tuple[int, int, str]] = []
    for a, b in zip(before, after):
        if "+" in a.group() or not _WORD.fullmatch(a.group()):
            replacements.append((b.start(), b.end(), a.group()))
    for start, end, value in reversed(replacements):
        processed = processed[:start] + value + processed[end:]
    return processed


def _ruaccent(text: str) -> str:
    from lindoma.tts import ruaccent_local
    if not ruaccent_local.is_ready():
        raise AccentNotReadyError("RUAccent is not installed. Install it in Settings or choose another accent mode.")
    try:
        return preserve_explicit_marks(text, ruaccent_local.accent(text))
    except (OSError, ValueError, RuntimeError):
        raise AccentNotReadyError("RUAccent could not process the phrase. Check the installed frontend.") from None


def prepare_cis(text: str, settings: Mapping[str, object] | None=None) -> tuple[str, str]:
    """Return bounded text and worker frontend selector for CIS only."""
    data = _snapshot(settings)
    mode = effective_mode("silero_cis", data)
    text = normalize_marks(text)
    if mode != "manual":
        text = apply_dictionary(text, get_dictionary(data))
    if mode == "silero_stress":
        return text, "auto"
    if mode == "ruaccent":
        text = _ruaccent(text)
    return text, "premarked"


def prepare_kokoro(text: str, settings: Mapping[str, object] | None=None) -> tuple[str, str]:
    """Return text plus selected frontend; adapter converts marks to phonemes."""
    data = _snapshot(settings)
    mode = effective_mode("kokoro_ru", data)
    if mode == "espeak":
        return text, mode
    text = normalize_marks(text)
    if mode != "manual":
        text = apply_dictionary(text, get_dictionary(data))
    if mode == "ruaccent":
        text = _ruaccent(text)
    return text, mode
