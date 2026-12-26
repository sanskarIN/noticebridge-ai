"""Offline source-only Q&A tests; no PDF files, network, or model required."""

import json
from types import SimpleNamespace as NS

import pytest

from noticebridge.chat_queries import (
    MAX_QUESTION_CHARS,
    Answer,
    Citation,
    ask_report,
    index_report,
    normalize,
    parse_query,
    tokens,
    valid_citation,
)


def _doc(role="original", **changes):
    item = dict(
        id=role,
        filename=f"{role}.pdf",
        sha256=("a" if role == "original" else "b") * 64,
        page_count=3,
        line_count=20,
        has_extractable_text=True,
        ocr_page_count=0,
        ocr_pages=[],
        pages_with_text=3,
        pages_without_text=[],
        pages_with_unchecked_images=[],
    )
    item.update(changes)
    return NS(**item)


def _evidence(role, text, page=1, **changes):
    item = dict(
        document_id=role,
        filename=f"{role}.pdf",
        page=page,
        text=text,
        bbox=(10.0, 20.0, 420.0, 35.0),
        page_width=612.0,
        page_height=792.0,
        page_rotation=0,
        extraction_method="native",
    )
    item.update(changes)
    return NS(**item)


def _change(kind, old, new, outcome="changed"):
    return NS(
        kind=kind,
        original=NS(kind=kind, raw=old, canonical=old, confidence="parsed"),
        revised=NS(kind=kind, raw=new, canonical=new, confidence="parsed"),
        outcome=outcome,
    )


def _finding(
    identifier="f1",
    category="deadline",
    status="confirmed_change",
    old=None,
    new=None,
    method="deterministic",
    changes=(),
    support=(),
):
    return NS(
        id=identifier,
        category=category,
        status=status,
        match_method=method,
        original=_evidence("original", old) if old is not None else None,
        revised=_evidence("revised", new) if new is not None else None,
        supporting_evidence=list(support),
        field_changes=list(changes),
        authority_verified=False,
        summary_en="Not independently verified",
    )


def _report(findings=None, **updates):
    if findings is None:
        findings = [
            _finding(
                "f1",
                "deadline",
                old="Registration deadline: 10 June 2026",
                new="Registration deadline: 20 June 2026",
                changes=[_change("date", "10 June 2026", "20 June 2026")],
            ),
            _finding(
                "f2",
                "fee",
                old="Application fee INR 200",
                new="Application fee INR 250",
                changes=[_change("amount", "INR 200", "INR 250")],
            ),
            _finding(
                "f3",
                "eligibility",
                "possible_change",
                old="Physics candidates need a diploma",
                new="Physics candidates need a certificate",
            ),
            _finding(
                "f4",
                "instruction",
                "missing_information",
                old="Submit offline validation form",
                new=None,
            ),
            _finding(
                "ai1",
                "time",
                "possible_change",
                method="semantic_proposal",
                old="Hall entry begins 09:00",
                new="Hall entry begins 09:30",
                changes=[_change("time", "09:00", "09:30", "uncertain")],
            ),
        ]
    items = dict(
        documents=[_doc(), _doc("revised")],
        findings=findings,
        checklist=[
            NS(finding_id=f.id, description_en=f"Inspect {f.id}", requires_human_verification=True)
            for f in findings
        ],
        warnings=[],
        text_coverage="all_pages_have_text",
        fuzzy_matching_limited=False,
        automatic_ocr=False,
        semantic_assistance="not_requested",
        verification_policy="Verify issuer",
    )
    items.update(updates)
    return NS(**items)


def test_unicode_tokens_strip_bidi_spoofing_but_keep_indic_words():
    assert normalize("\u202eRegistration\u202c   २०२६") == "registration २०२६"
    assert "चयन" in tokens("चयन प्रक्रिया")


