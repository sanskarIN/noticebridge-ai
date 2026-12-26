import pytest

from noticebridge.compare import compare_documents
from noticebridge.extract import extract_pdf


def _pair(pdf_bytes, a, b):
    return (
        extract_pdf(pdf_bytes([[a]]), document_id="original", filename="a.pdf"),
        extract_pdf(pdf_bytes([[b]]), document_id="revised", filename="b.pdf"),
    )


def test_evidence_linked_deadline_change(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Application deadline: 12 December 2026",
            "Application deadline: 19 December 2026",
        )
    )
    assert len(report.findings) == 1
    f = report.findings[0]
    assert f.status == "confirmed_change"
    assert f.category == "deadline"
    assert f.original.page == f.revised.page == 1
    assert "12 December" in f.original.text
    assert "19 December" in f.revised.text
    assert not f.authority_verified
    assert report.checklist[0].requires_human_verification


@pytest.mark.parametrize(
    ("original", "revised"),
    [
        ("Reporting time for Shift 1: 17:00", "Reporting time for Shift 2: 18:00"),
        ("Reporting time on 13 Dec 2026: 17:00", "Reporting time on 14 Dec 2026: 18:00"),
        ("Reporting time: 17:00 IST", "Reporting time: 18:00 UTC"),
        ("Reporting time: 17:00 UTC+05:30", "Reporting time: 18:00 UTC+06:00"),
        ("Reporting time: 17:00", "Reporting time: 18:00 IST"),
    ],
)
def test_clock_matching_preserves_schedule_scope_and_time_zone(pdf_bytes, original, revised):
    report = compare_documents(*_pair(pdf_bytes, original, revised))
    assert not any(f.status == "confirmed_change" for f in report.findings)
    assert not any(
        delta.kind == "time" and delta.outcome == "changed"
        for f in report.findings
        for delta in f.field_changes
    )


def test_different_clocks_do_not_create_a_calendar_date_conflict(pdf_bytes):
    old = [
        "Deadline: 13 December 2026 at 17:00",
        "Deadline: 14 December 2026 at 18:00",
    ]
    original = extract_pdf(pdf_bytes([old]), document_id="original", filename="a.pdf")
    revised = extract_pdf(pdf_bytes([old]), document_id="revised", filename="b.pdf")
    assert compare_documents(original, revised).findings == []


def test_identical_has_no_findings(pdf_bytes):
    report = compare_documents(*_pair(pdf_bytes, "Eligibility: class 12", "Eligibility: class 12"))
    assert not report.findings


def test_unmatched_is_not_assumed_removed(pdf_bytes):
    report = compare_documents(
        *_pair(pdf_bytes, "Candidates must submit photo", "Students should visit portal")
    )
    assert len(report.findings) == 2
    assert all(f.status == "missing_information" for f in report.findings)


def test_reordered_lines_are_not_changes(pdf_bytes):
    a = extract_pdf(
        pdf_bytes([["Eligibility: class 12", "Fee: Rs 100"]]),
        document_id="original",
        filename="a.pdf",
    )
    b = extract_pdf(
        pdf_bytes([["Fee: Rs 100", "Eligibility: class 12"]]),
        document_id="revised",
        filename="b.pdf",
    )
    assert not compare_documents(a, b).findings


def test_same_document_deadline_conflict(pdf_bytes):
    a = extract_pdf(
        pdf_bytes([["Deadline: 12 December 2026", "Deadline: 13 December 2026"]]),
        document_id="original",
        filename="a.pdf",
    )
    b = extract_pdf(
        pdf_bytes([["Deadline: 12 December 2026"]]), document_id="revised", filename="b.pdf"
    )
    report = compare_documents(a, b)
    contradictions = [f for f in report.findings if f.status == "contradiction"]
    assert len(contradictions) == 1
    assert len(contradictions[0].supporting_evidence) == 2
    assert all(e.document_id == "original" for e in contradictions[0].supporting_evidence)


