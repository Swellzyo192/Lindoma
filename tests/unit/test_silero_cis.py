"""Silero voices for the CIS languages: catalog, text, stress marks and routing."""

from __future__ import annotations

import io
import json
import types
import zipfile
from contextlib import nullcontext
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from lindoma.core.language import use_language
from lindoma.core.message_filters import FilterSettings, MessageFilter
from lindoma.core.runtime import SimpleModeController
from lindoma.core.speech_text import phrase_text
from lindoma.tts import silero_assets, silero_worker
from lindoma.tts.silero_cis import SILERO_CIS_VOICE_IDS, SILERO_CIS_VOICES, SileroCisEngine
from lindoma.tts.silero_engine import SileroEngine
from lindoma.tts.silero_worker import Accentor
from lindoma.ui.language_filter import LanguageFilter
from lindoma.ui.languages import NAMES
from lindoma.ui.voice_catalog import preview_text
from lindoma.ui.voice_packs import pack_for
from lindoma.voices.index import filter_voices

if TYPE_CHECKING:
    from fastapi.testclient import TestClient

KAZAKH = "silero_cis_kaz_zhadyra"
RUSSIAN = "silero_cis_ru_zhadyra"


def test_catalog_offers_every_voice_of_the_model() -> None:
    rows = filter_voices(engine="silero_cis")
    assert len(rows) == 60
    assert {row.voice_id for row in rows} == set(SILERO_CIS_VOICE_IDS)
    assert {row.voice_id: row.language for row in rows} == {
        voice.id: voice.language for voice in SILERO_CIS_VOICES
    }
    assert {row.license for row in rows} == {"MIT"}
    languages = {row.language for row in rows}
    assert len(languages) == 20
    assert languages <= NAMES.keys()
    pack = pack_for("silero_cis")
    assert pack is not None
    assert pack.sample_voice in SILERO_CIS_VOICE_IDS


def test_filter_names_every_language_in_english() -> None:
    use_language("en")
    widget = LanguageFilter()
    widget.set_options((row.voice_id, row.language) for row in filter_voices(engine="silero_cis"))
    expected = {"kbd": "Kabardian", "kjh": "Khakas", "udm": "Udmurt", "xal": "Kalmyk"}
    for code, name in expected.items():
        index = widget.findText(name)
        assert index > 0, f"{code}: expected {name}"
        widget.setCurrentIndex(index)
        assert widget.selected == {code}


def test_filter_names_cis_languages_in_russian() -> None:
    use_language("ru")
    widget = LanguageFilter()
    widget.set_options((row.voice_id, row.language) for row in filter_voices(engine="silero_cis"))
    expected = {
        "kbd": "Кабардино-черкесский",
        "kjh": "Хакасский",
        "udm": "Удмуртский",
        "xal": "Калмыцкий",
    }
    for code, name in expected.items():
        index = widget.findText(name)
        assert index > 0, f"{code}: expected {name}"
        widget.setCurrentIndex(index)
        assert widget.selected == {code}


def test_every_language_has_its_own_preview() -> None:
    texts = {voice.language: preview_text(voice.language) for voice in SILERO_CIS_VOICES}
    assert "Hello, this is a voice test" not in texts.values()


def _spoken(text: str, voice_id: str) -> str:
    return phrase_text(text, "silero_cis", voice_id, MessageFilter(FilterSettings()))


def test_numbers_become_words_in_russian_only() -> None:
    assert _spoken("Осталось 5 минут", RUSSIAN) == "Осталось пять минут"
    assert _spoken("Маған 5 теңге", KAZAKH) == "Маған 5 теңге"


def test_each_package_needs_its_own_model(tmp_path: Path) -> None:
    generation = tmp_path / ("runtime-" + "0" * 32)
    executable = silero_assets._exe(generation)
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"")
    (tmp_path / "active.txt").write_text(generation.name)
    for file in silero_assets.CIS.files:
        assert not SileroCisEngine(tmp_path).is_ready()
        with silero_assets.file_path(tmp_path, file).open("wb") as stream:
            stream.truncate(file.size)
    assert SileroCisEngine(tmp_path).is_ready()
    assert not SileroEngine(tmp_path).is_ready()


