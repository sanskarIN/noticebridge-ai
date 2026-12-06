"""Independent human review: neutral packets, source binding and strict imports."""

import copy
import hashlib
import json
from types import SimpleNamespace as NS

import pytest

from noticebridge.review_packets import (
    blank_submission,
    build_packet,
    submission_summary,
    validate_coordinator_key,
    validate_packet,
    validate_submission,
)
from noticebridge.review_wire import ReviewWireError, canonical_digest


def source(role, text, page=1, extraction="native", **updates):
    record = dict(
        document_id=role,
        filename=f"{role}.pdf",
        page=page,
        text=text,
        extraction_method=extraction,
        bbox=(12.0, 45.0, 500.0, 60.0),
        page_width=612.0,
        page_height=792.0,
        page_rotation=0,
    )
    record.update(updates)
    return NS(**record)


def finding(
    identifier,
    first,
    second,
    *,
    category="deadline",
    status="possible_change",
    match_method="deterministic",
    supporting=(),
):
    return NS(
        id=identifier,
        original=first,
        revised=second,
        supporting_evidence=list(supporting),
        category=category,
        status=status,
        match_method=match_method,
        similarity=0.9,
        authority_verified=False,
    )


def report():
    records = [
        finding(
            "f1",
            source("original", "Application deadline: 2 June 2026"),
            source("revised", "Application deadline: 12 June 2026"),
            status="confirmed_change",
        ),
        finding(
            "f2",
            source("original", "The fee is INR 200", page=2),
            source("revised", "The fee is INR 250", page=2),
            category="fee",
            match_method="semantic_proposal",
        ),
        finding(
            "f3",
            source("original", "Submit documents via the portal", page=3),
            None,
            category="instruction",
            status="missing_information",
        ),
        finding(
            "f4",
            None,
            source("revised", "Candidates must present hall ticket", page=3),
            category="eligibility",
            status="missing_information",
        ),
        finding(
            "f5",
            source("original", "Entrance starts at 9am", page=1, extraction="ocr"),
            source("revised", "Entrance starts at 10am", page=1),
            category="time",
        ),
    ]
    docs = [
        NS(
            id=role,
            filename=f"{role}.pdf",
            sha256=hashlib.sha256(role.encode()).hexdigest(),
            page_count=5,
        )
        for role in ("original", "revised")
    ]
    return NS(
        documents=docs, findings=records, checklist=[NS(finding_id=f"f{n}") for n in (1, 2, 5)]
    )


def packet():
    return build_packet(report())


def filled_submission(packet_value, reviewer, *, relation="material_change", kind="deadline"):
    form = blank_submission(packet_value, reviewer)
    form["independence_attested"] = True
    cases = {case["case_id"]: case for case in packet_value["cases"]}
    for decision in form["decisions"]:
        both = len({ref["role"] for ref in cases[decision["case_id"]]["source_references"]}) == 2
        decision.update(
            relation=relation if both else "insufficient_context",
            change_kind=kind if both else "unknown",
            inspection="both_pages_checked" if both else "partially_checked",
            note="Relevant source pages inspected",
        )
    return form


def test_all_findings_are_included_and_bound_to_distinct_neutral_case_ids():
    result, key, stats = packet()
    assert len(result["cases"]) == len(key["mapping"]) == 5
    assert stats.case_count == 5
    assert stats.with_both_roles == 3
    assert stats.single_role == 2
    assert stats.ocr_sources == 1
    ids = [row["case_id"] for row in result["cases"]]
    assert len(ids) == len(set(ids))
    assert set(ids) == {row["case_id"] for row in key["mapping"]}
    assert result["authority_verified"] is False
    assert all(case_id.startswith("case-") for case_id in ids)


def test_machine_classification_is_excluded_from_reviewers_packet():
    result, key, _ = packet()
    text = json.dumps(result)
    for secret in [
        "confirmed_change",
        "possible_change",
        "semantic_proposal",
        "match_method",
        "machine_category",
        '"similarity":',
        "finding_id",
    ]:
        assert secret not in text
    assert "confirmed_change" in json.dumps(key)
    assert "f1" in json.dumps(key)
    assert "The fee is INR 250" in text


def test_packet_is_deterministic_for_identical_source_report():
    first, key, stats = packet()
    again, next_key, next_stats = packet()
    assert first == again
    assert key == next_key
    assert stats == next_stats
    assert canonical_digest(first) == key["packet_sha256"]