def test_does_not_infer_authority_from_upload_order(pdf_bytes):
    a, b = _pair(pdf_bytes, "Deadline: 12 December 2026", "Deadline: 13 December 2026")
    findings = compare_documents(a, b).findings
    assert findings[0].status == "confirmed_change"
    assert not any(f.authority_verified for f in findings)


def test_reordered_duplicate_deadlines_preserve_exact_statements(pdf_bytes):
    a = extract_pdf(
        pdf_bytes([["Deadline: 13 December 2026", "Deadline: 14 December 2026"]]),
        document_id="original",
        filename="a.pdf",
    )
    b = extract_pdf(
        pdf_bytes([["Deadline: 14 December 2026", "Deadline: 13 December 2026"]]),
        document_id="revised",
        filename="b.pdf",
    )
    report = compare_documents(a, b)
    assert not any(f.status in {"confirmed_change", "possible_change"} for f in report.findings)


def test_duplicate_context_is_not_confirmed_change(pdf_bytes):
    a = extract_pdf(
        pdf_bytes([["Deadline: 13 December 2026", "Deadline: 14 December 2026"]]),
        document_id="original",
        filename="a.pdf",
    )
    b = extract_pdf(
        pdf_bytes([["Deadline: 15 December 2026", "Deadline: 16 December 2026"]]),
        document_id="revised",
        filename="b.pdf",
    )
    changes = [f for f in compare_documents(a, b).findings if f.revised and f.original]
    assert len(changes) == 2
    assert all(f.status == "possible_change" for f in changes)
    assert all(f.field_changes[0].outcome == "uncertain" for f in changes)


@pytest.mark.parametrize(
    ("original", "revised"),
    [
        ("Phase 1 deadline: 13 December 2026", "Phase 2 deadline: 14 December 2026"),
        ("Paper 1 fee: Rs. 200", "Paper 2 fee: Rs. 500"),
        ("Application deadline: 13 December 2026", "Online application deadline: 14 December 2026"),
    ],
)
def test_fuzzy_pair_does_not_certify_a_value_delta(pdf_bytes, original, revised):
    report = compare_documents(*_pair(pdf_bytes, original, revised))
    assert len(report.findings) == 1
    finding = report.findings[0]
    assert finding.status == "possible_change"
    assert finding.field_changes[0].outcome == "uncertain"
    assert finding.field_changes[0].original.canonical is not None
    assert finding.original.text == original
    assert finding.revised.text == revised


def test_distinct_numbered_deadline_labels_are_not_contradictory(pdf_bytes):
    revised_lines = [
        "Phase 1 deadline: 14 December 2026",
        "Phase 2 deadline: 18 December 2026",
    ]
    original_lines = [
        "Phase 2 deadline: 18 December 2026",
        "Phase 1 deadline: 13 December 2026",
    ]
    report = compare_documents(
        extract_pdf(pdf_bytes([original_lines]), document_id="original", filename="a.pdf"),
        extract_pdf(pdf_bytes([revised_lines]), document_id="revised", filename="b.pdf"),
    )
    assert [finding.status for finding in report.findings] == ["confirmed_change"]
    assert report.findings[0].field_changes[0].revised.canonical == "2026-12-14"
    assert not report.warnings


def test_numeric_ambiguity_does_not_create_false_contradiction(pdf_bytes):
    a = extract_pdf(
        pdf_bytes([["Deadline: 01/02/2026", "Deadline: 02/01/2026"]]),
        document_id="original",
        filename="a.pdf",
    )
    b = extract_pdf(pdf_bytes([["Deadline: 01/02/2026"]]), document_id="revised", filename="b.pdf")
    assert not any(f.status == "contradiction" for f in compare_documents(a, b).findings)


def test_syntactic_date_delta_is_included_in_finding(pdf_bytes):
    report = compare_documents(
        *_pair(pdf_bytes, "Deadline: 13 December 2026", "Deadline: 14 December 2026")
    )
    assert report.findings[0].field_changes[0].outcome == "changed"


