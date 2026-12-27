"""Message length limits, counted in Unicode code points."""

DEFAULT_TEXT_LIMIT = 500
MAX_TEXT_LIMIT = 1000
# Bound the original input before scanning it against the word list.
MAX_RAW_CHAT = 4096


def is_text_limit(value: object) -> bool:
    return type(value) is int and 1 <= value <= MAX_TEXT_LIMIT


def text_limit(value: object) -> int:
    """Return a valid limit unchanged and the default for anything else."""
    return value if isinstance(value, int) and is_text_limit(value) else DEFAULT_TEXT_LIMIT
