# Offline mixed-format evidence search

Run from a backend install:

```sh
python -m noticebridge.corpus_search_cli --question "Orchid enrolment" \
  --limit 4 notice.txt guide.md schedule.csv memo.docx
```

Only explicitly listed local files are read. TXT, Markdown, CSV and the bounded
DOCX body profile can be combined in one request; existing PDF search stays
separate. This command has no web endpoint, persistent sessions, database,
model, network provider, OCR, or text generation. No files are scanned from
the surrounding directory. File scope, including symlink targets, is the
caller's responsibility; this CLI is not a sandbox for hostile shared paths.

Success prints one JSON object. Its status is `excerpts` (candidate evidence,
not a factual answer) or `abstain`. Every selected passage contains every
non-stopword query token in that **one** passage; among eligible passages,
shorter ones rank first with document order and passage order breaking ties.
Negation, synonyms, numeric/date reasoning, contradictions and source
authority are not evaluated. No match does not establish nonexistence.
Match tokens are Unicode case-folded; the cited quotes are not altered by
the matcher. Filenames and text remain untrusted data.

A citation contains request-local source slot, display filename, SHA-256
of original bytes, format, extraction method, original normalized passage
coordinates, stable evidence ID, and exact quote plus half-open Unicode
code-point offsets within that passage. Independently re-ingest the original
bytes while passing the cited fingerprint and use `verify_quotation` with
the cited evidence ID and start. A hash establishes byte identity, not
authenticity. Word pagination and unsupported content are not inferred.

The aggregate limits are eight files, 4 MiB of source bytes, 1 Mi Unicode
code points and 8,192 passages; per-format limits still apply. Malformed
or oversized files fail the complete request without partial JSON. At most
eight passages are printed, each bounded by the ingestion limit. Use only
writable/private destinations for stdout capture: the export includes quoted
content, names and fingerprints, and the question may appear in shell history.

## Verify a saved citation

Save a single item from the search result's `citations` array as JSON.
Retain the explicit sources in their same order. For example:

```sh
python -m noticebridge.corpus_search_cli --verify-citation citation.json \\
  notice.txt guide.md schedule.csv memo.docx
```

The receipt is versioned. Replay checks the source slot, name and original byte
fingerprint, re-extracts only that source, and checks every citation field
including the exact quote, offsets and format coordinate. It does not certify
other source slots, the original search/query, authenticity or factual support.
Only `schema` and `verified` are printed. Exit 0 means exact match, 1 means
mismatch, and 2 means malformed, ambiguous, oversized or unreadable inputs.