def test_equivalent_date_written_differently_is_not_value_change(pdf_bytes):
    report = compare_documents(
        *_pair(pdf_bytes, "Deadline: 13 December 2026", "Deadline: 13/12/2026")
    )
    assert len(report.findings) == 1
    assert report.findings[0].field_changes[0].outcome == "same_value"


def test_ocr_sources_are_not_automatically_confirmed(pdf_bytes):
    from noticebridge.models import Evidence, ExtractedLine

    old, new = _pair(pdf_bytes, "Deadline: 13 December 2026", "Deadline: 14 December 2026")
    old_line = old.lines[0]
    old.lines[0] = ExtractedLine(
        text=old_line.text,
        evidence=Evidence(**{**old_line.evidence.model_dump(), "extraction_method": "ocr"}),
    )
    report = compare_documents(old, new)
    assert report.findings[0].status == "possible_change"
    assert report.findings[0].field_changes[0].outcome == "uncertain"


def test_ocr_sourced_deadlines_cannot_claim_a_contradiction(pdf_bytes):
    from noticebridge.models import Evidence, ExtractedLine

    old = extract_pdf(
        pdf_bytes([["Deadline: 13 December 2026", "Deadline: 14 December 2026"]]),
        document_id="original",
        filename="a.pdf",
    )
    new = extract_pdf(
        pdf_bytes([["Deadline: 13 December 2026"]]), document_id="revised", filename="b.pdf"
    )
    item = old.lines[1]
    old.lines[1] = ExtractedLine(
        text=item.text,
        evidence=Evidence(**{**item.evidence.model_dump(), "extraction_method": "ocr"}),
    )
    report = compare_documents(old, new)
    assert not any(f.status == "contradiction" for f in report.findings)


def test_text_coverage_is_complete_only_when_every_page_has_extracted_text(pdf_bytes):
    old = extract_pdf(
        pdf_bytes([["Deadline: 13 December 2026"], ["Requirements unchanged"]]),
        document_id="original",
        filename="old.pdf",
    )
    new = extract_pdf(
        pdf_bytes([["Deadline: 14 December 2026"], ["Requirements unchanged"]]),
        document_id="revised",
        filename="new.pdf",
    )
    assert compare_documents(old, new).text_coverage == "all_pages_have_text"


def test_partial_text_coverage_is_visible_even_with_valid_findings(pdf_bytes):
    old = extract_pdf(
        pdf_bytes([["Deadline: 13 December 2026"], []]),
        document_id="original",
        filename="old.pdf",
    )
    new = extract_pdf(
        pdf_bytes([["Deadline: 14 December 2026"], ["Information"]]),
        document_id="revised",
        filename="new.pdf",
    )
    report = compare_documents(old, new)
    assert report.text_coverage == "partial"
    assert any(f.status == "confirmed_change" for f in report.findings)
    assert any("omit changes" in warning for warning in report.warnings)


def test_inconclusive_text_coverage_when_either_document_has_no_text(pdf_bytes):
    old = extract_pdf(pdf_bytes([[]]), document_id="original", filename="old.pdf")
    new = extract_pdf(
        pdf_bytes([["Deadline: 14 December 2026"]]), document_id="revised", filename="new.pdf"
    )
    assert compare_documents(old, new).text_coverage == "inconclusive"


def test_repeated_deadline_label_across_pages_is_review_warning_not_contradiction(
    pdf_bytes,
):
    # Separate pages may concern separate phases or distinct requirements.
    old_bytes = pdf_bytes(
        [
            ["Deadline: 13 December 2026"],
            ["Deadline: 14 December 2026"],
        ]
    )
    new_bytes = pdf_bytes(
        [
            ["Deadline: 13 December 2026"],
            ["Deadline: 14 December 2026"],
        ]
    )
    old = extract_pdf(old_bytes, document_id="original", filename="old.pdf")
    new = extract_pdf(new_bytes, document_id="revised", filename="new.pdf")
    result = compare_documents(old, new)
    assert not result.findings
    assert sum("repeated deadline label on pages 1, 2" in w for w in result.warnings) == 2