@pytest.mark.parametrize(
    "phrase,expected",
    [
        ("Explain finding #f1", "f1"),
        ("Show case ai12", "ai12"),
        ("Find item f009", "f009"),
        ("No identifier in this question", None),
        ("finding f12345678", None),
    ],
)
def test_explicit_finding_id_has_strict_grammar(phrase, expected):
    assert parse_query(phrase).finding_id == expected


@pytest.mark.parametrize(
    "phrase,expected",
    [
        ("What should I do next?", "actions"),
        ("Is this an official notice?", "authority"),
        ("Which pages need checking?", "coverage"),
        ("Summarize all changes", "overview"),
        ("Which registration deadlines changed?", "findings"),
    ],
)
def test_parsing_avoids_misclassifying_safety_questions(phrase, expected):
    assert parse_query(phrase).focus == expected


def test_malformed_input_and_overlong_questions_are_rejected():
    for invalid in ("", "  ", "A" * (MAX_QUESTION_CHARS + 1), None, 123):
        with pytest.raises(ValueError):
            parse_query(invalid)


def test_report_index_has_real_page_linked_evidence_and_occurrence_frequency():
    search = index_report(_report())
    assert len(search.entries) == 5
    assert search.frequencies["registration"] >= 1
    assert search.frequencies["deadline"] >= 1
    assert search.omitted == 0


def test_document_frequency_counts_entries_and_never_weighted_term_scores():
    report = _report(
        [
            _finding(
                "f1", "deadline",
                old="Nursing registration deadline 10 June 2026",
                new="Registration deadline 20 June 2026",
            )
        ]
    )
    index = index_report(report)
    assert len(index.entries) == 1
    assert index.frequencies["nursing"] == 1
    assert index.frequencies["registration"] == 1
    assert all(1 <= frequency <= len(index.entries) for frequency in index.frequencies.values())

    answer = ask_report(
        report, "What did the original nursing deadline say?", search_index=index
    )
    assert answer.status == "report_match"
    assert answer.finding_ids == ["f1"]
    assert len(answer.citations) == 1
    assert answer.citations[0].role == "original"


def test_deadline_question_yields_both_printed_values_with_no_authentication_claim():
    result = ask_report(_report(), "Which registration deadlines changed?")
    assert result.status == "report_match"
    assert result.finding_ids == ["f1"]
    assert any("10 June" in line and "20 June" in line for line in result.bullets)
    assert {citation.role for citation in result.citations} == {"original", "revised"}
    assert all(citation.page == 1 for citation in result.citations)
    assert all("not an independently authenticated" in item for item in result.limitations)


def test_revised_only_role_cannot_quote_original_role():
    result = ask_report(_report(), "What is the revised application fee?")
    assert result.status == "report_match"
    assert result.finding_ids == ["f2"]
    assert result.citations
    assert all(citation.role == "revised" for citation in result.citations)


def test_semantic_proposals_never_become_confirmed_authority():
    result = ask_report(_report(), "What changed in hall entry time?")
    assert result.finding_ids == ["ai1"]
    assert any("not verified" in bullet for bullet in result.bullets)
    assert any("Possible" in line for line in result.lines)
    assert result.to_json()["authority_verified"] is False


def test_absence_from_one_report_side_does_not_prove_cancellation():
    result = ask_report(_report(), "What happened to offline validation form?")
    assert result.finding_ids == ["f4"]
    assert any("does not prove" in item for item in result.bullets)
    assert not any(citation.role == "revised" for citation in result.citations)


def test_unsupported_topic_abstains_without_echoing_hypothetical_answer():
    result = ask_report(_report(), "What are intergalactic scholarship exemptions?")
    assert result.status == "no_evidence"
    assert result.citations == []
    assert "missing finding" in result.title.lower() or "supporting" in result.title.lower()


def test_direct_id_lookup_is_exact_and_does_not_match_unrelated_text():
    index = index_report(_report())
    found = ask_report(index.report, "Explain finding #f3", search_index=index)
    assert found.finding_ids == ["f3"]
    missing = ask_report(index.report, "Explain finding #f1234", search_index=index)
    assert missing.status == "no_evidence"
    assert missing.citations == []


