# Own voices

**Catalog > Your voices…** adds voices from three sources:

- **Files**: a Piper `.onnx` with its `.onnx.json`, or a Kokoro style (`.npy`, `.npz` or
  `.bin`), with its `.onnx` when it does not belong to the Kokoro package. Lindoma makes its
  own copy.
- **A Hugging Face repository** with pairs of `.onnx` and `.onnx.json`.
- **A JSON catalog** at an https address, with the voices on the same host:

```json
{
  "format": "lindoma.piper-catalog.v1",
  "voices": [
    {
      "language": "ru",
      "model": {"url": "voices/my.onnx", "bytes": 63201294, "sha256": "<64 hex digits>"},
      "config": {"url": "voices/my.onnx.json", "bytes": 4822, "sha256": "<64 hex digits>"}
    }
  ]
}
```

Addresses are relative or full, in Latin letters and without parameters. The config has the
name of the model plus `.json`; `language` is optional. Sites in a local network are refused,
and the system proxy is not used. Add only voices whose author you trust.
