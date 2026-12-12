# NoticeBridge AI

**Understand what changed. Know what to do. Verify the evidence.**

NoticeBridge AI is an open-source document comparison prototype for official notices. It compares two PDFs and produces **evidence-linked wording differences, conservative deadline/examination-date, fee, vacancy, eligibility-threshold/qualification/experience and instruction-modality checks, and optional bilingual OCR**.

> **Prototype, not an official verification service.** Document upload order is not proof of authority. Check deadlines, eligibility, and requirements against the issuing organization's official website. A report may miss changes and must not be used as the sole basis for an important decision.

**Beta:** `v1.0.0-beta` is a local, human-reviewed prototype. See the [beta notes](docs/releases/v1.0.0-beta.md) for supported use and known limits. The fictional showcase does not need an upload backend.

## What works now

- Two-PDF upload with per-file checks (10 MiB/PDF), **total ASGI request-body cap** (20 MiB plus 1 MiB framing), PDF type, encryption, and page-count checks. Upload reception is limited to **90 seconds** and **eight concurrent compare requests per API process**, before multipart parsing.
- A **browser-origin admission check** rejects cross-origin compare POSTs from unlisted origins before reading or spooling uploads. It accepts the two local Vite origins (`localhost:5173` and `127.0.0.1:5173`) and same-origin API requests (`localhost:8000` and `127.0.0.1:8000`); native clients without browser-origin metadata remain usable. This is not user authentication or a production internet-upload security boundary.
- Line-level PDF text extraction with **actual 1-based page references, source coordinates, and SHA-256 file fingerprints** from PyMuPDF. The API also reports per-document pages without extractable text and overall text-coverage status: all pages yielded text, partial, or inconclusive.
- **Evidence from simple ruled tables.** NoticeBridge compares native PDF rows with a label in one cell and a standalone date, INR amount, or supported schedule value in the next. The source highlight spans both cells in the same row.
- **Optional local OCR** for image-only pages and selected pages with garbled or incomplete embedded text (English + Hindi). Each document reports the selected pages and the pages that yielded OCR text. A limit of 12 attempts per document and a render-pixel ceiling bound work.
- **Mixed text and image coverage.** The results flag pages that have some selectable text but little text over a large image. Open the original page to inspect it, or use the selected-page OCR settings for that document. The JSON evidence report records the flagged page numbers.
- **PDF.js source preview with rotation/crop/UserUnit-aware evidence highlights**, rendered locally from the selected File without a CDN. The viewer transforms each source box through the PDF.js page viewport, verifies page dimensions and rotation, and suppresses highlights when geometry does not match. Browser regressions cover 0°, 90°, 180° and 270° pages, cropping and non-default units. Rendered bitmaps remain capped at 9 million physical pixels and 4096 pixels per dimension.
- Identical-text reconciliation, anchored value comparison, and globally ranked fuzzy proposals. Unique masked context in native text supports a matched text change. Fuzzy, duplicated-context, and OCR pairings stay possible and associated dates and fees stay uncertain. Conflicting calendar dates under the same label on one page are flagged for review.
- A separate correction can link to its original deadline or fee when the updated quote explicitly states a prior value and a replacement, and the earlier label and value match uniquely. Each link stays in the human review queue.
- **Structured consequential changes** alongside quoted evidence: deadlines, examination dates and correction-window dates/times, cutoff/schedule times, INR fees, bounded eligibility percentages/explicit ages, bounded educational qualifications, explicit experience durations normalized to months, explicit vacancy counts, and instruction modality (required/permitted/optional/prohibited). Qualification changes never infer degree equivalence, and experience changes never determine whether a person is eligible. A same-day deadline change from `5 PM` to `14:00` appears in **Review first** with links to both PDF quotes. Canonical values are emitted only for supported, unambiguous syntax; these records describe source wording, not legal effect or issuer authority.
- **Layout-noise reduction without semantic guessing.** Exact native 1↔2 line-wrap reflow can be suppressed when geometry and reconstructed text agree; surplus unchanged generic headers/footers can be suppressed only when repeated near the same page margin in both PDFs. Page-navigation furniture and tightly aligned split label/value continuations are handled conservatively, while changed wording, OCR, body text, distant lines, cross-page joins and ambiguous duplicates remain reviewable.
- Ambiguous dates like `01/02/2026` retain an `uncertain` outcome instead of assuming a date order. Supports English and Hindi written month names and Devanagari numerals.
- Printed formats such as `13th December 2026`, `Dec. 13th, 2026`, and `13-Dec-2026` retain their exact wording in the evidence. Compact ranges such as `13–15 December 2026` stay uncertain as a single deadline value.
- With explicit opt-in, an **experimental local Ollama model** can propose related unmatched passages. Each proposed pair references extracted source IDs in the same category and appears as a `possible_change`. The API verifies the source references before returning a proposal.
- Human-verification checklist next to the quoted evidence, plus source-text search and finding category, status, and review filters. Long reports show 20 findings per page. Open pages with missing extracted text from the coverage panel.
- Use **Compare source pages** on a paired finding to open both highlighted PDF pages in one dialog. The pages appear side by side on wide screens and stack on narrow screens.
- React/TypeScript comparison workspace with an English review interface, side-by-side evidence, and a local PDF.js viewer loaded on demand. **JSON and spreadsheet-safe CSV exports** include every finding and checklist selection regardless of the active filters. CSV carries source references, fingerprints, authority status and comparison coverage.
- Worker outputs undergo independent **structural provenance checks** in the API: the SHA-256 must match uploaded bytes, document roles and filenames cannot be swapped, evidence page references must be in range, and an AI suggestion cannot become a confirmed/official claim. This is not independent verification of the actual notice's authenticity.
- Stateless FastAPI endpoint with **disposable subprocess PDF/OCR workers**, 45-second native and 120-second OCR wall-clock deadlines, bounded per-process concurrency, Linux address-space ceilings (2 GiB), POSIX CPU/file/open-descriptor limits, no-cache responses, Pytest regression tests, and CI configuration. Worker stdout is captured in a private temporary file and read with a 64 MiB result limit. Opt-in local Ollama responses are streamed with a 64 KiB total byte cap.
- **Browser end-to-end tests** (Playwright/Chromium) cover live uploads, the API-free showcase, source highlighting, review priorities, and report export.
- A reproducible **fictional-notice regression benchmark** checks specific findings and evidence backing.
- A local-only [labeled evaluation tool](docs/labeled-evaluation.md) for evidence-pair precision/recall on operator-supplied PDFs. **Version-2 pinned-source manifests** record exact PDF SHA-256 fingerprints and declared label provenance; a non-overwriting helper preserves human labels. An explicit `--enable-ocr` option can evaluate scanned documents using local Tesseract while leaving experimental AI disabled. The report exposes OCR usage and extraction gaps. A representative, independently labeled real-world corpus does **not** yet exist.
- The local [release evaluation gate](docs/labeled-evaluation.md#freeze-the-deterministic-release-evaluation) verifies reconciled reviews and split isolation, then scores the held-out corpus against a recorded plan and thresholds.

## Local development

Requires Python 3.11+, Node 22+, and npm. CI uses the tested Python 3.12 constraint set in `backend/constraints-py312.txt` and npm's `frontend/package-lock.json`. The Python constraints pin versions, **not wheel hashes**, and do not claim reproducibility on every supported Python/OS combination. Local AI suggestions also require Ollama running on the **backend** at `127.0.0.1:11434` with `qwen2.5:3b` installed (or another installed model named by `NOTICEBRIDGE_LOCAL_MODEL`). The model feature sends only selected unmatched text passages to this loopback endpoint when explicitly enabled; keep the backend and Ollama instance trusted. Optional OCR requires Tesseract with English (`eng`) and Hindi (`hin`) language data available on the **backend** machine, and a supported PyMuPDF build. Check with `tesseract --list-langs`. Without it, leave OCR disabled: native PDF extraction and comparison still work.

```bash
python -m venv .venv
# Activate the environment (.venv/Scripts/activate on Windows; source .venv/bin/activate on macOS/Linux)
# For Python 3.12, reproduce the tested CI dependency set:
python -m pip install -c backend/constraints-py312.txt -e './backend[dev]'
python -m pip check
python backend/scripts/verify_python_constraints.py
python -m noticebridge
```

In a separate terminal:

```bash
cd frontend
npm ci
npm run dev
```

Open **http://127.0.0.1:5173**. API schema: **http://127.0.0.1:8000/docs**.

```bash
pytest -q backend/tests
ruff check backend
PYTHONPATH=backend python backend/benchmarks/evaluate.py
cd frontend && npm run build
# Optional live browser tests (after Tesseract setup if OCR is desired):
npx playwright install chromium
npm run test:e2e
```

## API

`POST /api/compare` accepts multipart fields `original` and `revised` (PDFs, maximum 10 MiB each, 80 pages each), plus optional `enable_ocr=true` and `enable_semantic=true` (both default to false; when supplied, use the exact text `true` or `false`). Each recognized multipart field may occur only once. File roles must contain uploads and options must be text fields. Unknown fields are rejected. Use `original_ocr_pages` and `revised_ocr_pages` for page-specific recovery, for example `1, 3-5`. Returns `documents`, `findings`, `impact_summaries`, `checklist`, `warnings`, `text_coverage`, `semantic_assistance`, and `verification_policy`. Each document reports `pages_with_text` and `pages_without_text`. Matched findings may include `field_changes` containing `kind`, original and revised raw/canonical values, parser confidence, and an outcome of `changed`, `same_value`, or `uncertain`. This is syntactic interpretation, **not official source verification**.

All evidence references point to source text extracted from the uploaded PDFs, including the extraction method (`native` or `ocr`) and page geometry. Both source locations are included when a passage is matched. The application has **no durable upload storage**, but FastAPI/Starlette multipart parsing **may temporarily spool uploads to local OS temporary files**. Deployments must secure temporary storage, server logs, networking, reverse proxies, and crash dumps. Do not upload private or confidential files to an untrusted hosted instance.

## Offline command-line comparison

Use a private output directory on a filesystem that supports the CLI’s exclusive hard-link publication step. exFAT does not support this; failure preserves the no-overwrite guarantee.

For reproducible comparisons without running a browser or HTTP server,
use the same isolated evidence engine locally:

```bash
python -m noticebridge.compare_cli original.pdf revised.pdf --output evidence.json
python -m noticebridge.verify_report evidence.json original.pdf revised.pdf
```

The command refuses to overwrite an existing file, writes a private
replay-verifiable report and prints only quote-free summary information.
Optional bounded OCR is explicit; local AI proposals are unavailable in this
deterministic CLI. See [the offline CLI guide](docs/offline-cli.md) for
cross-platform examples, atomic filesystem requirements and limitations.

## Verify a saved evidence report

After installing the backend, run the following command with the exported JSON
and the exact original and revised PDFs.

```bash
python -m noticebridge.verify_report noticebridge-evidence-report.json original.pdf revised.pdf
```

The command checks both SHA-256 fingerprints before parsing either file, then
replays the comparison in the local worker and checks the saved findings,
quotations, page coordinates, and coverage. Renaming a local PDF is fine when its
bytes match the export. A failed check exits with a nonzero status.

New reports record whether automatic OCR was enabled and which pages were
selected. The verifier uses those settings by default. For an older report,
pass `--ocr selected` if OCR was enabled only for selected pages, or
`--ocr automatic` if the automatic OCR checkbox was enabled. Use the same
NoticeBridge revision and OCR environment as the original comparison.

Replay accepts deterministic exports with experimental AI disabled. It verifies
the comparison engine fields without silently coercing JSON field types,
dropping unknown engine fields, or filling in missing fields. The only legacy
exception is an omitted automatic OCR setting. Browser export metadata
(`review`, `comparison_source`, and `exported_at`) is outside the replay
contract. Checklist selections express a reviewer's decisions; replay does not
authenticate those selections, export timestamps, or the issuer's authority.

## Explicit limitations

- **OCR is optional and fallible**: by default image-only PDFs produce warnings. OCR requires Tesseract and shares one limit of 12 page attempts per PDF. If a selected page yields no OCR text, it appears under pages without extracted text for manual inspection. Machine transcription may hallucinate or omit characters; OCR provenance lowers downstream confidence. There is no calibrated OCR confidence score.
- **Experimental local AI only**: explanations are rule-based; opt-in model suggestions are not proofs of meaning, accuracy, authority or document precedence. Invalid outputs and unavailable Ollama are explicitly reported without changing deterministic findings.
- **No verified authority resolution**: a revised filename or upload position cannot establish official precedence.
- **No open-ended semantic proof**: structured deadline/exam-date/fee/vacancy/eligibility/modality checks are deliberately narrow. Qualification canonicalization covers only an explicit allowlist of common printed degree/school-level forms; it does not infer equivalence, specialization, recognition or eligibility. Experience parsing requires explicit experience wording and does not infer applicability. The similarity matcher can still misalign duplicate headings or heavily rephrased statements. Local-AI pairings remain unverified proposals. Check every important finding against both sources.
- **Limited canonical value parsing**: clock comparisons use the times printed in the notice and retain any time-zone text as source context. Time-zone conversion, time ranges, and many local date or currency formats remain outside the parser.
- **PDF.js geometry limitations**: rotated and cropped pages are now supported when page dimensions, rotation and source coordinates can be reconciled. If the geometry disagrees, the viewer deliberately omits the marker. Complex PDF transformation matrices, unusual font placement and nonstandard pages still require manual inspection.
- **Local checklist sessions**: after reload, compare the same PDF pair and use **Restore checklist from JSON** to recover saved selections. Restore checks the source fingerprints and selected evidence before adding any selections. Protect [exports](docs/review-csv.md) that include sensitive source quotations.
- **Ambiguous dates**: dates are parsed conservatively. A numeric date with both first and second parts ≤12 and different is not interpreted as DD/MM or MM/DD. Month-name and ISO formats are safer. Not all language/date/amount formats are recognized.
- **Security**: frontend npm dependencies are pinned with an npm-generated package lock and CI runs `npm ci` for the production build and browser E2E. Python dependencies, advisories and the deployment environment still require separate review. Processing uses a disposable subprocess, restricted inherited environment, and hard wall-clock deadline. Unexpected worker input-pipe failures also terminate and reap the process tree; temporary upload storage failures produce explicit HTTP 503 errors, and disconnects release upload capacity. On POSIX, timeout kills the process group; on Windows, each real worker must be assigned to a kill-on-close **Job Object before any PDF bytes are supplied**, with a 2 GiB job/process memory ceiling and an eight-process limit. On timeout the job terminates its worker descendants; normal completion closes the job handle. Assignment failures abort processing rather than falling back to an uncontained worker. Temporary OS spooling is still used. These limits are **not an OS sandbox** and the app is **not hardened for hostile public internet uploads**. Deployments need OS isolation, disk/CPU quotas, authentication, proxy rate limits, monitoring and security review. Encrypted PDFs and >80-page PDFs are rejected.

## Roadmap

1. Independently evaluated semantic relationship analysis with provenance and issuer authority metadata; expand the experimental local proposals only after measured accuracy on a representative corpus.
2. OS-level sandboxing and worker memory/CPU budgets, plus better OCR quality evaluation and calibrated confidence when supported.
3. Semantic matching with structured LLM proposals and independent deterministic verification.
4. Broader source-highlight geometry regression and independent visual calibration; reviewed CSV export is implemented, while calendar export remains a future item.
5. Stronger adversarial testing, privacy/security hardening, and an accessible deployed demo.

See [engineering verification notes](docs/verification-matrix.md), the [security threat model](docs/security-threat-model.md), and the [Windows worker isolation guide](docs/windows-worker-isolation.md) for data boundaries, remaining P0 risks, test coverage and accepted limitations.

## Try the fictional showcase

Choose **Try a fictional notice** in the app to run the sample PDFs through
the live comparison API. The sample has a deadline that moved six days
earlier, a fee change and an ambiguous interview date.

The static showcase bundles the same PDFs and an engine-generated report.
It can run on a static host under a subdirectory and clearly labels the
saved comparison. Build it from `frontend`:

```bash
npm ci
npm run build:showcase
npm run preview -- --outDir dist-showcase
```

The build output is `frontend/dist-showcase/`. Verify that the PDFs and
report match the live worker by running
`python backend/benchmarks/generate_showcase.py --check` from the repository
root with the backend installed. The browser tests exercise real API runs,
source preview and export in the API-free build.
Passing browser CI runs also attach the tested files as the
`noticebridge-static-showcase` build artifact.

## Generate the basic fictional PDF pair

Generate two attractive **fictional** sample PDFs to demonstrate the changed-deadline/changed-fee workflow without using real applicants' documents or confusing anyone with an actual official notice:

```bash
PYTHONPATH=backend python backend/benchmarks/generate_demo.py --output demo-output
```

The generated documents have obvious "FICTIONAL" labeling and are deliberately not suitable for any actual application. Upload them in the UI, compare, click the source evidence and review the highlighted PDF source. The synthetic benchmark and Chromium browser tests are separate checks.

## GitHub Pages showcase deployment

The repository includes a **manual-only** GitHub Pages workflow for the fictional,
read-only showcase. It builds the same `showcase` mode exercised by CI and uploads
only `frontend/dist-showcase`.

Before the first deployment, configure the repository's Pages source to **GitHub
Actions**, then run **Deploy static showcase to GitHub Pages** from the Actions tab.
The workflow is intentionally not triggered by pushes or pull requests.

This Pages site is a demonstration surface only: it does **not** deploy the FastAPI
comparison backend, accept live PDF uploads, verify issuer authority, or turn the
fictional showcase into real-world accuracy evidence.

## Hackathon

Planned for **GenHacks 2026**, AI/Agentic Systems/Cybersecurity/Dev Tools track. Eligibility is student-only, ages 13+. The official overview/rules/schedule currently agree on **26 December 2026 at 5:00 PM EST** (rechecked 6 December 2026), while **25 December 2026** remains the internal submission target; verify the live form before submission. Required: public code, project description, up-to-3-minute embedded video, team and technology disclosures. See `docs/devpost-draft.md`.

## License

Apache-2.0. Contributions welcome through issues and pull requests.
