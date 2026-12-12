"""Native split-label continuations stay source-bounded and conservative."""

import pymupdf as fitz
import pytest
from fastapi.testclient import TestClient

from noticebridge.api import app
from noticebridge.compare import compare_documents
from noticebridge.extract import extract_pdf


def _pdf(entries):
    with fitz.open() as document:
        page = document.new_page(width=595, height=842)
        for x, y, text in entries:
            page.insert_text((x, y), text, fontsize=11)
        return document.tobytes()


@pytest.mark.parametrize(
    ("label", "value", "expected"),
    [
        ("Application deadline:", "13 December 2026", "Application deadline: 13 December 2026"),
        ("Examination date:", "15 December 2026", "Examination date: 15 December 2026"),
        ("Correction window:", "18 December 2026", "Correction window: 18 December 2026"),
        ("Application fee:", "Rs. 350", "Application fee: Rs. 350"),
        ("Minimum percentage:", "65%", "Minimum percentage: 65%"),
        ("Minimum age:", "21 years", "Minimum age: 21 years"),
        ("Required qualification:", "B.Tech", "Required qualification: B.Tech"),
        ("Minimum experience:", "2 years", "Minimum experience: 2 years"),
        ("Reporting time:", "17:30 IST", "Reporting time: 17:30 IST"),
    ],
)
def test_adjacent_recognized_label_and_single_value_are_joined(label, value, expected):
    payload = _pdf([(60, 100, label), (60, 118, value)])
    result = extract_pdf(payload, document_id="original", filename="notice.pdf")
    assert [line.text for line in result.lines] == [expected]
    line = result.lines[0]
    assert line.evidence.text == expected
    assert line.evidence.extraction_method == "native"
    assert line.evidence.page == 1
    assert line.evidence.bbox[1] < line.evidence.bbox[3]


def test_split_deadline_revision_becomes_confirmed_source_linked_change():
    original = extract_pdf(
        _pdf([(60, 100, "Application deadline:"), (60, 118, "13 December 2026")]),
        document_id="original",
        filename="old.pdf",
    )
    revised = extract_pdf(
        _pdf([(60, 100, "Application deadline:"), (60, 118, "15 December 2026")]),
        document_id="revised",
        filename="new.pdf",
    )
    report = compare_documents(original, revised)
    (finding,) = report.findings
    assert finding.category == "deadline"
    assert finding.status == "confirmed_change"
    assert finding.original.page == finding.revised.page == 1
    assert finding.original.text == "Application deadline: 13 December 2026"
    assert finding.revised.text == "Application deadline: 15 December 2026"
    assert report.impact_summaries[0].magnitude == "2"


@pytest.mark.parametrize(
    "entries",
    [
        [(60, 100, "Application deadline:"), (60, 180, "13 December 2026")],
        [(60, 100, "Application deadline:"), (120, 118, "13 December 2026")],
        [(60, 100, "Application deadline"), (60, 118, "13 December 2026")],
        [(60, 100, "Reference number:"), (60, 118, "13 December 2026")],
        [(60, 100, "Eligibility:"), (60, 118, "21 years")],
        [(60, 100, "Minimum percentage:"), (60, 118, "21 years")],
        [(60, 100, "Application deadline:"), (60, 118, "13 December 2026 to 15 December 2026")],
    ],
)
def test_ambiguous_or_distant_lines_remain_separate(entries):
    result = extract_pdf(_pdf(entries), document_id="original", filename="notice.pdf")
    assert len(result.lines) == 2


def test_isolated_api_worker_preserves_split_field_comparison():
    original = _pdf([(60, 100, "Minimum age:"), (60, 118, "18 years")])
    revised = _pdf([(60, 100, "Minimum age:"), (60, 118, "21 years")])
    with TestClient(app) as client:
        response = client.post(
            "/api/compare",
            files={
                "original": ("old.pdf", original, "application/pdf"),
                "revised": ("new.pdf", revised, "application/pdf"),
            },
        )
    assert response.status_code == 200, response.text
    payload = response.json()
    (finding,) = payload["findings"]
    assert finding["category"] == "eligibility"
    assert finding["status"] == "confirmed_change"
    assert finding["field_changes"][0]["kind"] == "age"
    assert payload["impact_summaries"][0]["magnitude"] == "3"


def test_ocr_lines_are_never_joined_by_native_continuation_rule(monkeypatch):
    def transcribe(page):
        return page.get_text("dict", flags=0, sort=True)

    monkeypatch.setattr("noticebridge.extract._extract_ocr_dict", transcribe)
    payload = _pdf([(60, 100, "Application deadline:"), (60, 118, "13 December 2026")])
    result = extract_pdf(
        payload,
        document_id="revised",
        filename="scan.pdf",
        ocr_override_pages=(1,),
    )
    assert [line.text for line in result.lines] == [
        "Application deadline:",
        "13 December 2026",
    ]
    assert all(line.evidence.extraction_method == "ocr" for line in result.lines)


def test_value_line_that_is_itself_a_consequential_label_is_not_joined():
    result = extract_pdf(
        _pdf([(60, 100, "Application deadline:"), (60, 118, "Exam date: 13 December 2026")]),
        document_id="original",
        filename="notice.pdf",
    )
    assert [line.text for line in result.lines] == [
        "Application deadline:",
        "Exam date: 13 December 2026",
    ]
