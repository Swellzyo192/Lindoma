"""Offline regression checks; real upstream inference is a separate release test."""
from contextlib import contextmanager
import hashlib
import io
import sys
import types
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import numpy as np
from lindoma.tts import kokoro_ru as ru
from lindoma.core import standalone_onnx
from lindoma.tts.kokoro_engine import KokoroEngine, KokoroModelNotReady
from tests.test_community_voices import blob

def digest(data): return hashlib.sha256(data).hexdigest()

def graph(outputs=(b"waveform", b"duration"), inputs=(b"input_ids", b"style", b"speed"), *, external=False):
    # ModelProto fixture reflects the two-output official graph contract.
    g = blob(1, blob(4, b"Identity"))
    g += b"".join(blob(11, blob(1, name)) for name in inputs)
    g += b"".join(blob(12, blob(1, name)) for name in outputs)
    if external:
        g += blob(5, blob(13, b"external"))
    return blob(1, 8) + blob(7, g) + blob(8, blob(2, 13))


def _input_metadata():
    return [
        types.SimpleNamespace(name="input_ids", type="tensor(int64)", shape=["batch_size", "input_ids_len"]),
        types.SimpleNamespace(name="style", type="tensor(float)", shape=["batch_size", 256]),
        types.SimpleNamespace(name="speed", type="tensor(float)", shape=["batch_size"]),
    ]


def _output_metadata():
    return [
        types.SimpleNamespace(name="waveform", type="tensor(float)", shape=["waveform_len"]),
        types.SimpleNamespace(name="duration", type="tensor(int64)", shape=["duration_len"]),
    ]

