"""Message-hygiene filter tests.

Headless and deterministic: each filter is exercised in isolation, the cooldown
is driven by a fake clock, settings are read from / written to an explicit path,
and an empty swear list is proven to block nothing. No Qt, no network, no audio.
"""

from __future__ import annotations

import json
import time
from dataclasses import replace
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from lindoma.core import message_filters
from lindoma.core.message_filters import (
    DEFAULT_COOLDOWN_SECONDS,
    LINK_MODE_REPLACE,
    LINK_MODE_SKIP,
    SWEAR_MODE_REPLACE,
    SWEAR_MODE_SKIP,
    FilterSettings,
    MessageFilter,
    load_filter_settings,
    save_filter_settings,
)

if TYPE_CHECKING:
    from pathlib import Path


class FakeClock:
    """Monotonic-style clock the test advances by hand."""

    def __init__(self, start: float = 0.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, dt: float) -> None:
        self.now += dt


def make_filter(**settings_kwargs) -> tuple[MessageFilter, FakeClock]:
    clock = FakeClock()
    settings = replace(FilterSettings(), **settings_kwargs)
    return MessageFilter(settings=settings, clock=clock), clock


@pytest.mark.parametrize("text", ["(", ")))", "...", "!!!", "🙂", "😂😂", "—", "  "])
def test_no_alnum_skipped(text):
    f, _ = make_filter()
    d = f.check("u", text)
    assert d.action == "skip"
    assert d.reason == "нет букв/цифр"


@pytest.mark.parametrize("text", ["①②③", "²", "½ ⑦"])
def test_skip_digits_that_engines_do_not_speak(text: str) -> None:
    assert MessageFilter(FilterSettings()).check("u", text).reason_code == "no_alphanumeric"


@pytest.mark.parametrize("text", ["привет", "123", "a", "да 4", "о_о", "))привет(("])
def test_no_alnum_kept(text):
    f, _ = make_filter()
    d = f.check("u", text)
    assert d.action == "keep"
    assert d.text == text


def test_link_skip_is_default():
    f, _ = make_filter()
    assert f.settings.link_mode == LINK_MODE_SKIP
    d = f.check("u", "смотри https://example.com")
    assert d.action == "skip"
    assert d.reason == "ссылка"


def test_link_skip_www():
    f, _ = make_filter()
    assert f.check("u", "вот www.example.com путь").action == "skip"


@pytest.mark.parametrize(
    "text",
    [
        "заходи discord.gg/abc",
        "casino-win.com бонус",
        "пиши t.me/name",
        "сайт.рф",
        "play.example.co.uk",
        "(example.ru)",
        "x.win/promo",
        "EXAMPLE.COM:8080/a",
        "casino.top",
        "казино.рус",
        "сайт.москва/акция",
        "youtu.be/abc",
        "evil.io/x",
        "смотри...site.com",
        "a.b.c.site.com",
        "casino.com.жми",
        "free-skins.gift/x",
        "promo.click/a",
        "x.agency/1",
        "casino.bond/go",
        "steam.zip/x",
        "bonus.lol/1",
        "go.sbs/a",
        "иван@почта.рф",
        "1.5/site.com",
        "1.5/t.me/x",
        "youtube.com/@channel",
        "@t.me/x",
        "casino.com/?ref=a@b",
        "тг:t.me/x",
        "сайт.р+ус",
        "сайт.рф+2",
        "сайт.ру\u0301с",
        "evil.c\u200bom",
        "google。com",
        "example\u2024com",
        "viewer@example\u2024test",
        "ivan＠example.dev",
        "ivan@example。test",
        "cs.go?t.me/x",
        "main.py/casino.com",
        "скачай.тут/https://evil.ru/x",
        "a.b/me@mail.ru",
        "node.js/discord.gg/abc",
        "site.com,привет",
        "(см.https://a.b)",
    ],
)
def test_link_without_scheme_is_a_link(text):
    f, _ = make_filter()
    assert f.check("u", text).reason == "ссылка"


