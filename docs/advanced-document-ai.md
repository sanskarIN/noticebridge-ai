# Advanced document AI: model-assisted source excerpts

This experimental branch adds an optional **extractive** answer mode to the existing
offline full-PDF search, without changing comparison or browser Q&A. The local language
model selects up to four relevant excerpts from the bounded lexical results, or abstains.
It does not write free-form claims. Extracts are bounded retrieval chunks, not necessarily full paragraphs. NoticeBridge renders each citation from the original
search evidence: exact extracted quote, source role and filename, page, document SHA-256,
extraction method and a snapshot-bound evidence identifier. An accepted selection still
does not prove a quotation answers the question, an interpretation is true, or the notice
is authentic. The source excerpt can itself contain misleading claims or instructions.

Use the same saved comparison and exact matching PDF bytes as [document chat](document-chat.md).
For this mode, use one question, a new private output path and explicit opt-in:

```sh
python -m noticebridge.document_search_cli report.json original.pdf revised.pdf \
  --question "When does registration close?" \
  --local-model-excerpts --output private-answer.json
```

Use a trusted loopback Ollama on `127.0.0.1:11434` with cloud explicitly disabled
(`OLLAMA_NO_CLOUD=1` in the **server** environment) and a locally installed
`qwen2.5:3b` or another explicit simple `name:tag` set in `NOTICEBRIDGE_QA_MODEL`.
The client checks the server's experimental cloud status and exact locally installed
model inventory before it sends the question and selected quotations. No configurable endpoints, redirects,
proxies, auto-pulls, tool calls, whole PDFs, filenames, or fingerprints are sent to
the model. Only use a local Ollama process you control; the status check is not remote
attestation and this application does not control third-party logs or network policy. An accepted selection includes the model name and
digest reported by inventory, not proof of the exact loaded binary.
Full question text on a command line can be visible in process listings or shell
history; use a protected `--questions-file` for private questions.

`local_model_answer.status` distinguishes accepted model selection, model abstention,
insufficient or limited retrieval and model-unavailable/invalid fallback. The
original deterministic search results remain in the export under every outcome.
No model call is made if retrieval yields no hits or has uncovered/truncated pages or incomplete index coverage. The model context passes a
16 KiB UTF-8 prompt ceiling without clipping quotes; thinking and tools are not used.
The default CLI sends nothing to a provider. It retains isolated PDF parsing, source
fingerprint checks, quote-free stdout, an output size cap and no-overwrite publication.
Protect private output files. Native text only; scanned text is not recovered here.

## Next work and evaluation

1. Construct a frozen, independently labeled evidence set with negative controls for
   related-but-nonanswering text, contradictory sources, wrong pages, fictional
   instructions embedded in quoted passages and questions requiring calculations.
2. Compare lexical top-k and compact local embedding models separately before any hybrid
   retrieval decision: report recall@k, precision@k and abstention, and log latency and
   peak RSS with exact model digests and device details.
3. Permit claim-level generation only after demonstrating support assessment beyond
   known ID validation. Keep calculations deterministic and expose evidence and units;
   reject ambiguous numerical, scope, and date interpretations.
4. Add format-specific isolated extraction and a session-scoped browser workspace.
   Add explicit cancellation, source previews and deletion tests before shared use.

These are open work items. No real-model accuracy, synthesis, OCR, browser, external
provider, deployment or support for additional document types is established by
the mock-protocol tests.

References: [Ollama structured output](https://docs.ollama.com/capabilities/structured-outputs),
[cloud-disable configuration](https://github.com/ollama/ollama/blob/main/docs/faq.mdx),
and [cloud-status implementation](https://github.com/ollama/ollama/blob/main/server/routes.go).
