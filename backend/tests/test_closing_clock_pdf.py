"""Native PDF extraction through deterministic deadline-clock report Q&A."""

import pytest

from noticebridge.chat_queries import ask_report
from noticebridge.compare import compare_documents
from noticebridge.extract import extract_pdf

CLOCK = "What is the application closing time in the revised notice?"
DATE = "What is the application deadline in the revised notice?"


def _report(pdf_bytes, old, revised):
    return compare_documents(
        extract_pdf(pdf_bytes([old]), document_id="original", filename="original.pdf"),
        extract_pdf(pdf_bytes([revised]), document_id="revised", filename="revised.pdf"),
    )


def test_native_labeled_closing_clock_cites_the_clock_not_an_inferred_cutoff(pdf_bytes):
    old = "Application deadline: 14 January 2027 at 17:00 IST."
    revised = "Application deadline: 14 January 2027 at 18:00 IST."
    report = _report(pdf_bytes, [old], [revised])
    (finding,) = report.findings
    assert (finding.category, finding.status) == ("deadline", "confirmed_change")
    (clock,) = [delta for delta in finding.field_changes if delta.kind == "time"]
    assert (clock.original.canonical, clock.revised.canonical) == ("17:00", "18:00")
    single = ask_report(report, CLOCK)
    assert single.status == "report_match"
    assert [(c.role, c.filename, c.page, c.quote) for c in single.citations] == [
        ("revised", "revised.pdf", 1, revised)
    ]
    assert all("17:00" not in line for line in single.bullets)
    assert any("No effective cutoff was selected" in line for line in single.bullets)
    assert not single.to_json()["authority_verified"]
    both = ask_report(report, "Compare the application closing time")
    assert [(c.role, c.quote) for c in both.citations] == [("original", old), ("revised", revised)]
    narrow = ask_report(report, "Compare the application closing time", max_sources=1)
    assert narrow.status == "no_evidence"
    assert not narrow.citations


@pytest.mark.parametrize(
    ("old", "revised"),
    [
        ("Applications close on January 14,2027.", "Applications close on January 16,2027."),
        ("Applications close by 14 Jan.,2027.", "Applications close by 16 Jan.,2027."),
    ],
)
def test_native_compact_date_only_never_answers_an_explicit_clock(pdf_bytes, old, revised):
    report = _report(pdf_bytes, [old], [revised])
    (finding,) = report.findings
    assert finding.category == "deadline"
    assert [delta.kind for delta in finding.field_changes] == ["date"]
    assert [c.quote for c in ask_report(report, DATE).citations] == [revised]
    for question in (CLOCK, f"What is the closing time in finding {finding.id}?"):
        answer = ask_report(report, question)
        assert answer.status == "no_evidence"
        assert not answer.citations


@pytest.mark.parametrize(
    ("old", "revised", "category"),
    [
        (
            "Application deadline: 14 January 2027. Help desk opens at 17:00 IST.",
            "Application deadline: 14 January 2027. Help desk opens at 18:00 IST.",
            "deadline",
        ),
        ("Gate closing time: 17:00 IST.", "Gate closing time: 18:00 IST.", "time"),
    ],
)
def test_native_typed_clock_needs_deadline_scope(pdf_bytes, old, revised, category):
    report = _report(pdf_bytes, [old], [revised])
    assert any(f.category == category and any(d.kind == "time" for d in f.field_changes)
               for f in report.findings)
    answer = ask_report(report, CLOCK)
    assert answer.status == "no_evidence"
    assert not answer.citations


def test_native_clock_keeps_its_pdf_linked_condition_or_abstains(pdf_bytes):
    old = "Application deadline: 14 January 2027 at 17:00 IST."
    revised = "Application deadline: 14 January 2027 at 18:00 IST."
    condition = "The revised deadline applies only if the council approves."
    report = _report(pdf_bytes, [old], [revised, condition])
    answer = ask_report(report, CLOCK)
    assert answer.status == "report_match"
    assert [(c.role, c.page, c.quote) for c in answer.citations] == [
        ("revised", 1, revised), ("revised", 1, condition)
    ]
    limited = ask_report(report, CLOCK, max_sources=1)
    assert limited.status == "no_evidence"
    assert not limited.citations
