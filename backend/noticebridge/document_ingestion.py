"""Bounded, local source passages for text, Markdown, CSV and Word documents.

This does not render markup, invoke applications, follow links, index documents
globally, or replace the separately isolated PDF extraction pipelines.
"""

import csv
import hashlib
import io
import json
import re
import stat
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import asdict, dataclass, replace
from typing import Literal

DocumentFormat = Literal["txt", "markdown", "csv", "docx"]
ExtractionMethod = Literal["utf8_text", "markdown_source", "csv_record", "docx_body"]
LocationKind = Literal["lines", "csv_record", "docx_paragraph", "docx_table_cell"]

MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_EXTRACTED_CHARS = 1024 * 1024
MAX_PASSAGES = 8192
MAX_PASSAGE_CHARS = 4096
MAX_TEXT_LINES = 24_000
MAX_CSV_RECORDS = 8000
MAX_CSV_COLUMNS = 128
MAX_CSV_FIELD_CHARS = 2048
MAX_DOCX_MEMBERS = 128
MAX_DOCX_EXPANDED_BYTES = 16 * 1024 * 1024
MAX_DOCX_XML_BYTES = 4 * 1024 * 1024
MAX_DOCX_XML_NODES = 40_000
MAX_DOCX_XML_DEPTH = 64

_EXTENSIONS: dict[str, DocumentFormat] = {
    "txt": "txt",
    "md": "markdown",
    "markdown": "markdown",
    "csv": "csv",
    "docx": "docx",
}
_METHODS: dict[DocumentFormat, ExtractionMethod] = {
    "txt": "utf8_text",
    "markdown": "markdown_source",
    "csv": "csv_record",
    "docx": "docx_body",
}
_BAD_FILENAME = re.compile(r"[/\\:\x00-\x1f\x7f\ud800-\udfff]")
_BAD_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MD_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*)|$)")
_MD_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_XML_DECLARATION_FORBIDDEN = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_WORD_NAMESPACES = (
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "http://purl.oclc.org/ooxml/wordprocessingml/main",
)
_CT_NS = "{http://schemas.openxmlformats.org/package/2006/content-types}"
_RELS_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_DOCUMENT_ROLE = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
    "http://purl.oclc.org/ooxml/officeDocument/relationships/officeDocument",
)
_WORD_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
)


