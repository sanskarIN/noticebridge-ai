# Evidence-first document Q&A

NoticeBridge AI provides two distinct ways to ask questions about a comparison. Both operate locally in the browser, without sending the questions to a cloud AI service. These features are **not** a replacement for verifying the latest official notice.

In the local, non-showcase app, **Compare PDFs** is the default workspace. The
separate **Single-PDF chat** link opens `?view=document-chat` to ask about one
PDF with selectable text. The public showcase stays limited to the bundled
fictional evidence; adding that query parameter does not enable uploads there.
Single-PDF chat is distinct from the two comparison modes described below.

## 1. Comparison finding Q&A

After comparing two PDFs, the **Ask about this comparison** panel indexes only findings and evidence quotations already present in the JSON comparison report. Questions can be about deadline changes, fee changes, eligibility wording, review priorities and next source-verification steps, OCR coverage, original or revised passages, and the overall count of recorded differences.

The finding Q&A does **not** scan unchanged PDF passages. A missing finding never establishes that a condition has been rescinded, that no rule exists, or that the two PDFs are identical. An exact textual match does not independently establish the authority or publication sequence of the uploaded documents.

The panel treats PDF quotations as untrusted data and never executes instructions contained in them. Responses are deterministic templates. It does not fetch third-party data and does not send questions, quotations, or uploaded files to a model.

### Evidence provenance

Every finding citation identifies the original/revised role, document filename, page number, extraction method and a quotation. The existing PDF viewer opens the corresponding uploaded file and uses the original report's bounded page geometry. The chat layer cannot manufacture an evidence box or invoke a non-existent page.

If a finding has both original and revised references, the answer can show both. If only one side is present, it warns that a missing match does not prove addition or cancellation. OCR quotations are marked for manual verification. Semantic proposals and explicit amendment matches are presented as needing review, never as independent proof of an official rule change.

### Question classification and retrieval

The engine normalizes Unicode input, removes bidirectional display controls, keeps combining marks, performs small vocabulary-based alias resolution, and retrieves report findings with bounded inverse-document-frequency scoring. Domain-specific topic hints are not enough to answer highly specific questions: identifying query terms must actually be present in recorded evidence.

When no finding supports a question, the answer abstains. The same request and same report yield the same answer, independent of a model or network response. A limited user-question follow-up can inherit the preceding question's topic; it does not take instructions from the previous answer.

Each question is limited to 500 characters and each Q&A history is capped at 20 entries. The history remains in React memory and is discarded when a comparison changes or the page is reloaded. JSON export is optional and user-triggered. **Export questions for restore** downloads only questions and report identity (roles, filenames and fingerprints), omitting generated answers, quotations, citation records and PDF files. The separate evidence export still contains generated evidence. Keep either download private if its contents are sensitive; clearing the conversation does not delete downloaded files. Saved transcripts can be restored only to the same report identity (document roles, SHA-256 fingerprints and display names). Restored answer text and citations are never trusted: every answer is regenerated against the current report. A different document pair or malformed export is rejected.

## 2. Optional local full-PDF text index

For questions about unchanged PDF text, the user can explicitly choose **Index both PDF text layers**. This runs PDF.js locally in the same browser and scans the embedded text layers of the original and revised PDFs. The PDF files are never sent to a new server, model endpoint or CDN for this operation; the parser and worker are bundled with the frontend.

Before parsing, SHA-256 is computed over each file's bytes and checked against the corresponding comparison-report fingerprint. The role, SHA-256 hash, and page count must agree. Browser File names may differ from server-sanitized display filenames; the hash is the byte identity check and the report filename is used in citations. If either file fails, indexing stops rather than returning a partial two-document answer. Local files are not persistently stored by this chat feature.

Source text indexing is bounded: at most 10 MiB per PDF, 80 pages, 10,000 PDF.js items and 80,000 text characters per page, 12,000 passage segments and one million extracted characters per document. The index reports truncated or unreadable pages. Resources are destroyed on completion or failure. Cancellation is supported when the report changes or the component unmounts.

