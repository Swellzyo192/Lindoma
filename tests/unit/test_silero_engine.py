"""Actual subprocess/pipe tests without the optional Torch/model download."""

import hashlib
import io
import os
import struct
import sys
import threading
import time
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from lindoma.tts import silero_worker
from lindoma.tts.silero_engine import (
    SILERO_VOICE_IDS,
    SileroEngine,
    SileroNotReadyError,
    SileroWorkerError,
    _worker_env,
)

_FAKE = """
import io, json, struct, sys, time, wave
def read(n):
    buf = bytearray()
    while len(buf)<n:
        part=sys.stdin.buffer.read(n-len(buf))
        if not part: raise EOFError
        buf.extend(part)
    return bytes(buf)
sys.stdout.buffer.write(struct.pack('>BI',0,0));sys.stdout.buffer.flush()
while True:
    try: n,=struct.unpack('>I',read(4))
    except EOFError: break
    req=json.loads(read(n))
    if req['text']=='завис':
        time.sleep(120)
    if req['text']=='много':
        print('',end='')
        sys.stdout.buffer.write(struct.pack('>BI',0,2**30));sys.stdout.buffer.flush();continue
    if req['text']=='сбой':
        sys.exit(1)
    assert req['speaker'] in ('aidar','baya','kseniya','xenia','eugene')
    assert isinstance(req['speed'],(int,float))
    out=io.BytesIO()
    with wave.open(out,'wb') as w:
        w.setparams((1,2,24000,0,'NONE','not compressed'))
        w.writeframes(b'\\x01\\x00'*2400)
    audio=out.getvalue()
    sys.stdout.buffer.write(struct.pack('>BI',0,len(audio))+audio);sys.stdout.buffer.flush()
"""


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.worker = self.root / "пробный процесс.py"
        self.worker.write_text(_FAKE, encoding="utf-8")
        self.e = SileroEngine(cache_dir=self.root)
        self.addCleanup(self.e.close)
        self.e.is_ready = lambda: True
        self.e._command = lambda: [sys.executable, "-I", "-u", str(self.worker)]
        self.vid = SILERO_VOICE_IDS[0]

    def test_voice_ids_and_lazy_catalog(self):
        self.assertEqual(len(SILERO_VOICE_IDS), 5)
        self.assertEqual({v.id for v in self.e.list_voices()}, set(SILERO_VOICE_IDS))
        self.assertTrue(
            all(v.source.value == "silero" and v.language == "ru" for v in self.e.list_voices())
        )
        self.assertIsNone(self.e._session.process)

    def test_missing_pack_explicit_error_no_subprocess(self):
        self.e.is_ready = lambda: False
        with self.assertRaises(SileroNotReadyError):
            self.e.speak("нет пакета", self.vid)
        self.assertIsNone(self.e._session.process)

    def test_persistent_synthesis_preview_and_file(self):
        self.assertFalse(self.e.has_warm_worker)
        self.e.speak("Привет", self.vid)
        self.assertTrue(self.e.has_warm_worker)
        p = self.e._session.process
        self.assertIsNotNone(p)
        for vid in SILERO_VOICE_IDS:
            result = self.e.preview(vid, "Мир.")
            self.assertEqual((result.engine, result.duration_ms), ("silero", 100))
            self.assertIs(self.e._session.process, p)
        path = self.e.generate_file("Куда?", self.vid, self.root / "отчёт" / "test.wav")
        with wave.open(str(path)) as w:
            self.assertEqual((w.getframerate(), w.getnchannels(), w.getsampwidth()), (24000, 1, 2))

    def test_bounded_request(self):
        for text, voice, rate in [
            ("", self.vid, 1),
            ("x" * 1001, self.vid, 1),
            ("т", "bad", 1),
            ("т", self.vid, float("nan")),
            ("т", self.vid, 3),
        ]:
            with self.subTest(text=text[:5], voice=voice, rate=rate), self.assertRaises(ValueError):
                self.e.speak(text, voice, rate)
        self.assertIsNone(self.e._session.process)

    def test_failures_and_oversize_response_do_not_poison_next_call(self):
        for case in ("сбой", "много"):
            with self.subTest(case=case), self.assertRaises(SileroWorkerError):
                self.e.speak(case, self.vid)
            self.assertIsNone(self.e._session.process)
            self.assertTrue(self.e.speak("следующая реплика", self.vid).startswith(b"RIFF"))

    def test_cancel_active_and_disallow_parallel(self):
        done = []

        def speak():
            try:
                self.e.speak("завис", self.vid)
            except SileroWorkerError:
                done.append(True)

        t = threading.Thread(target=speak)
        t.start()
        deadline = time.monotonic() + 2
        while self.e._session.process is None and time.monotonic() < deadline:
            time.sleep(0.005)
        process = self.e._session.process
        with self.assertRaises(SileroWorkerError):
            self.e.speak("ещё", self.vid)
        start = time.monotonic()
        self.e.cancel()
        t.join(1)
        self.assertEqual(done, [True])
        self.assertLess(time.monotonic() - start, 1)
        assert process is not None
        self.assertIsNotNone(process.poll())
        self.assertFalse(self.e.has_warm_worker)
        self.assertTrue(self.e.speak("после остановки", self.vid).startswith(b"RIFF"))

    def test_does_not_inherit_secrets_proxies_or_search_path(self):
        with patch.dict(
            os.environ,
            {
                "TWITCH_ACCESS_TOKEN": "private",
                "HTTPS_PROXY": "secret",
                "PYTHONPATH": "foreign",
                "PATH": "/untrusted",
            },
        ):
            env = _worker_env()
            self.assertFalse({"TWITCH_ACCESS_TOKEN", "PYTHONPATH", "HTTPS_PROXY"} & env.keys())
            self.assertNotEqual(env.get("PATH"), "/untrusted")

    def test_cancel_after_receiving_audio_does_not_return_stale_bytes(self):
        pending, release = threading.Event(), threading.Event()
        exchange = self.e._exchange

        def delayed(*args):
            data = exchange(*args)
            pending.set()
            release.wait(2)
            return data

        self.e._exchange = delayed
        errors = []

        def speak():
            try:
                self.e.speak("поздняя реплика", self.vid)
            except SileroWorkerError:
                errors.append(True)

        t = threading.Thread(target=speak)
        t.start()
        self.assertTrue(pending.wait(2))
        self.e.cancel()
        release.set()
        t.join(1)
        self.assertEqual(errors, [True])

    def test_pre_cancelled_call_does_not_spawn(self):
        stop = threading.Event()
        stop.set()
        with self.assertRaises(SileroWorkerError):
            self.e.speak("отменено", self.vid, cancel_event=stop)
        self.assertIsNone(self.e._session.process)

    def test_exit_while_idle_restarts_without_dropping_next_message(self):
        self.e.speak("первая", self.vid)
        old = self.e._session.process
        assert old is not None
        old.kill()
        old.wait(2)
        self.assertFalse(self.e.has_warm_worker)
        self.assertTrue(self.e.speak("вторая", self.vid).startswith(b"RIFF"))
        self.assertIsNot(old, self.e._session.process)

    def test_timeout_kills_worker(self):
        self.e._deadline = 0.10
        with self.assertRaises(SileroWorkerError):
            self.e.speak("завис", self.vid)
        self.assertIsNone(self.e._session.process)

    def test_documented_ssml_rate_and_untrusted_markup(self):
        from contextlib import nullcontext

        model = Mock(speakers=("baya",))
        model.apply_tts.side_effect = RuntimeError("intercept")
        torch = Mock(inference_mode=nullcontext)
        literal = '<break time="10s"/> & привет'
        for speed in (0.5, 1, 2):
            with self.assertRaisesRegex(RuntimeError, "intercept"):
                silero_worker._synthesize(
                    model, torch, {"text": literal, "speaker": "baya", "speed": speed}
                )
            spoken = model.apply_tts.call_args.kwargs
            if speed == 1:
                assert spoken["text"] == literal
            else:
                assert ("x-slow" if speed < 1 else "x-fast") in spoken["ssml_text"]
                assert "<break" not in spoken["ssml_text"]
                assert "&lt;break" in spoken["ssml_text"]

    def test_real_worker_with_test_double_for_torch(self):
        # Exercise the actual worker entry point, digest check and WAV framing.
        # Deliberately not an acoustic/model compatibility test.
        model = self.root / "модель.pt"
        model.write_bytes(b"fixture")
        loader = self.root / "harness.py"
        loader.write_text(
            """
import ctypes, os, runpy, sys, types
from contextlib import nullcontext
class Tensor:
    ndim = 1
    def __init__(self): self.data=(ctypes.c_int16*3)(-32767, 0, 32767)
    def numel(self): return 3
    def data_ptr(self): return ctypes.addressof(self.data)
    def __getattr__(self, k): return lambda *a, **kw: self
class Model:
    speakers = ('aidar', 'baya')
    packages = [types.SimpleNamespace(ext_alph=None)]
    def to(self, device): assert device=='cpu'
    def apply_tts(self, speaker, sample_rate, **kw):
        assert speaker in ('baya','aidar') and sample_rate==24000
        assert ('text' in kw) != ('ssml_text' in kw)
        if 'ssml_text' in kw: 'ru' in self.packages[0].ext_alph.keys()  # as the real model
        print('third-party stdout',flush=True)
        os.write(1,b'native chatter')
        return Tensor()
class Importer:
    def __init__(self,f): assert f.read()==b'fixture'
    def load_pickle(self,k1,k2):
        assert (k1,k2)==('tts_models','model')
        return Model()
sys.modules['torch']=types.SimpleNamespace(set_num_threads=lambda n: None,
    inference_mode=nullcontext, device=str, float32='f32', int16='i16',
    package=types.SimpleNamespace(PackageImporter=Importer))
sys.argv=sys.argv[1:]
runpy.run_path(sys.argv[0],run_name='__main__')
""",
            encoding="utf-8",
        )
        self.e._command = lambda: [
            sys.executable,
            "-I",
            "-u",
            str(loader),
            str(Path(silero_worker.__file__).resolve()),
            str(model),
            hashlib.sha256(b"fixture").hexdigest(),
            "7",
        ]
        for vid, speed in (("silero_ru_baya", 1.0), ("silero_ru_aidar", 1.4)):
            with wave.open(io.BytesIO(self.e.speak("Привет!", vid, speed))) as w:
                self.assertEqual(w.getframerate(), 24000)
                self.assertEqual(struct.unpack("<3h", w.readframes(3)), (-32767, 0, 32767))

    def test_model_digest_checked_before_importer(self):
        from unittest.mock import MagicMock

        wrong = self.root / "model.pt"
        wrong.write_bytes(b"modified")
        torch = MagicMock()
        with patch.dict(sys.modules, torch=torch), self.assertRaises(ValueError):
            silero_worker._load(str(wrong), "a" * 64, "8")
        torch.package.PackageImporter.assert_not_called()


if __name__ == "__main__":
    unittest.main()