def test_direct_source_role_request_cannot_invent_missing_side():
    result = ask_report(_report(), "Show revised evidence for finding f4")
    assert result.status == "no_evidence"
    assert result.citations == []
    assert "missing" in result.lines[1].lower()


def test_summary_count_uses_all_report_entries_without_claiming_effective_policy_changes():
    result = ask_report(_report(), "How many deadlines are there?")
    assert result.status == "summary"
    assert "1 finding(s)" in result.lines[0]
    assert "not a count of legally effective" in result.lines[1]
    assert result.citations == []


@pytest.mark.parametrize(
    ("question", "category"),
    [
        ("Did the exam date change?", "exam_date"),
        ("What changed in the examination date?", "exam_date"),
        ("Did the required qualification change?", "eligibility"),
        ("What changed in the work experience requirement?", "eligibility"),
        ("Did the degree requirement change?", "eligibility"),
    ],
)
def test_policy_intelligence_queries_route_to_first_class_categories(question, category):
    assert parse_query(question).category == category


def test_count_query_markers_do_not_become_required_document_tokens():
    parsed = parse_query("How many nursing deadlines changed?")
    assert parsed.is_count
    assert parsed.specific == ("nursing",)
    assert "many" not in parsed.important
    assert "count" not in parse_query("Count of nursing deadlines").important


def test_narrow_count_returns_cited_matches_not_unrelated_category_total():
    report = _report(
        [
            _finding(
                "f1", "deadline",
                old="Nursing registration deadline 10 June 2026",
                new="Nursing registration deadline 20 June 2026",
            ),
            _finding(
                "f2", "deadline",
                old="Pharmacy registration deadline 2 July 2026",
                new="Pharmacy registration deadline 3 July 2026",
            ),
        ]
    )
    answer = ask_report(report, "How many nursing deadlines changed?")
    assert answer.status == "summary"
    assert "1 finding(s)" in answer.lines[0]
    assert answer.finding_ids == ["f1"]
    assert {item.role for item in answer.citations} == {"original", "revised"}
    assert all(item.finding_id == "f1" for item in answer.citations)


def test_narrow_count_abstains_when_only_category_matches():
    answer = ask_report(_report(), "How many nursing deadlines changed in 2027?")
    assert answer.status == "no_evidence"
    assert answer.citations == []
    assert answer.finding_ids == []


def test_count_identifying_terms_must_appear_in_a_real_source_quote():
    report = _report(
        [
            _finding(
                "f1",
                "deadline",
                old="Registration deadline changed 10 June 2026",
                new="Registration deadline changed 20 June 2026",
                changes=[_change("date", "Nursing 2027", "Nursing 2028")],
            )
        ]
    )
    # Field-change metadata is not a source quotation. Never cite a generic
    # passage as if it substantiated the unrelated topic in that metadata.
    answer = ask_report(report, "How many nursing deadlines changed?")
    assert answer.status == "no_evidence"
    assert answer.citations == []


def test_role_scoped_count_requires_topic_on_requested_pdf_side():
    report = _report(
        [
            _finding(
                "f1", "deadline",
                old="Nursing application deadline 10 June 2026",
                new="Application deadline 20 June 2026",
            )
        ]
    )
    # Even a valid revised citation cannot support a term that occurs only
    # on the original side of the reported difference.
    revised = ask_report(report, "How many revised nursing deadlines?")
    assert revised.status == "no_evidence"
    assert revised.citations == []
    original = ask_report(report, "How many original nursing deadlines?")
    assert original.status == "summary"
    assert [item.role for item in original.citations] == ["original"]