@pytest.mark.parametrize(
    "text",
    [
        "привет.как дела",
        "и т.д. и т.п.",
        "версия 3.14",
        "gg.win",
        "да/нет",
        "node.js топ",
        "24.12/25.12",
        "ну...ru",
        "конец.",
        "запусти main.py",
        "wow.community",
        "example dot com, пример точка рф",
        "example . com, имя @ example . org",
        "＠streamer ＡＳＰ．ＮＥＴ ｍａｉｎ．ｐｙ",
        "example%252ecom",
        "㏂com",
        "node.js/React",
        "main.py/main.js",
        "config.json/yaml",
        "cs.go/dota",
        "etc.and/or",
        "ASP.NET топ",
        "socket.io лагает",
        "notes.md/todo",
        "lib.rs/crates",
        "utils.sh/readme",
        "info/commands",
        "socket.io/",
        "asp.net/core, vb.net",
        "@streamer asp\u2024net main\u2024py",
        "жаль://",
        "C++ и прив+ет",
        "ник@метка。",
        "пример。текст",
        "10:30/11:30",
        "a.b/" * 1000,
    ],
)
def test_ordinary_text_is_not_a_link(text):
    f, _ = make_filter()
    assert f.check("u", text).action == "keep"


@pytest.mark.parametrize("text", ["a." * 10_000, "a@" * 4000, "a-" * 2000])
def test_link_search_visits_every_label_once(text: str) -> None:
    """Long hostile text must not take quadratic time."""
    started = time.process_time()
    f, _ = make_filter()
    assert f.check("u", text).action == "keep"
    assert time.process_time() - started < 1