def test_same_page_contradictions_remain_evidence_linked_across_multiple_pages(
    pdf_bytes,
):
    original = extract_pdf(
        pdf_bytes(
            [
                ["Deadline: 13 December 2026", "Deadline: 14 December 2026"],
                ["Deadline: 18 December 2026", "Deadline: 19 December 2026"],
            ]
        ),
        document_id="original",
        filename="old.pdf",
    )
    revised = extract_pdf(
        pdf_bytes(
            [
                ["Deadline: 13 December 2026", "Deadline: 14 December 2026"],
                ["Deadline: 18 December 2026", "Deadline: 19 December 2026"],
            ]
        ),
        document_id="revised",
        filename="new.pdf",
    )
    report = compare_documents(original, revised)
    contradictions = [f for f in report.findings if f.status == "contradiction"]
    assert len(contradictions) == 4
    assert all(
        len({e.document_id for e in f.supporting_evidence}) == 1
        and len({e.page for e in f.supporting_evidence}) == 1
        for f in contradictions
    )
    assert not any("repeated deadline label on pages" in w for w in report.warnings)


@pytest.mark.parametrize(
    ("passage", "expected"),
    [
        ("Coffee break is available", "general"),
        ("Repayment details will be communicated later", "general"),
        ("The application officer is offering a new programme", "general"),
        ("Please review the certification offered", "general"),
        ("Application fee: Rs. 500", "fee"),
        ("Exam fees must be paid online", "fee"),
        ("The payment deadline is 13 December 2026", "deadline"),
        ("Eligibility: class 12", "eligibility"),
        ("Eligible applicants should apply", "eligibility"),
        ("Ineligible applicants may not register", "eligibility"),
        ("अंतिम तिथि: 13 दिसंबर 2026", "deadline"),
        ("आवेदन शुल्क: 250 रुपये", "fee"),
        ("आवेदन शुल्क।", "fee"),
        ("सभी के लिए पात्रता आवश्यक है", "eligibility"),
        ("पात्रताहीन आवेदन मान्य नहीं", "general"),
        ("Registration closes on 13 Dec 2026", "deadline"),
        ("The final date for submission is 14 Dec 2026", "deadline"),
        ("Last day to apply: 19 Dec 2026", "deadline"),
        ("Gate closing time: 17:00", "time"),
        ("Gate closes at 17:00", "time"),
        ("Examination time: 18:00", "time"),
        ("Eligibility cut-off date: 13 Dec 2026", "eligibility"),
        ("The registration closure notice is available", "general"),
        ("This application closesource reference is unrelated", "general"),
        ("The gate closes atlantis exhibit", "general"),
    ],
)
def test_category_matchers_use_token_boundaries(passage, expected):
    from noticebridge.compare import category_for

    assert category_for(passage) == expected


def test_unrelated_coffee_remarks_do_not_require_fee_verification(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Coffee break at examination center",
            "Coffee service will not be provided",
        )
    )
    assert report.findings
    assert all(f.category == "general" for f in report.findings)
    assert not any("fee" in item.description_en.lower() for item in report.checklist)


def test_real_fee_variants_remain_evidence_backed(pdf_bytes):
    report = compare_documents(*_pair(pdf_bytes, "Exam fees: Rs. 200", "Exam fees: Rs. 300"))
    assert len(report.findings) == 1
    finding = report.findings[0]
    assert finding.category == "fee"
    assert finding.status == "confirmed_change"
    assert finding.field_changes[0].outcome == "changed"
    assert len(report.checklist) == 1