def test_count_cannot_join_unrelated_quotes_into_a_single_topic():
    report = _report(
        [
            _finding(
                "f1", "deadline",
                old="Nursing registration deadline 10 June 2026",
                new="Scholarship application deadline 20 June 2026",
            )
        ]
    )
    answer = ask_report(report, "How many nursing scholarship deadlines?")
    assert answer.status == "no_evidence"
    assert answer.citations == []


def test_specific_count_prioritizes_relevant_quote_when_citations_are_limited():
    report = _report(
        [
            _finding(
                "f1", "deadline",
                old="Registration deadline 10 June 2026",
                new="Nursing application deadline 20 June 2026",
            )
        ]
    )
    answer = ask_report(report, "How many nursing deadlines?", max_sources=1)
    assert answer.status == "summary"
    assert len(answer.citations) == 1
    assert answer.citations[0].role == "revised"
    assert "Nursing" in answer.citations[0].quote


def test_role_scoped_count_does_not_invent_missing_side():
    answer = ask_report(_report(), "How many revised instruction findings?")
    assert answer.status == "no_evidence"
    assert answer.citations == []


def test_count_by_finding_id_is_not_replaced_by_category_wide_total():
    answer = ask_report(_report(), "How many cases for finding f2?")
    assert answer.status == "summary"
    assert "1 finding(s)" in answer.lines[0]
    assert answer.finding_ids == ["f2"]
    assert {item.role for item in answer.citations} == {"original", "revised"}


def test_scoped_count_discloses_index_truncation_instead_of_false_complete_total():
    report = _report()
    limited_index = index_report(report, limit=1)
    answer = ask_report(
        report, "How many registration deadlines changed?", search_index=limited_index
    )
    assert answer.status == "summary"
    assert answer.index_limited
    assert "at least 1 finding(s)" in answer.lines[0]
    assert any("omitted 4 later" in line for line in answer.lines)
    assert answer.finding_ids == ["f1"]


@pytest.mark.parametrize(
    "question,status,expected",
    [
        ("How many confirmed changes?", "confirmed_change", 2),
        ("How many possible changes?", "possible_change", 2),
        ("How many unmatched statements?", "missing_information", 1),
        ("How many contradictions?", "contradiction", 0),
    ],
)
def test_plural_status_counts_filter_instead_of_reporting_everything(
    question, status, expected
):
    assert parse_query(question).status == status
    result = ask_report(_report(), question)
    assert result.status == "summary"
    assert f"{expected} finding(s)" in result.lines[0]


def test_count_query_filler_terms_do_not_override_named_topic():
    query = parse_query("How many cases for nursing deadlines?")
    assert query.is_count
    assert query.specific == ("nursing",)
    assert "cases" not in query.important


def test_normal_question_does_not_join_unrelated_topics_across_pdf_sides():
    report = _report(
        [
            _finding(
                "f1",
                "deadline",
                old="Nursing registration deadline 10 June 2026",
                new="Scholarship application deadline 20 June 2026",
            )
        ]
    )
    answer = ask_report(report, "What changed about nursing scholarship deadlines?")
    assert answer.status == "no_evidence"
    assert answer.citations == []
    assert answer.finding_ids == []


def test_normal_question_prefers_a_topic_grounding_quote_with_one_citation():
    report = _report(
        [
            _finding(
                "f1",
                "deadline",
                old="Registration deadline 10 June 2026",
                new="Nursing application deadline 20 June 2026",
            )
        ]
    )
    answer = ask_report(
        report, "What changed about nursing deadlines?", max_sources=1
    )
    assert answer.status == "report_match"
    assert answer.finding_ids == ["f1"]
    assert len(answer.citations) == 1
    assert answer.citations[0].role == "revised"
    assert "Nursing" in answer.citations[0].quote


def test_normal_question_does_not_retrieve_topic_found_only_in_parsed_metadata():
    report = _report(
        [
            _finding(
                "f1", "deadline",
                old="Registration deadline 10 June 2026",
                new="Registration deadline 20 June 2026",
                changes=[_change("date", "Nursing 2027", "Nursing 2028")],
            )
        ]
    )
    answer = ask_report(report, "What changed about nursing deadlines?")
    assert answer.status == "no_evidence"
    assert answer.citations == []


