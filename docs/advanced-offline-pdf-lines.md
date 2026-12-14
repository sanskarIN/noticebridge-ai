# Offline PDF-line evidence adapter (fictional fixtures only)

This is a local source candidate, not a route or demo upload option.
The existing experimental browser/API still rejects PDFs. Native parser
process isolation is not a security sandbox; do not pass real, sensitive,
external, or otherwise untrusted PDFs into this adapter. Inspecting native
parser containment is a separate requirement before any upload integration.

The adapter accepts one or two explicitly supplied PDFs, no more than 2 MiB
and 12 pages per source. Zero-text, truncated, long-line or index-limit pages
cause conservative whole-search abstention. A worker terminates at the first
incomplete page, marks later pages `not_examined`, and returns no extracted
lines from that PDF. The result distinguishes `no_native_text`,
`extraction_limit`, `not_examined`, and successfully extracted
`native_text`; the latter does not mean images or all layout are covered.
No text in images, embedded objects, attachments or annotations is searched.
An existing PDF text layer may itself have come from prior OCR; the adapter
cannot establish that layer's origin. Malformed, encrypted and over-page-count documents are rejected.

The isolated worker reuses the existing native PDF line extraction and runs
with a short wall deadline, the existing allowlisted worker environment and
existing platform process/resource controls. Line count (1,024), line length
(480 characters), combined text bytes (64 KiB per PDF) and inspected worker
response (256 KiB) are capped. The child receives exact PDF bytes on stdin;
the response passes through a private temporary file and parser stderr is
discarded. This does not establish memory-only handling, secure deletion, or
hard isolation of untrusted native code. There is no external API, model,
OCR, network inference, upload support, or public deploy.

## What a citation means

A match is one whitespace-normalized line from the extracted native text,
with all significant lexical terms on that same line. The citation gives a
1-based **PDF page index** and **extracted text line ordinal**, not a printed
line number, visual coordinate, or raw PDF byte offset. Candidate excerpts
remain separate when sources conflict; this is not a complete search,
issuer attestation, factual synthesis or semantic entailment.

`replay_pdf_citation(sources, citation)` repeats isolated extraction from the
original selected bytes and verifies the entire versioned citation (slot,
filename, SHA-256, extracted page/line/quote and evidence ID). This proves
literal replay of a citation, not that it was the right answer or that all
other sources were covered. Use the same extractor/runtime to reproduce
normalized text exactly.

## Reproduce only the fictional checks

```sh
cd backend
python -m unittest discover -s tests -p test_corpus_pdf.py -v
```

The test creates fictional PDFs in memory and checks a positive page-two
deadline, conflicting source, unrelated-question abstention, blank and
truncated-page abstention, corruption/empty/encrypted/page-cap rejection,
citation tampering, timeout cleanup, and unchanged PDF upload rejection.

## Narrow closing-time decision experiment

The separate offline command below inspects only explicitly labelled or
unqualified application closing-time lines in one or two trusted fixture PDFs.

    python -B -m noticebridge.pdf_closing_time original.pdf revised.pdf

It searches all extracted lines before picking citations. An explicit value
requires a compatible statement from every supplied PDF and no unmatched
application-related deadline line. A date alone, an invalid clock/calendar date,
a document without a recognized closing time, or an incomplete page cannot
support a single answer. Known disagreement returns two contrasting
citations, never a chosen winner. The clock is normalized to 24-hour notation;
zone strings are preserved as printed without inference or conversion.
Different date values with the same clock are not a conflict for this narrow
time-of-day question. The adapter does not interpret corrections, conditions,
eligibility, implicit dates, or arbitrary natural-language questions.
Citations only identify extracted native-text lines and can be replayed using
the original bytes. The public showcase and upload endpoints are unchanged.