Browser text-layer quotations have a **page citation only**, not a claimed pixel-accurate evidence box. PDF.js and PyMuPDF may order multi-column text differently; a line assembled by the browser is not proof that a table cell belongs to a particular row. Users should open the PDF page directly when reviewing a result.

The feature does not automatically OCR scanned pages. Pages that lack embedded text may require selective OCR through the existing comparison controls or manual inspection.

### Scope and limitations

The full-text mode returns matching source excerpts, **not a model-generated conclusion**. It makes no assertion about official issuer identity, effective date, a rule being added or canceled, or the legally controlling version. A query with no match yields an explicit no-evidence result.

If the question explicitly requests comparison and the source texts yield passages from only one document, the answer warns against interpreting the missing side as evidence of absence. Both report Q&A and full-text search preserve the original source role and page so users can inspect the actual PDFs.

For a comparison naming one supported fee type explicitly (application or registration, examination, admission, late, or late application), an excerpt needs a matching fee label in the same extracted line. An application portal or a different fee type does not fill the missing side. This conservative English label check can miss paraphrases and labels split across lines. Even if both documents match, the search does not establish which amount applies or resolve different applicant categories, waivers, or effective dates.

## 3. Local evidence citation audit

After indexing both PDFs, **Cross-check report quotes against PDF text** independently searches for the report's evidence quotations in the PDF.js text-layer index. The audit classifies recovered text, unresolved quotations, unavailable pages, OCR requiring manual review, ambiguous reading order, invalid source references and incomplete index coverage. Users can filter findings, open cited PDF pages, and export a **metadata-only** audit. No original PDF bytes or raw quotations are included in the audit export.

A recovered quote establishes neither issuer authenticity nor correct interpretation of a multi-column layout. OCR evidence is always marked as requiring manual visual inspection, even when text appears to match.

## 4. Offline Python workflows

These tools run on the user's own machine. By default they print only counts, status, page references and limitations; they do not echo private quotations into terminal logs. Use a new JSON filename when requesting detailed local output, because exports reject existing destinations.

### Question answering from a saved report

```bash
cd backend
python -m noticebridge.chat_cli report.json \
  --question "Which deadlines changed?" --summary-json
python -m noticebridge.chat_cli report.json --interactive
python -m noticebridge.chat_cli report.json \
  --question "What changed in fees?" --output private-answers.json
```

The first two forms answer only from the saved comparison report, so unchanged text is outside their scope. Optionally supply **both** `--original` and `--revised` to request an exact local replay of the comparison using the original PDFs before answering. A JSON report alone is not proof that it came from the intended source files.

### Search the actual PDF text layers

```bash
cd backend
python -m noticebridge.document_search_cli \
  report.json original.pdf revised.pdf \
  --question "What is the registration deadline?" --summary-json
python -m noticebridge.document_search_cli \
  report.json original.pdf revised.pdf \
  --question "What documents are required?" \
  --output private-source-excerpts.json
```

The search tool verifies both PDF SHA-256 values and page counts against the saved report before indexing. It parses native PDF text inside a separate bounded subprocess with a fixed time limit, bounded output, strict response validation and restricted inherited environment. It cannot perform OCR and cannot decide whether an official policy changed. Process separation is not a security sandbox: public deployment needs OS-level isolation and resource controls.

### Frozen source-page retrieval evaluation

Predeclare exact role/page labels and acceptance thresholds *before* running a dataset. For example, a single **fictional** test case could use:

```json
{
  "schema_version": 1,
  "suite_id": "fictional-page-retrieval-v1",
  "source_kind": "synthetic",
  "source_sha256": {"original": "<64 lowercase hex bytes>", "revised": "<64 lowercase hex bytes>"},
  "acceptance": {
    "minimum_precision": 1.0,
    "minimum_recall": 1.0,
    "minimum_status_accuracy": 1.0,
    "maximum_wrong_page_citations": 0
  },
  "cases": [{
    "id": "deadline-both",
    "question": "Compare registration deadlines",
    "expected_status": "matches",
    "expected_pages": [
      {"document_id": "original", "page": 1},
      {"document_id": "revised", "page": 1}
    ]
  }]
}
```