def test_query_treats_generic_what_did_the_original_say_as_filler():
    intent = parse_query("What did the original nursing deadline say?")
    assert intent.focus == "findings"
    assert intent.role == "original"
    assert intent.category == "deadline"
    assert intent.specific == ("nursing",)


def test_normal_role_question_cannot_borrow_topic_from_original_quote():
    report = _report(
        [
            _finding(
                "f1", "deadline",
                old="Nursing registration deadline 10 June 2026",
                new="Registration deadline 20 June 2026",
            )
        ]
    )
    revised = ask_report(report, "What does the revised nursing deadline say?")
    assert revised.status == "no_evidence"
    original = ask_report(report, "What did the original nursing deadline say?")
    assert original.status == "report_match"
    assert original.citations
    assert all(item.role == "original" for item in original.citations)


def test_coverage_reports_empty_pages_and_ocr_ambiguity():
    r = _report()
    r.documents[0].pages_without_text = [2]
    r.documents[0].pages_with_text = 2
    r.documents[0].ocr_page_count = 1
    r.text_coverage = "partial"
    result = ask_report(r, "Which pages need checking?")
    assert result.title == "Extraction coverage"
    assert any("pages without text: 2" in item for item in result.bullets)
    assert any("not" in text for text in result.lines)


def test_official_authority_question_never_returns_a_verified_badge():
    r = _report()
    r.findings[0].authority_verified = True
    result = ask_report(r, "Is the original officially verified?")
    assert result.status == "summary"
    assert result.citations == []
    assert result.to_json()["authority_verified"] is False


def test_next_steps_refer_to_source_pdfs_not_actions_to_pay_or_apply():
    result = ask_report(_report(), "What should I do next?")
    assert result.status == "review"
    assert all("page" in item for item in result.bullets)
    assert all(citation.role in ("original", "revised") for citation in result.citations)
    assert "official authority" in result.lines[0]


def test_forged_and_out_of_page_evidence_is_never_emitted_as_citation():
    r = _report()
    e = r.findings[0].original
    assert valid_citation(e, r)
    e.page = 90
    assert not valid_citation(e, r)
    e.page = 1
    e.filename = "evil.pdf"
    assert not valid_citation(e, r)
    e.filename = "original.pdf"
    e.bbox = (0.0, 0.0, float("inf"), 3.0)
    assert not valid_citation(e, r)
    e.bbox = (10.0, 20.0, 420.0, 35.0)
    assert valid_citation(e, r)


def test_corrupted_evidence_does_not_leak_in_no_match_output():
    r = _report()
    r.findings[0].original.text = "NOT A REAL SOURCE QUOTE"
    r.findings[0].original.page = -1
    r.findings[0].revised.page = -1
    answer = ask_report(r, "Which registration deadline changed?")
    assert answer.status == "no_evidence"
    assert answer.citations == []
    assert "NOT A REAL" not in json.dumps(answer.to_json())


def test_query_index_rejects_using_another_reports_source():
    first = _report()
    second = _report()
    with pytest.raises(ValueError, match="different report"):
        ask_report(second, "What changed?", search_index=index_report(first))


def test_document_index_limit_discloses_skipped_findings():
    r = _report()
    index = index_report(r, limit=2)
    assert index.truncated and index.omitted == 3
    answer = ask_report(r, "Summarize all changes", search_index=index)
    assert answer.status == "summary"
    assert any("omitted" in text for text in answer.lines)


def test_session_context_inherits_previous_question_not_previous_answer():
    follow = parse_query("And what about those?", preceding="What changed about application fees?")
    assert follow.inherited_context
    assert follow.category == "fee"
    assert not any("payment" in token for token in follow.important if token == "malicious")


