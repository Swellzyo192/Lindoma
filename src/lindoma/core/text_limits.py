"""Safe character budgets, measured in Unicode code points before synthesis."""
DEFAULT_TEXT_LIMIT = 500
MAX_TEXT_LIMIT = 1000
# Never retain or run regex filters on arbitrarily large SDK input.
MAX_RAW_CHAT = 4096


def text_limit(value: object) -> int:
    return value if type(value) is int and 1 <= value <= MAX_TEXT_LIMIT else DEFAULT_TEXT_LIMIT
