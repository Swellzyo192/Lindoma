"""Public engine entry point -> real -I Python child -> shipped worker loop.
Only trusted model loading/inference kernels are fakes; no network or device.
"""
import io
import struct
import sys
import subprocess
import wave
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from threading import Event

from lindoma.tts import silero_worker as worker
from lindoma.tts.silero_engine import SileroEngine, SileroTextError, SileroWorkerError

CHILD = """
import contextlib, ctypes, sys
from xml.etree import ElementTree as ET
sys.path.append(sys.argv.pop(1))
import silero_worker as w

class Tensor:
    ndim=1
    raw=(ctypes.c_int16 * 3)(123,3,7)
    def numel(self): return 3
    def data_ptr(self): return ctypes.addressof(self.raw)
    def __getattr__(self, _): return lambda *a, **k:self
class Torch:
    set_num_threads=staticmethod(lambda value: None)
    inference_mode=staticmethod(contextlib.nullcontext)
    float32=int16=None
class Model:
    def apply_tts(self, *, sample_rate, speaker, text=None, ssml_text=None):
        assert speaker == "aidar" and sample_rate == 24000
        if ssml_text is not None:
            e=ET.fromstring(ssml_text)
            child=e.find("prosody")
            if len(child): raise RuntimeError("interpreted markup")
            text=child.text
            if text=="тест mediumplain": raise ValueError()
            if "типографика" in text:
                if child.get("rate")!="fast": raise RuntimeError()
                if "«" in text: raise ValueError()
            if "тест fastproof" in text and child.get("rate")!="fast": raise RuntimeError()
        elif text and ("escapedonly" in text or "тест fastproof" in text): raise ValueError()
        if text=="тест systemfailure": raise RuntimeError("do not send me through the pipe")
        if text=="тест oomfailure": raise MemoryError("private allocation context")
        if text=="тест torchmemory": raise RuntimeError("DefaultCPUAllocator: can't allocate memory: private data")
        if text=="тест oomtext": raise ValueError("out of memory is viewer text, not an allocator")
        if text=="тест reject": raise ValueError("private text")
        if text=="тест badpcm": return []
        if text=="тест silent":
            a=Tensor(); a.raw=(ctypes.c_int16 * 3)(); return a
        if text=="тест nonfinite":
            a=Tensor(); a.item=lambda:False; return a
        return Tensor()
w._load=lambda *a:(Model(),Torch(),None)
sys.exit(w.main())
"""

