from __future__ import annotations

import pytest

from lindoma.core import english_aliases, stress
from lindoma.core.message_filters import FilterSettings, MessageFilter
from lindoma.core.mixed_preview import prepare_preview
from lindoma.core.settings_store import update_settings
from lindoma.tts.mixed_ru_en import render
from lindoma.tts.silero_text import SileroInputError
from lindoma.user_paths import current

VOICE = "silero_ru_baya"


def _save(source: str) -> english_aliases.AliasBook:
    english_aliases.save_dictionary(
        english_aliases.parse_dictionary(source), previous=english_aliases.load_dictionary()
    )
    return english_aliases.load_aliases()


def test_exact_aliases_precedence_boundaries_and_longest() -> None:
    book = _save("good = гут\ngood game = гуд гейм\nGG = гэ гэ\nus = нас\nUS = юэс")
    assert render("GG good game, good!", book) == "гэ гэ гуд гейм, гут!"
    assert render("GOOD GAME", book) == "гуд гейм"
    assert render("us US Us", book) == f"нас юэс {render('Us')}"
    assert render("goodness", book) == render("goodness")
    assert render("good, game", book) == "гут, гейм"


@pytest.mark.parametrize(
    "row",
    [
        "missing separator",
        "rеd = ред",
        "viewer@example.org = алекс",
        "http://example.org = пример",
        "s.* = эс",
        "a" * 65 + " = а",
        "one two three four five six seven eight nine = тест",
        "a--b = аб",
        "good = game",
        "good = <speak>гуд</speak>",
        "good = +гуд",
        "good = г+у+д",
        "good = гуд\u200b",
        "good = гуд\tгейм",
        "good = " + "а" * 129,
        "good = гуд\ngood = гут",
    ],
)
def test_invalid_aliases_cannot_replace_saved_profile(row: str) -> None:
    _save("good = гут")
    path = current().settings_file
    original = path.read_bytes()
    with pytest.raises(english_aliases.AliasError):
        _save(row)
    assert path.read_bytes() == original


def test_row_limit_and_whitespace() -> None:
    rows = "\n".join(f"x{i} = икс" for i in range(english_aliases.MAX_ENTRIES))
    assert len(english_aliases.parse_dictionary(rows)) == english_aliases.MAX_ENTRIES
    with pytest.raises(english_aliases.AliasError, match="too_many"):
        english_aliases.parse_dictionary(rows + "\nlast = ласт")
    with pytest.raises(english_aliases.AliasError, match="too_long"):
        english_aliases.parse_dictionary(" " * (english_aliases.MAX_TEXT + 1))
    assert english_aliases.parse_dictionary("  good = г+уд  \n\n") == {"good": "г+уд"}


def test_atomic_reopen_and_conflicting_editor_keeps_stress_and_aliases() -> None:
    stress.save_dictionary({"замок": "з+амок"})
    _save("Alex = алекс")
    snapshot = english_aliases.load_dictionary()
    _save("Alex = элекс")
    path = current().settings_file
    original = path.read_bytes()
    with pytest.raises(english_aliases.AliasError, match="changed"):
        english_aliases.save_dictionary({"Alex": "ликс"}, previous=snapshot)
    assert path.read_bytes() == original
    assert stress.load_dictionary() == {"замок": "з+амок"}
    assert english_aliases.load_dictionary() == {"Alex": "элекс"}
    english_aliases.save_dictionary({}, previous=english_aliases.load_dictionary())
    assert not english_aliases.load_dictionary()
    assert render("Alex", english_aliases.load_aliases()) == render("Alex")


def test_unknown_names_and_numbers_are_bounded_and_not_dropped() -> None:
    assert render("NightFox") == "найт фокс"
    assert render("MoonRider") == "мун райдёр"
    assert render("AqzQzxFox") == "эй кью зэд кью зэд экс фокс"
    assert render("nightfox") == "эн ай джи эйч ти эф оу экс"
    assert render("unknownzzqx") == "неизвестное слово"
    assert render("русский 夜") == "русский неизвестное слово"
    policy = MessageFilter(FilterSettings())
    sample = prepare_preview("NightFox_007", "silero", VOICE, policy, mixed=True)
    assert "найт фокс" in sample.spoken
    assert sample.spoken.endswith("ноль ноль семь")


