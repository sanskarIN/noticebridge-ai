"""The prose closing label and compact-comma date parser must compose."""

import pytest

from noticebridge.chat_queries import ask_report
from noticebridge.classification import category_for
from noticebridge.compare import compare_documents
from noticebridge.extract import extract_pdf
from noticebridge.facts import date_tokens

QUESTION = "What is the application deadline in the revised notice?"


def _extract(pdf_bytes, role, lines):
    return extract_pdf(pdf_bytes([lines]), document_id=role, filename=f"{role}.pdf")


@pytest.mark.parametrize(
    ("old_text", "new_text"),
    [
        ("Applications close on January 14,2027.", "Applications close on January 16,2027."),
        ("Applications close by 14 Jan.,2027.", "Applications close by 16 Jan.,2027."),
    ],
)
def test_compact_comma_prose_yields_exact_role_values(pdf_bytes, old_text, new_text):
    report = compare_documents(
        _extract(pdf_bytes, "original", [old_text]), _extract(pdf_bytes, "revised", [new_text])
    )
    (finding,) = report.findings
    assert (finding.category, finding.status) == ("deadline", "confirmed_change")
    (change,) = finding.field_changes
    assert (change.original.canonical, change.revised.canonical) == ("2027-01-14", "2027-01-16")
    assert [citation.quote for citation in ask_report(report, QUESTION).citations] == [new_text]
    assert not finding.authority_verified


@pytest.mark.parametrize(
    "text",
    [
        "Applications close on January 14,2027 through January 16,2027.",
        "Applications close on 14 or 16 January,2027.",
    ],
)
def test_compact_comma_prose_range_stays_ambiguous(pdf_bytes, text):
    revised = _extract(pdf_bytes, "revised", [text])
    assert revised.lines[0].text == text
    (date,) = date_tokens(revised.lines[0].text)
    assert date.confidence == "ambiguous" and date.canonical is None
    assert category_for(revised.lines[0].text) == "general"


def test_compact_comma_prose_conflict_citations_are_atomic(pdf_bytes):
    old_text = "Applications close on January 14,2027."
    first = "Applications close on January 16,2027."
    second = "Applications close on January 19,2027."
    report = compare_documents(
        _extract(pdf_bytes, "original", [old_text]),
        _extract(pdf_bytes, "revised", [first, second]),
    )
    answered = ask_report(report, QUESTION, max_findings=1, max_sources=2)
    assert [citation.quote for citation in answered.citations] == [first, second]
    assert all(citation.role == "revised" for citation in answered.citations)
    assert any("conflicting dates" in line for line in answered.lines)

    narrowed = ask_report(report, QUESTION, max_findings=1, max_sources=1)
    assert narrowed.status == "no_evidence"
    assert not narrowed.citations
    assert any("conflicting dates" in line for line in narrowed.lines)
