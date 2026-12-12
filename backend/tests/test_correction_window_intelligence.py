"""First-class correction-window temporal intelligence regressions."""

import pytest

from noticebridge.classification import category_for
from noticebridge.compare import compare_documents
from noticebridge.extract import extract_pdf
from noticebridge.models import Evidence, ExtractedLine


def _pair(pdf_bytes, original: str, revised: str):
    return (
        extract_pdf(pdf_bytes([[original]]), document_id="original", filename="old.pdf"),
        extract_pdf(pdf_bytes([[revised]]), document_id="revised", filename="new.pdf"),
    )


@pytest.mark.parametrize(
    "text",
    [
        "Correction window closes: 28 May 2026",
        "Correction period ends: 28 May 2026",
        "Correction deadline: 28 May 2026",
        "Last date for correction: 28 May 2026",
        "Duration for Correction in Particulars: 26 May 2026 to 28 May 2026",
        "Edit window closes: 28 May 2026",
        "Editing window: 28 May 2026",
        "Rectification window closes: 28 May 2026",
    ],
)
def test_correction_window_phrases_are_first_class_category(text):
    assert category_for(text) == "correction_window"


def test_generic_correction_word_does_not_steal_general_text():
    assert category_for("A correction was printed in paragraph 4") == "general"


def test_correction_window_date_change_is_source_linked_and_quantified(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Correction window closes: 28 May 2026",
            "Correction window closes: 30 May 2026",
        )
    )
    (finding,) = report.findings
    assert finding.status == "confirmed_change"
    assert finding.category == "correction_window"
    (change,) = finding.field_changes
    assert (change.kind, change.outcome) == ("date", "changed")

    (impact,) = report.impact_summaries
    assert impact.finding_id == finding.id
    assert (impact.kind, impact.direction, impact.magnitude, impact.unit) == (
        "date",
        "later",
        "2",
        "days",
    )
    assert impact.summary_en == "Correction-window date moved 2 days later."
    assert (impact.original_filename, impact.original_page) == ("old.pdf", 1)
    assert (impact.revised_filename, impact.revised_page) == ("new.pdf", 1)
    assert report.checklist[0].finding_id == finding.id
    assert "correction window" in report.checklist[0].description_en


def test_correction_window_moved_earlier_is_quantified(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Last date for correction: 30 May 2026",
            "Last date for correction: 28 May 2026",
        )
    )
    (impact,) = report.impact_summaries
    assert (impact.direction, impact.magnitude, impact.unit) == ("earlier", "2", "days")


def test_correction_window_time_change_is_quantified(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Correction window closes at 23:50",
            "Correction window closes at 22:30",
        )
    )
    (impact,) = report.impact_summaries
    assert (impact.kind, impact.direction, impact.magnitude, impact.unit) == (
        "time",
        "earlier",
        "80",
        "minutes",
    )
    assert impact.summary_en == "Correction-window time moved 80 minutes earlier."


def test_correction_date_and_time_change_gets_combined_timestamp_impact(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Correction deadline: 28 May 2026 at 23:50",
            "Correction deadline: 29 May 2026 at 00:20",
        )
    )
    (impact,) = report.impact_summaries
    assert (impact.kind, impact.direction, impact.magnitude, impact.unit) == (
        "datetime",
        "later",
        "30",
        "minutes",
    )
    assert impact.summary_en == "Correction-window timestamp moved 30 minutes later."


def test_correction_date_range_stays_uncertain_instead_of_guessing_endpoints(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Correction window: 26 May 2026 to 28 May 2026",
            "Correction window: 26 May 2026 to 29 May 2026",
        )
    )
    (finding,) = report.findings
    assert finding.category == "correction_window"
    assert finding.field_changes
    assert all(change.outcome == "uncertain" for change in finding.field_changes)
    assert report.impact_summaries == []


def test_fuzzy_correction_pair_never_becomes_confirmed_temporal_change(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Correction window for application details: 28 May 2026",
            "Correction window for candidate profile details: 30 May 2026",
        )
    )
    assert report.findings
    assert all(finding.status != "confirmed_change" for finding in report.findings)
    assert report.impact_summaries == []


def test_ocr_correction_date_is_not_promoted_to_confirmed_impact(pdf_bytes):
    old, new = _pair(
        pdf_bytes,
        "Correction window closes: 28 May 2026",
        "Correction window closes: 30 May 2026",
    )
    line = old.lines[0]
    old.lines[0] = ExtractedLine(
        text=line.text,
        evidence=Evidence(**{**line.evidence.model_dump(), "extraction_method": "ocr"}),
    )
    report = compare_documents(old, new)
    assert report.findings[0].status == "possible_change"
    assert report.impact_summaries == []


def test_same_page_conflicting_correction_dates_are_flagged(pdf_bytes):
    old = extract_pdf(
        pdf_bytes(
            [[
                "Correction deadline: 28 May 2026",
                "Correction deadline: 29 May 2026",
            ]]
        ),
        document_id="original",
        filename="old.pdf",
    )
    new = extract_pdf(
        pdf_bytes(
            [[
                "Correction deadline: 28 May 2026",
                "Correction deadline: 29 May 2026",
            ]]
        ),
        document_id="revised",
        filename="new.pdf",
    )
    contradictions = [
        finding
        for finding in compare_documents(old, new).findings
        if finding.status == "contradiction"
    ]
    assert len(contradictions) == 2
    assert all(finding.category == "correction_window" for finding in contradictions)
