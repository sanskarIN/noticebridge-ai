# Bounded text, Markdown, CSV, and DOCX ingestion

This is a backend foundation for the isolated advanced document AI branch. It
does not alter comparison, PDF extraction (native or OCR), existing
deterministic Q&A, upload routing, or the beta. It adds no dependency, network
service, persistence, file reads, model call, or export.

## Internal integration contract

Pass already admitted local bytes and a display basename to
`noticebridge.document_ingestion.ingest_document`. It accepts `.txt`,
`.md`/`.markdown`, `.csv`, and a restricted `.docx` profile. A saved
evidence replay can pass `expected_sha256` for an exact byte match. The result
contains the original byte SHA-256, filename, format, bounded ordered
passages, extracted character count, and document limitations. If data is
malformed, unsupported, empty, or over a limit, the whole call fails with a
safe `IngestionError.code`; it never returns an apparently complete partial
index. The filename is for display only and never used to open a file.

Every passage has an evidence ID bound to its original document fingerprint,
format, exact normalized source coordinate, and ID algorithm version. IDs
are stable when identical bytes are renamed within the same format. They
are not issuer signatures and do not prove authority or freshness. Render
filenames and document text as untrusted data, not executable HTML or model
instructions. `verify_quotation(document, evidence_id, quote, start=...)`
matches the literal text, optionally at an exact zero-based Unicode
code-point offset within that passage. It does not casefold, normalize
Unicode, reconstruct truncated content, or let a citation cross boundaries.

| Format | Coordinate and extraction |
| --- | --- |
| TXT | A one-based inclusive physical line range, after removing a UTF-8 BOM and mapping CRLF and lone CR to LF. Long individual lines have separate passages with zero-based offsets in the line. Nonblank line text and spaces are retained. |
| Markdown | Same source-line coordinates and literal text. Simple ATX heading paths are optional navigation metadata, not evidence. Markdown is not rendered; headings in fenced code are not promoted, and links are not fetched. |
| CSV | One raw normalized comma-delimited record per passage, with an inclusive physical line range and a separate one-based logical record ordinal. Blank records advance the ordinal but are not indexed. Quoted multiline cells, empty cells, and doubled quotes retain their boundaries; parsed fields are positional metadata. Formula-like input is inert text. |
| DOCX | Body paragraph ordinal or physical direct-table/row/cell ordinal, all one-based. Offsets refer to the extracted block, not compressed XML bytes. Limited UTF-8 WordprocessingML direct text runs, line breaks, tabs, hyperlink labels, and direct table cells only. No inferred page number, rendered layout, formula recalculation, OCR, drawings, footnotes, nested tables, external content, or tracked-change interpretation. |

The outer byte cap is 2 MiB; up to 1 Mi Unicode code points and 8,192
passages are extracted, each no longer than 4,096 code points. Text has a
physical line cap. CSV also limits rows, columns, and field size. DOCX uses a
plain ZIP with bounded member count and declared expansion, bounded
individual XML reads, and limits on XML nodes and nesting. The package
must have the expected internal Word body relationship and main content
type. Duplicate or ambiguous members, encrypted members, unsupported
compression, invalid member names, macro project entries, and DTD/custom
entity declarations are rejected. No archive member is written to disk, and
document relationships are never followed. These bounds are not a deployed
upload sandbox; the future API must apply admission limits and an isolation
policy before loading bytes.

## Next scope, not implemented here

Bridge this adapter and the existing isolated PDF extractor behind a common
upload request budget without changing what the existing PDF routes accept.
Keep mixed-document indexing, cached passages, and citations scoped to the
authorized conversation; formats that lack coverage must not be silently
treated as complete. Keep PDF's one-based page coordinates distinct from
the equivalent locations above. Preserving a date or table cell in TXT or
DOCX does not yet imply that the QA engine can correctly infer a deadline or
perform a calculation. Existing source evidence and policy boundaries
remain authoritative.
