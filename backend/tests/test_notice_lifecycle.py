"""Lifecycle intelligence regressions for official notice event wording."""

import pytest

from noticebridge.extract import extract_pdf
from noticebridge.notice_lifecycle import (
    build_lifecycle_report,
    extract_lifecycle_events,
    lifecycle_counts,
)


def _document(pdf_bytes, role: str, *lines: str):
    return extract_pdf(
        pdf_bytes([list(lines)]),
        document_id=role,
        filename=f"{role}.pdf",
    )


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Application opens: 13 December 2026", "application_open"),
        ("Registration deadline: 20 December 2026", "application_close"),
        ("Correction window opens: 22 December 2026", "correction_open"),
        ("Correction deadline: 23 December 2026", "correction_close"),
        ("Last date for fee payment: 24 December 2026", "fee_payment_close"),
        ("Admit card release: 2 January 2027", "admit_card_release"),
        ("Examination date: 5 January 2027", "exam"),
        ("Answer key release: 6 January 2027", "answer_key_release"),
        ("Answer key objection deadline: 8 January 2027", "answer_key_objection_close"),
        ("Interview date: 10 January 2027", "interview"),
        ("Document verification: 12 January 2027", "document_verification"),
        ("Medical examination: 14 January 2027", "medical_exam"),
        ("Result declaration: 16 January 2027", "result"),
        ("Counselling date: 18 January 2027", "counselling"),
        ("Joining date: 20 January 2027", "joining"),
        ("Training starts: 22 January 2027", "training_start"),
    ],
)
def test_lifecycle_phrase_families_are_page_linked(pdf_bytes, text, kind):
    document = _document(pdf_bytes, "original", text)
    events = extract_lifecycle_events(document)
    assert len(events) == 1
    event = events[0]
    assert event.kind == kind
    assert event.evidence.page == 1
    assert event.evidence.filename == "original.pdf"
    assert event.date is not None
    assert event.date.confidence == "parsed"
    assert event.authority_verified is False


@pytest.mark.parametrize(
    ("old", "new", "expected", "delta"),
    [
        ("13 December 2026", "15 December 2026", "date_changed", 2),
        ("15 December 2026", "13 December 2026", "date_changed", -2),
        ("13 December 2026", "13 December 2026", "same_value", 0),
    ],
)
def test_application_deadline_calendar_delta(pdf_bytes, old, new, expected, delta):
    first = _document(pdf_bytes, "original", f"Application deadline: {old}")
    second = _document(pdf_bytes, "revised", f"Application deadline: {new}")
    report = build_lifecycle_report(first, second)
    assert len(report.changes) == 1
    change = report.changes[0]
    assert change.kind == "application_close"
    assert change.change == expected
    assert change.date_delta_days == delta
    assert change.authority_verified is False


def test_same_date_clock_change_is_quantified(pdf_bytes):
    first = _document(pdf_bytes, "original", "Exam date: 13 December 2026 at 10:00")
    second = _document(pdf_bytes, "revised", "Exam date: 13 December 2026 at 11:30")
    change = build_lifecycle_report(first, second).changes[0]
    assert change.change == "time_changed"
    assert change.date_delta_days == 0
    assert change.time_delta_minutes == 90


def test_date_and_clock_change_remain_one_source_linked_change(pdf_bytes):
    first = _document(pdf_bytes, "original", "Interview date: 13 December 2026 at 10:00")
    second = _document(pdf_bytes, "revised", "Interview date: 14 December 2026 at 11:30")
    change = build_lifecycle_report(first, second).changes[0]
    assert change.change == "date_time_changed"
    assert change.date_delta_days == 1
    assert change.time_delta_minutes == 90
    assert change.original.evidence.text.startswith("Interview date")
    assert change.revised.evidence.text.startswith("Interview date")


def test_ambiguous_numeric_date_is_not_promoted(pdf_bytes):
    document = _document(pdf_bytes, "original", "Exam date: 05/06/2027")
    event = extract_lifecycle_events(document)[0]
    assert event.status == "ambiguous"
    assert event.date is not None
    assert event.date.confidence == "ambiguous"
    assert event.date.canonical is None


def test_negated_event_is_not_treated_as_scheduled(pdf_bytes):
    document = _document(pdf_bytes, "original", "Interview date to be announced")
    event = extract_lifecycle_events(document)[0]
    assert event.status == "negated"
    assert any("negates or defers" in reason for reason in event.review_reasons)


def test_ocr_event_remains_review_only(pdf_bytes):
    from noticebridge.models import Evidence, ExtractedLine

    document = _document(pdf_bytes, "original", "Exam date: 13 December 2026")
    line = document.lines[0]
    document.lines[0] = ExtractedLine(
        text=line.text,
        evidence=Evidence(**{**line.evidence.model_dump(), "extraction_method": "ocr"}),
    )
    event = extract_lifecycle_events(document)[0]
    assert event.status == "review_only"
    assert any("OCR" in reason for reason in event.review_reasons)


def test_multiple_dates_are_review_only(pdf_bytes):
    document = _document(
        pdf_bytes,
        "original",
        "Exam date: 13 December 2026 and 14 December 2026",
    )
    event = extract_lifecycle_events(document)[0]
    assert event.status == "ambiguous"
    assert event.date is not None
    assert event.date.confidence == "ambiguous"


def test_added_event_never_implies_official_addition(pdf_bytes):
    first = _document(pdf_bytes, "original", "General instructions")
    second = _document(pdf_bytes, "revised", "Admit card release: 2 January 2027")
    change = build_lifecycle_report(first, second).changes[0]
    assert change.change == "added"
    assert "appears only" in change.summary
    assert "issuer" in change.summary
    assert change.authority_verified is False


def test_removed_event_never_implies_cancellation(pdf_bytes):
    first = _document(pdf_bytes, "original", "Joining date: 20 January 2027")
    second = _document(pdf_bytes, "revised", "General instructions")
    change = build_lifecycle_report(first, second).changes[0]
    assert change.change == "removed"
    assert "do not infer cancellation" in change.summary


def test_distinct_event_families_are_not_cross_paired(pdf_bytes):
    first = _document(
        pdf_bytes,
        "original",
        "Exam date: 5 January 2027",
        "Interview date: 10 January 2027",
    )
    second = _document(
        pdf_bytes,
        "revised",
        "Exam date: 6 January 2027",
        "Interview date: 11 January 2027",
    )
    report = build_lifecycle_report(first, second)
    assert [item.kind for item in report.changes] == ["exam", "interview"]


def test_lifecycle_counts_are_sorted_and_bounded(pdf_bytes):
    document = _document(
        pdf_bytes,
        "original",
        "Exam date: 5 January 2027",
        "Interview date: 10 January 2027",
        "Exam date: 6 January 2027",
    )
    assert lifecycle_counts(extract_lifecycle_events(document)) == {"exam": 2, "interview": 1}


@pytest.mark.parametrize(
    "text",
    [
        "Coffee fee counter opens at 10:00",
        "Training material is available online",
        "The result of 2 + 2 is four",
        "Interview skills workshop on 13 December 2026",
        "Medical reimbursement form",
        "Application server maintenance window",
    ],
)
def test_unrelated_wording_is_not_promoted_to_lifecycle_event(pdf_bytes, text):
    document = _document(pdf_bytes, "original", text)
    assert extract_lifecycle_events(document) == []