class IngestionError(ValueError):
    """Safe error code/message, without input contents, filename, or parser details."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class SourceLocation:
    """Locations are 1-based except offset within a normalized text block."""

    kind: LocationKind
    start_line: int | None = None
    end_line: int | None = None
    record: int | None = None
    paragraph: int | None = None
    table: int | None = None
    row: int | None = None
    cell: int | None = None
    offset: int = 0


@dataclass(frozen=True, slots=True)
class IngestedPassage:
    evidence_id: str
    sequence: int
    text: str
    extraction_method: ExtractionMethod
    location: SourceLocation
    heading_path: tuple[str, ...] = ()
    fields: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class IngestedDocument:
    filename: str
    sha256: str
    format: DocumentFormat
    passages: tuple[IngestedPassage, ...]
    indexed_characters: int
    warnings: tuple[str, ...] = ()


class _Collector:
    def __init__(self, sha256: str, document_format: DocumentFormat):
        self.sha256 = sha256
        self.format = document_format
        self.characters = 0
        self.passages: list[IngestedPassage] = []

    def add(
        self,
        text: str,
        location: SourceLocation,
        *,
        heading_path: tuple[str, ...] = (),
        fields: tuple[str, ...] | None = None,
    ) -> None:
        if not text.strip():
            return
        if _BAD_TEXT.search(text):
            raise IngestionError("encoding", "Document contains unsupported text controls.")
        if self.characters + len(text) > MAX_EXTRACTED_CHARS:
            raise IngestionError("extraction_limit", "Document exceeds the extracted text limit.")
        for offset in range(0, len(text), MAX_PASSAGE_CHARS):
            if len(self.passages) >= MAX_PASSAGES:
                raise IngestionError("extraction_limit", "Document exceeds the passage limit.")
            local = replace(location, offset=offset)
            provenance = json.dumps(asdict(local), sort_keys=True, separators=(",", ":"))
            fingerprint = hashlib.sha256(
                f"noticebridge-ingestion/v1\0{self.sha256}\0{self.format}\0{provenance}".encode()
            ).hexdigest()
            self.passages.append(
                IngestedPassage(
                    evidence_id=f"nbi1_{fingerprint}",
                    sequence=len(self.passages) + 1,
                    text=text[offset : offset + MAX_PASSAGE_CHARS],
                    extraction_method=_METHODS[self.format],
                    location=local,
                    heading_path=heading_path,
                    fields=fields,
                )
            )
        self.characters += len(text)


def _decode(source: bytes) -> str:
    try:
        text = source.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise IngestionError("encoding", "Document text must use UTF-8.") from None
    if _BAD_TEXT.search(text):
        raise IngestionError("encoding", "Document contains unsupported text controls.")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _lines(text: str) -> list[str]:
    # Split only physical newlines; U+0085 and U+2028 are source characters.
    lines = text.split("\n")
    if text.endswith("\n"):
        lines.pop()  # A terminal newline ends the last line, not a new empty one.
    if len(lines) > MAX_TEXT_LINES:
        raise IngestionError("extraction_limit", "Document exceeds the physical line limit.")
    return lines


def _text_passages(text: str, collector: _Collector) -> None:
    lines = _lines(text)
    headings: list[tuple[int, str]] = []
    fence: str | None = None
    pending: list[str] = []
    first = 0
    chars = 0

    def flush() -> None:
        nonlocal chars
        if pending:
            collector.add(
                "\n".join(pending),
                SourceLocation("lines", start_line=first, end_line=first + len(pending) - 1),
                heading_path=tuple(heading for _, heading in headings),
            )
        pending.clear()
        chars = 0

    for number, line in enumerate(lines, 1):
        if collector.format == "markdown":
            marker = _MD_FENCE.fullmatch(line)
            if marker:
                symbols, suffix = marker.groups()
                if fence is None and (symbols[0] != "`" or "`" not in suffix):
                    fence = symbols
                elif (
                    fence is not None
                    and symbols[0] == fence[0]
                    and len(symbols) >= len(fence)
                    and not suffix.strip()
                ):
                    fence = None
                # Retain the original fence as text. It is never interpreted by an engine.
            heading = _MD_HEADING.match(line) if fence is None and marker is None else None
            if heading:
                flush()
                marks, label = heading.groups()
                level = len(marks)
                label = (label or "").rstrip(" \t")
                prefix = label.rstrip("#")
                if prefix != label and (not prefix or prefix[-1] in " \t"):
                    label = prefix.rstrip(" \t")
                # This is display metadata only, not the source quote.
                headings = [(n, item) for n, item in headings if n < level]
                if label:
                    headings.append((level, label[:MAX_PASSAGE_CHARS]))
                collector.add(
                    line,
                    SourceLocation("lines", start_line=number, end_line=number),
                    heading_path=tuple(item for _, item in headings),
                )
                continue
        if not line.strip():
            flush()
            continue
        if pending and chars + len(line) + 1 > MAX_PASSAGE_CHARS:
            flush()
        if not pending:
            first = number
        pending.append(line)
        chars += len(line) + (len(pending) > 1)
    flush()


def _csv_passages(text: str, collector: _Collector) -> None:
    lines = _lines(text)
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    end_line = 0
    try:
        for record, fields in enumerate(reader, 1):
            start_line, end_line = end_line + 1, reader.line_num
            if record > MAX_CSV_RECORDS:
                raise IngestionError("extraction_limit", "CSV exceeds the record limit.")
            if not fields:
                continue
            quote = "\n".join(lines[start_line - 1 : end_line])
            if (
                len(fields) > MAX_CSV_COLUMNS
                or len(quote) > MAX_PASSAGE_CHARS
                or any(len(field) > MAX_CSV_FIELD_CHARS for field in fields)
            ):
                raise IngestionError("extraction_limit", "CSV exceeds the row or field limit.")
            collector.add(
                quote,
                SourceLocation(
                    "csv_record", start_line=start_line, end_line=end_line, record=record
                ),
                fields=tuple(fields),
            )
    except csv.Error:
        raise IngestionError("invalid_csv", "CSV has an unsupported or malformed record.") from None


def _read_xml(archive: zipfile.ZipFile, name: str) -> ET.Element:
    item = archive.getinfo(name)
    if not 0 < item.file_size <= MAX_DOCX_XML_BYTES:
        raise IngestionError("extraction_limit", "Word body XML exceeds the member limit.")
    with archive.open(item) as stream:
        raw = stream.read(MAX_DOCX_XML_BYTES + 1)
    if len(raw) != item.file_size or len(raw) > MAX_DOCX_XML_BYTES:
        raise IngestionError("invalid_docx", "Word XML does not match its declared member size.")
    text = _decode(raw)
    if _XML_DECLARATION_FORBIDDEN.search(text):
        raise IngestionError("invalid_docx", "Word XML declarations or custom entities are unsafe.")
    nodes = depth = 0
    events = ET.iterparse(io.StringIO(text), events=("start", "end"))
    for event, _ in events:
        if event == "start":
            nodes += 1
            depth += 1
            if nodes > MAX_DOCX_XML_NODES or depth > MAX_DOCX_XML_DEPTH:
                raise IngestionError("extraction_limit", "Word XML exceeds structural limits.")
        else:
            depth -= 1
    return events.root


def _validate_docx(archive: zipfile.ZipFile) -> ET.Element:
    members = archive.infolist()
    if len(members) > MAX_DOCX_MEMBERS:
        raise IngestionError("extraction_limit", "Word archive exceeds the file count limit.")
    expanded = 0
    names: set[str] = set()
    for member in members:
        name = member.orig_filename
        key = name.casefold().rstrip("/")
        if (
            not name
            or "\\" in name
            or ":" in name
            or name.startswith("/")
            or any(piece in ("", ".", "..") for piece in name.rstrip("/").split("/"))
            or re.search(r"[\x00-\x1f\x7f]", name)
            or key in names
            or stat.S_ISLNK(member.external_attr >> 16)
            or member.flag_bits & 1
            or member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
            or key.endswith("/vbaproject.bin")
        ):
            raise IngestionError("invalid_docx", "Word archive contains unsupported members.")
        names.add(key)
        expanded += member.file_size
        if expanded > MAX_DOCX_EXPANDED_BYTES:
            raise IngestionError(
                "extraction_limit", "Word archive exceeds the expanded size limit."
            )
    types = _read_xml(archive, "[Content_Types].xml")
    rels = _read_xml(archive, "_rels/.rels")
    main_types = [
        node.get("ContentType")
        for node in types.findall(f"{_CT_NS}Override")
        if node.get("PartName") == "/word/document.xml"
    ]
    main_links = [
        node for node in rels.findall(f"{_RELS_NS}Relationship")
        if node.get("Type") in _DOCUMENT_ROLE
    ]
    if (
        types.tag != f"{_CT_NS}Types"
        or rels.tag != f"{_RELS_NS}Relationships"
        or main_types != [_WORD_CONTENT_TYPE]
        or len(main_links) != 1
        or main_links[0].get("Target") not in ("word/document.xml", "/word/document.xml")
        or main_links[0].get("TargetMode", "Internal") != "Internal"
    ):
        raise IngestionError("invalid_docx", "Archive is not a supported Word document package.")
    return _read_xml(archive, "word/document.xml")


def _paragraph_text(paragraph: ET.Element, namespace: str) -> str:
    parts = []
    runs = (f"{namespace}r", f"{namespace}hyperlink")
    for container in paragraph:
        if container.tag not in runs:
            continue
        segments = container.findall(f"{namespace}r") if container.tag == runs[1] else [container]
        for segment in segments:
            for node in segment:
                if node.tag == f"{namespace}t":
                    parts.append(node.text or "")
                elif node.tag == f"{namespace}tab":
                    parts.append("\t")
                elif node.tag in (f"{namespace}br", f"{namespace}cr"):
                    parts.append("\n")
    return "".join(parts).replace("\r\n", "\n").replace("\r", "\n")


def _docx_locations(
    body: ET.Element, namespace: str
) -> Iterator[tuple[str, SourceLocation]]:
    paragraph = table = 0
    for node in body:
        if node.tag == f"{namespace}p":
            paragraph += 1
            yield _paragraph_text(node, namespace), SourceLocation(
                "docx_paragraph", paragraph=paragraph
            )
        elif node.tag == f"{namespace}tbl":
            table += 1
            for row_index, row in enumerate(node.findall(f"{namespace}tr"), 1):
                for cell_index, cell in enumerate(row.findall(f"{namespace}tc"), 1):
                    text = "\n".join(
                        _paragraph_text(part, namespace)
                        for part in cell.findall(f"{namespace}p")
                    )
                    yield text, SourceLocation(
                        "docx_table_cell", table=table, row=row_index, cell=cell_index
                    )


def _docx_passages(source: bytes, collector: _Collector) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(source)) as archive:
            document = _validate_docx(archive)
        namespace = next(
            (
                f"{{{name}}}"
                for name in _WORD_NAMESPACES
                if document.tag == f"{{{name}}}document"
            ),
            None,
        )
        if namespace is None:
            raise IngestionError("invalid_docx", "Word document XML has an unsupported root.")
        bodies = document.findall(f"{namespace}body")
        if len(bodies) != 1:
            raise IngestionError("invalid_docx", "Word document must contain one body.")
        for text, location in _docx_locations(bodies[0], namespace):
            collector.add(text, location)
    except (
        KeyError, OSError, RuntimeError, EOFError, UnicodeError,
        ET.ParseError, zipfile.BadZipFile, zlib.error,
    ):
        raise IngestionError("invalid_docx", "Word package is malformed or unsupported.") from None


def ingest_document(
    source: bytes, *, filename: str, expected_sha256: str | None = None
) -> IngestedDocument:
    """Extract bounded non-PDF passages, with no filesystem or network access.

    Invalid or over-limit inputs fail entirely, not as apparently complete
    partial documents. Filename is display metadata only, never opened.
    """
    if type(source) is not bytes or not 0 < len(source) <= MAX_SOURCE_BYTES:
        raise IngestionError("source_size", "Document must be nonempty and at most 2 MiB.")
    if (
        type(filename) is not str
        or not 0 < len(filename) <= 200
        or _BAD_FILENAME.search(filename)
    ):
        raise IngestionError("filename", "Document display name is invalid.")
    basename, dot, extension = filename.rpartition(".")
    document_format = _EXTENSIONS.get(extension.lower()) if dot and basename.strip() else None
    if document_format is None:
        raise IngestionError("format", "Use a TXT, Markdown, CSV, or DOCX document.")
    digest = hashlib.sha256(source).hexdigest()
    if expected_sha256 is not None and (
        type(expected_sha256) is not str or expected_sha256 != digest
    ):
        raise IngestionError("fingerprint", "Document fingerprint does not match saved evidence.")
    collector = _Collector(digest, document_format)
    warnings: tuple[str, ...] = ()
    if document_format == "docx":
        if not source.startswith(b"PK\x03\x04"):
            raise IngestionError("invalid_docx", "Word source must be a plain ZIP package.")
        _docx_passages(source, collector)
        warnings = (
            "Only supported Word body text is indexed; pagination, drawings, footnotes, "
            "embedded objects and tracked changes are not interpreted.",
        )
    else:
        prefix = source.removeprefix(b"\xef\xbb\xbf").lstrip()
        if prefix.startswith((b"%PDF-", b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
            raise IngestionError("format", "Binary documents cannot be ingested as text.")
        text = _decode(source)
        if document_format == "csv":
            _csv_passages(text, collector)
        else:
            _text_passages(text, collector)
    if not collector.passages:
        raise IngestionError("no_text", "Document contains no supported extractable text.")
    return IngestedDocument(
        filename, digest, document_format, tuple(collector.passages), collector.characters, warnings
    )


def verify_quotation(
    document: IngestedDocument, evidence_id: str, quote: str, *, start: int | None = None
) -> bool:
    """Verify a literal quote within one bounded passage, optionally at an exact offset."""
    if type(quote) is not str or len(quote) > MAX_PASSAGE_CHARS or not quote.strip():
        return False
    for passage in document.passages:
        if passage.evidence_id == evidence_id:
            if start is None:
                return quote in passage.text
            return type(start) is int and start >= 0 and passage.text.startswith(quote, start)
    return False