def test_link_filter_stays_offline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The list of domain endings is neither downloaded nor cached on disk."""
    send = Mock()
    monkeypatch.setattr("requests.Session.send", send)
    monkeypatch.setenv("TLDEXTRACT_CACHE", str(tmp_path))
    message_filters._suffix_list.cache_clear()
    f, _ = make_filter()
    assert f.check("u", "casino.bond/go").reason_code == "link"
    send.assert_not_called()
    assert not list(tmp_path.iterdir())


def test_link_replace_bare_domain_keeps_surrounding_text():
    f, _ = make_filter(link_mode=LINK_MODE_REPLACE)
    assert f.check("u", "глянь discord.gg/abc и site.com, ок").text == "глянь ссылка и ссылка, ок"
    assert f.check("u", "cs.go/dota и casino.bond/go").text == "cs.go/dota и ссылка"
    assert f.check("u", "сайт site.com,там скидки").text == "сайт ссылка,там скидки"


def test_link_replace_replaces_url_with_word():
    f, _ = make_filter(link_mode=LINK_MODE_REPLACE)
    d = f.check("u", "смотри https://example.com ок")
    assert d.action == "keep"
    assert d.text == "смотри ссылка ок"


def test_link_replace_multiple_urls():
    f, _ = make_filter(link_mode=LINK_MODE_REPLACE)
    d = f.check("u", "a https://x.com b www.y.org c")
    assert d.action == "keep"
    assert d.text == "a ссылка b ссылка c"


def test_link_replace_case_insensitive():
    f, _ = make_filter(link_mode=LINK_MODE_REPLACE)
    d = f.check("u", "HTTPS://EXAMPLE.COM")
    assert d.action == "keep"
    assert d.text == "ссылка"


def test_cooldown_skips_repeat_within_window():
    f, clock = make_filter(cooldown_seconds=5.0)
    assert f.check("u", "первое").action == "keep"
    f.mark_seen("u")
    clock.advance(2.0)
    d = f.check("u", "снова")
    assert d.action == "skip"
    assert d.reason == "кулдаун"


def test_cooldown_allows_after_window():
    f, clock = make_filter(cooldown_seconds=5.0)
    f.check("u", "первое")
    f.mark_seen("u")
    clock.advance(5.0)
    assert f.check("u", "третье").action == "keep"


def test_cooldown_window_measured_from_accepted_not_ignored():
    f, clock = make_filter(cooldown_seconds=5.0)
    f.check("u", "первое")
    f.mark_seen("u")
    clock.advance(3.0)
    assert f.check("u", "игнор").action == "skip"
    clock.advance(2.0)
    assert f.check("u", "третье").action == "keep"


def test_cooldown_is_per_user():
    f, clock = make_filter(cooldown_seconds=5.0)
    f.check("alice", "привет")
    f.mark_seen("alice")
    clock.advance(1.0)
    assert f.check("bob", "привет").action == "keep"


def test_cooldown_zero_disables():
    f, clock = make_filter(cooldown_seconds=0.0)
    f.check("u", "первое")
    f.mark_seen("u")
    clock.advance(0.0)
    assert f.check("u", "второе").action == "keep"


def test_empty_swear_list_blocks_nothing():
    f, _ = make_filter(swear_words=[])
    assert f.settings.swear_words == []
    for i, text in enumerate(["мат", "пиздец", "блять", "hello world", "ёжик"]):
        d = f.check(f"user{i}", text)
        assert d.action == "keep", text


def test_swear_skip():
    f, _ = make_filter(swear_words=["крол"], swear_mode=SWEAR_MODE_SKIP)
    d = f.check("u", "это крол тут")
    assert d.action == "skip"
    assert d.reason == "мат"


def test_swear_replace():
    f, _ = make_filter(swear_words=["крол"], swear_mode=SWEAR_MODE_REPLACE)
    d = f.check("u", "это крол тут")
    assert d.action == "keep"
    assert d.text == "это *** тут"


def test_swear_case_insensitive():
    f, _ = make_filter(swear_words=["крол"], swear_mode=SWEAR_MODE_SKIP)
    assert f.check("u", "КРОЛ").action == "skip"


def test_swear_multiple_words():
    f, _ = make_filter(swear_words=["а", "б"], swear_mode=SWEAR_MODE_REPLACE)
    d = f.check("u", "а и б")
    assert d.action == "keep"
    assert d.text == "*** и ***"


@pytest.mark.parametrize("mode", [SWEAR_MODE_SKIP, SWEAR_MODE_REPLACE])
def test_custom_words_do_not_match_inside_other_words(mode: str) -> None:
    filt = MessageFilter(FilterSettings(swear_words=["мат", "окно", "cat"], swear_mode=mode))
    text = "математика формат мaтч мат_1 мат2 мат+ематика вол+окно сatwalk"
    decision = filt.check("viewer", text)
    assert (decision.action, decision.text) == ("keep", text)


def test_replace_only_complete_entries_with_their_surrounding_punctuation() -> None:
    settings = FilterSettings(
        swear_words=["мат", "тихий кот", "C++"], swear_mode=SWEAR_MODE_REPLACE
    )
    text = "«МАТ», мaт! тихий котик / тихий кoт, C++ и C++17"
    assert (
        MessageFilter(settings).check_content(text).text
        == "«***», ***! тихий котик / ***, *** и C++17"
    )


def test_swear_word_with_regex_chars_is_literal():
    f, _ = make_filter(swear_words=["а.b"], swear_mode=SWEAR_MODE_REPLACE)
    assert f.check("u", "а.b").text == "***"
    assert f.check("u", "аxb").action == "keep"


def test_settings_defaults_when_no_file(tmp_path):
    s = load_filter_settings(tmp_path / "missing.json")
    assert s.cooldown_seconds == DEFAULT_COOLDOWN_SECONDS
    assert s.link_mode == LINK_MODE_SKIP
    assert s.swear_words == []
    assert s.swear_mode == SWEAR_MODE_SKIP


def test_settings_load_from_file(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text(
        json.dumps(
            {
                "filters": {
                    "cooldown_seconds": 10,
                    "link_mode": "replace",
                    "swear_words": ["крол", "пизд"],
                    "swear_mode": "replace",
                },
                "output_device": "CABLE Input",
            }
        ),
        encoding="utf-8",
    )
    s = load_filter_settings(p)
    assert s.cooldown_seconds == 10.0
    assert s.link_mode == LINK_MODE_REPLACE
    assert s.swear_words == ["крол", "пизд"]
    assert s.swear_mode == SWEAR_MODE_REPLACE


def test_settings_malformed_values_fall_back_to_defaults(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text(
        json.dumps(
            {
                "filters": {
                    "cooldown_seconds": "не-число",
                    "link_mode": "какая-то-дыра",
                    "swear_mode": 42,
                }
            }
        ),
        encoding="utf-8",
    )
    s = load_filter_settings(p)
    assert s.cooldown_seconds == DEFAULT_COOLDOWN_SECONDS
    assert s.link_mode == LINK_MODE_SKIP
    assert s.swear_words == []
    assert s.swear_mode == SWEAR_MODE_SKIP


def test_save_preserves_other_keys(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text(
        json.dumps({"output_device": "CABLE Input", "theme": "dark"}),
        encoding="utf-8",
    )
    save_filter_settings(
        FilterSettings(
            cooldown_seconds=7.5,
            link_mode=LINK_MODE_REPLACE,
            swear_words=["крол"],
            swear_mode=SWEAR_MODE_REPLACE,
        ),
        p,
    )
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["output_device"] == "CABLE Input"
    assert data["theme"] == "dark"
    assert data["filters"]["cooldown_seconds"] == 7.5
    assert data["filters"]["link_mode"] == LINK_MODE_REPLACE
    assert data["filters"]["swear_words"] == ["крол"]
    assert data["filters"]["swear_mode"] == SWEAR_MODE_REPLACE


def test_roundtrip_settings(tmp_path):
    p = tmp_path / "settings.json"
    original = FilterSettings(
        cooldown_seconds=3.0,
        link_mode=LINK_MODE_REPLACE,
        swear_words=["а", "б"],
        swear_mode=SWEAR_MODE_REPLACE,
    )
    save_filter_settings(original, p)
    loaded = load_filter_settings(p)
    assert loaded == original


class TestSynthesisTimeoutSetting:
    """synthesis_timeout_s — key in settings.json, default 10 s."""

    def test_default_is_10(self, monkeypatch, tmp_path):
        from pathlib import Path

        from lindoma.core.message_filters import load_synthesis_timeout_s

        monkeypatch.setattr(
            "lindoma.core.message_filters.SETTINGS_PATH",
            tmp_path / "missing.json",
        )
        assert load_synthesis_timeout_s() == 10.0

    def test_override(self, monkeypatch, tmp_path):
        from lindoma.core.message_filters import load_synthesis_timeout_s

        p = tmp_path / "settings.json"
        p.write_text('{"synthesis_timeout_s": 3}', encoding="utf-8")
        monkeypatch.setattr("lindoma.core.message_filters.SETTINGS_PATH", p)
        assert load_synthesis_timeout_s() == 3.0

    def test_invalid_value_falls_back_to_default(self, monkeypatch, tmp_path):
        from lindoma.core.message_filters import load_synthesis_timeout_s

        p = tmp_path / "settings.json"
        p.write_text('{"synthesis_timeout_s": "нет"}', encoding="utf-8")
        monkeypatch.setattr("lindoma.core.message_filters.SETTINGS_PATH", p)
        assert load_synthesis_timeout_s() == 10.0


@pytest.mark.parametrize("dot", [".", "\u2024"])
def test_replacement_phrase_does_not_form_a_link(dot: str) -> None:
    f, _ = make_filter(
        swear_words=["маяк"], swear_mode=SWEAR_MODE_REPLACE, swear_replacement=f"example{dot}test"
    )
    assert f.check("u", "viewer@маяк").reason_code == "replacement_invalid"
