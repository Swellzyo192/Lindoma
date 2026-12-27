"""Smoke-test bundled resources, the voice registry and local HTTP routes."""

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

import lindoma
from lindoma import user_paths
from lindoma.core.server import APIServer
from lindoma.voices import VoiceRegistry
from lindoma.voices.index import load_voice_index
from lindoma.tts.mixed_ru_en import ASSET, Lexicon, adapt


def main() -> None:
    package = Path(lindoma.__file__).resolve().parent
    assert package.is_relative_to(Path(sys.prefix).resolve()), package
    schema = package / "voices" / "voice_index_schema.json"
    assert isinstance(json.loads(schema.read_text(encoding="utf-8")), dict)
    user_paths.apply_user_paths(user_paths.UserDataPaths())
    index = load_voice_index()
    print("Bundled voice index entries:", len(index))
    assert len(index) >= 391
    silero_ids = {v.voice_id for v in index if v.engine == "silero"}
    expected_v56 = {
        "silero_ru_aidar",
        "silero_ru_baya",
        "silero_ru_kseniya",
        "silero_ru_xenia",
        "silero_ru_eugene",
    }
    cis_names = [
        "aigul", "albina", "alexandr", "alfia", "alfia2", "bogdan",
        "dmitriy", "eduard", "ekaterina", "gamat", "igor", "karina",
        "kejilgan", "kermen", "marat", "miyau", "nurgul", "oksana",
        "onaoy", "ramilia", "roman", "safarhuja", "saida", "sibday",
        "vika", "zara", "zhadyra", "zhazira", "zinaida",
    ]
    expected_cis = {f"silero_cis_ru_{n}" for n in cis_names}
    assert silero_ids == expected_v56 | expected_cis, sorted(
        silero_ids ^ (expected_v56 | expected_cis)
    )
    assert ASSET.is_relative_to(package)
    assert ASSET.with_name("CMUDICT-LICENSE.txt").is_file()
    assert adapt("hello", "silero_ru_baya", Lexicon(), enabled=True).text == "хэлоу"
    registry = VoiceRegistry(cache_dir=str(user_paths.current().registry_cache_dir))
    server = APIServer(registry=registry)
    with TestClient(
        server.app,
        base_url="http://127.0.0.1:8080",
        client=("127.0.0.1", 50000),
    ) as client:
        health = client.get("/api/health")
        panel = client.get("/mobile/panel")
        assert health.status_code == 200, health.text
        assert panel.status_code == 200, panel.text
        assert panel.headers["content-type"].startswith("text/html")
        assert len(panel.content) > 400


if __name__ == "__main__":
    main()
