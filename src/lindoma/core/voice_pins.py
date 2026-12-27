"""Pinned files of the voices and of their samples: address, size and SHA-256."""

from __future__ import annotations

from typing import NamedTuple

from lindoma.core.piper_assets import PIPER_REVISION


class PinnedFile(NamedTuple):
    url: str
    size: int
    sha256: str


_KOKORO_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
_HUB = "https://huggingface.co/"


def _kokoro_ru(path: str, size: int, sha256: str) -> PinnedFile:
    revision = "d649c57b239b18c4c384378127cbf01dba039bc1"
    return PinnedFile(f"{_HUB}zaakirio/kokoro-ru/resolve/{revision}/{path}", size, sha256)


def _kokoro(path: str, size: int, sha256: str) -> PinnedFile:
    revision = "f3ff3571791e39611d31c381e3a41a3af07b4987"
    return PinnedFile(f"{_HUB}hexgrad/Kokoro-82M/resolve/{revision}/{path}", size, sha256)


def _litert(path: str, size: int, sha256: str) -> PinnedFile:
    revision = "b4417fe28ce0343d6a64ce7cc42a754b14a3afd6"
    return PinnedFile(f"{_HUB}litert-community/Kokoro-82M/resolve/{revision}/{path}", size, sha256)


def _piper(path: str, size: int, sha256: str) -> PinnedFile:
    url = f"{_HUB}rhasspy/piper-voices/resolve/{PIPER_REVISION}/{path}"
    return PinnedFile(url, size, sha256)


# GitHub publishes no digests for this release. The same values are in the LFS metadata of
# huggingface.co/fastrtc/kokoro-onnx and huggingface.co/ExNihilus/kokoro-onnx, and
# github.com/nordwestt/kokoro-wyoming builds from these release URLs with them.
KOKORO_MODEL = PinnedFile(
    _KOKORO_RELEASE + "kokoro-v1.0.onnx",
    325_532_387,
    "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5",
)
KOKORO_STYLES = PinnedFile(
    _KOKORO_RELEASE + "voices-v1.0.bin",
    28_214_398,
    "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
)

# SHA-256 from the LFS metadata of the publisher.
KOKORO_RU_MODEL = _kokoro_ru(
    "onnx/model_quantized.onnx",
    138_285_043,
    "03ab70fbd197ea249cca965cdda0cf76575c2cee45a30f673e67f42c830c69de",
)
KOKORO_RU_DIMA_MODEL = _kokoro_ru(
    "onnx/model_dima_quantized.onnx",
    138_285_044,
    "e5bc91f0b15fa85886a82a4fb87e2345fc3de3e6025820a059dde215eb154071",
)
KOKORO_RU_STYLES = {
    "kokoro_ru_sveta": _kokoro_ru(
        "voices/sveta.bin",
        522_240,
        "10df737d434a84a04e9de193ff5e9be8a4bbe4944706a236bb64dab317620508",
    ),
    "kokoro_ru_masha": _kokoro_ru(
        "voices/masha.bin",
        522_240,
        "627c261c34391d16f3b7b21a3aad73e289d97623a4eb5f125a8b7e7fe214b97a",
    ),
    "kokoro_ru_dima": _kokoro_ru(
        "voices/dima.bin",
        522_240,
        "e774e8859604164aa27c393fa4393c3a4ff2162d37911a39574551edbc801dcb",
    ),
}

# The publisher gives no digests: these are of the files downloaded from its server.
SILERO_CIS_MODEL = PinnedFile(
    "https://models.silero.ai/models/tts/ru/v5_cis_base_nostress.pt",
    91_685_438,
    "0405777e332906f0644e08a680f7cfdc2137ea864090079c1fdd30a43c1b8761",
)
# SHA-256 from PyPI.
SILERO_STRESS = PinnedFile(
    "https://files.pythonhosted.org/packages/d4/ca/"
    "e5af7cf4f85a1422824463ab885880f00ab39e0fe9589342eadfc98862de/"
    "silero_stress-1.5-py3-none-any.whl",
    38_701_152,
    "408e333e67ebb407be656f32e8d5c46ad811c2598ebdbaed0e627ee980579e4a",
)