def test_package_joins_the_installed_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    generation = tmp_path / ("runtime-" + "0" * 32)
    generation.mkdir()
    lock = json.loads(
        Path(silero_assets.__file__)
        .with_name("assets")
        .joinpath("silero-runtime.json")
        .read_text("utf-8")
    )
    receipt = silero_assets._tree_hash(generation, lock, lambda: None)
    (generation / silero_assets._RECEIPT).write_text(receipt)
    (tmp_path / "active.txt").write_text(generation.name)
    downloads: list[str] = []

    def download(url: str, dest: Path, **_options: object) -> None:
        downloads.append(url)
        dest.write_bytes(b"content")

    monkeypatch.setattr(silero_assets, "_target_system", Mock(return_value="linux"))
    monkeypatch.setattr(silero_assets, "stream_artifact", download)
    monkeypatch.setattr(silero_assets, "_run", Mock())
    silero_assets.install(tmp_path, silero_assets.CIS, accept_license=True)
    assert downloads == [file.url for file in silero_assets.CIS.files]
    assert (tmp_path / "active.txt").read_text() == generation.name
    for file in silero_assets.CIS.files:
        assert silero_assets.file_path(tmp_path, file).read_bytes() == b"content"


def _fake_torch(loaded: list[bytes]) -> Mock:
    class Weight:
        data = 3.0

    network = types.SimpleNamespace(
        embedding=types.SimpleNamespace(weight=Weight()), scale=2.0, zero_point=1.0
    )

    class Model:
        accentor = types.SimpleNamespace(model=network)

        def __call__(self, text: str) -> str:
            return f"{network.embedding.weight.data}:{text}"

    def importer(data: io.BytesIO) -> types.SimpleNamespace:
        loaded.append(data.read())
        return types.SimpleNamespace(load_pickle=Mock(return_value=Model()))

    return Mock(package=Mock(PackageImporter=importer))


def test_stress_is_marked_in_slavic_languages_only() -> None:
    wheel = io.BytesIO()
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("silero_stress/data/accentor-ukr.pt", b"ukrainian")
    loaded: list[bytes] = []
    accentor = Accentor(_fake_torch(loaded), wheel)
    assert accentor.mark("Сәлем", "kaz_zhadyra") == "Сәлем"
    assert loaded == []
    assert accentor.mark("Привіт", "ukr_igor") == "4.0:Привіт"
    assert accentor.mark("Так", "ukr_roman") == "4.0:Так"
    assert loaded == [b"ukrainian"]


def test_session_routes_the_voice_to_its_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = SimpleModeController()
    monkeypatch.setattr(SileroCisEngine, "is_ready", Mock(return_value=True))
    offered = {voice.id: voice for voice in controller.list_voices()}
    assert offered[KAZAKH].engine == "silero_cis"
    assert offered[KAZAKH].label == "Zhadyra (Silero CIS, kk, локально)"
    assert controller._resolve_engine(KAZAKH) == "silero_cis"


def test_api_requires_the_matching_source(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(SileroCisEngine, "is_ready", Mock(return_value=False))
    payload = {"voice": KAZAKH, "text": "Сәлем"}
    for source, status in (("silero", 422), ("piper", 422), ("silero_cis", 409)):
        response = client.post("/instances/speak", json={**payload, "source": source})
        assert response.status_code == status


def test_loading_a_model_does_not_leave_one_thread() -> None:
    torch = Mock(inference_mode=nullcontext)

    def load_and_mark(text: str, _speaker: str) -> str:
        torch.set_num_threads(1)
        return text

    model = Mock(speakers=("ukr_igor",))
    model.apply_tts.side_effect = LookupError
    with pytest.raises(LookupError):
        silero_worker._synthesize(
            model,
            torch,
            {"text": "Привіт", "speaker": "ukr_igor", "speed": 1},
            Mock(mark=load_and_mark),
        )
    torch.set_num_threads.assert_called_with(silero_worker.THREADS)
