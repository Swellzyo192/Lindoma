import importlib.util
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from lindoma.core.diagnostics import _safe_event
from lindoma.core.install_failure import failure_code


class FailureUi(TestCase):
    def test_numeric_codes_and_stage_only_exported(self):
        value = _safe_event(
            dict(
                event="catalog_install_finished",
                error_code="tls_certificate",
                stage="model",
                outcome="error",
                url="https://private",
                file="private.pt",
                traceback="secret",
            )
        )
        self.assertEqual(
            value,
            {
                "event": "catalog_install_finished",
                "error_code": "tls_certificate",
                "stage": "model",
                "outcome": "error",
            },
        )
        self.assertNotIn(
            "error_code", _safe_event(dict(event="catalog_install_finished", error_code="secret"))
        )
        self.assertEqual(failure_code(OSError("secret")), "unexpected")
        self.assertEqual(failure_code(InterruptedError()), "cancelled")
        err = RuntimeError("secret")
        err.code = "http_503"
        self.assertEqual(failure_code(err), "http_503")

    def test_formatter_does_not_echo_arbitrary_text(self):
        path = Path(__file__).resolve().parents[1] / "src/lindoma/ui/catalog_errors.py"
        fake = types.ModuleType("lindoma.ui.i18n")
        fake.tr = lambda ru, en: en
        spec = importlib.util.spec_from_file_location("catalog_errors_test", path)
        mod = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"lindoma.ui.i18n": fake}):
            spec.loader.exec_module(mod)
        msg = mod.install_failure_text("dns", "wheel", "files.pythonhosted.org")
        self.assertIn("Runtime dependencies", msg)
        self.assertIn("DNS", msg)
        self.assertIn("files.pythonhosted.org", msg)
        self.assertNotIn("secret", mod.install_failure_text("secret", "secret", "https://secret"))
        self.assertNotIn("secret", mod.install_failure_text("http_403", "wheel", "secret"))

    def test_local_model_requires_explicit_selection(self):
        path = Path(__file__).resolve().parents[1] / "src/lindoma/ui/voice_catalog.py"
        text = path.read_text(encoding="utf-8")
        self.assertIn("local_model=Path(name)", text)
        self.assertIn("if not name:", text)
        self.assertIn(
            "if local_model is not None and key[1] not in (_SILERO_PACK, _CIS_PACK)", text
        )
