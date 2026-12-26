import json
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase

from lindoma.voices.catalog_groups import _group_rows, _package_id


class CatalogGroups(TestCase):
    def test_release_index_has_single_card_per_pack(self):
        path = Path(__file__).resolve().parents[1] / "src/lindoma/voices/voice_index.json"
        rows = [
            SimpleNamespace(id=r["voice_id"], engine=r["engine"])
            for r in json.loads(path.read_text(encoding="utf-8"))
        ]
        groups = _group_rows(rows)
        packs = [(k, len(items)) for items in groups if (k := _package_id(items[0]))]
        self.assertEqual(len(packs), 4)
        counts = dict(packs)
        self.assertEqual(
            (counts["silero56"], counts["silero_cis"], counts["kokoro_ru_shared"]), (5, 29, 2)
        )
        self.assertGreater(counts["kokoro_stock"], 1)
        self.assertEqual(sum(map(len, groups)), len(rows))
        self.assertEqual([i.id for g in groups for i in g].count("kokoro_ru_dima"), 1)

    def test_custom_voices_ungrouped_and_filtered_subset(self):
        rows = [
            SimpleNamespace(id=v, engine=e)
            for v, e in (
                ("userkokoro-a", "kokoro"),
                ("silero_custom_b", "silero"),
                ("silero_ru_aidar", "silero"),
                ("silero_ru_xenia", "silero"),
            )
        ]
        self.assertEqual([len(g) for g in _group_rows(rows)], [1, 1, 2])
        self.assertEqual(len(_group_rows(rows[-1:])), 1)
        self.assertEqual(_package_id(rows[-1]), "silero56")
