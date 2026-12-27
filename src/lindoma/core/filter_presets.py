"""Small editor-selected Russian/English speech filters; not platform ban lists.

Offline, original entries. Neither Twitch nor YouTube supplies or endorses
these lists. Explicit forms are intentional: no stemming, regex input, remote
updates, user bans, platform moderation actions or changes to the source chat.
"""
from __future__ import annotations

import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import cast


@dataclass(frozen=True)
class FilterPreset:
    id: str
    platform: str
    label_ru: str
    label_en: str
    terms: tuple[str, ...]


_PROFANITY = (
    "блядь", "бляди", "блядство", "блять", "ёбаный", "ёбаная", "ёбаное",
    "ёбаные", "ебать", "ебануться", "ебанулся", "ебанулись", "ебучий",
    "ебучая", "заебал", "заебала", "заебали", "заебись", "наебать",
    "наебал", "наебали", "нахуя", "нахуй", "пизда", "пиздец", "пиздеть",
    "пиздёж", "пиздят", "хуй", "хуйня", "хуйню", "хуёвый", "хуёвая",
    "fuck", "fucks", "fucked", "fucker", "fuckers", "fucking", "motherfucker",
    "motherfuckers", "motherfucking", "bullshit", "shit", "shits", "shitty",
    "horseshit", "holy shit", "what the fuck",
)
_INSULTS = (
    "мудак", "мудаки", "мудаком", "мудила", "мразь", "мразина", "ублюдок",
    "ублюдки", "ублюдком", "уёбок", "уёбки", "долбоёб", "долбоёбы",
    "ты ничтожество", "ты позорище", "тупая мразь", "тупой мудак",
    "asshole", "assholes", "dickhead", "dickheads", "shithead", "shitheads",
    "dumbass", "dumbasses", "piece of shit", "you are worthless", "go fuck yourself",
)

TEST_CHAT_SCOPE = "test_chat"  # No source platform; combine only explicitly enabled presets.
PRESET_VERSION = 1
PRESETS = tuple(
    FilterPreset(f"{platform}_{kind}", platform, label_ru, label_en, terms)
    for platform in ("twitch", "youtube")
    for kind, label_ru, label_en, terms in (
        ("profanity", "Мат (RU/EN)", "Profanity (RU/EN)", _PROFANITY),
        ("insults", "Грубые оскорбления (RU/EN)", "Abusive insults (RU/EN)", _INSULTS),
    )
)
_BY_ID = {p.id:p for p in PRESETS}


def enabled_ids(raw: object) -> tuple[str, ...]:
    """Opaque exact IDs only. Malformed profile data must not enable anything."""
    if type(raw) not in (list, tuple):
        return ()
    known = {value for value in cast(Sequence[object], raw)[:32] if type(value) is str and value in _BY_ID}
    return tuple(p.id for p in PRESETS if p.id in known)


def _fold(word: str) -> str:
    # Normalize individual tokens and keep offsets in the original message.
    text = unicodedata.normalize("NFKC",word).casefold().replace("ё","е")
    return "".join(ch for idx,ch in enumerate(text)
                   if not (ch == "\u0301" and idx and text[idx-1] in "аеёиоуыэюя"))


def enabled_terms(ids: object, platform: str | None) -> tuple[str, ...]:
    """Use the same platform scope for exact and optional disguised matching."""
    return tuple(term for pid in enabled_ids(ids)
                 if platform == TEST_CHAT_SCOPE or _BY_ID[pid].platform == platform
                 for term in _BY_ID[pid].terms)


@lru_cache(maxsize=32)
def _terms(ids: tuple[str, ...], platform: str | None) -> tuple[tuple[int, set[tuple[str, ...]]], ...]:
    """Fixed word tuples keyed by length; match longest phrase first."""
    terms = {tuple(_fold(w) for w in term.split()) for term in enabled_terms(ids, platform)}
    return tuple((n,{t for t in terms if len(t)==n}) for n in sorted({len(t) for t in terms},reverse=True))


def _tokens(text: str) -> Iterator[tuple[int, int, str]]:
    start = None
    for pos,ch in enumerate(text):
        # Marks stay part of their word (e.g. decomposed ё). Identifiers such
        # as 'class_foo' stay intact, as do alphanumeric compound words.
        constituent = ch.isalnum() or ch=="_" or unicodedata.category(ch).startswith("M")
        if constituent and start is None:
            start = pos
        elif not constituent and start is not None:
            yield start,pos,_fold(text[start:pos])
            start = None
    if start is not None:
        yield start,len(text),_fold(text[start:])


def match_spans(text: str, ids: object, platform: str | None) -> Iterator[tuple[int, int]]:
    """Yield disjoint original-text spans; phrases may span whitespace, not punctuation."""
    if platform not in ("twitch", "youtube", TEST_CHAT_SCOPE):
        return
    groups = _terms(enabled_ids(ids),platform)
    if not groups:
        return
    tokens = list(_tokens(text))
    i = 0
    while i < len(tokens):
        for size,terms in groups:
            if i+size > len(tokens):
                continue
            group = tokens[i:i+size]
            if tuple(x[2] for x in group) not in terms:
                continue
            if any(not text[x[1]:y[0]].isspace() for x,y in zip(group,group[1:])):
                continue
            yield group[0][0],group[-1][1]
            i += size
            break
        else:
            i += 1
