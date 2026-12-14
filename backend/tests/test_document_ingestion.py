"""Synthetic format, limit, and quotation-replay contracts."""

import hashlib
import io
import socket
import warnings
import zipfile
import zlib

import pytest

from noticebridge import document_ingestion as ingestion
from noticebridge.document_ingestion import IngestionError, ingest_document, verify_quotation

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
TYPES = (
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    "</Types>"
)
MAIN_REL = (
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
    'officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
)
RELATIONSHIPS = (
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    + MAIN_REL
    + "</Relationships>"
)
EXTERNAL_MAIN = RELATIONSHIPS.replace(
    'Target="word/document.xml"', 'Target="https://example.invalid/" TargetMode="External"'
)
DUPLICATE_MAIN = RELATIONSHIPS.replace("</Relationships>", MAIN_REL + "</Relationships>")


def package(
    body="<w:p><w:r><w:t>release notice</w:t></w:r></w:p>",
    *,
    types=TYPES,
    relations=RELATIONSHIPS,
    extras=(),
    xml=None,
):
    if xml is None:
        xml = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{W}">'
        xml += f"<w:body>{body}</w:body></w:document>"
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, value in (
            ("[Content_Types].xml", types),
            ("_rels/.rels", relations),
            ("word/document.xml", xml),
            *extras,
        ):
            archive.writestr(name, value)
    return stream.getvalue()


def rejected(source, filename, code):
    with pytest.raises(IngestionError) as err:
        ingest_document(source, filename=filename)
    assert err.value.code == code
    assert filename not in str(err.value)
    return err.value


def test_txt_normalization_and_physical_line_replay():
    raw = b"\xef\xbb\xbf  Deadline 10 May \r\nSubmit before noon.\r\n\r\nOriginal\rEND"
    normalized = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    doc = ingest_document(raw, filename="Notice–alpha.TXT")
    assert doc.sha256 == hashlib.sha256(raw).hexdigest()
    assert doc.filename == "Notice–alpha.TXT" and doc.format == "txt"
    assert [p.sequence for p in doc.passages] == [1, 2]
    assert [(p.location.start_line, p.location.end_line) for p in doc.passages] == [(1, 2), (4, 5)]
    for p in doc.passages:
        assert p.extraction_method == "utf8_text"
        assert p.text == "\n".join(lines[p.location.start_line - 1 : p.location.end_line])
    assert doc.indexed_characters == sum(len(p.text) for p in doc.passages)
    assert doc.passages[0].text.startswith("  Deadline 10 May \n")


def test_exact_fingerprint_and_literal_unicode_quotes():
    raw = "Notice: e\u0301 date 10 May.\nNext line".encode()
    one = ingest_document(raw, filename="a.txt")
    renamed = ingest_document(raw, filename="b.txt", expected_sha256=one.sha256)
    other = ingest_document(raw.replace(b"\n", b"\r\n"), filename="b.txt")
    p = one.passages[0]
    assert renamed.passages == one.passages and other.sha256 != one.sha256
    assert other.passages[0].text == p.text and other.passages[0].evidence_id != p.evidence_id
    assert verify_quotation(one, p.evidence_id, "e\u0301", start=8)
    assert not verify_quotation(one, p.evidence_id, "é")
    assert not verify_quotation(one, p.evidence_id, "e\u0301", start=9)
    assert not verify_quotation(one, p.evidence_id, "e\u0301", start=True)
    assert not verify_quotation(other, p.evidence_id, "e\u0301")
    assert not verify_quotation(one, p.evidence_id, "")
    with pytest.raises(IngestionError) as err:
        ingest_document(raw, filename="b.txt", expected_sha256="a" * 64)
    assert err.value.code == "fingerprint"


def test_long_line_chunk_offsets_reassemble_unicode_and_never_hide_text():
    line = "α" * (2 * ingestion.MAX_PASSAGE_CHARS + 5)
    doc = ingest_document(("before\n" + line + "\nafter").encode(), filename="long.txt")
    chunks = doc.passages[1:-1]
    assert len(chunks) == 3
    assert all(p.location.start_line == p.location.end_line == 2 for p in chunks)
    assert [p.location.offset for p in chunks] == [0, 4096, 8192]
    assert "".join(p.text for p in chunks) == line
    assert len({p.evidence_id for p in doc.passages}) == 5