class TestKokoroRu(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory();self.addCleanup(tmp.cleanup);self.path=Path(tmp.name)
        self.model=graph();self.style=np.zeros((510,256),dtype="<f4").tobytes()
    @contextmanager
    def pins(self):
        fixture_digest = digest(self.model)
        with patch.multiple(ru, GRAPHS={"shared": ("onnx/model_quantized.onnx", fixture_digest),
                                       "dima": ru.GRAPHS["dima"]},
                            GRAPH_BYTES={**ru.GRAPH_BYTES, "onnx/model_quantized.onnx": len(self.model)},
                            STYLES={**ru.STYLES, "sveta": digest(self.style), "masha": digest(self.style)}), \
                patch.object(standalone_onnx, "_KOKORO_RU_SHA256", frozenset({fixture_digest})):
            yield
    def transfer(self,url,out,**kw):
        data=self.model if url.endswith(".onnx") else self.style
        self.assertEqual(digest(data), kw["expected_sha256"])
        self.assertEqual(len(data), kw["expected_size"])
        out.write_bytes(data)
        return len(data)
    def test_cold_and_unknown_fail_without_download(self):
        engine=KokoroEngine(self.path)
        with patch.object(ru,"stream_artifact",side_effect=AssertionError):
            for vid in ru.VOICE_IDS:
                self.assertFalse(ru.ready(self.path,vid))
                with self.assertRaises(KokoroModelNotReady): engine.speak("Привет",vid)
            with self.assertRaises(ValueError): ru.install(self.path,"../evil")
    def test_shared_download_and_tamper(self):
        with self.pins(),patch.object(ru,"stream_artifact",side_effect=self.transfer) as t:
            main,style=ru.install(self.path,ru.VOICE_IDS[0])
            self.assertTrue(ru.ready(self.path,ru.VOICE_IDS[0]))
            self.assertFalse(ru.ready(self.path,ru.VOICE_IDS[1]))
            main2,_=ru.install(self.path,ru.VOICE_IDS[1])
            self.assertEqual(main,main2);self.assertEqual(t.call_count,3)
            self.assertFalse(ru.ready(self.path,ru.VOICE_IDS[2]))
            style.write_bytes(b"X"+self.style[1:]);self.assertFalse(ru.ready(self.path,ru.VOICE_IDS[0]))
    def test_shared_batch_downloads_graph_once_and_publishes_both(self):
        progress=[]
        with self.pins(),patch.object(ru,"stream_artifact",side_effect=self.transfer) as t:
            paths=ru.install_pack(self.path,ru.VOICE_IDS[:2],on_progress=lambda *p:progress.append(p))
            self.assertEqual(len(paths),3)
            self.assertEqual(t.call_count,3)
            self.assertTrue(all(ru.ready(self.path,vid) for vid in ru.VOICE_IDS[:2]))
            self.assertEqual(progress[-1][0],100)
            ru.install_pack(self.path,ru.VOICE_IDS[:2])
            self.assertEqual(t.call_count,3)
            with self.assertRaises(ValueError): ru.install_pack(self.path,(ru.VOICE_IDS[0],ru.VOICE_IDS[2]))
    def test_shared_batch_failure_does_not_publish_partial_package(self):
        count=0
        def transfer(url,out,**kw):
            nonlocal count
            count+=1
            if count==3: raise OSError("fixture failure")
            return self.transfer(url,out,**kw)
        with self.pins(),patch.object(ru,"stream_artifact",side_effect=transfer):
            with self.assertRaises(OSError): ru.install_pack(self.path,ru.VOICE_IDS[:2])
            self.assertFalse(any(ru.ready(self.path,v) for v in ru.VOICE_IDS[:2]))
            self.assertEqual(list(self.path.iterdir()),[])
    def test_failed_install_publishes_no_files(self):
        def corrupt(url,out,**kw):
            out.write_bytes(b"bad")
        with self.pins(),patch.object(ru,"stream_artifact",side_effect=corrupt):
            with self.assertRaises(ValueError): ru.install(self.path,ru.VOICE_IDS[0])
        self.assertEqual(list(self.path.iterdir()),[])
    def test_fixture_inference_works_through_engine(self):
        test=self
        class Session:
            def __init__(self,model,**kw):
                test.assertEqual(model,test.model)
                test.assertEqual(kw["providers"],["CPUExecutionProvider"])
            def get_inputs(self): return _input_metadata()
            def get_outputs(self): return _output_metadata()
            def run(self,outputs,args):
                test.assertEqual(outputs,["waveform"])
                test.assertEqual(args["input_ids"].tolist(),[[0,43,44,0]])
                test.assertEqual(args["style"].shape,(1,256))
                test.assertEqual(args["input_ids"].dtype,np.int64)
                return [np.full(240,0.25,dtype=np.float32)]
        ort=types.SimpleNamespace(SessionOptions=types.SimpleNamespace,InferenceSession=Session)
        kokoro=types.ModuleType("kokoro_onnx"); config=types.SimpleNamespace(DEFAULT_VOCAB={"a":43,"b":44})
        frontend=types.SimpleNamespace(phonemize=lambda *a,**kw:["ab"])
        with self.pins(),patch.object(ru,"stream_artifact",side_effect=self.transfer):
            ru.install(self.path,ru.VOICE_IDS[0])
            engine=KokoroEngine(self.path)
            with patch.dict(sys.modules,{"onnxruntime":ort,"kokoro_onnx":kokoro,"kokoro_onnx.config":config}),patch.object(ru,"_frontend",return_value=frontend):
                audio=engine.speak("Привет",ru.VOICE_IDS[0])
                with wave.open(io.BytesIO(audio)) as w:
                    self.assertEqual((w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getnframes()),(1,2,24000,240))
                ru._path(self.path,"voices/sveta.bin").write_bytes(b"bad")
                with self.assertRaises(KokoroModelNotReady): engine.speak("Привет",ru.VOICE_IDS[0])
    def test_selected_marks_reach_engine_input(self):
        class Session:
            def __init__(self,*args,**kwargs): pass
            def get_inputs(self): return _input_metadata()
            def get_outputs(self): return _output_metadata()
            def run(self,outputs,args):
                results.append(args["input_ids"].tolist())
                return [np.full(240,0.2,dtype=np.float32)]
        ort=types.SimpleNamespace(SessionOptions=types.SimpleNamespace,InferenceSession=Session)
        kokoro=types.ModuleType("kokoro_onnx")
        letters=list(dict.fromkeys("zɑmokaˈ"))
        vocab={v:i+1 for i,v in enumerate(letters)}
        config=types.SimpleNamespace(DEFAULT_VOCAB=vocab)
        frontend=types.SimpleNamespace(phonemize=lambda words,**kw:["zˈɑmok" for word in words])
        results=[]
        with self.pins(),patch.object(ru,"stream_artifact",side_effect=self.transfer):
            ru.install(self.path,ru.VOICE_IDS[0])
            engine=KokoroEngine(self.path)
            with patch.dict(sys.modules,{"onnxruntime":ort,"kokoro_onnx":kokoro,"kokoro_onnx.config":config}),patch.object(ru,"_frontend",return_value=frontend):
                for mark in ("з+амок","зам+ок"):
                    with patch("lindoma.tts.accent_config.prepare_kokoro",return_value=(mark,"manual")) as prepare:
                        self.assertTrue(engine.speak("замок",ru.VOICE_IDS[0]).startswith(b"RIFF"))
                        prepare.assert_called_once_with("замок")
        expected=[[0,*[vocab[c] for c in ipa],0] for ipa in ("zˈamok","zɑmˈok")]
        self.assertEqual(results,[[x] for x in expected])

    def test_two_outputs_are_exclusive_to_exact_verified_ru_graph(self):
        path = self.path / "model.onnx"
        path.write_bytes(self.model)
        fixture_digest = digest(self.model)
        # Custom and stock Kokoro keep their previous single-output contract.
        for options in ({}, {"pinned_kokoro": True}):
            with self.assertRaisesRegex(ValueError, "Expected standalone Kokoro"):
                standalone_onnx.validate(path, engine="kokoro", **options)
        with self.assertRaisesRegex(ValueError, "Unapproved Kokoro-RU"):
            standalone_onnx.validate(path, engine="kokoro", pinned_kokoro_ru_sha256=fixture_digest)
        with self.pins():
            standalone_onnx.validate(path, engine="kokoro", pinned_kokoro_ru_sha256=fixture_digest)
            with self.assertRaises(ValueError):
                standalone_onnx.validate(path, engine="piper", pinned_kokoro_ru_sha256=fixture_digest)
            path.write_bytes(self.model[:-1] + b"X")
            with self.assertRaisesRegex(ValueError, "fingerprint mismatch"):
                standalone_onnx.validate(path, engine="kokoro", pinned_kokoro_ru_sha256=fixture_digest)

    def test_ru_contract_does_not_skip_structure_or_external_tensor_checks(self):
        variants = [
            graph(outputs=(b"waveform",)),
            graph(outputs=(b"waveform", b"duration", b"extra")),
            graph(inputs=(b"tokens", b"style", b"speed")),
            graph(external=True),
        ]
        for data in variants:
            path = self.path / "invalid.onnx"
            path.write_bytes(data)
            pin = digest(data)
            # Even an explicitly pinned blob must obey the exact signature
            # and the full standard-domain/standalone parser checks.
            with patch.object(standalone_onnx, "_KOKORO_RU_SHA256", frozenset({pin})):
                with self.assertRaises(ValueError):
                    standalone_onnx.validate(path, engine="kokoro", pinned_kokoro_ru_sha256=pin)

    def test_runtime_typed_interface_and_auxiliary_output_are_checked(self):
        good = types.SimpleNamespace(get_inputs=_input_metadata, get_outputs=_output_metadata)
        ru._check_session_signature(good)
        inputs = _input_metadata()
        inputs[1].shape = [1, 255]
        wrong_style = types.SimpleNamespace(get_inputs=lambda: inputs, get_outputs=_output_metadata)
        with self.assertRaisesRegex(ValueError, "tensor metadata"):
            ru._check_session_signature(wrong_style)
        outputs = _output_metadata()
        outputs[1].type = "tensor(float)"
        wrong_duration = types.SimpleNamespace(get_inputs=_input_metadata, get_outputs=lambda: outputs)
        with self.assertRaisesRegex(ValueError, "tensor metadata"):
            ru._check_session_signature(wrong_duration)

    def test_chunk_bounds(self):
        result=list(ru.chunks("a"*1200,{"a":43}))
        self.assertEqual([len(x) for x in result],[510,510,180])
