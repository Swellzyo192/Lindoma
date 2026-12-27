"""Bounded plain-text preparation. Not a moderation or SSML parser."""
import re
import unicodedata as ud


class SileroInputError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


_URL = re.compile(r"(?i)(?:\b(?:https?|ftp)://|\bwww\.)[^\s<>]+")
_KEYCAP = re.compile("[0-9#*]\ufe0f?\u20e3")
_STYLE = str.maketrans({"“": '"', "”": '"', "«": '"', "»": '"',
                        "‘": "'", "’": "'", "…": "...", "‑": "-", "‐": "-"})


def _strip_model_markup(text: str) -> str:
    """Discard model control markers without merging two numeric operands."""
    chars: list[str] = []
    pos = 0
    while pos < len(text):
        if text[pos] not in "*^":
            chars.append(text[pos])
            pos += 1
            continue
        while pos < len(text) and text[pos] in "*^":
            pos += 1
        if chars and chars[-1].isdecimal() and pos < len(text) and text[pos].isdecimal():
            chars.append(", ")
    return "".join(chars)


def normalize_silero_text(text: object, *, max_length: int = 1000) -> str:
    """Prepare a text= argument only. Always recheck moderation after normalization."""
    if not isinstance(text, str):
        raise SileroInputError("input_type")
    if len(text) > min(4096, max_length):
        raise SileroInputError("input_length")
    text = _KEYCAP.sub(" ", _URL.sub(" ", ud.normalize("NFC", text)))
    chars: list[str] = []
    for c in text:
        category = ud.category(c)
        if category == "Cf":
            continue
        if (category.startswith("C") or category in {"So", "Sk"} and c not in "№°^"
                or '\ufe00' <= c <= '\ufe0f' or '\U000e0100' <= c <= '\U000e01ef'):
            chars.append(" ")
        else:
            chars.append(c)
    result = " ".join(ud.normalize("NFC", _strip_model_markup("".join(chars))).split())
    if len(result) > min(4096, max_length):
        raise SileroInputError("input_length")
    if not any(c.isalnum() for c in result):
        raise SileroInputError("no_speech")
    return result


def prepare_silero_speech(text: str, voice_id: str) -> str:
    """Final spoken form; the stream checks this exact text before synthesis."""
    from .silero_worker import CIS_SPEAKERS, SPEAKERS
    clean = normalize_silero_text(text)
    # Only the supported RU-only voices and Russian profiles of the CIS pack.
    # Do not impose Russian numerals on other languages or engines.
    classic = voice_id.startswith("silero_ru_") and voice_id.removeprefix("silero_ru_") in SPEAKERS
    cis_ru = voice_id.startswith("silero_cis_ru_") and voice_id.removeprefix("silero_cis_") in CIS_SPEAKERS
    if not (classic or cis_ru):
        return clean
    if any(c.isdecimal() for c in clean):
        from .ru_numbers import expand_ru_numbers
        try:
            clean = expand_ru_numbers(clean, max_length=1000)
        except ValueError:
            raise SileroInputError("expanded_length") from None
    # Do not impose v5.6's alphabet restriction on the multilingual CIS pack.
    if classic and not any(c == "ё" or "а" <= c <= "я" for c in clean.lower()):
        raise SileroInputError("unreadable")
    return clean


def silero_fallback_text(normalized: str, *, max_length: int = 1000) -> str | None:
    """Return one typographic alternative; never strip or transliterate words."""
    base = normalize_silero_text(normalized, max_length=max_length)
    candidate = base.translate(_STYLE)
    return candidate if candidate != base and len(candidate) <= min(4096, max_length) else None