# Samples of the publishers by voice id.
VOICE_SAMPLES = {
    "af_heart": _kokoro(
        "samples/af_heart_0.wav",
        237644,
        "dd7999ebbc8369779d5d3f504399ea466c909339f90231143416a7819a2047fc",
    ),
    "bf_emma": _litert(
        "samples/en-GB_bf_emma.wav",
        441644,
        "8bc0f01b2fd3c06c55c22b70e8ba702961ffc354699450a30cba03b3daac27bc",
    ),
    "ef_dora": _litert(
        "samples/es_ef_dora.wav",
        383902,
        "f4a6ac7b7491898044335606483bcd95c8dce68d99ec749a307cd26e59d33357",
    ),
    "ff_siwis": _litert(
        "samples/fr_ff_siwis.wav",
        417752,
        "75a5e3c6ab8b604fb6eb8a80a3c3d81ee475611baf2d3ec19c7c5b49ddb93a31",
    ),
    "hf_alpha": _litert(
        "samples/hi_hf_alpha.wav",
        493688,
        "a28b73799229a7a097ad8561bdb9ae5e372921eb3a7f69617d414e63d59a5d85",
    ),
    "if_sara": _litert(
        "samples/it_if_sara.wav",
        424844,
        "022a33e6352b900817220e02566cfe65ea096df01ad7ef0722acaad6d757036e",
    ),
    "jf_alpha": _litert(
        "samples/ja_jf_alpha.wav",
        514606,
        "b4c1f9923e4b7612f427be26f5f4c9c9093cffc50b9410464b4b3577794504ce",
    ),
    "pf_dora": _litert(
        "samples/pt-BR_pf_dora.wav",
        379288,
        "f1eda5784f0d27e73b673bc320b61cd610022dd3f8735b95b46a1cb6e9dcbf47",
    ),
    "zf_xiaobei": _litert(
        "samples/zh_zf_xiaobei.wav",
        506356,
        "d88aae84d6409502adaf02a0f8c71f68ca6063306ef6783d2732a4ecfba76c12",
    ),
    "de_DE-thorsten-high": _piper(
        "de/de_DE/thorsten/high/samples/speaker_0.mp3",
        83573,
        "633cb4eb4abcdc09e2b549e849e501dac8ed5b9090dc09cfc8afc5d810ed5746",
    ),
    "de_DE-thorsten_emotional-medium": _piper(
        "de/de_DE/thorsten_emotional/medium/samples/speaker_0.mp3",
        84797,
        "a28f73c173e99c3518c88cdce4ad5bf294ef087b857fa94e54786bc20a05a6ed",
    ),
    "en_GB-alba-medium": _piper(
        "en/en_GB/alba/medium/samples/speaker_0.mp3",
        91550,
        "971cc5c4f8d44544224ea62595d0aec5f5e0cb1fe200cce432b27840b7a9f7f3",
    ),
    "en_US-lessac-medium": _piper(
        "en/en_US/lessac/medium/samples/speaker_0.mp3",
        83453,
        "50952249253e66f8d448ace6a8b1ca32eee1209aa41a81898d83e71979c86c52",
    ),
    "es_MX-claude-high": _piper(
        "es/es_MX/claude/high/samples/speaker_0.mp3",
        189537,
        "9022f6b03498baacffe28024506f40ac43fa5a6c533b6dd902c2f3767acbfc94",
    ),
    "fr_FR-siwis-medium": _piper(
        "fr/fr_FR/siwis/medium/samples/speaker_0.mp3",
        70376,
        "893c074332dff74e4d48fda5655df32e9356dbfc071e1178676b7c3655d499c7",
    ),
    "fr_FR-tom-medium": _piper(
        "fr/fr_FR/tom/medium/samples/speaker_0.mp3",
        137257,
        "d4a8b04ce5d377b78f92490a9acb5215dbda967a352354100b5807e4dc4169f1",
    ),
    "it_IT-paola-medium": _piper(
        "it/it_IT/paola/medium/samples/speaker_0.mp3",
        129150,
        "b4182f2c1244633445a8547a06f3289e358740b5017fa86aad4c341625b3f1f5",
    ),
    "it_IT-serena-medium": _piper(
        "it/it_IT/serena/medium/samples/speaker_0.mp3",
        124648,
        "3a63ebea5657a6179ba47281a68764f95e84500d0397b2b31eb03d318fcefa6a",
    ),
    "nl_BE-nathalie-medium": _piper(
        "nl/nl_BE/nathalie/medium/samples/speaker_0.mp3",
        90188,
        "f11b50849698a63d46cb9464a58cd48806efe98f2af5933b54106a2e2df905d9",
    ),
    "pt_BR-cadu-medium": _piper(
        "pt/pt_BR/cadu/medium/samples/speaker_0.mp3",
        96720,
        "c17c644a8008942c9b6196b2f97159ad02bb6d351c9230d61964d0ddbb6bfc14",
    ),
    "pt_BR-faber-medium": _piper(
        "pt/pt_BR/faber/medium/samples/speaker_0.mp3",
        92077,
        "2f6dccd43b610fc778cfd3a99c730858df38f666e47e4e398754af6d8f619f18",
    ),
    "ru_RU-denis-medium": _piper(
        "ru/ru_RU/denis/medium/samples/speaker_0.mp3",
        75250,
        "e41b492e408aa93958b19f6cbbdd28c5ae592f40861ba8d97d0d6e30432d5095",
    ),
    "ru_RU-dmitri-medium": _piper(
        "ru/ru_RU/dmitri/medium/samples/speaker_0.mp3",
        69781,
        "9b1c2f9a61b7fe8ab4abce0afb4e80b0f3d8b05b3a0bd05956f775f3713bb7a9",
    ),
    "ru_RU-irina-medium": _piper(
        "ru/ru_RU/irina/medium/samples/speaker_0.mp3",
        98358,
        "496c1b28d55c896dbc5d5a459bf51fec36e01f2e5f36b0f4142bdc48c5f975a1",
    ),
    "kokoro_ru_dima": _kokoro_ru(
        "samples/dima_01.wav",
        200444,
        "fe90399e7c6e5ec8194209b840ab1d96ff81024e0688dafc36a58a02f74ee4ff",
    ),
    "kokoro_ru_masha": _kokoro_ru(
        "samples/masha_01.wav",
        196844,
        "d9f88e5c909ebe346449d90c37bd2aa9f8ff44050788327b9c024b0f7aa966cf",
    ),
    "kokoro_ru_sveta": _kokoro_ru(
        "samples/sveta_01.wav",
        196844,
        "90a7af97aeb2b2d1170ad5e1e6608a173ee2f2a81cceb3dc10e66ce6fe8ccdad",
    ),
}