def test_followup_without_new_topic_inherits_precise_user_context():
    report = _report()
    prior = "Which registration deadlines changed?"
    for followup in ("And what about those?", "And the same one?"):
        answer = ask_report(report, followup, previous_question=prior)
        assert answer.status == "report_match"
        assert answer.finding_ids == ["f1"]
        assert answer.citations
        assert all(item.finding_id == "f1" for item in answer.citations)


def test_contextual_followup_can_select_only_the_revised_pdf():
    answer = ask_report(
        _report(),
        "And what about the revised version?",
        previous_question="What changed about application fees?",
    )
    assert answer.status == "report_match"
    assert answer.finding_ids == ["f2"]
    assert answer.citations
    assert all(item.role == "revised" for item in answer.citations)


def test_quote_free_output_cannot_accidentally_log_uploaded_paragraphs():
    r = _report()
    answer = ask_report(r, "What changed about application fees?")
    data = json.dumps(answer.to_json(with_quotations=False))
    assert "INR 200" not in data
    assert "INR 250" not in data
    assert '"quote"' not in data
    assert '"bbox"' not in data
    assert '"filename"' not in data
    assert '"authority_verified": false' in data


def test_stable_results_under_reordered_nonmatching_lines():
    r = _report()
    one = ask_report(r, "Which registration deadline changed?")
    r.findings.append(
        _finding("f99", "general", old="Completely unrelated event", new="Other unrelated event")
    )
    two = ask_report(r, "Which registration deadline changed?")
    assert one.finding_ids == two.finding_ids
    assert [c.quote for c in one.citations] == [c.quote for c in two.citations]


def test_source_page_deduplication_handles_duplicate_supporting_evidence():
    r = _report()
    original = r.findings[0].original
    r.findings[0].supporting_evidence = [original, original]
    result = ask_report(r, "Which registration deadline changed?")
    assert len(result.citations) == 2


def test_very_large_corpus_still_enforces_index_budget():
    base = _finding(
        "f1", "deadline", old="Registration deadline 10 June", new="Registration deadline 20 June"
    )
    r = _report([base] * 4100)
    index = index_report(r)
    assert len(index.entries) == 4000
    assert index.omitted == 100
    assert index.truncated
    result = ask_report(r, "Which registration deadline changed?", search_index=index)
    assert len(result.finding_ids) <= 8
    assert result.index_limited


def test_citation_serialization_contains_exact_role_page_and_no_authentication():
    citation = Citation("f1", "original", "original.pdf", 2, "Fee INR 25", "native", (0, 1, 2, 3))
    answer = Answer("report_match", "Fee", citations=[citation])
    encoded = answer.to_json()
    assert encoded["citations"][0]["page"] == 2
    assert encoded["citations"][0]["document_id"] == "original"
    assert encoded["authority_verified"] is False



def test_closing_clock_relevance_does_not_answer_from_date_only_even_by_id():
    for query in ("What is the closing time?", "What is the closing time in finding f1?"):
        assert ask_report(_report(), query).status == "no_evidence"
    assert ask_report(_report(), "Compare the deadlines").status == "report_match"


def _report_with_clock(*, new="Registration closes at 6 p.m. IST.", support=(),
                       status="confirmed_change"):
    return _report([_finding(
        old="Registration closes at 17:00 IST.", new=new,
        changes=[_change("time", "17:00", "18:00")], support=support, status=status,
    )])


def test_closing_clock_role_and_comparison_require_printed_canonical_evidence():
    report = _report_with_clock()
    comparison = ask_report(report, "Compare the closing time")
    assert [citation.role for citation in comparison.citations] == ["original", "revised"]
    direct = ask_report(report, "What is the revised closing time in finding f1?")
    assert [citation.role for citation in direct.citations] == ["revised"]
    report = _report_with_clock(new="Deadline: 20 June 2026.")
    assert ask_report(report, "Compare the closing time").status == "no_evidence"
    assert ask_report(report, "What is the revised closing time?").status == "no_evidence"
    fallback = ask_report(report, "What is the closing time?")
    assert [citation.role for citation in fallback.citations] == ["original"]