class FramedSynthesis(unittest.TestCase):
    def setUp(self):
        self.engine=SileroEngine()
        self.addCleanup(self.engine.close)
        self.enterContext(patch.object(self.engine,"ensure_voice",return_value=SimpleNamespace(device="cpu",threads=2)))
        self.events=self.enterContext(patch("lindoma.core.logger.get_event_logger")).return_value.log
        self.cmd=self.enterContext(patch.object(self.engine,"_command",return_value=[
            sys.executable,"-I","-u","-c",CHILD,str(Path(worker.__file__).parent),"unused","fake","1","2"]))
        self.voice="silero_ru_aidar"

    def test_dense_mixed_messages_keep_voice_and_process(self):
        self.assertTrue(self.engine.prepare(self.voice))
        initial=self.engine._session.process
        for _ in range(66):
            for text,speed in [("тест mediumplain",.94),("escapedonly <break/> & текст",1),("тест fastproof",1.35)]:
                self.assertEqual(self.engine.speak(text,self.voice,speed)[44:46], bytes([123,0]))
            with self.assertRaises(SileroTextError) as err:
                self.engine.speak("тест reject",self.voice)
            self.assertEqual(err.exception.stage_code,"model_input")
            self.assertFalse(err.exception.retryable)
        recovered=[args for args in self.events.call_args_list if args.args[0]=="silero_frontend_recovered"]
        self.assertEqual(len(recovered),66)
        self.assertIs(initial,self.engine._session.process)
        self.cmd.assert_called_once()

    def test_other_speed_needs_explicit_prechecked_typography(self):
        with self.assertRaises(SileroTextError):
            self.engine.speak("«типографика»", self.voice, 1.35)
        self.assertTrue(self.engine.speak("«типографика»", self.voice, 1.35,
                                         allow_typographic_retry=True).startswith(b"RIFF"))

    def test_system_and_invalid_pcm_do_not_turn_into_bad_text(self):
        for text,stage in [("тест systemfailure","model_system"),("тест badpcm","audio"),("тест silent","audio"),
                           ("тест nonfinite","audio"),("тест oomfailure","no_memory"),("тест torchmemory","no_memory")]:
            with self.assertRaises(SileroWorkerError) as exc:
                self.engine.speak(text,self.voice)
            self.assertEqual(exc.exception.stage_code,stage)
            self.assertNotIsInstance(exc.exception,SileroTextError)
            self.assertFalse(exc.exception.retryable)
            self.assertIsNone(self.engine._session.process)
            self.assertTrue(self.engine.speak("снова",self.voice).startswith(b"RIFF"))

    def test_memory_text_is_not_allocation_failure(self):
        self.assertTrue(self.engine.prepare(self.voice))
        initial = self.engine._session.process
        with self.assertRaises(SileroTextError) as err:
            self.engine.speak("тест oomtext", self.voice)
        self.assertEqual(err.exception.stage_code, "model_input")
        self.assertIs(self.engine._session.process, initial)
        self.assertTrue(self.engine.speak("снова", self.voice).startswith(b"RIFF"))

    def test_worker_oom_frame_only_contains_fixed_code(self):
        cmd = [sys.executable, "-I", "-u", "-c", CHILD, str(Path(worker.__file__).parent),
               "unused", "fake", "1", "2"]
        request = '{"speaker":"aidar","text":"тест oomfailure","speed":1}'.encode("utf-8")
        proc = subprocess.run(cmd, input=struct.pack(">I", len(request)) + request,
                              capture_output=True, timeout=5)
        # One optional model-load timing frame followed by a fixed error.
        self.assertEqual(proc.stdout[-5:], struct.pack(">BI", 13, 0))
        self.assertEqual(len(proc.stdout), 10)
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn(b"private", proc.stdout)

    def test_worker_malformed_frame_no_raw_input_and_no_payload(self):
        cmd = [sys.executable, "-I", "-u", "-c", CHILD, str(Path(worker.__file__).parent),
               "unused", "fake", "1", "2"]
        garbage = b'{"a": private-message}'
        proc = subprocess.run(cmd, input=struct.pack(">I",len(garbage))+garbage,
                              capture_output=True, timeout=5)
        self.assertEqual(proc.stdout, struct.pack(">BI",11,0))
        self.assertNotEqual(proc.returncode,0)

    def test_wav_validation_rejects_all_zero_but_accepts_quiet_clip(self):
        for sample in (bytes([0,0]), bytes([1,0])):
            out=io.BytesIO()
            with wave.open(out,"wb") as w:
                w.setparams((1,2,24000,0,"NONE","not compressed"))
                w.writeframes(bytes(480)+sample)
            data=out.getvalue()
            p=SimpleNamespace(stdin=io.BytesIO(),stdout=io.BytesIO(struct.pack(">BI",0,len(data))+data))
            if sample[0]:
                self.assertEqual(self.engine._exchange(p,b"{}"),data)
            else:
                with self.assertRaises(SileroWorkerError) as err:
                    self.engine._exchange(p,b"{}")
                self.assertEqual(err.exception.stage_code,"audio")

    def test_invalid_framing_has_no_dynamic_payload(self):
        for status,n in [(255,0),(8,321),(4,1024),(0,0)]:
            p=SimpleNamespace(stdin=io.BytesIO(),stdout=io.BytesIO(struct.pack(">BI",status,n)))
            with self.assertRaises(SileroWorkerError) as err:
                self.engine._exchange(p,b"{}")
            self.assertEqual(err.exception.stage_code,"protocol")
            self.assertFalse(err.exception.retryable)

    def test_no_speech_and_preset_cancel(self):
        with self.assertRaises(SileroTextError) as err:
            self.engine.speak("🥳",self.voice)
        self.assertEqual(err.exception.stage_code,"normalization")
        ev=Event()
        ev.set()
        with self.assertRaises(SileroWorkerError) as err:
            self.engine.speak("тест",self.voice,cancel_event=ev)
        self.assertEqual(err.exception.stage_code,"cancel")
        self.cmd.assert_not_called()
