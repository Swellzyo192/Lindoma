import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lindoma.user_paths import UserDataPaths, silero_cache_for


class SharedSileroRoutingTests(unittest.TestCase):
    def test_shared_id_stable_but_other_data_does_not_move(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(Path, "home", return_value=Path(tmp) / "profile"),
        ):
            a, b = (
                UserDataPaths(Path(tmp) / name, portable=True) for name in ("releaseA", "releaseB")
            )
            for v in (
                None,
                "silero_ru_baya",
                "silero_ru_aidar",
                "silero_ru_eugene",
                "silero_ru_xenia",
                "silero_ru_kseniya",
            ):
                self.assertEqual(silero_cache_for(v, paths=a), silero_cache_for(v, paths=b))
                self.assertEqual(
                    silero_cache_for(v, paths=a), Path.home() / ".cache/lindoma/silero"
                )
            self.assertEqual(
                silero_cache_for("silero_cis_ru_aigul", paths=b), b.cache_dir / "silero"
            )
            self.assertNotEqual(a.settings_file, b.settings_file)
            self.assertNotEqual(a.piper_cache_dir, b.piper_cache_dir)
            self.assertNotEqual(a.kokoro_cache_dir, b.kokoro_cache_dir)
            self.assertEqual(list(Path(tmp).iterdir()), [])  # resolution is side-effect free

    def test_unknown_family_not_interpreted_as_path(self):
        with self.assertRaises(ValueError):
            silero_cache_for("../../another-model")

    def test_engine_uses_shared_and_profile_roots_without_loading_models(self):
        from lindoma.tts import silero_assets
        from lindoma.tts.silero_engine import SileroEngine

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(Path, "home", return_value=Path(tmp) / "profile"),
        ):
            a, b = (UserDataPaths(Path(tmp) / name, portable=True) for name in ("A", "B"))
            ea, eb = SileroEngine(user_paths=a), SileroEngine(user_paths=b)
            self.addCleanup(ea.close)
            self.addCleanup(eb.close)
            self.assertEqual(ea._cache_for(None), eb._cache_for("silero_ru_aidar"))
            self.assertEqual(
                silero_assets._profile_root(ea._cache_for(None), False),
                silero_assets._profile_root(eb._cache_for(None), False),
            )
            self.assertNotEqual(
                ea._cache_for("silero_cis_ru_aigul"), eb._cache_for("silero_cis_ru_aigul")
            )
            explicit = SileroEngine(Path(tmp) / "fixture")
            self.addCleanup(explicit.close)
            self.assertEqual(explicit._cache_for("silero_cis_ru_aigul"), Path(tmp) / "fixture")
            self.assertFalse(ea.is_ready())
            self.assertEqual(list(Path(tmp).iterdir()), [])