@pytest.mark.parametrize("quote", [
    "Registration deadline: 20 June 2026. Help desk opens at 18:00.",
    "Registration closes at 18:00 to 19:00.", "Registration closes at 19:00.",
])
def test_closing_clock_rejects_unrelated_or_ambiguous_values(quote):
    assert ask_report(_report_with_clock(new=quote),
                      "What is the revised closing time?").status == "no_evidence"


def test_closing_clock_quotes_recorded_context_or_abstains_atomically():
    condition = _evidence("revised", "The cutoff applies only if the board approves.", page=2)
    report = _report_with_clock(support=(condition,))
    question = "What is the revised closing time?"
    result = ask_report(report, question)
    assert [citation.role for citation in result.citations] == ["revised", "revised"]
    assert ask_report(report, question, max_sources=1).status == "no_evidence"
    assert ask_report(_report_with_clock(status="contradiction"), question).status == "no_evidence"
    assert ask_report(_report_with_clock(status="possible_change"), question).status == "no_evidence"
    uncertain = _report_with_clock()
    uncertain.findings[0].field_changes[0].outcome = "uncertain"
    assert ask_report(uncertain, question).status == "no_evidence"
    apprentice = _evidence("revised", "Apprentice applications are reviewed separately.", page=2)
    assert ask_report(_report_with_clock(support=(apprentice,)),
                      "What is the revised apprentice closing time?").status == "no_evidence"


def test_closing_time_is_withheld_for_same_role_date_conflict():
    old = "Application deadline: 10 February 2027 at 17:00 IST."
    revised = "Application deadline: 17 February 2027 at 18:00 IST."
    competing = "Application deadline: 24 February 2027 at 18:00 IST."
    matched = _finding(
        "f1", old=old, new=revised,
        changes=[_change("date", "10 February 2027", "17 February 2027"),
                 _change("time", "17:00", "18:00")],
    )
    conflict = _finding(
        "f3", status="contradiction",
        support=[_evidence("revised", revised), _evidence("revised", competing)],
    )
    report = _report([matched, conflict])
    for question in (
        "What is the application closing time in the revised notice?",
        "What is the revised closing time in finding f1?",
        "What is the closing time in finding f3?",
        "Compare the application closing time",
    ):
        answer = ask_report(report, question)
        assert answer.status == "no_evidence"
        assert not answer.citations
        assert any("No closing time or date was selected" in line for line in answer.lines)

    date = ask_report(report, "What is the application deadline in the revised notice?",
                      max_findings=1, max_sources=2)
    assert [citation.quote for citation in date.citations] == [revised, competing]
    assert not any("18:00" in bullet for bullet in date.bullets)
    assert not ask_report(
        report, "What is the application deadline in the revised notice?", max_sources=1,
    ).citations

    original = ask_report(report, "What is the original application closing time?")
    assert [(c.role, c.quote) for c in original.citations] == [("original", old)]


def test_clock_conflict_does_not_override_an_unrelated_explicit_finding():
    ordinary = _finding(
        "f4", old="Housing application deadline: 10 February 2027 at 15:00 IST.",
        new="Housing application deadline: 11 February 2027 at 16:00 IST.",
        changes=[_change("time", "15:00", "16:00")],
    )
    conflict = _finding(
        "f3", status="contradiction",
        support=[_evidence("revised", "Application deadline: 17 February 2027 at 18:00 IST."),
                 _evidence("revised", "Application deadline: 24 February 2027 at 18:00 IST.")],
    )
    report = _report([ordinary, conflict])
    for question in ("What is the revised housing application closing time?",
                     "What is the revised closing time in finding f4?"):
        answer = ask_report(report, question)
        assert answer.status == "report_match"
        assert [c.finding_id for c in answer.citations] == ["f4"]
