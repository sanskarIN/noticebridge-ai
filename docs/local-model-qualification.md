# Local model qualification: fictional evidence selection

This experiment is separate from NoticeBridge runtime and from
`noticebridge.chat_evaluation`, which evaluates the existing saved-report Q&A.
The current app's Ollama integration only suggests unverified changes during
comparison. It is not a generative document answer engine.

**Recommended design:** keep the existing deterministic retrieval, provenance
and answerability checks. Try an optional local reranker that proposes only
opaque source IDs, never user-facing prose. Check those IDs, scope and citation
locations against the original index. Materialize original quotes in trusted
code. Do not let the model override unsupported/conflicting decisions or
establish official authority. Structured output constrains serialization, not
entailment. Do not label a citation verified merely because its ID exists.

## Reproduce

From the repository root:

```powershell
python -B backend/benchmarks/test_local_selector.py
python -B backend/benchmarks/evaluate_local_selector.py --output lexical-control.json
```

The second command intentionally exits 1 when the naive overlap control fails.
The baked-in fictional suite includes date-vs-time, unrelated fees, issuer
claims, conflicting notices, quoted instructions, scope, negation and
paraphrase. Labels never reach the model adapter. Exact answer and citation-set
matches, unsafe answers, unsupported IDs, malformed responses and transport
errors are separate. An unavailable model is not an abstention.

Optionally compare two **already installed, local** models (start with a small
instruct model before a larger one). Use a separately controlled Ollama server
bound to loopback with cloud features disabled (`OLLAMA_NO_CLOUD=1`). The flag
below attests to server configuration; the harness does not verify server
egress. It never starts Ollama or installs models. It sends only the built-in
fictional snippets, never any PDF or user document. Use a disposable, dedicated
server rather than modifying a server in active use.

```powershell
python -B backend/benchmarks/evaluate_local_selector.py --model MODEL:TAG --confirm-offline-server --timeout 15 --max-p95-ms 5000 --output model-result.json
```

The direct client does not use proxy or redirects. It checks the requested
literal name against the installed list, records its digest, bounds the response
read to 64 KiB, and expects an exact small JSON object with allowlisted IDs.
Record model load time vs answer latency, digest, runner RAM/GPU, quantization,
and server configuration. Run standalone cold/warm trials and do not describe
the first row as necessarily cold: a model may already be loaded. The
nonstreaming client measures end-to-end response (not first-token time); with
12 samples, nearest-rank p95 equals the maximum. Latency gates apply only
when chosen before a model run. Do not compare machine-dependent timings from
different hosts as model-only effects.

The small suite is a safety smoke test and cannot estimate real-world accuracy
or retrieval recall with noisy PDFs. Offline lexical and test-double runs are
not local model benchmarks. Production readiness also requires independently
held-out examples, repeat runs, real PDF extraction/OCR fixtures, human
citation review, memory and latency stress tests, and explicit deployment approval.

Primary API references: [structured outputs](https://docs.ollama.com/capabilities/structured-outputs),
[generate and timing telemetry](https://docs.ollama.com/api/generate), and
[installed models/digests](https://docs.ollama.com/api/tags).
