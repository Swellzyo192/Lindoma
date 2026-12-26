"""The first-write hook measures native-buffer acceptance once, not audible onset."""

import unittest
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from lindoma.core.diagnostics import _safe_event
from lindoma.core.runtime import _StageStopped, _write_to_device


class FirstAudioBlockTests(unittest.TestCase):
    def test_notifies_only_after_first_write_and_survives_observer_error(self):
        events = []

        class Stream:
            def __enter__(self):
                events.append("opened")
                return self

            def __exit__(self, *a):
                return False

            def write(self, block):
                events.append("write")

        def observer():
            events.append("first")
            raise RuntimeError("observer failure must not stop audio")

        _write_to_device(
            SimpleNamespace(OutputStream=lambda **kw: Stream()),
            list(range(60)),
            1000,
            None,
            on_first_write=observer,
        )
        self.assertEqual(events, ["opened", "write", "first", "write", "write"])

    def test_cancel_before_output_never_fires(self):
        cancel = Event()
        cancel.set()
        callbacks = []
        with self.assertRaises(_StageStopped):
            _write_to_device(
                SimpleNamespace(OutputStream=lambda **kw: self.fail("unexpected output")),
                [1],
                1000,
                None,
                cancel=cancel,
                on_first_write=lambda: callbacks.append(True),
            )
        self.assertFalse(callbacks)

    def test_new_diagnostics_events_include_duration_not_sensitive_fields(self):
        for event, stage in [
            ("manual_tts_stage", "first_write"),
            ("silero_prepare_stage", "integrity"),
        ]:
            out = _safe_event(
                dict(
                    event=event,
                    stage=stage,
                    outcome="ok",
                    duration_ms=51.2,
                    engine="silero",
                    compute_device="cpu",
                    text="PRIVATE",
                    path="C:\\PRIVATE",
                    voice_id="PRIVATE",
                    device="PRIVATE",
                )
            )
            self.assertEqual(
                out,
                dict(
                    event=event,
                    stage=stage,
                    outcome="ok",
                    duration_ms=51.2,
                    engine="silero",
                    compute_device="cpu",
                ),
            )
            self.assertNotIn("stage", _safe_event(dict(event=event, stage="PRIVATE")))
