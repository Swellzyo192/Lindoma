"""Static settings search is bounded, bilingual, deterministic and literal."""
from __future__ import annotations

from dataclasses import FrozenInstanceError
import unicodedata

import pytest

from lindoma.ui.settings_search_index import ENTRIES, MAX_QUERY, SearchEntry, search


def test_all_entries_have_unique_identity_and_actual_category_path():
    keys = [entry.key for entry in ENTRIES]
    targets = [entry.target for entry in ENTRIES]
    assert len(keys) == len(set(keys)) == len(targets) == len(set(targets))
    assert {entry.category for entry in ENTRIES} == {"general", "chat", "voice", "performance", "diagnostics"}
    for entry in ENTRIES:
        assert isinstance(entry, SearchEntry)
        assert entry.title_ru and entry.title_en and entry.card and entry.target and entry.terms
        assert " › " in entry.path_ru and " › " in entry.path_en
        assert all(isinstance(term, str) for term in entry.terms)
    with pytest.raises(FrozenInstanceError):
        ENTRIES[0].target = "changed"


@pytest.mark.parametrize("entry", ENTRIES, ids=lambda entry: entry.key)
def test_exact_bilingual_titles_rank_first(entry):
    for title in (entry.title_ru, entry.title_en):
        assert search(title)[0] == entry
        assert search(title.upper())[0] == entry
        assert search(unicodedata.normalize("NFD", title))[0] == entry


@pytest.mark.parametrize(("query", "key"), [
    ("тёмная", "theme"),
    ("темная", "theme"),
    ("palette", "accent"),
    ("локализация", "language"),
    ("no internet", "offline"),
    ("OAuth", "twitch-login"),
    ("ютуб", "youtube-setup"),
    ("stream message length", "live-length"),
    ("test chat char", "test-length"),
    ("cooldown", "cooldown"),
    ("TTL", "age"),
    ("email", "links"),
    ("почта", "links"),
    ("замена мата", "replacement"),
    ("confusables", "disguised"),
    ("запрещенные слова", "personal-words"),
    ("сохранить фильтры", "save-filters"),
    ("presets Twitch", "twitch-all"),
    ("chorus", "chorus"),
    ("проверить RUAccent", "stress-check"),
    ("омографы", "stress-mode"),
    ("сохранить словарь", "save-dictionary"),
    ("nickname address", "mention-mode"),
    ("сохранить обращения", "save-mentions"),
    ("Read author", "author-mode"),
    ("наушники", "audio"),
    ("volume", "audio"),
    ("RVC model", "rvc-model"),
    ("localhost", "rvc-host"),
    ("NVIDIA", "cuda-install"),
    ("CPU threads", "cpu-threads"),
    ("prefetch", "prefetch"),
    ("очередь", "queue-capacity"),
    ("support logs", "diagnostic-export"),
    ("copy build id", "copy-build-id"),
])
def test_synonyms_prefixes_and_mixed_query(query, key):
    assert key in {entry.key for entry in search(query)}
    assert search(query) == search(query)


def test_exact_title_beats_broad_terms_and_partial_tokens_work():
    assert search("Сохранить словарь")[0].key == "save-dictionary"
    assert search("save dictionary")[0].key == "save-dictionary"
    assert search("пров обор")[0].key == "hardware"
    assert search("CPU потоки")[0].key == "cpu-threads"
    assert search("очередь")[0].key == "queue-capacity"


@pytest.mark.parametrize("query", ["", " ", "\t", "😀", ".*", "[^]", "xyzzy no-such-control",
                                    "(((((((((((((", "account-private-987654321"])
def test_empty_unknown_and_punctuation_have_no_special_operator_semantics(query):
    assert search(query) == ()


def test_query_length_is_bounded_and_results_have_no_duplicate_targets():
    assert search("x" * (MAX_QUERY + 1)) == ()
    assert search("theme" + " " * MAX_QUERY) == ()
    assert search("theme" + " " * (MAX_QUERY - len("theme")))[0].key == "theme"
    for query in ("save", "сохранить", "RVC", "чат", "Silero"):
        entries = search(query)
        assert entries and len({entry.target for entry in entries}) == len(entries)