@pytest.mark.parametrize(
    "label",
    [
        "Registration closes on",
        "Application closes on",
        "Last day to apply:",
        "Final date for submission:",
        "Submission closes on",
    ],
)
def test_english_closure_labels_support_evidence_linked_date_changes(pdf_bytes, label):
    old, new = f"{label} 13 Dec 2026", f"{label} 14 Dec 2026"
    report = compare_documents(*_pair(pdf_bytes, old, new))
    (finding,) = report.findings
    assert (finding.status, finding.category) == ("confirmed_change", "deadline")
    assert (finding.original.text, finding.revised.text) == (old, new)
    (delta,) = finding.field_changes
    assert (delta.kind, delta.outcome) == ("date", "changed")
    assert (delta.original.canonical, delta.revised.canonical) == ("2026-12-13", "2026-12-14")
    assert not finding.authority_verified
    assert report.checklist[0].finding_id == finding.id


@pytest.mark.parametrize(
    "label",
    [
        "Gate closing time:",
        "Gate closes at",
        "Entry closes at",
        "Exam starts at",
        "Examination time:",
        "Reporting starts at",
    ],
)
def test_english_schedule_labels_support_evidence_linked_clock_changes(pdf_bytes, label):
    old, new = f"{label} 17:00 IST", f"{label} 18:00 IST"
    report = compare_documents(*_pair(pdf_bytes, old, new))
    (finding,) = report.findings
    assert (finding.status, finding.category) == ("confirmed_change", "time")
    assert (finding.original.text, finding.revised.text) == (old, new)
    (delta,) = finding.field_changes
    assert (delta.kind, delta.outcome) == ("time", "changed")
    assert (delta.original.canonical, delta.revised.canonical) == ("17:00", "18:00")
    assert not finding.authority_verified
    assert report.checklist[0].finding_id == finding.id


def test_eligibility_cutoff_is_not_a_deadline_change(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Eligibility cut-off date: 13 Dec 2026",
            "Eligibility cut-off date: 14 Dec 2026",
        )
    )
    (finding,) = report.findings
    assert finding.category == "eligibility"
    assert not finding.field_changes
    assert not finding.authority_verified


def test_gate_closing_time_keeps_shift_and_zone_scope(pdf_bytes):
    report = compare_documents(
        *_pair(
            pdf_bytes,
            "Gate closing time Shift 1: 17:00 IST",
            "Gate closing time Shift 2: 18:00 UTC",
        )
    )
    assert report.findings
    assert all(f.category == "time" for f in report.findings)
    assert all(f.status != "confirmed_change" for f in report.findings)
    assert not any(delta.outcome == "changed" for f in report.findings for delta in f.field_changes)


@pytest.mark.parametrize(
    ("original", "revised", "category"),
    [
        (
            "Application deadline: 13 December 2026 or 19 December 2026",
            "Application deadline: 13 December 2026 or 20 December 2026",
            "deadline",
        ),
        ("Application fee: Rs. 300 or Rs. 450", "Application fee: Rs. 300 or Rs. 500", "fee"),
    ],
)
def test_multiple_printed_values_do_not_confirm_which_value_changed(
    pdf_bytes,
    original,
    revised,
    category,
):
    report = compare_documents(*_pair(pdf_bytes, original, revised))
    assert len(report.findings) == 1
    (finding,) = report.findings
    assert finding.category == category
    assert finding.status == "possible_change"
    assert finding.original.text == original
    assert finding.revised.text == revised
    assert not finding.field_changes
    assert not finding.authority_verified


@pytest.mark.parametrize(
    ("original", "revised"),
    [
        ("13 December 2026", "19 December 2026"),
        ("2026-12-13", "2026-12-19"),
        ("Rs. 300", "Rs. 450"),
        ("INR 300", "INR 450"),
        ("17:00 IST", "18:00 IST"),
        ("2026-12-13 at 17:00 IST", "2026-12-19 at 18:00 IST"),
        ("09:00 to 10:00", "11:00 to 12:00"),
        ("100", "200"),
    ],
)
def test_bare_values_cannot_claim_confirmed_text_change(pdf_bytes, original, revised):
    from noticebridge.compare import has_descriptive_context

    assert not has_descriptive_context(original)
    assert not has_descriptive_context(revised)
    report = compare_documents(*_pair(pdf_bytes, original, revised))
    assert not any(f.status == "confirmed_change" for f in report.findings)
    assert not any(delta.outcome == "changed" for f in report.findings for delta in f.field_changes)


