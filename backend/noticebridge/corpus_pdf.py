"""Disposable, bounded native PDF text lines for the local corpus demo only.

The process boundary is not an OS sandbox. Never use this with untrusted
PDFs or expose the experimental service. A citation is an extracted line,
not an issuer assertion, verbatim visual transcript, or raw byte offset.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import dataclass

import pymupdf

from .corpus_search_cli import _WORD, CorpusSource, _query_terms, _same_json
from .document_ingestion import MAX_SOURCE_BYTES, IngestionError
from .document_search import DocumentSearchError, _read_page_lines
from .document_search_process import (
    SearchWorkerError,
    _kill,
    _strict_json,
    _windows_job,
    _worker_environment,
)
from .worker_limits import apply_worker_limits

MAX_PDF_DOCUMENTS = 2
MAX_PDF_PAGES = 12
MAX_PDF_LINES = 1024
MAX_PDF_LINE_CHARS = 480
MAX_PDF_TEXT_BYTES = 64 * 1024
MAX_PDF_WORKER_OUTPUT = 256 * 1024
PDF_WORKER_SECONDS = 10
PDF_CITATION_SCHEMA = "noticebridge-pdf-line-citation-v1"
WORKER_SCHEMA = "noticebridge-native-pdf-lines-v2"
LAYOUT_UNITS_PER_POINT = 8
_MAX_LAYOUT_POINT = 100_000


class PdfWorkerUnavailable(RuntimeError):
    """Source-free parser, timeout or containment failure."""


@dataclass(frozen=True, slots=True)
class PdfLine:
    page: int
    line: int
    text: str
    origin: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class PdfLines:
    fingerprint: str
    page_count: int
    page_status: tuple[str, ...]
    lines: tuple[PdfLine, ...]

    @property
    def unindexed_pages(self) -> tuple[int, ...]:
        return tuple(number for number, status in enumerate(self.page_status, 1)
                     if status != "native_text")


def _checked_source(source: bytes) -> None:
    if type(source) is not bytes or not 0 < len(source) <= MAX_SOURCE_BYTES:
        raise IngestionError("source_size", "PDF must be nonempty and at most 2 MiB.")
    if not source.lstrip().startswith(b"%PDF-"):
        raise IngestionError("format", "The file is not a recognized PDF.")


def _layout_origin(x: float, y: float) -> tuple[int, int] | None:
    # Fixed-point coordinates keep the worker protocol compact and bounded.
    if (x, y) == (0, 0) or not all(abs(v) <= _MAX_LAYOUT_POINT for v in (x, y)):
        return None
    return round(x * LAYOUT_UNITS_PER_POINT), round(y * LAYOUT_UNITS_PER_POINT)


def _valid_layout_origin(value: object) -> bool:
    return value is None or (
        type(value) is list and len(value) == 2
        and all(type(n) is int and abs(n) <= _MAX_LAYOUT_POINT * LAYOUT_UNITS_PER_POINT
                for n in value)
    )


def _native_lines(source: bytes) -> dict:
    _checked_source(source)
    try:
        pdf = pymupdf.open(stream=source, filetype="pdf")
    except (ValueError, RuntimeError, OSError):
        raise IngestionError("invalid_pdf", "PDF is unreadable.") from None
    with pdf:
        if not pdf.is_pdf or pdf.is_encrypted or pdf.needs_pass:
            raise IngestionError("invalid_pdf", "Encrypted or unrecognized PDF.")
        pages = len(pdf)
        if not 1 <= pages <= MAX_PDF_PAGES:
            raise IngestionError("invalid_pdf", "PDF is outside the page limit.")
        lines = []
        text_size = 0
        page_status = []
        for page in pdf:
            content, truncated = _read_page_lines(page)
            page_size = sum(len(line.text.encode("utf-8")) for line in content)
            if (
                truncated
                or any(len(line.text) > MAX_PDF_LINE_CHARS for line in content)
                or len(lines) + len(content) > MAX_PDF_LINES
                or text_size + page_size > MAX_PDF_TEXT_BYTES
            ):
                page_status.append("extraction_limit")
            elif not content:
                page_status.append("no_native_text")
            else:
                page_status.append("native_text")
                lines.extend(
                    (page.number + 1, line.order + 1, line.text, _layout_origin(line.x, line.y))
                    for line in content
                )
                text_size += page_size
                continue
            page_status.extend(["not_examined"] * (pages - len(page_status)))
            lines.clear()
            break
    return {
        "schema": WORKER_SCHEMA,
        "sha256": hashlib.sha256(source).hexdigest(),
        "page_count": pages,
        "page_status": page_status,
        "lines": lines,
    }


def _worker_entry() -> int:
    apply_worker_limits(enable_ocr=False)
    try:
        result = _native_lines(sys.stdin.buffer.read(MAX_SOURCE_BYTES + 1))
        payload = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()
    except IngestionError:
        payload = b'{"error":"invalid_pdf"}'
    except (DocumentSearchError, OSError, RuntimeError, MemoryError, OverflowError, ValueError):
        payload = b'{"error":"unavailable"}'
    if len(payload) > MAX_PDF_WORKER_OUTPUT:
        payload = b'{"error":"unavailable"}'
    sys.stdout.buffer.write(payload)
    return 0


def _decode_worker(raw: bytes, expected_hash: str) -> PdfLines:
    invalid = PdfWorkerUnavailable("PDF text worker did not return valid source evidence.")
    if not 0 < len(raw) <= MAX_PDF_WORKER_OUTPUT:
        raise invalid
    try:
        result = _strict_json(raw)
    except SearchWorkerError:
        raise invalid from None
    if result == {"error": "invalid_pdf"}:
        raise IngestionError("invalid_pdf", "PDF is malformed, encrypted, or outside limits.")
    if (
        result.keys() != {"schema", "sha256", "page_count", "page_status", "lines"}
        or result["schema"] != WORKER_SCHEMA
        or result["sha256"] != expected_hash
        or type(result["page_count"]) is not int
        or not 1 <= result["page_count"] <= MAX_PDF_PAGES
        or type(result["page_status"]) is not list
        or type(result["lines"]) is not list
    ):
        raise invalid
    pages = result["page_count"]
    statuses = result["page_status"]
    rows = result["lines"]
    if len(statuses) != pages or not all(type(status) is str for status in statuses):
        raise invalid
    first_incomplete = next(
        (i for i, status in enumerate(statuses) if status != "native_text"), None
    )
    if first_incomplete is not None:
        if (
            rows or statuses[first_incomplete] not in ("no_native_text", "extraction_limit")
            or statuses[first_incomplete + 1:] != ["not_examined"] * (pages - first_incomplete - 1)
        ):
            raise invalid
        return PdfLines(expected_hash, pages, tuple(statuses), ())

    if not 0 < len(rows) <= MAX_PDF_LINES:
        raise invalid
    lines = []
    prior_page = prior_line = text_size = 0
    for row in rows:
        if (
            type(row) is not list or len(row) != 4
            or type(row[0]) is not int or not 1 <= row[0] <= pages
            or type(row[1]) is not int or not 1 <= row[1] <= MAX_PDF_LINES
            or type(row[2]) is not str or not 0 < len(row[2]) <= MAX_PDF_LINE_CHARS
            or row[2] != row[2].strip()
            or not _valid_layout_origin(row[3])
            or any(ord(ch) < 32 or 0xD800 <= ord(ch) <= 0xDFFF for ch in row[2])
        ):
            raise invalid
        page, line, value, origin = row
        if (page, line) not in ((prior_page, prior_line + 1), (prior_page + 1, 1)):
            raise invalid
        text_size += len(value.encode("utf-8"))
        if text_size > MAX_PDF_TEXT_BYTES:
            raise invalid
        lines.append(PdfLine(page, line, value, None if origin is None else (origin[0], origin[1])))
        prior_page, prior_line = page, line
    if prior_page != pages:
        raise invalid
    return PdfLines(expected_hash, pages, tuple(statuses), tuple(lines))


def extract_pdf_lines(source: bytes) -> PdfLines:
    """Run the same bounded native-text extractor in a short-lived process."""
    _checked_source(source)
    fingerprint = hashlib.sha256(source).hexdigest()
    try:
        with tempfile.TemporaryFile(mode="w+b") as output:
            process = subprocess.Popen(
                [sys.executable, "-B", "-m", "noticebridge.corpus_pdf"],
                stdin=subprocess.PIPE,
                stdout=output,
                stderr=subprocess.DEVNULL,
                env=_worker_environment(),
                start_new_session=os.name == "posix",
            )
            job = _windows_job(process)
            try:
                try:
                    process.communicate(input=source, timeout=PDF_WORKER_SECONDS)
                except BaseException as exc:
                    if job is None or not job.terminate():
                        _kill(process)
                    try:
                        process.communicate(timeout=2)
                    except (subprocess.TimeoutExpired, OSError):
                        pass
                    if isinstance(exc, subprocess.TimeoutExpired):
                        raise PdfWorkerUnavailable(
                            "PDF text worker exceeded its deadline."
                        ) from None
                    raise
                if process.returncode:
                    raise PdfWorkerUnavailable("PDF text worker failed.")
                output.seek(0)
                raw = output.read(MAX_PDF_WORKER_OUTPUT + 1)
            finally:
                if job is not None:
                    job.close()
    except (OSError, SearchWorkerError):
        raise PdfWorkerUnavailable("PDF text worker could not start.") from None
    return _decode_worker(raw, fingerprint)


def _pdf_name(filename: str) -> bool:
    return (
        type(filename) is str and 4 < len(filename) <= 200 and filename.lower().endswith(".pdf")
        and bool(filename[:-4].strip())
        and not any(
            ch in "/\\:" or unicodedata.category(ch) in {"Cc", "Cf", "Cs"}
            for ch in filename
        )
    )


def _citation(slot: int, source: CorpusSource, document: PdfLines, line: PdfLine) -> dict:
    identity = f"{document.fingerprint}:{line.page}:{line.line}:{line.text}".encode()
    return {
        "schema": PDF_CITATION_SCHEMA,
        "source_slot": slot,
        "filename": source.filename,
        "sha256": document.fingerprint,
        "format": "pdf",
        "evidence_id": "nbpdf1_" + hashlib.sha256(identity).hexdigest(),
        "location": {"kind": "pdf_text_line", "page": line.page, "line": line.line},
        "extraction_method": "native_text_layer",
        "quote": line.text,
    }


def _read_pdf_corpus(sources: tuple[CorpusSource, ...]) -> tuple[PdfLines, ...]:
    if (
        not 1 <= len(sources) <= MAX_PDF_DOCUMENTS
        or not all(_pdf_name(source.filename) for source in sources)
    ):
        raise IngestionError("format", "Select one or two PDFs; do not mix formats.")
    for source in sources:
        _checked_source(source.content)
    if len({hashlib.sha256(source.content).hexdigest() for source in sources}) != len(sources):
        raise IngestionError("duplicate", "Do not select the same PDF twice.")
    return tuple(extract_pdf_lines(source.content) for source in sources)


def search_pdf_corpus(sources: tuple[CorpusSource, ...], question: str) -> dict:
    """Return bounded source lines or abstain; never invoke OCR or inference."""
    terms = _query_terms(question)
    documents = _read_pdf_corpus(sources)
    incomplete = any(document.unindexed_pages for document in documents)
    hits = []
    if terms and not incomplete:
        for slot, (source, document) in enumerate(zip(sources, documents, strict=True), 1):
            for line in document.lines:
                # Reuse exact lexical token boundaries, not aliases or OCR confidence.
                words = _WORD.findall(line.text.casefold())
                if terms.issubset(words):
                    hits.append((len(words), slot, line.page, line.line, source, document, line))
    selected = sorted(hits, key=lambda item: item[:4])[:5]
    return {
        "schema": "noticebridge-lexical-evidence-v1",
        "status": "excerpts" if selected else "abstain",
        "reason": None if selected else (
            "pdf_text_incomplete" if incomplete else
            "no_full_term_match" if terms else "no_search_terms"
        ),
        "sources": [
            {
                "source_slot": slot, "filename": source.filename,
                "sha256": document.fingerprint, "format": "pdf",
                "page_count": document.page_count,
                "page_status": list(document.page_status),
                "unindexed_pages": list(document.unindexed_pages),
            }
            for slot, (source, document) in enumerate(zip(sources, documents, strict=True), 1)
        ],
        "citations": [
            _citation(slot, source, doc, line) for _, slot, _, _, source, doc, line in selected
        ],
        "limitations": [
            "Extracted native PDF text lines only; whitespace may differ from the visual PDF.",
            "No OCR, model, image/annotation review, generated answer, or authority check.",
        ],
    }


def replay_pdf_citation(sources: tuple[CorpusSource, ...], citation: object) -> bool:
    """Reopen the exact original source bytes and compare every citation field."""
    if type(citation) is not dict or citation.get("schema") != PDF_CITATION_SCHEMA:
        return False
    slot = citation.get("source_slot")
    if type(slot) is not int or not 1 <= slot <= min(len(sources), MAX_PDF_DOCUMENTS):
        return False
    source = sources[slot - 1]
    if (
        not _pdf_name(source.filename) or type(source.content) is not bytes
        or not 0 < len(source.content) <= MAX_SOURCE_BYTES
        or citation.get("sha256") != hashlib.sha256(source.content).hexdigest()
    ):
        return False
    try:
        document = extract_pdf_lines(source.content)
    except (IngestionError, PdfWorkerUnavailable):
        return False
    return any(
        _same_json(_citation(slot, source, document, line), citation) for line in document.lines
    )


if __name__ == "__main__":
    raise SystemExit(_worker_entry())
