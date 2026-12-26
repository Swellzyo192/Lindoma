import unittest

from lindoma.tts.silero_engine import CIS_VOICE_IDS
from lindoma.voices.curated_sources import BY_KEY, matches_origin
from lindoma.voices.index import filter_voices
from lindoma.voices.kokoro_ru_catalog import RU_NAMES


class CuratedSourcesTest(unittest.TestCase):
    def test_exact_builtin_membership(self):
        silero = BY_KEY["curated:silero"]
        kokoro = BY_KEY["curated:kokoro-ru"]
        self.assertEqual(len(silero.voice_ids), 5)
        self.assertEqual(kokoro.voice_ids, set(RU_NAMES))
        for source in (silero, kokoro):
            for voice in source.voice_ids:
                self.assertTrue(matches_origin(source.key, "builtin", voice))
                self.assertFalse(matches_origin(source.key, "local", voice))
        self.assertFalse(matches_origin(silero.key, "builtin", "silero_ru_unknown"))

    def test_cis_separate_pack_and_custom_filter_unaffected(self):
        self.assertFalse(matches_origin("curated:cis", "builtin", "silero_ru_aidar"))
        self.assertEqual(BY_KEY["curated:cis"].voice_ids, frozenset(CIS_VOICE_IDS))
        self.assertEqual(len(CIS_VOICE_IDS), 29)
        self.assertEqual(
            {v.voice_id for v in filter_voices(engine="silero") if v.license == "MIT"},
            set(CIS_VOICE_IDS),
        )
        for voice in BY_KEY["curated:cis"].voice_ids:
            self.assertTrue(voice.startswith("silero_cis_ru_"))
            self.assertTrue(matches_origin("curated:cis", "builtin", voice))
        self.assertTrue(matches_origin(None, "my-repo", "userpiper-p1"))
        self.assertTrue(matches_origin("my-repo", "my-repo", "userpiper-p1"))
        self.assertFalse(matches_origin("builtin", "my-repo", "userpiper-p1"))