def test_another_batch_key_changes_case_order_not_case_identity():
    first, _, _ = build_packet(report(), batch_key="one")
    second, _, _ = build_packet(report(), batch_key="two")
    assert {case["case_id"] for case in first["cases"]} == {
        case["case_id"] for case in second["cases"]
    }
    assert first["batch_key"] != second["batch_key"]


def test_all_cases_and_review_only_scope_are_distinct():
    full, _, _ = packet()
    limited, _, stats = build_packet(report(), scope="requires_review")
    assert len(full["cases"]) == 5
    assert len(limited["cases"]) == 3
    assert stats.excluded == 0


def test_scope_limit_maintains_explicit_excluded_count():
    result, _, summary = build_packet(report(), max_cases=2)
    assert len(result["cases"]) == 2
    assert result["excluded_findings"] == 3
    assert summary.truncated is True
    assert summary.excluded == 3


def test_packet_contains_native_or_ocr_source_references_without_changing_quotes():
    result, _, _ = packet()
    items = [ref for case in result["cases"] for ref in case["source_references"]]
    assert any(ref["extraction"] == "ocr" for ref in items)
    assert any(ref["quote"] == "The fee is INR 250" for ref in items)
    assert all(
        ref["quote_sha256"] == hashlib.sha256(ref["quote"].encode()).hexdigest() for ref in items
    )


def test_coordinator_key_validates_against_packet():
    result, key, _ = packet()
    assert validate_packet(result) == result
    assert validate_coordinator_key(key, result) == key


def test_exam_date_machine_category_survives_coordinator_validation():
    candidate = report()
    candidate.findings[0].category = "exam_date"
    packet_value, key, _ = build_packet(candidate)
    mapped = next(row for row in key["mapping"] if row["finding_id"] == "f1")
    assert mapped["machine_category"] == "exam_date"
    assert validate_coordinator_key(key, packet_value) == key


def test_blank_submission_never_attests_independence_or_machine_fills_labels():
    result, _, _ = packet()
    form = blank_submission(result, "Reviewer_002")
    assert form["independence_attested"] is False
    assert len(form["decisions"]) == 5
    assert all(
        row["relation"] == "unanswered" and row["inspection"] == "not_checked"
        for row in form["decisions"]
    )
    assert validate_submission(form, result, complete=False) == form
    with pytest.raises(ReviewWireError, match="attest"):
        validate_submission(form, result, complete=True)


def test_complete_review_requires_all_case_ids_and_manual_inspection():
    result, _, _ = packet()
    form = filled_submission(result, "Reviewer_002")
    assert validate_submission(form, result, complete=True) == form
    summary = submission_summary(form, result)
    assert summary["answered"] == 5
    assert summary["unanswered"] == 0
    assert summary["authority_verified"] is False


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema_version", 2),
        ("schema_version", True),
        ("kind", "noticebridge-export"),
        ("authority_verified", True),
        ("human_review_only", False),
        ("excluded_findings", -1),
        ("excluded_findings", True),
        ("scope", "AI_verified"),
        ("source_roles", None),
        ("source_fingerprints", None),
        ("cases", {}),
        ("limitations", []),
        ("batch_key", ""),
    ],
)
def test_packet_rejects_invalid_root_fields(field, value):
    result, _, _ = packet()
    result[field] = value
    with pytest.raises(ReviewWireError):
        validate_packet(result)


@pytest.mark.parametrize(
    "field,value",
    [
        ("case_id", "f1"),
        ("case_id", "case-zzzzzzzzzzzzzzzzzzzzzzzz"),
        ("review_instruction", ""),
        ("source_references", []),
        ("source_references", None),
    ],
)
def test_packet_rejects_invalid_case_fields(field, value):
    result, _, _ = packet()
    result["cases"][0][field] = value
    with pytest.raises(ReviewWireError):
        validate_packet(result)


@pytest.mark.parametrize(
    "field,value",
    [
        ("role", "both"),
        ("filename", "..\\stolen.pdf"),
        ("filename", "revised.pdf"),
        ("page", 0),
        ("page", 999),
        ("page", True),
        ("quote", ""),
        ("quote_sha256", "0" * 64),
        ("bbox", [0, float("inf"), 1, 1]),
        ("bbox", [0, 1, 2]),
        ("extraction", "generated"),
    ],
)
def test_packet_rejects_invalid_evidence_fields(field, value):
    result, _, _ = packet()
    result["cases"][0]["source_references"][0][field] = value
    with pytest.raises(ReviewWireError):
        validate_packet(result)


