# Private local PDF answer preview

This opt-in Windows x64 preview selects a literal answer from a trusted text PDF and
returns a page citation. It does not summarize arbitrary PDFs, do OCR, establish
issuer authenticity, or resolve every contradiction. Use locally trusted documents
only. PDF mode is off unless explicitly requested; never expose this launcher to a
LAN or use it as a public upload service.

Install with Python 3.12: `python -m pip install -e "./backend[trained-preview]"`.
Use the separately supplied local model files; they are not shipped or downloaded
at startup. The model is [deepset TinyRoBERTa SQuAD2](https://huggingface.co/deepset/tinyroberta-squad2),
converted to ONNX by [onnx-community](https://huggingface.co/onnx-community/tinyroberta-squad2-ONNX),
under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The project adds local answer calibration and conservative evidence checks.

Place the model, tokenizer, and the two calibration JSON files from
`examples/private-pdf-qa` in the same directory. The loader requires these exact
model file checksums:

| Name | SHA-256 |
| --- | --- |
| `model.onnx` | `4db70e7a019e32bf652fb9d30a5c24d18b6949fae2f1dd00d9fe6d43052b77cd` |
| `tokenizer.json` | `7b62d797c95d1563d3467f48daad0eca3e150f2d587e7e687b557c9ef1b25473` |

Set `NOTICEBRIDGE_TRAINED_MODEL_DIR` to that directory and run:

```text
python launch_preview.py --trusted-pdf --trained-pdf --isolated-port
```

Open `http://127.0.0.1:8191/experimental/document-chat` in a browser on that computer.
The current preview intentionally does not supply an overview model; an overview
request returns no answer rather than choosing an unrelated sentence.
