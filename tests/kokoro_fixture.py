"""Small, data-only test pair. Never download weights or invoke native inference."""

import hashlib
import io

import numpy as np

from tests.test_custom_kokoro import graph


def pair():
    styles = io.BytesIO()
    from lindoma.tts.kokoro_engine import KOKORO_VOICE_IDS

    a = np.zeros((511, 1, 256), dtype="<f4")
    np.savez_compressed(styles, **dict.fromkeys(KOKORO_VOICE_IDS, a))
    return graph(), styles.getvalue()


def pins(model, styles):
    return {
        "MODEL_BYTES": len(model),
        "VOICES_BYTES": len(styles),
        "MODEL_SHA256": hashlib.sha256(model).hexdigest(),
        "VOICES_SHA256": hashlib.sha256(styles).hexdigest(),
    }
