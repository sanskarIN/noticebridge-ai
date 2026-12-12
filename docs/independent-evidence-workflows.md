# Independent evidence and acceptance workflows

NoticeBridge AI — private developer tools, November 2026.

**Scope:** Development/test evidence only. The workflows below do not authenticate an issuer, establish whether a notice is legally effective, infer whether someone is eligible, prove a PDF is complete or approve a deployment. PDF source material, reviewer comments and evaluation labels should remain on machines where the operator has permission to keep them.

## Prerequisites and trust boundaries

- Python 3.11+ and the existing NoticeBridge backend environment (PyMuPDF, Pydantic and the repository's declared dependencies).
- A saved comparison JSON produced with the unchanged comparison engine. Keep the **exact two PDF files** used to make it.
- Only accept source documents from verified issuer locations after **separate manual verification**. Hashes provide reproducibility and substitution detection, not publisher authentication.
- The native quote-checking path uses a **disposable subprocess** with explicit limits. It is not an operating-system sandbox. Do not expose this prototype directly to untrusted internet clients.
- Keep all evaluation cohorts, review packets, reviewer drafts and reports on private storage. Exports are explicitly selected, atomic, and never overwrite existing files.

## 1. Build an independent-review packet

The `noticebridge.review_cli` command-line entry point supports creating a randomized, source-bound review packet from the project review schemas. The reviewer browser is at `/independent-review.html` when using the multi-page Vite build. It opens only local packet and PDF files and verifies their SHA-256 fingerprints before allowing review.

Reviewers should assess the original and revised source pages independently, without seeing engine predictions. Review form submissions are strict JSON. Separate human reviews are reconciled with disagreements retained, not silently resolved by the order of answers. Record any later adjudication explicitly. A reviewer ID is not proof of an individual's identity.

Do not automatically mark an unreviewed item as correct, and do not treat a model-authored label as an independent human decision.

## 2. Register and freeze a private PDF corpus

The `noticebridge.corpus_cli` workflow accepts explicitly selected local PDF bytes and source metadata. It records the issuer/event family, download date, permissions and a SHA-256 fingerprint. A frozen evaluation cohort cannot share exact byte hashes or declared event families with the development cohort.

A near-duplicate analyzer is advisory: it uses native text and bounded similarity checks to flag review candidates. It cannot decide that two PDFs are semantically identical or that their issuing authorities are valid. Use it to send suspicious pairs to a human, not as automatic ground truth.

Never store private source PDFs in Git, and never invent retrieval dates or reuse permissions.

## 3. Inspect page coverage and quote consistency

```bash
cd backend
python -m noticebridge.page_coverage_cli comparison.json \
  --output page-atlas.json --summary-json

python -m noticebridge.evidence_integrity_cli comparison.json \
  original.pdf revised.pdf --output quote-audit.json --summary-json

python -m noticebridge.evidence_assurance_cli comparison.json \
  original.pdf revised.pdf --output combined-assurance.json --summary-json
```

The page atlas reports text-empty pages, OCR pages, unchecked images, source-linked findings, and the attention queue. It does not read PDF bytes; its data is projected conservatively from the comparison report.

The independent quote-audit subprocess reopens the actual PDFs and checks native quotations and source coordinates. OCR and unrecoverable text are flagged for manual review. Passing quote checks do not prove all text was recovered or the PDFs are official.

The combined assurance command verifies each PDF's fingerprint, merges the two inspections, preserves omissions due to queue and quote limits, and exports source-linked attention reasons **without the PDF quotations**. Add `--replay` to reproduce the original deterministic comparison first. The `--require-no-manual` option returns status `2` when any assessed quote needs review or a quote was skipped by the configured quote budget. It is not an issuer-authentication flag.

For every output, select a new `.json` destination in an existing private directory. Files are not overwritten. Summary output includes only aggregate counts and SHA-256 digests.

## 4. Compare a human-mapped revision series

The `noticebridge.revision_chain_cli` workflow checks adjacent source fingerprints and a **human-written mapping of the same requirement** across a series of notice comparisons. The browser explorer at `/revision-chain.html` can display revisions, supporting source role/page links, possible printed-value reversals, and cases that need reinspection.

A sequence of uploaded PDF files does not establish that the same issuer published them or that an intermediate publication was never missed. A printed value reverting to a previous value is a *reversion candidate*, not proof that a real-world deadline was officially changed and changed back.

## 5. Build a byte-bound local artifact inventory

```bash
python -m noticebridge.evidence_manifest_cli create \
  --output evidence-manifest.json \
  original_pdf=original.pdf \
  revised_pdf=revised.pdf \
  page_atlas=page-atlas.json \
  independent_assurance=combined-assurance.json

python -m noticebridge.evidence_manifest_cli check \
  --manifest evidence-manifest.json

python -m noticebridge.evidence_manifest_cli verify \
  --manifest evidence-manifest.json \
  original_pdf=original.pdf \
  revised_pdf=revised.pdf \
  page_atlas=page-atlas.json \
  independent_assurance=combined-assurance.json
```

The `check` action verifies the **saved structure only** and must not be presented as a fresh file read. The `verify` action rehashes exact local bytes in the specified order and compares them with the saved inventory. Both the source assurance's top-level fingerprints and the page atlas's nested document fingerprints are linked to the supplied PDFs.

If any input file changes, rerun the analysis and publish a *new* immutable inventory rather than editing the old one. An attacker who can replace all PDFs and the inventory at once is **not** stopped by the hashing scheme; a signed external trust root is out of scope.

## 6. Apply release gates without automating publication

The `noticebridge.release_gate_cli` workflow evaluates frozen corpus, independent reviews, comparison outcomes, source safety claims, question-answer citation metrics and exact CI evidence against an acceptance policy chosen before seeing held-out results. The HTML review dashboard at `/readiness.html` can inspect saved assessment snapshots locally.

A green gate report **never** implies release approval. CI runs must be checked on the exact candidate commit and remain separately reviewable. Unknown checks are not equivalent to successful checks. Owner actions for tagging, deployment, public submission and approvals remain manual.

## 7. Reproduce testing before integrating

In a complete checkout of the current repository (with prior chat patch applied), run:

```bash
cd backend
python -m compileall -q noticebridge
python -m pytest tests/test_review_wire.py tests/test_review_packets.py \
  tests/test_review_reconcile.py tests/test_review_cli.py
python -m pytest tests/test_corpus_registry.py tests/test_corpus_similarity.py \
  tests/test_corpus_store.py tests/test_corpus_process.py tests/test_corpus_cli.py
python -m pytest tests/test_evidence_integrity.py \
  tests/test_evidence_integrity_process.py tests/test_evidence_integrity_cli.py \
  tests/test_evidence_assurance.py tests/test_evidence_assurance_cli.py \
  tests/test_cross_evidence_assurance.py
python -m pytest tests/test_page_coverage.py tests/test_page_coverage_cli.py \
  tests/test_evidence_manifest.py tests/test_evidence_manifest_cli.py
python -m pytest tests/test_release_validation.py tests/test_release_gate.py \
  tests/test_release_gate_cli.py tests/test_revision_chain.py \
  tests/test_revision_chain_cli.py tests/test_change_timeline.py \
  tests/test_change_timeline_cli.py

cd ../frontend
npm ci
npm run build
npm run build:showcase
npm run test:e2e
```

Also run repository-standard linting, the existing Linux and Windows backend suites, and all browser Playwright jobs on an exact-head PR. The local development overlay lacks an independently cloned complete repository and all npm dependencies; passing isolated logic checks must not be described as proof of these complete integration gates.

## Attribution and manual publication

This package does not push, commit, comment, create a milestone or publish on GitHub. The project owner should inspect the patch and commit under their own actual authorship/attribution rules. Keep legally required AI-use disclosures; do not misrepresent work as entirely human-authored. The release candidate must pass checks and receive explicit owner approval before merging.