def test_unicode_line_separator_stays_source_text():
    doc = ingest_document("A\u2028B\nC\u0085D".encode(), filename="unicode.txt")
    p = doc.passages[0]
    assert p.text == "A\u2028B\nC\u0085D"
    assert p.location.end_line == 2


def test_markdown_hierarchy_does_not_promote_code_or_follow_links(monkeypatch):
    def no_connection(*args, **kwargs):
        pytest.fail("ingestion must not connect")

    monkeypatch.setattr(socket, "create_connection", no_connection)
    raw = (
        "# Root #\n\n"
        "## Child\n[document](https://example.invalid/private)\n"
        "````txt\n# forged first\n```\n## forged second\n````\n"
        "### Subsection\nValue\n\n"
        "# Sister\nText\n"
    ).encode()
    doc = ingest_document(raw, filename="Guide.markdown")
    flattened = "\n".join(p.text for p in doc.passages)
    assert "[document](https://example.invalid/private)" in flattened
    assert "## forged second" in flattened
    assert all("forged" not in "/".join(p.heading_path) for p in doc.passages)
    assert {p.heading_path for p in doc.passages} == {
        ("Root",), ("Root", "Child"), ("Root", "Child", "Subsection"), ("Sister",)
    }


def test_csv_quoted_multiline_uses_physical_and_logical_coordinates():
    raw = b'item,detail\r\n\r\nA,"Line 1\r\nLine 2, \"\"quoted\"\""\r\nB,=A1\r\n'
    doc = ingest_document(raw, filename="data.csv")
    assert len(doc.passages) == 3
    head, multi, formula = doc.passages
    assert head.fields == ("item", "detail")
    assert multi.fields == ("A", 'Line 1\nLine 2, "quoted"')
    assert multi.text == 'A,"Line 1\nLine 2, ""quoted"""'
    assert (multi.location.start_line, multi.location.end_line, multi.location.record) == (3, 4, 3)
    assert (formula.location.start_line, formula.location.end_line, formula.location.record) == (
        5, 5, 4
    )
    assert formula.fields == ("B", "=A1")
    assert verify_quotation(doc, multi.evidence_id, 'Line 2, ""quoted""')


@pytest.mark.parametrize(
    ("source", "filename", "code"),
    [
        (b"", "x.txt", "source_size"),
        (b"value", "unknown.pdf", "format"),
        (b"value", "../private.txt", "filename"),
        (b"value", "C:private.txt", "filename"),
        (b"value", "hidden\0.csv", "filename"),
        (b"value", "bad\ud800.txt", "filename"),
        (b"\xffunknown", "x.txt", "encoding"),
        (b"first\0private", "unsafe.md", "encoding"),
        (b"\xef\xbb\xbf%PDF-1.7", "spoof.txt", "format"),
        (b"PK\x03\x04", "spoof.md", "format"),
        (b"   \n\t", "blank.txt", "no_text"),
        (b'header,details\nrow,"missing end', "truncated.csv", "invalid_csv"),
        (b"not a ZIP", "malformed.docx", "invalid_docx"),
    ],
)
def test_rejects_invalid_or_disguised_inputs(source, filename, code):
    rejected(source, filename, code)


@pytest.mark.parametrize(
    ("limit", "value", "source", "filename", "code"),
    [
        ("MAX_SOURCE_BYTES", 3, b"1234", "limit.txt", "source_size"),
        ("MAX_TEXT_LINES", 1, b"a\nb\n", "limit.txt", "extraction_limit"),
        ("MAX_PASSAGES", 1, b"a\n\nb", "limit.txt", "extraction_limit"),
        ("MAX_EXTRACTED_CHARS", 2, b"a\nb", "limit.txt", "extraction_limit"),
        ("MAX_CSV_RECORDS", 1, b"a\nb", "limit.csv", "extraction_limit"),
        ("MAX_CSV_FIELD_CHARS", 2, b"a,long", "limit.csv", "extraction_limit"),
        ("MAX_CSV_COLUMNS", 1, b"a,b", "limit.csv", "extraction_limit"),
    ],
)
def test_limits_fail_closed(monkeypatch, limit, value, source, filename, code):
    monkeypatch.setattr(ingestion, limit, value)
    rejected(source, filename, code)


def test_terminal_newline_does_not_consume_an_extra_line(monkeypatch):
    monkeypatch.setattr(ingestion, "MAX_TEXT_LINES", 1)
    assert ingest_document(b"text\n", filename="one.txt").passages[0].text == "text"


