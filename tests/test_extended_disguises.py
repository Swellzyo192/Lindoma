"""Synthetic markers only: extended literal masks and strict whole-script opt-ins."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest

from lindoma.core import filter_presets
from lindoma.core.message_filters import (
    FilteredSynthesis, FilterPolicyError, FilterSettings, MessageFilter, load_filter_settings, save_filter_settings,
)
from lindoma.core.runtime import SimpleModeController
from lindoma.core.settings_store import update_settings
from lindoma.tts.silero_engine import SileroEngine
from lindoma.ui.chat_filter_settings import ChatFilterSettingsPanel
from lindoma.ui.manual_chat import ManualChat


def policy(*terms: str, strict: bool = False, extended: bool = True, **options: object) -> FilterSettings:
    return FilterSettings(swear_words=list(terms), match_disguised_words=True,
                          match_extended_disguises=extended,
                          match_whole_script_disguises=strict, **options)


@pytest.mark.parametrize("latin,cyrillic", tuple(zip("abcehkmoptxy", "авсенкмортху", strict=True)))
def test_bidirectional_lookalike_v1_pairs(latin: str, cyrillic: str) -> None:
    en, ru = "ace" + latin, "асе" + cyrillic
    for rule, mixed, alternate in ((en, "ace" + cyrillic, ru), (ru, "асе" + latin, en)):
        checker = MessageFilter(policy(rule))
        assert checker.check_content(mixed).reason_code == "blocked_word"
        assert checker.check_content(mixed.upper()).reason_code == "blocked_word"
        assert checker.check_content(alternate).action == "keep"
        strict = MessageFilter(policy(rule, strict=True, extended=False))
        assert strict.check_content(alternate.upper()).reason_code == "blocked_word"


@pytest.mark.parametrize("rule,marker", [
    ("тест", "tect"), ("COPE", "\u0421\u041e\u0420\u0415"),
    ("тест", "t e c t"), ("COPE", "С.О.Р.Е"),
])
def test_whole_script_requires_explicit_strict(rule: str, marker: str) -> None:
    assert MessageFilter(policy(rule)).check_content(marker).action == "keep"
    assert MessageFilter(policy(rule, strict=True)).check_content(marker).reason_code == "blocked_word"


@pytest.mark.parametrize("term,marker", [
    ("маяк", "м а я к"), ("marker", "m\ta r k e r"),
    ("marker", "mar_ker"), ("marker", "mar-ker"), ("marker", "mar*ker"),
    ("marker", "m4rker"), ("test", "te$t"), ("маяк", "маааяк"),
    ("marker", "maaarker"), ("coffee", "cofffeee"), ("тест", "тeеест"),
    ("marker", "m-4-r-k-e-e-e-r"), ("маркер", "м-а-р-к-е-р"),
    ("маяк", "м а\u200b я\u0301 к"),
])
def test_extended_complete_source_span_skip_and_replace(term: str, marker: str) -> None:
    raw = f"до ({marker}), после!"
    rules = policy(term)
    assert MessageFilter(rules).check_content(raw).reason_code == "blocked_word"
    assert MessageFilter(replace(rules, swear_mode="replace", swear_replacement="скрыто")).check_content(raw).text == "до (скрыто), после!"
    assert MessageFilter(replace(rules, match_extended_disguises=False)).check_content(raw).action == "keep"


@pytest.mark.parametrize("term,raw", [
    ("marker", "m4rker_extra"), ("marker", "maarker"), ("coffee", "cofee"),
    ("marker", "mar ker"), ("marker", "mar.ker"), ("marker", "m a r k e r x"),
    ("маяк", "м.аяк"), ("тест", "tect"), ("marker", "120 FPS RTX4090 Alex_007"),
    ("marker", "ordinary mixed привет world"), ("marker", "İ x 120 😀"),
    ("bookkeeper", "bokeper"),
])
def test_benign_boundaries_and_no_broad_fuzzy_matching(term: str, raw: str) -> None:
    decision = MessageFilter(policy(term)).check_content(raw)
    assert decision.action == "keep" and decision.text == raw


@pytest.mark.parametrize("term,raw,replacement", [
    ("cat", "c a t", None),
    ("cat", "cat", "скрыто"),
    ("cat", "educate", "eduскрытоe"),
    ("маяк", "м а я к", "скрыто"),
    ("marker", "m a r k e r", "скрыто"),
    ("sandbox", "s a n d b o x", "скрыто"),
    ("marker", "m a r k e r x", None),
    ("marker", "я m a r k e r и", None),
    ("marker", "я, m a r k e r, и", "я, скрыто, и"),
    ("тест", "t e c t", "скрыто"),
])
def test_all_disguise_flags_keep_documented_boundaries(term: str, raw: str, replacement: str | None) -> None:
    settings = policy(term, strict=True)
    assert MessageFilter(settings).check_content(raw).action == ("keep" if replacement is None else "skip")
    checker = MessageFilter(replace(settings, swear_mode="replace", swear_replacement="скрыто"))
    decision = checker.check_content(raw)
    assert decision.action == "keep"
    assert decision.text == (raw if replacement is None else replacement)


@pytest.mark.parametrize("scope", ["twitch", "youtube", filter_presets.TEST_CHAT_SCOPE])
def test_final_frontend_output_checks_spaced_marker(scope: str) -> None:
    settings = policy("маяк", strict=True)

    def prepare(text: str, voice: str) -> str:
        return "м а я к" if text == "привет" else text

    with pytest.raises(FilteredSynthesis, match="blocked_word"):
        MessageFilter(settings).checked_silero_text("привет", "silero_ru_baya", platform=scope, prepare=prepare)
    checker = MessageFilter(replace(settings, swear_mode="replace", swear_replacement="скрыто"))
    assert checker.checked_silero_text("привет", "silero_ru_baya", platform=scope, prepare=prepare) == ("скрыто", True)


@pytest.mark.parametrize("rule,disguised,distinct", [
    ("café", "\u0441afé", "cafe"), ("mañana", "m\u0430ñana", "manana"),
    ("möbel", "\u041cöbel", "mobel"),
    ("français", "fr\u0430nçais", "francais"),
])
def test_latin_language_diacritics_are_distinct(rule: str, disguised: str, distinct: str) -> None:
    checker = MessageFilter(policy(rule))
    assert checker.check_content(disguised).reason_code == "blocked_word"
    assert checker.check_content(distinct).action == "keep"


def test_canonical_latin_acute_preserved_in_opt_in_mode() -> None:
    assert MessageFilter(policy("cafe")).check_content("cafe\u0301").action == "keep"
    assert MessageFilter(policy("cafe\u0301")).check_content("café").reason_code == "blocked_word"
    assert MessageFilter(policy("café")).check_content("\u0441afe\u0301").reason_code == "blocked_word"
    # Legacy policy remains unchanged rather than silently rewriting old profiles.
    assert MessageFilter(FilterSettings(swear_words=["cafe"])).check_content("cafe\u0301").action == "skip"


def test_strict_persistence_legacy_migration_and_invalid_flags(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text('{"filters":{"match_disguised_words":true}}', encoding="utf-8")
    old = load_filter_settings(path, strict=True)
    assert old.match_disguised_words and not old.match_extended_disguises and not old.match_whole_script_disguises
    settings = policy("тест", strict=True)
    save_filter_settings(settings, path)
    assert load_filter_settings(path, strict=True) == settings
    for key in ("match_extended_disguises", "match_whole_script_disguises"):
        for bad in ('{"filters":{"' + key + '":"true"}}', '{"filters":{"' + key + '":true}}'):
            path.write_text(bad, encoding="utf-8")
            before = path.read_bytes()
            with pytest.raises(FilterPolicyError):
                load_filter_settings(path, strict=True)
            assert MessageFilter(path=path).check_content("hello").reason_code == "invalid_policy"
            with pytest.raises(FilterPolicyError):
                save_filter_settings(settings, path)
            assert path.read_bytes() == before


def test_extension_replacement_cannot_recreate_selected_rule() -> None:
    for marker in ("m4rker", "m a r k e r", "maaarker"):
        settings = policy("marker", swear_mode="replace", swear_replacement=marker)
        assert MessageFilter(settings).check_content("marker").reason_code == "replacement_invalid"
    settings = policy("тест", strict=True, swear_mode="replace", swear_replacement="tect")
    assert MessageFilter(settings).check_content("тест").reason_code == "replacement_invalid"


def test_platform_scope_and_link_policy_reused() -> None:
    key = "twitch_insults"
    synthetic = replace(filter_presets._BY_ID[key], terms=("тест", "marker"))
    filter_presets._terms.cache_clear()
    try:
        with patch.dict(filter_presets._BY_ID, {key: synthetic}):
            checker = MessageFilter(policy(strict=True, preset_ids=[key], link_mode="replace"))
            assert checker.check_content("tect", platform="twitch").reason_code == "blocked_preset"
            assert checker.check_content("m4rker", platform=filter_presets.TEST_CHAT_SCOPE).reason_code == "blocked_preset"
            assert checker.check_content("tect", platform="youtube").action == "keep"
            assert checker.check_content("m4rker@example.com", platform="twitch").text == "ссылка"
    finally:
        filter_presets._terms.cache_clear()


@pytest.mark.parametrize("source", ["twitch", "youtube"])
@pytest.mark.parametrize("marker,strict", [("m4rker", False), ("m4rker", True), ("m a r k e r", True)])
def test_live_handler_filters_original_before_cutoff_and_accounts_once(source: str, marker: str, strict: bool) -> None:
    ctrl = SimpleModeController(platform=source, filter_settings=policy(
        "marker", strict=strict, stream_text_limit=12, cooldown_seconds=0))
    ctrl._log = Mock()
    queue = asyncio.Queue()
    handler = ctrl._make_handler(queue)
    handler(SimpleNamespace(user="fixture", message=f"безопасное начало {marker}"))
    assert queue.empty()
    assert ctrl.drop_counts["blocked_word"] == 1
    assert marker not in str(ctrl._log.mock_calls)
    ctrl = SimpleModeController(platform=source, filter_settings=policy(
        "marker", strict=strict, cooldown_seconds=300, swear_mode="replace", swear_replacement="скрыто"))
    ctrl._log = Mock()
    queue = asyncio.Queue()
    handler = ctrl._make_handler(queue)
    handler(SimpleNamespace(user="fixture", message=f"до {marker} после"))
    assert queue.get_nowait()[1] == "до скрыто после"
    handler(SimpleNamespace(user="fixture", message="привет"))
    assert queue.empty() and ctrl.drop_counts["cooldown"] == 1


@pytest.fixture
def chat_form(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    registry = Mock()
    chat = ManualChat(registry, settings_path=path)
    chat._receive_scan([SimpleNamespace(id="silero_ru_baya", name="Baya", language="ru",
                                        source="silero", is_local=True)], [])
    monkeypatch.setattr("lindoma.ui.manual_chat._metric", Mock())
    monkeypatch.setattr("lindoma.ui.manual_chat.process_audio", lambda audio, **_: audio)
    monkeypatch.setattr(chat.output, "play", Mock())
    yield chat, registry, path
    chat.stop()
    finish(chat)
    chat.close()


def finish(chat):
    for _ in range(300):
        if chat.job.cancel_event is None:
            return
        QTest.qWait(5)
    pytest.fail("Test speech did not finish")


def submit(chat, raw):
    chat.input.setText(raw)
    assert chat.send.isEnabled()
    QTest.mouseClick(chat.send, Qt.MouseButton.LeftButton)
    finish(chat)


def test_qt_switches_save_and_test_chat_mention_ru_en_exact_checks(chat_form):
    chat, registry, path = chat_form
    panel = ChatFilterSettingsPanel(settings_path=path)
    assert not panel.extended_disguises.isEnabled() and not panel.whole_script_disguises.isEnabled()
    panel.disguised_words.setChecked(True)
    panel.extended_disguises.setChecked(True)
    panel.whole_script_disguises.setChecked(True)
    panel.words.setPlainText("marker\nтест\nгейм")
    panel.save.click()
    settings = load_filter_settings(path, strict=True)
    assert settings.match_extended_disguises and settings.match_whole_script_disguises
    update_settings(path, lambda data: data.update({"test_mixed_ru_en": True}))
    for marker in ("m4rker", "tect", "@m4rker привет", "hello game", "m a r k e r", "t e c t"):
        submit(chat, marker)
        registry._get_engine.assert_not_called()
        assert chat.input.text() == marker and not chat.history.toPlainText()
    panel.swears.setCurrentIndex(panel.swears.findData("replace"))
    panel.replacement.setText("скрыто")
    panel.save.click()
    for marker in ("m4rker", "m a r k e r"):
        submit(chat, f"hello {marker}")
        assert registry._get_engine.return_value.speak.call_args.args[0] == "хэлоу скрыто"
        assert marker not in chat.history.toPlainText() and "скрыто" in chat.history.toPlainText()
    panel.disguised_words.setChecked(False)
    assert not panel.extended_disguises.isChecked() and not panel.whole_script_disguises.isChecked()
    panel.save.click()
    saved = load_filter_settings(path, strict=True)
    assert not saved.match_disguised_words and not saved.match_extended_disguises and not saved.match_whole_script_disguises
    panel.close()


def test_typographic_retry_rechecks_extended_masks(chat_form) -> None:
    chat, registry, path = chat_form
    registry._get_engine.return_value = Mock(spec=SileroEngine)
    save_filter_settings(policy("маяк"), path)
    submit(chat, "ма‐як")
    call = registry._get_engine.return_value.speak.call_args
    assert call.args[0] == "ма‐як" and not call.kwargs.get("allow_typographic_retry")


def test_bounded_1000_terms_and_raw_limit() -> None:
    words = ["marker"] + [f"term{chr(97+i//676)}{chr(97+(i//26)%26)}{chr(97+i%26)}" for i in range(999)]
    checker = MessageFilter(policy(*words, strict=True))
    raw = ("hello m.a.y.x m a y a 123 " * 200)[:4096]
    assert checker.check_content(raw).action == "keep"
    assert checker.check_content(raw + "x").reason_code == "input_too_long"