@pytest.mark.parametrize(
    "text",
    [
        "Application deadline: 13 December 2026",
        "Paper 1 fee: INR 300",
        "Exam starts at 17:00 IST",
        "Room 100",
    ],
)
def test_descriptive_labels_remain_eligible_for_strong_matching(text):
    from noticebridge.compare import has_descriptive_context

    assert has_descriptive_context(text)


@pytest.mark.parametrize(
    ("old_value", "new_value"),
    [
        ("USD 300", "USD 450"),
        ("EUR 300", "EUR 450"),
        ("GBP 300", "GBP 450"),
        ("Rs. -300", "Rs. -450"),
        ("INR -300", "INR -450"),
        ("300 dollars", "450 dollars"),
        ("300 rupees", "450 rupees"),
    ],
)
def test_unlabeled_unsupported_currency_cells_are_review_only(
    pdf_bytes,
    old_value,
    new_value,
):
    from noticebridge.compare import has_descriptive_context

    assert not has_descriptive_context(old_value)
    assert not has_descriptive_context(new_value)
    report = compare_documents(*_pair(pdf_bytes, old_value, new_value))
    assert all(f.status != "confirmed_change" for f in report.findings)
    assert not any(
        delta.outcome == "changed" for finding in report.findings for delta in finding.field_changes
    )


@pytest.mark.parametrize(
    "description",
    [
        "Application fee: USD 300",
        "Parking charge: EUR 300",
        "Payment note: Rs. -300",
        "Foreign-currency fee: GBP 200",
    ],
)
def test_currency_inside_an_explicit_label_keeps_descriptive_context(description):
    from noticebridge.compare import has_descriptive_context

    assert has_descriptive_context(description)

@pytest.mark.parametrize(
    ("old_extra", "new_extra", "expected_roles"),
    [
        ([], ["The revised deadline applies only if the council approves."], ["revised"]),
        (
            ["The application deadline applies only if the council approves."],
            ["The application deadline applies only if the council approves."],
            ["original", "revised"],
        ),
        ([], ["Interview dates are subject to council approval."], []),
        ([], ["The original deadline applies only if approved."], []),
        ([], ["The registration deadline applies only if approved."], []),
        ([], ["Room details are below.", "The revised deadline applies only if approved."], []),
    ],
)
def test_deadline_condition_survives_report_qa(pdf_bytes, old_extra, new_extra, expected_roles):
    from noticebridge.chat_queries import ask_report

    old_lines = ["Application deadline: 10 February 2027.", *old_extra]
    new_lines = ["Application deadline: 17 February 2027.", *new_extra]
    old = extract_pdf(pdf_bytes([old_lines]), document_id="original", filename="a.pdf")
    new = extract_pdf(pdf_bytes([new_lines]), document_id="revised", filename="b.pdf")
    report = compare_documents(old, new)
    deadline = report.findings[0]
    assert [ev.document_id for ev in deadline.supporting_evidence] == expected_roles
    for source in deadline.supporting_evidence:
        doc = old if source.document_id == "original" else new
        assert source == doc.lines[1].evidence

    answer = ask_report(report, "What is the application deadline in the revised notice?")
    assert answer.status == "report_match"
    assert any(c.quote == new_lines[0] for c in answer.citations)
    assert all(c.role == "revised" for c in answer.citations)
    if "revised" in expected_roles:
        assert any(c.quote == new_extra[0] for c in answer.citations)
        assert any("conditional" in line.lower() for line in answer.lines)
        narrow = ask_report(
            report, "What is the application deadline in the revised notice?", max_sources=1
        )
        assert narrow.status == "no_evidence"
    else:
        assert not any("conditional" in line.lower() for line in answer.lines)

    comparison = ask_report(report, "How did the application deadline change?")
    assert {c.quote for c in comparison.citations} >= {old_lines[0], new_lines[0]}
    if "revised" in expected_roles:
        assert new_extra[0] in {c.quote for c in comparison.citations}
        assert any("conditional" in line.lower() for line in comparison.lines)