def test_docx_body_paragraphs_cells_and_no_fake_pagination(monkeypatch):
    def no_connection(*args, **kwargs):
        pytest.fail("ingestion must not read external relationship")

    monkeypatch.setattr(socket, "create_connection", no_connection)
    raw = package(
        "<w:p><w:r><w:t>First </w:t><w:tab/><w:t>line</w:t><w:br/><w:t>Next</w:t></w:r></w:p>"
        "<w:p/>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Amount</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>42</w:t></w:r></w:p><w:p><w:r><w:t>INR</w:t></w:r></w:p>"
        "</w:tc></w:tr></w:tbl>"
        "<w:p><w:hyperlink><w:r><w:t>Literal link label</w:t></w:r></w:hyperlink>"
        "<w:del><w:r><w:delText>obsolete</w:delText></w:r></w:del></w:p>",
        extras=(("word/_rels/document.xml.rels",
                 '<Relationships><Relationship Target="https://example.invalid/x" '
                 'TargetMode="External"/></Relationships>'),),
    )
    doc = ingest_document(raw, filename="Word notice.DOCX")
    first, label, amount, last = doc.passages
    assert doc.format == "docx" and doc.sha256 == hashlib.sha256(raw).hexdigest()
    assert (first.location.paragraph, last.location.paragraph) == (1, 3)
    assert first.location.start_line is None
    assert first.text == "First \tline\nNext"
    assert label.location.cell == 1
    assert (amount.location.table, amount.location.row, amount.location.cell) == (1, 1, 2)
    assert amount.text == "42\nINR" and amount.extraction_method == "docx_body"
    assert last.text == "Literal link label"
    assert verify_quotation(doc, amount.evidence_id, "42", start=0)
    assert doc.warnings and "pagination" in doc.warnings[0]


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"types": TYPES.replace("document.main", "template.main")}, "invalid_docx"),
        ({"relations": EXTERNAL_MAIN}, "invalid_docx"),
        ({"relations": DUPLICATE_MAIN}, "invalid_docx"),
        ({"body": "<w:p><w:r><w:t>&#127;</w:t></w:r></w:p>"}, "encoding"),
        ({"body": "<w:p><w:r><w:t>&unknown;</w:t></w:r></w:p>"}, "invalid_docx"),
        ({"extras": (("../outside.xml", "<doc/>"),)}, "invalid_docx"),
        ({"extras": (("word/vbaProject.bin", b"not a macro"),)}, "invalid_docx"),
        ({"extras": (("WORD/DOCUMENT.XML", "<doc/>"),)}, "invalid_docx"),
        ({"xml": f'<!DOCTYPE w:document><w:document xmlns:w="{W}"><w:body/></w:document>'},
         "invalid_docx"),
        ({"body": "<w:p/>"}, "no_text"),
    ],
)
def test_docx_strict_package_validation(kwargs, code):
    rejected(package(**kwargs), "fixture.docx", code)


def test_docx_duplicate_members_rejected():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        raw = package(extras=(("word/document.xml", "<different/>"),))
    rejected(raw, "duplicate.docx", "invalid_docx")


@pytest.mark.parametrize(
    ("limit", "value"),
    [
        ("MAX_DOCX_MEMBERS", 2),
        ("MAX_DOCX_EXPANDED_BYTES", 10),
        ("MAX_DOCX_XML_BYTES", 19),
        ("MAX_DOCX_XML_NODES", 3),
        ("MAX_DOCX_XML_DEPTH", 3),
    ],
)
def test_docx_structural_and_expansion_bounds(monkeypatch, limit, value):
    monkeypatch.setattr(ingestion, limit, value)
    rejected(package(), "limit.docx", "extraction_limit")


def test_zero_configuration_does_not_unpack_or_execute(monkeypatch):
    def forbid(*args, **kwargs):
        pytest.fail("no archive extraction to a filesystem is allowed")

    monkeypatch.setattr(zipfile.ZipFile, "extract", forbid)
    monkeypatch.setattr(zipfile.ZipFile, "extractall", forbid)
    raw = package(extras=(("word/embeddings/foreign.bin", b"not executed"),))
    assert ingest_document(raw, filename="private.docx").passages[0].text == "release notice"


def test_package_decompression_failure_does_not_expose_private_details(monkeypatch):
    raw = package()

    def malformed(*args, **kwargs):
        raise zlib.error("secret underlying parser message")

    monkeypatch.setattr(zipfile.ZipFile, "open", malformed)
    error = rejected(raw, "private.docx", "invalid_docx")
    assert "secret" not in str(error)