def test_duplicate_cases_are_rejected_even_if_quotes_are_identical():
    result, _, _ = packet()
    result["cases"].append(copy.deepcopy(result["cases"][0]))
    with pytest.raises(ReviewWireError, match="Duplicate"):
        validate_packet(result)


def test_coordinator_mapping_must_follow_packet_order():
    result, key, _ = packet()
    key["mapping"].reverse()
    with pytest.raises(ReviewWireError):
        validate_coordinator_key(key, result)


def test_coordinator_key_cannot_bind_to_a_changed_packet():
    result, key, _ = packet()
    result["cases"][0]["review_instruction"] += " Use the updated date."
    with pytest.raises(ReviewWireError, match="bind"):
        validate_coordinator_key(key, result)


def test_valid_review_rejects_forged_source_pair_even_when_ids_match():
    result, _, _ = packet()
    form = filled_submission(result, "Reviewer_002")
    form["source_fingerprints"]["original"] = "0" * 64
    with pytest.raises(ReviewWireError):
        validate_submission(form, result)


@pytest.mark.parametrize(
    "change_kind",
    [
        "deadline",
        "exam_date",
        "correction_window",
        "fee",
        "eligibility",
        "vacancy",
        "time",
        "other",
    ],
)
def test_material_change_requires_explicit_category(change_kind):
    result, _, _ = packet()
    form = filled_submission(result, "Reviewer_002", kind=change_kind)
    assert validate_submission(form, result) == form


@pytest.mark.parametrize("relation", ["same_requirement", "unrelated_passages"])
def test_negative_relation_accepts_none_category(relation):
    result, _, _ = packet()
    form = filled_submission(result, "Reviewer_002", relation=relation, kind="none")
    assert validate_submission(form, result) == form


@pytest.mark.parametrize("relation", ["insufficient_context", "unreadable_source"])
def test_uncertain_relation_does_not_claim_a_category(relation):
    result, _, _ = packet()
    form = filled_submission(result, "Reviewer_002")
    form["decisions"][0].update(
        relation=relation, change_kind="unknown", inspection="partially_checked"
    )
    assert validate_submission(form, result)


@pytest.mark.parametrize(
    "field,value",
    [
        ("relation", "auto_confirmed"),
        ("change_kind", "AI"),
        ("inspection", "by_model"),
        ("note", "\x00"),
        ("note", "\u202e hidden"),
        ("case_id", "case-" + "f" * 24),
    ],
)
def test_review_rejects_unknown_or_unsafe_decision_fields(field, value):
    result, _, _ = packet()
    form = filled_submission(result, "Reviewer_002")
    form["decisions"][0][field] = value
    with pytest.raises(ReviewWireError):
        validate_submission(form, result)


def test_unknown_case_and_duplicate_answer_fail_closed():
    result, _, _ = packet()
    form = filled_submission(result, "Reviewer_002")
    form["decisions"].append(copy.deepcopy(form["decisions"][0]))
    with pytest.raises(ReviewWireError):
        validate_submission(form, result)


def test_submission_of_partial_review_is_explicitly_allowed_for_drafts_only():
    result, _, _ = packet()
    form = blank_submission(result, "Reviewer_002")
    del form["decisions"][-1]
    assert validate_submission(form, result, complete=False)
    with pytest.raises(ReviewWireError):
        validate_submission(form, result, complete=True)


def test_blind_labels_cannot_be_auto_populated_from_engine_status():
    result, key, _ = packet()
    form = blank_submission(result, "Reviewer_002")
    assert all(item["relation"] == "unanswered" for item in form["decisions"])
    assert any(item["machine_status"] == "confirmed_change" for item in key["mapping"])


def test_boolean_page_numbers_and_floats_do_not_pass_as_int():
    result, _, _ = packet()
    for page in (True, 1.0, "1"):
        clone = copy.deepcopy(result)
        clone["cases"][0]["source_references"][0]["page"] = page
        with pytest.raises(ReviewWireError):
            validate_packet(clone)


def test_no_findings_yields_review_packet_without_false_assurance():
    empty = report()
    empty.findings = []
    empty.checklist = []
    result, key, summary = build_packet(empty)
    assert result["cases"] == []
    assert key["mapping"] == []
    assert summary.case_count == 0
    assert result["authority_verified"] is False


def test_reviewer_display_name_does_not_allow_markup_or_spaces():
    result, _, _ = packet()
    for candidate in ("a", "../file", " spaces ", "<h1>test</h1>", "x\u202eabc"):
        with pytest.raises(ReviewWireError):
            blank_submission(result, candidate)