def test_application_deadline_condition_does_not_cross_pages(pdf_bytes):
    old_data = pdf_bytes([["Application deadline: 10 February 2027."]])
    new_data = pdf_bytes([
        ["Application deadline: 17 February 2027."],
        ["The revised deadline applies only if the council approves."],
    ])
    old = extract_pdf(old_data, document_id="original", filename="a.pdf")
    new = extract_pdf(new_data, document_id="revised", filename="b.pdf")
    assert not compare_documents(old, new).findings[0].supporting_evidence


@pytest.mark.parametrize("conditional_role", ["original", "revised", None])
def test_report_deadline_answer_is_role_scoped(pdf_bytes, conditional_role):
    from noticebridge.chat_queries import ask_report

    dates = {"original": "10 February 2027", "revised": "17 February 2027"}
    documents = []
    qualifier = None
    for role, date in dates.items():
        lines = [f"Application deadline: {date}."]
        if role == conditional_role:
            qualifier = f"The {role} deadline applies only if the council approves."
            lines.append(qualifier)
        documents.append(
            extract_pdf(pdf_bytes([lines]), document_id=role, filename=f"{role}.pdf")
        )

    report = compare_documents(*documents)
    for role, date in dates.items():
        opposite = "revised" if role == "original" else "original"
        answer = ask_report(report, f"What is the application deadline in the {role} notice?")
        assert answer.status == "report_match"
        assert set(c.role for c in answer.citations) == {role}
        assert any(date in bullet for bullet in answer.bullets)
        assert all(dates[opposite] not in bullet for bullet in answer.bullets)
        assert any("conditional" in line for line in answer.lines) == (role == conditional_role)
        if qualifier:
            assert any(c.quote == qualifier for c in answer.citations) == (
                role == conditional_role
            )

    comparison = ask_report(report, "How did the application deadline change?")
    assert set(c.role for c in comparison.citations) == set(dates)
    assert all(any(date in bullet for bullet in comparison.bullets) for date in dates.values())
    if qualifier:
        assert any(c.quote == qualifier for c in comparison.citations)
        assert any(
            conditional_role in line and "conditional" in line for line in comparison.lines
        )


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


def test_report_closing_time_names_scope_when_unchanged_condition_is_on_later_page(pdf_bytes):
    from noticebridge.chat_queries import ask_report

    original_line = "Registration closes at 14:20 IST."
    revised_line = "Registration closes at 16:35 IST."
    condition = "The registration closing time applies only after the atlas board approves it."
    old = extract_pdf(
        pdf_bytes([[original_line], [condition]]), document_id="original", filename="atlas-a.pdf"
    )
    revised = extract_pdf(
        pdf_bytes([[revised_line], [condition]]), document_id="revised", filename="atlas-b.pdf"
    )
    assert any(line.evidence.page == 2 and line.text == condition for line in revised.lines)
    report = compare_documents(old, revised)
    warning = "comparison findings, which may omit conditions printed elsewhere"
    for role, expected in (("original", original_line), ("revised", revised_line)):
        question = f"What is the closing time in the {role} notice?"
        answer = ask_report(report, question)
        assert answer.status == "report_match"
        assert [(c.role, c.page, c.quote) for c in answer.citations] == [(role, 1, expected)]
        assert any(warning in line and "Check the complete notice" in line for line in answer.lines)
        assert any("No effective cutoff was selected" in bullet for bullet in answer.bullets)

    missed = ask_report(report, "What is the revised scholarship closing time?")
    assert missed.status == "no_evidence"
    assert not missed.citations
    assert not any(warning in line for line in missed.lines)
