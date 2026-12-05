"""Regression coverage for examination-date classification and impact summaries."""

import pytest

from noticebridge.classification import category_for
from noticebridge.compare import compare_documents
from noticebridge.extract import extract_pdf


def _pair(pdf_bytes, original: str, revised: str):
    return (
        extract_pdf(pdf_bytes([[original]]), document_id="original", filename="old.pdf"),
        extract_pdf(pdf_bytes([[revised]]), document_id="revised", filename="new.pdf"),
    )


@pytest.mark.parametrize(
    "text",
    [
        "Exam date: 13 December 2026",
        "Examination date: 13 December 2026",
        "Examination dates: 13 December 2026",
        "Date of examination: 13 December 2026",
        "Date of exam: 13 December 2026",
        "Test date: 13 December 2026",
        "Assessment date: 13 December 2026",
        "Date of assessment: 13 December 2026",
    ],
)
def test_examination_dates_are_first_class_category(text):
    assert category_for(text) == "exam_date"


def test_application_deadline_remains_deadline():
    assert category_for("Application deadline: 13 December 2026") == "deadline"


def test_exam_date_change_has_source_linked_impact(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Examination date: 13 December 2026",
            "Examination date: 15 December 2026",
        )
    )
    (finding,) = report.findings
    assert finding.category == "exam_date"
    assert finding.status == "confirmed_change"
    assert finding.field_changes[0].kind == "date"
    (impact,) = report.impact_summaries
    assert impact.finding_id == finding.id
    assert impact.direction == "later"
    assert impact.magnitude == "2"
    assert impact.unit == "days"
    assert impact.summary_en == "Examination date moved 2 days later."
    assert (impact.original_filename, impact.original_page) == ("old.pdf", 1)
    assert (impact.revised_filename, impact.revised_page) == ("new.pdf", 1)


def test_deadline_moved_earlier_is_quantified(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Application deadline: 20 December 2026",
            "Application deadline: 17 December 2026",
        )
    )
    (impact,) = report.impact_summaries
    assert (impact.category, impact.direction, impact.magnitude, impact.unit) == (
        "deadline",
        "earlier",
        "3",
        "days",
    )


def test_fee_increase_is_quantified_without_semantic_inference(pdf_bytes):
    report = compare_documents(
        *_pair(pdf_bytes, "Application fee: Rs. 200", "Application fee: Rs. 350")
    )
    (impact,) = report.impact_summaries
    assert (impact.direction, impact.magnitude, impact.unit) == (
        "increased",
        "150.00",
        "INR",
    )
    assert impact.summary_en == "Fee increased by INR 150.00."


def test_schedule_time_shift_is_quantified(pdf_bytes):
    report = compare_documents(
        *_pair(pdf_bytes, "Examination time: 17:00", "Examination time: 18:30")
    )
    (impact,) = report.impact_summaries
    assert (impact.category, impact.direction, impact.magnitude, impact.unit) == (
        "time",
        "later",
        "90",
        "minutes",
    )


def test_clock_only_midnight_crossing_does_not_guess_direction(pdf_bytes):
    report = compare_documents(
        *_pair(pdf_bytes, "Examination time: 23:00", "Examination time: 01:00")
    )
    (impact,) = report.impact_summaries
    assert impact.direction == "changed"
    assert impact.magnitude is None
    assert impact.unit is None
    assert "day-boundary" in impact.summary_en


def test_date_and_clock_change_is_one_exact_timestamp_impact(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Examination date: 13 December 2026 at 23:00",
            "Examination date: 14 December 2026 at 01:00",
        )
    )
    (impact,) = report.impact_summaries
    assert impact.kind == "datetime"
    assert impact.direction == "later"
    assert impact.magnitude == "120"
    assert impact.unit == "minutes"
    assert impact.summary_en == "Examination timestamp moved 120 minutes later."
    assert impact.original_value == "13 December 2026 at 23:00"
    assert impact.revised_value == "14 December 2026 at 01:00"


def test_possible_pairing_never_gets_quantified_impact(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Phase 1 deadline: 13 December 2026",
            "Phase 2 deadline: 14 December 2026",
        )
    )
    assert report.findings[0].status == "possible_change"
    assert report.impact_summaries == []


def test_explicit_amendment_stays_review_only_without_quantified_impact(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Application deadline 13 December 2026",
            "Application deadline changed from 13 December 2026 to 14 December 2026",
        )
    )
    assert report.findings[0].status in {"possible_change", "missing_information"}
    assert report.impact_summaries == []


def test_conflicting_exam_dates_preserve_exam_date_category(pdf_bytes):
    old = extract_pdf(
        pdf_bytes([["Exam date: 13 December 2026", "Exam date: 14 December 2026"]]),
        document_id="original",
        filename="old.pdf",
    )
    new = extract_pdf(
        pdf_bytes([["Exam date: 13 December 2026", "Exam date: 14 December 2026"]]),
        document_id="revised",
        filename="new.pdf",
    )
    contradictions = [
        finding
        for finding in compare_documents(old, new).findings
        if finding.status == "contradiction"
    ]
    assert len(contradictions) == 2
    assert all(finding.category == "exam_date" for finding in contradictions)