Replace the angle-bracket examples with *actual SHA-256 digests*, and label the actual expected pages independently. Then run:

```bash
python -m noticebridge.document_search_evaluation \
  report.json original.pdf revised.pdf \
  --suite frozen-source-evaluation.json --summary-json
```

The evaluator checks exact role/page precision, recall, abstention status and wrong-page citations. The separate `noticebridge.chat_evaluation` entry point evaluates finding-ID and finding-citation retrieval from frozen report labels. Synthetic passing tests do **not** establish accuracy on genuinely independent official notices. Do not create reference answers from the model being evaluated.

### Optional model suggestions and offline evaluation

Comparison Q&A and browser PDF text search do not call a model. When local
semantic assistance is explicitly enabled for a comparison, the backend
sends bounded unmatched excerpts to Ollama on the backend computer. Ollama
suggests pairs of existing passage IDs; accepted suggestions are still marked
unverified. This option is off by default and does not answer questions or
verify an issuer. The experimental trained-answer model is not enabled.

From the repository root of the
[published fictional benchmark](https://github.com/sanskarIN/noticebridge-ai/tree/4c32a7ccdb2a699a302c3733a180fb452904663b):

```powershell
python -B backend/benchmarks/test_local_selector.py
python -B backend/benchmarks/evaluate_local_selector.py --output lexical-control.json
```

The lexical control can exit 1 when it fails the safety checks. A separate
[optional local-model run](https://github.com/sanskarIN/noticebridge-ai/blob/4c32a7ccdb2a699a302c3733a180fb452904663b/docs/local-model-qualification.md)
uses only built-in fictional snippets and an already-installed model on a
dedicated loopback Ollama server. The harness does not verify server egress.
The results do not measure real-PDF or OCR accuracy, prove issuer authority,
or qualify a trained answer model for release.

## 5. Security boundaries

The browser index has no new backend API endpoint, no new authentication assumption, and no external retrieval or model call. PDF.js still parses lower-trust content locally; the browser's normal sandbox applies and is not a complete security guarantee. Host deployments still need HTTPS, content security policy, dependency auditing and appropriate backend authentication and rate limits.

An existing comparison report is not a public-key attestation of official publication. The SHA-256 comparison binds a local file to the report's recorded fingerprint but does not certify that the issuer published it. There is no independent source-signature verification or retrieval from an issuer domain.

The UI renders all source text using React's normal escaping. It never treats PDF text as HTML, Markdown commands, JavaScript, instructions for a model or a trusted URL. Exported chat data is JSON with citations and user questions, not raw PDF bytes. Because citation quotations may be sensitive, users should decide carefully before sharing exports.

## 6. Testing

The patch includes Node's dependency-free test runner for the pure TypeScript question engines:

```bash
node --experimental-strip-types --test devtools/chat-*.test.mjs
```

For the new backend modules after installing the project's existing Python development dependencies:

```bash
cd backend
python -m pip install -e '.[dev]'
python -m pytest tests/test_chat*.py tests/test_document_search*.py
```

For the full application after installing existing frontend dependencies:

```bash
cd frontend
npm ci
npm run build
npm run test:e2e
```

The browser tests include report Q&A, no-evidence responses, source navigation, keyboard submission, explicit indexing, local file fingerprints, privacy boundaries and JSON export. Full Playwright runs require the repository's normal frontend/browser setup; Node tests alone cannot establish full-browser compatibility.

## 7. Manual integration

Apply the source patch against the reviewed main commit, run the tests on a fresh branch, and manually open a PR. Do not merge solely on the basis of isolated TypeScript tests: the regular Linux backend, Windows backend, frontend build and Chromium E2E jobs must pass on the exact PR head, followed by a successful main-branch push CI run.

The feature does not claim real-notice accuracy, independent human adjudication, public deployment readiness or GenHacks submission readiness. Those remain separate acceptance gates.
