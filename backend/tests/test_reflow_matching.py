"""Regression tests for exact PDF line-wrap normalization."""

import pymupdf as fitz

from noticebridge.compare import compare_documents
from noticebridge.extract import extract_pdf
from noticebridge.models import Evidence, ExtractedLine


def _pdf(lines: list[tuple[float, float, str]], *, page_count: int = 1) -> bytes:
    doc = fitz.open()
    pages = [doc.new_page() for _ in range(page_count)]
    for page_number, (x, y, text) in enumerate(lines):
        page = pages[min(page_number, page_count - 1)]
        page.insert_text((x, y), text, fontsize=12)
    payload = doc.tobytes()
    doc.close()
    return payload


def _extract(payload: bytes, role: str):
    return extract_pdf(payload, document_id=role, filename=f"{role}.pdf")


def test_one_line_equals_two_native_wrapped_lines():
    old = _extract(
        _pdf([(60, 80, "Eligibility: candidates must have Class 12 qualification")]),
        "original",
    )
    new = _extract(
        _pdf([
            (60, 80, "Eligibility: candidates must have"),
            (60, 98, "Class 12 qualification"),
        ]),
        "revised",
    )
    assert compare_documents(old, new).findings == []


def test_reverse_two_to_one_reflow_is_equivalent():
    old = _extract(
        _pdf([
            (60, 80, "Candidates must upload a photograph"),
            (60, 98, "and identity card"),
        ]),
        "original",
    )
    new = _extract(
        _pdf([(60, 80, "Candidates must upload a photograph and identity card")]),
        "revised",
    )
    assert compare_documents(old, new).findings == []


def test_printed_line_end_hyphen_is_dehyphenated_only_for_exact_match():
    old = _extract(
        _pdf([
            (60, 80, "Eligibility requires qualifi-"),
            (60, 98, "cation from a recognized board"),
        ]),
        "original",
    )
    new = _extract(
        _pdf([(60, 80, "Eligibility requires qualification from a recognized board")]),
        "revised",
    )
    assert compare_documents(old, new).findings == []


def test_changed_word_is_not_hidden_by_reflow_matching():
    old = _extract(
        _pdf([(60, 80, "Eligibility: Class 12 from a recognized board")]),
        "original",
    )
    new = _extract(
        _pdf([
            (60, 80, "Eligibility: Class 10 from"),
            (60, 98, "a recognized board"),
        ]),
        "revised",
    )
    report = compare_documents(old, new)
    assert report.findings
    assert any("Class 10" in evidence.text for finding in report.findings
               for evidence in [finding.revised] if evidence is not None)


def test_large_vertical_gap_is_not_treated_as_wrapping():
    old = _extract(
        _pdf([(60, 80, "Candidates must submit photo and identity card")]),
        "original",
    )
    new = _extract(
        _pdf([
            (60, 80, "Candidates must submit photo"),
            (60, 155, "and identity card"),
        ]),
        "revised",
    )
    assert compare_documents(old, new).findings


def test_large_column_indent_is_not_treated_as_wrapping():
    old = _extract(
        _pdf([(60, 80, "Candidates must submit photo and identity card")]),
        "original",
    )
    new = _extract(
        _pdf([
            (60, 80, "Candidates must submit photo"),
            (220, 98, "and identity card"),
        ]),
        "revised",
    )
    assert compare_documents(old, new).findings


def test_three_line_reflow_remains_reviewable():
    old = _extract(
        _pdf([(60, 80, "Candidates must submit photo and identity card online")]),
        "original",
    )
    new = _extract(
        _pdf([
            (60, 80, "Candidates must submit"),
            (60, 98, "photo and identity"),
            (60, 116, "card online"),
        ]),
        "revised",
    )
    assert compare_documents(old, new).findings


def test_ocr_lines_are_not_silently_consumed_as_reflow():
    old = _extract(
        _pdf([(60, 80, "Candidates must submit photo and identity card")]),
        "original",
    )
    new = _extract(
        _pdf([
            (60, 80, "Candidates must submit photo"),
            (60, 98, "and identity card"),
        ]),
        "revised",
    )
    for index, line in enumerate(new.lines):
        evidence = Evidence(**{
            **line.evidence.model_dump(),
            "extraction_method": "ocr",
        })
        new.lines[index] = ExtractedLine(text=line.text, evidence=evidence)
    assert compare_documents(old, new).findings


def test_duplicate_reflow_candidates_are_not_arbitrarily_consumed():
    old = _extract(
        _pdf([(60, 80, "Candidates must submit photo and identity card")]),
        "original",
    )
    new = _extract(
        _pdf([
            (60, 80, "Candidates must submit photo"),
            (60, 98, "and identity card"),
            (60, 130, "Candidates must submit photo"),
            (60, 148, "and identity card"),
        ]),
        "revised",
    )
    assert compare_documents(old, new).findings


def test_line_reflow_never_crosses_pdf_pages():
    old_doc = fitz.open()
    old_page = old_doc.new_page()
    old_page.insert_text((60, 80), "Candidates must submit photo and identity card", fontsize=12)
    old_payload = old_doc.tobytes()
    old_doc.close()

    new_doc = fitz.open()
    first = new_doc.new_page()
    first.insert_text((60, 80), "Candidates must submit photo", fontsize=12)
    second = new_doc.new_page()
    second.insert_text((60, 80), "and identity card", fontsize=12)
    new_payload = new_doc.tobytes()
    new_doc.close()

    old = _extract(old_payload, "original")
    new = _extract(new_payload, "revised")
    assert compare_documents(old, new).findings
