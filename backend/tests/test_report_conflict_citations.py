import pytest

from noticebridge.compare import compare_documents
from noticebridge.extract import extract_pdf


@pytest.mark.parametrize("max_findings,max_sources", [(8, 1), (1, 2), (8, 12)])
def test_report_deadline_conflict_never_selects_just_one_date(pdf_bytes, max_findings, max_sources):
    from noticebridge.chat_queries import ask_report

    old_text = "Application deadline: 10 February 2027."
    revised_dates = ["Application deadline: 17 February 2027.",
                     "Application deadline: 24 February 2027."]
    housing_text = "Housing application deadline: 25 February 2027."
    old = extract_pdf(pdf_bytes([[old_text]]), document_id="original", filename="a.pdf")
    new = extract_pdf(
        pdf_bytes([[*revised_dates, housing_text]]), document_id="revised", filename="b.pdf"
    )
    report = compare_documents(old, new)
    limits = dict(max_findings=max_findings, max_sources=max_sources)
    disputed = ask_report(report, "What is the application deadline in the revised notice?",
                          **limits)
    if max_sources == 1:
        assert disputed.status == "no_evidence"
        assert not disputed.citations
    else:
        assert disputed.status == "report_match"
        assert [c.quote for c in disputed.citations][:2] == revised_dates
    assert any("conflicting dates" in line.lower() for line in disputed.lines)

    original = ask_report(report, "What is the application deadline in the original notice?",
                           **limits)
    assert original.status == "report_match"
    assert {c.quote for c in original.citations} == {old_text}
    assert not any("conflicting dates" in line.lower() for line in original.lines)
    housing = ask_report(report, "What is the revised housing application deadline?", **limits)
    assert {c.quote for c in housing.citations} == {housing_text}
    unsupported = ask_report(report, "What is the revised scholarship application deadline?",
                             **limits)
    assert unsupported.status == "no_evidence"
    assert not unsupported.citations
