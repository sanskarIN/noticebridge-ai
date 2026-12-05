"""Regression coverage for repeated PDF header/footer suppression."""

import pymupdf as fitz

from noticebridge.compare import compare_documents
from noticebridge.extract import extract_pdf
from noticebridge.models import Evidence, ExtractedLine


def _multi_page(header: str, pages: int, *, body: str = "Body text") -> bytes:
    doc = fitz.open()
    for _page_number in range(1, pages + 1):
        page = doc.new_page(width=595, height=842)
        page.insert_text((45, 42), header, fontsize=10)
        page.insert_text((45, 190), body, fontsize=12)
        page.insert_text((45, 810), "Official portal: example.invalid", fontsize=9)
    payload = doc.tobytes()
    doc.close()
    return payload


def _extract(payload: bytes, role: str):
    return extract_pdf(payload, document_id=role, filename=f"{role}.pdf")


def test_extra_unchanged_repeated_header_and_footer_do_not_create_findings():
    old = _extract(_multi_page("Example Recruitment Board", 4), "original")
    new = _extract(_multi_page("Example Recruitment Board", 3), "revised")
    findings = compare_documents(old, new).findings
    # The surplus body passage remains reviewable; only repeated page chrome
    # is suppressed.
    assert [finding.original.text for finding in findings if finding.original] == ["Body text"]


def test_changed_repeated_header_remains_visible():
    old = _extract(_multi_page("Example Recruitment Board", 4), "original")
    new = _extract(_multi_page("Example Selection Board", 3), "revised")
    report = compare_documents(old, new)
    texts = [
        evidence.text
        for finding in report.findings
        for evidence in (finding.original, finding.revised)
        if evidence is not None
    ]
    assert any("Recruitment Board" in text for text in texts)
    assert any("Selection Board" in text for text in texts)


def test_repeated_body_text_is_not_suppressed_as_page_chrome():
    old = _extract(_multi_page("Same header", 4, body="Important body statement"), "original")
    new = _extract(_multi_page("Same header", 3, body="Important body statement"), "revised")
    report = compare_documents(old, new)
    assert any(
        finding.original is not None and finding.original.text == "Important body statement"
        for finding in report.findings
    )


def test_repeated_deadline_near_header_is_never_suppressed():
    old = _extract(_multi_page("Application deadline: 13 December 2026", 4), "original")
    new = _extract(_multi_page("Application deadline: 13 December 2026", 3), "revised")
    report = compare_documents(old, new)
    assert any(
        finding.category == "deadline" and finding.status == "missing_information"
        for finding in report.findings
    )


def test_repeated_date_bearing_generic_header_is_never_suppressed():
    old = _extract(_multi_page("Notice issued 13 December 2026", 4), "original")
    new = _extract(_multi_page("Notice issued 13 December 2026", 3), "revised")
    assert compare_documents(old, new).findings


def test_text_repeated_only_on_one_side_is_not_suppressed():
    old = _extract(_multi_page("Example Recruitment Board", 4), "original")
    new_doc = fitz.open()
    for page_number in range(3):
        page = new_doc.new_page(width=595, height=842)
        if page_number == 0:
            page.insert_text((45, 42), "Example Recruitment Board", fontsize=10)
        page.insert_text((45, 190), "Body text", fontsize=12)
        page.insert_text((45, 810), "Official portal: example.invalid", fontsize=9)
    payload = new_doc.tobytes()
    new_doc.close()
    new = _extract(payload, "revised")
    assert any(
        finding.original is not None and finding.original.text == "Example Recruitment Board"
        for finding in compare_documents(old, new).findings
    )


def test_ocr_margin_text_is_not_suppressed():
    old = _extract(_multi_page("Example Recruitment Board", 4), "original")
    new = _extract(_multi_page("Example Recruitment Board", 3), "revised")
    for index, line in enumerate(old.lines):
        if line.text == "Example Recruitment Board":
            old.lines[index] = ExtractedLine(
                text=line.text,
                evidence=Evidence(**{
                    **line.evidence.model_dump(),
                    "extraction_method": "ocr",
                }),
            )
    assert any(
        finding.original is not None and finding.original.text == "Example Recruitment Board"
        for finding in compare_documents(old, new).findings
    )


def test_rotated_margin_text_is_not_suppressed():
    old_payload = _multi_page("Example Recruitment Board", 4)
    with fitz.open(stream=old_payload, filetype="pdf") as doc:
        for page in doc:
            page.set_rotation(90)
        rotated = doc.tobytes()
    old = _extract(rotated, "original")
    new = _extract(_multi_page("Example Recruitment Board", 3), "revised")
    assert any(
        finding.original is not None and finding.original.text == "Example Recruitment Board"
        for finding in compare_documents(old, new).findings
    )
