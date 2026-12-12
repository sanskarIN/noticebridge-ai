"""Combined notice lifecycle + policy intelligence integration coverage."""

from noticebridge.extract import extract_pdf
from noticebridge.notice_intelligence import (
    build_notice_intelligence_report,
    quote_free_summary,
)


def _document(pdf_bytes, role: str, lines: list[str]):
    return extract_pdf(
        pdf_bytes([lines]),
        document_id=role,
        filename=f"{role}.pdf",
    )


def test_combined_report_prioritizes_critical_lifecycle_and_policy_changes(pdf_bytes):
    original = _document(
        pdf_bytes,
        "original",
        [
            "Application deadline: 20 December 2026",
            "Exam date: 5 January 2027",
            "Age relaxation for SC: 5 years",
            "Reservation for EWS: 10%",
        ],
    )
    revised = _document(
        pdf_bytes,
        "revised",
        [
            "Application deadline: 18 December 2026",
            "Exam date: 7 January 2027",
            "Age relaxation for SC: 3 years",
            "Reservation for EWS: 12%",
        ],
    )
    report = build_notice_intelligence_report(original, revised)
    assert report.kind == "noticebridge-notice-intelligence"
    assert report.schema_version == 1
    assert report.authority_verified is False
    assert report.legal_effect_determined is False
    assert report.eligibility_determined is False
    assert report.release_approved is False
    assert report.summary.lifecycle_changes == 2
    assert report.summary.policy_changes == 2
    assert report.summary.critical_review_items >= 2
    assert report.priorities
    assert report.priorities[0].level == "critical"


def test_quote_free_summary_excludes_source_passages(pdf_bytes):
    original = _document(pdf_bytes, "original", ["Exam date: 5 January 2027"])
    revised = _document(pdf_bytes, "revised", ["Exam date: 7 January 2027"])
    report = build_notice_intelligence_report(original, revised)
    summary = quote_free_summary(report)
    serialized = str(summary)
    assert "Exam date" not in serialized
    assert "5 January 2027" not in serialized
    assert summary["authority_verified"] is False
    assert summary["release_approved"] is False


def test_source_fingerprints_are_preserved(pdf_bytes):
    original = _document(pdf_bytes, "original", ["Exam date: 5 January 2027"])
    revised = _document(pdf_bytes, "revised", ["Exam date: 7 January 2027"])
    report = build_notice_intelligence_report(original, revised)
    assert report.source_fingerprints == {
        "original": original.summary.sha256,
        "revised": revised.summary.sha256,
    }


def test_unchanged_structured_items_are_counted_but_not_prioritized(pdf_bytes):
    original = _document(
        pdf_bytes,
        "original",
        ["Exam date: 5 January 2027", "Age relaxation for SC: 5 years"],
    )
    revised = _document(
        pdf_bytes,
        "revised",
        ["Exam date: 5 January 2027", "Age relaxation for SC: 5 years"],
    )
    report = build_notice_intelligence_report(original, revised)
    assert report.summary.unchanged_structured_items == 2
    assert report.priorities == []


def test_ambiguous_values_are_counted_and_kept_for_review(pdf_bytes):
    original = _document(
        pdf_bytes,
        "original",
        ["Exam date: 05/06/2027", "Age relaxation for SC"],
    )
    revised = _document(
        pdf_bytes,
        "revised",
        ["Exam date: 06/07/2027", "Age relaxation for SC"],
    )
    report = build_notice_intelligence_report(original, revised)
    assert report.summary.ambiguous_items >= 2
    assert all(item.action_determined is False for item in report.priorities)


def test_report_always_contains_scope_limitations(pdf_bytes):
    original = _document(pdf_bytes, "original", ["Exam date: 5 January 2027"])
    revised = _document(pdf_bytes, "revised", ["Exam date: 7 January 2027"])
    report = build_notice_intelligence_report(original, revised)
    text = " ".join(report.warnings).casefold()
    assert "printed source wording" in text
    assert "issuer authority" in text
    assert "applicant eligibility" in text