def test_corrupt_saved_aliases_fail_closed_only_in_optional_preview() -> None:
    update_settings(
        current().settings_file,
        lambda data: data.update(english_pronunciation_aliases_v1={"good": "@bad"}),
    )
    policy = MessageFilter(FilterSettings())
    with pytest.raises(SileroInputError, match="english_aliases_invalid"):
        prepare_preview("hello", "silero", VOICE, policy, mixed=True)
    assert (
        prepare_preview("привет hello", "silero", VOICE, policy, mixed=False).spoken
        == "привет hello"
    )
    assert prepare_preview("hello", "piper", "ru_irina", policy, mixed=True).spoken == "hello"


def test_before_after_filter_and_bounded_alias_expansion() -> None:
    _save("good game = добрый матч\nsmall = " + "а" * 128)
    for word in ("good", "матч"):
        policy = MessageFilter(FilterSettings(swear_words=[word]))
        with pytest.raises(SileroInputError, match="blocked_word"):
            prepare_preview("good game", "silero", VOICE, policy, mixed=True)
    with pytest.raises(SileroInputError, match="expanded_length"):
        prepare_preview("small " * 9, "silero", VOICE, MessageFilter(FilterSettings()), mixed=True)


def test_alias_words_do_not_reinterpret_links_or_email() -> None:
    _save("example = пример\nAlex = алекс")
    text = "@Alex hello viewer@example.test https://example.org"
    policy = MessageFilter(FilterSettings(link_mode="replace"), platform="twitch")
    result = prepare_preview(text, "silero", VOICE, policy, mixed=True)
    assert result.spoken == "Для алекс: хэлоу ссылка ссылка"
    assert "viewer" not in result.display
    assert "example" not in result.display


def test_alias_replacement_is_reprepared_and_moderated() -> None:
    _save("game = матч\nhello = хэлоу")
    settings = FilterSettings(swear_words=["матч"], swear_mode="replace", swear_replacement="hello")
    result = prepare_preview("game", "silero", VOICE, MessageFilter(settings), mixed=True)
    assert result.spoken == "хэлоу"
    settings.swear_words.append("хэлоу")
    with pytest.raises(SileroInputError, match="replacement_invalid"):
        prepare_preview("game", "silero", VOICE, MessageFilter(settings), mixed=True)


def test_retry_keeps_alias_snapshot_when_user_saves_new_dictionary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from lindoma.core import mixed_preview

    _save("game = матч\nhello = хэлоу")
    calls: list[english_aliases.AliasBook | None] = []

    def render_and_edit(text: str, aliases: english_aliases.AliasBook | None = None) -> str:
        result = render(text, aliases)
        if not calls:
            _save("game = матч\nhello = новый")
        calls.append(aliases)
        return result

    monkeypatch.setattr(mixed_preview, "render", render_and_edit)
    policy = MessageFilter(
        FilterSettings(swear_words=["матч"], swear_mode="replace", swear_replacement="hello")
    )
    assert prepare_preview("game", "silero", VOICE, policy, mixed=True).spoken == "хэлоу"
    assert len(calls) == 2
    assert calls[0] is calls[1]
    assert english_aliases.load_dictionary()["hello"] == "новый"


def test_mixed_preview_retries_with_the_explicit_shared_word() -> None:
    _save("game = маркер")
    stress.save_dictionary(stress.parse_dictionary("hello = приветствие"))
    settings = FilterSettings(
        swear_words=["маркер"], swear_mode="replace", swear_replacement="hello"
    )
    result = prepare_preview("game", "silero", VOICE, MessageFilter(settings), mixed=True)
    assert result.spoken == "приветствие"
