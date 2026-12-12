"""Multiple notice revisions are only byte-linked; scope identity requires human mapping."""

from __future__ import annotations

import copy
import hashlib
from types import SimpleNamespace

import pytest

from noticebridge.revision_chain import (
    RevisionChainError,
    analyze_revision_chain,
    blank_scope_map,
    prepare_chain,
    validate_scope_map,
)


def summary(role: str, fingerprint: str, *, page_count: int = 1):
    return SimpleNamespace(
        id=role,
        sha256=fingerprint,
        page_count=page_count,
        filename=f"{role}.pdf",
    )


def quote(role: str, text: str):
    return SimpleNamespace(
        document_id=role,
        filename=f"{role}.pdf",
        page=1,
        text=text,
        extraction_method="native",
    )


def value(
    old: str,
    revised: str,
    *,
    kind: str = "date",
    outcome: str = "changed",
    confidence: str = "parsed",
):
    return SimpleNamespace(
        kind=kind,
        outcome=outcome,
        original=SimpleNamespace(raw=old, canonical=old, confidence=confidence),
        revised=SimpleNamespace(raw=revised, canonical=revised, confidence=confidence),
    )


def stage(
    index: int,
    old: str,
    new: str,
    *,
    kind: str = "date",
    method: str = "deterministic",
    extraction: str = "native",
    outcome: str = "changed",
):
    a = hashlib.sha256(f"notice-source-{index}".encode()).hexdigest()
    b = hashlib.sha256(f"notice-source-{index + 1}".encode()).hexdigest()
    old_quote = quote("original", "Prior original source quote for fictional exam")
    new_quote = quote("revised", "Next revised source quote for fictional exam")
    old_quote.extraction_method = extraction
    entry = SimpleNamespace(
        id="f1",
        category={
            "date": "deadline",
            "amount": "fee",
            "time": "time",
            "percentage": "eligibility",
            "age": "eligibility",
            "count": "vacancy",
            "qualification": "eligibility",
            "experience": "eligibility",
            "modality": "instruction",
        }[kind],
        status="confirmed_change" if method == "deterministic" else "possible_change",
        match_method=method,
        original=old_quote,
        revised=new_quote,
        field_changes=[value(old, new, kind=kind, outcome=outcome)],
        authority_verified=False,
    )
    return SimpleNamespace(
        documents=[summary("original", a), summary("revised", b)], findings=[entry]
    )


def series():
    return [stage(0, "2026-12-20", "2026-12-25"), stage(1, "2026-12-25", "2026-12-20")]


def mapping(reports=None, *, kind="date"):
    reports = reports or series()
    packet = blank_scope_map(prepare_chain(reports))
    packet["scopes"] = [
        {
            "scope_id": "registration.deadline",
            "occurrences": [
                {"stage": index, "finding_id": "f1", "value_index": 0, "value_kind": kind}
                for index in range(len(reports))
            ],
            "manually_mapped": True,
            "note": "Human reviewer manually aligned the same printed requirement scope",
        }
    ]
    return packet


def test_revision_index_stays_source_hash_bound_and_without_authority():
    source = series()
    index = prepare_chain(source)
    assert index["stage_count"] == 2
    assert index["stages"][0]["revised_sha256"] == index["stages"][1]["original_sha256"]
    assert index["manual_scope_mapping_required"] is True
    assert not index["authority_verified"]
    assert not index["series_completeness_verified"]
    assert not index["last_notice_is_current"]


def test_chain_index_can_be_prepared_before_any_requirement_is_mapped():
    report_list = series()
    index = prepare_chain(report_list)
    scope = blank_scope_map(index)
    result = analyze_revision_chain(report_list, scope)
    assert result["stage_count"] == 2
    assert result["scope_count"] == 0
    assert result["mapped_source_fields"] == 0
    assert result["unmapped_source_fields"] == 2
    assert not result["authority_verified"]


def test_manual_scope_maps_two_consecutive_versions_without_guessing():
    reports = series()
    scope = mapping(reports)
    linked = validate_scope_map(scope, chain=prepare_chain(reports))
    assert len(linked) == 1
    assert [entry.stage for entry in linked[0].occurrences] == [0, 1]
    assert linked[0].manually_mapped


def test_identical_first_and_last_printed_dates_flag_reversion_candidate_only():
    report_list = series()
    outcome = analyze_revision_chain(report_list, mapping(report_list))
    scope = outcome["scopes"][0]
    assert scope["pattern"] == "printed_value_reversion_candidate"
    assert scope["net_printed_delta"]["calendar_day_delta"] == 0
    assert scope["net_printed_delta"]["manually_mapped_and_verified"] is False
    assert scope["human_source_review_required"] is True
    assert scope["issuer_verified"] is False
    assert not outcome["latest_pdf_is_current"]


def test_unbroken_forward_date_changes_are_not_marked_as_policy_reversal():
    reports = [stage(0, "2026-12-20", "2026-12-25"), stage(1, "2026-12-25", "2027-01-05")]
    analysis = analyze_revision_chain(reports, mapping(reports))
    record = analysis["scopes"][0]
    assert record["pattern"] == "changed_printed_value"
    assert record["net_printed_delta"]["calendar_day_delta"] == 16
    assert record["human_source_review_required"] is True


def test_unbroken_fee_changes_use_exact_decimal_arithmetic():
    reports = [
        stage(0, "INR 100.00", "INR 150.00", kind="amount"),
        stage(1, "INR 150.00", "INR 130.00", kind="amount"),
    ]
    record = analyze_revision_chain(reports, mapping(reports, kind="amount"))["scopes"][0]
    assert record["value_kind"] == "amount"
    assert record["net_printed_delta"]["printed_inr_delta"] == "30.00"
    assert record["pattern"] == "changed_printed_value"


def test_time_revisions_never_claim_known_timezone_or_day():
    reports = [
        stage(0, "09:30", "10:00", kind="time"),
        stage(1, "10:00", "12:00", kind="time"),
    ]
    record = analyze_revision_chain(reports, mapping(reports, kind="time"))["scopes"][0]
    assert record["net_printed_delta"]["clock_time_zone_known"] is False
    assert record["net_printed_delta"]["calendar_day_delta"] is None


def test_exam_date_can_be_manually_mapped_across_revision_chain():
    reports = [
        stage(0, "2027-05-01", "2027-05-03"),
        stage(1, "2027-05-03", "2027-05-05"),
    ]
    for source in reports:
        source.findings[0].category = "exam_date"
    record = analyze_revision_chain(reports, mapping(reports))["scopes"][0]
    assert record["net_printed_delta"]["calendar_day_delta"] == 4
    assert record["human_source_review_required"] is True


def test_percentage_revisions_use_exact_decimal_point_delta():
    reports = [
        stage(0, "60", "65", kind="percentage"),
        stage(1, "65", "62.5", kind="percentage"),
    ]
    record = analyze_revision_chain(
        reports, mapping(reports, kind="percentage")
    )["scopes"][0]
    assert record["net_printed_delta"]["printed_percentage_point_delta"] == "2.5"
    assert record["pattern"] == "changed_printed_value"


def test_age_revisions_report_numeric_difference_without_policy_inference():
    reports = [
        stage(0, "18", "21", kind="age"),
        stage(1, "21", "20", kind="age"),
    ]
    record = analyze_revision_chain(reports, mapping(reports, kind="age"))["scopes"][0]
    assert record["net_printed_delta"]["printed_age_year_delta"] == 2
    assert record["human_source_review_required"] is True


def test_vacancy_and_experience_revisions_keep_exact_numeric_deltas():
    vacancies = [
        stage(0, "100", "125", kind="count"),
        stage(1, "125", "120", kind="count"),
    ]
    vacancy = analyze_revision_chain(vacancies, mapping(vacancies, kind="count"))["scopes"][0]
    assert vacancy["net_printed_delta"]["printed_position_delta"] == 20

    experience = [
        stage(0, "24", "36", kind="experience"),
        stage(1, "36", "48", kind="experience"),
    ]
    requirement = analyze_revision_chain(
        experience, mapping(experience, kind="experience")
    )["scopes"][0]
    assert requirement["net_printed_delta"]["printed_experience_month_delta"] == 24


def test_qualification_revisions_never_infer_equivalence():
    reports = [
        stage(0, "btech", "mtech", kind="qualification"),
        stage(1, "mtech", "master", kind="qualification"),
    ]
    record = analyze_revision_chain(
        reports, mapping(reports, kind="qualification")
    )["scopes"][0]
    assert record["net_printed_delta"]["qualification_equivalence_inferred"] is False


def test_modality_revisions_never_infer_policy_effect():
    reports = [
        stage(0, "required", "permitted", kind="modality"),
        stage(1, "permitted", "optional", kind="modality"),
    ]
    record = analyze_revision_chain(
        reports, mapping(reports, kind="modality")
    )["scopes"][0]
    assert record["net_printed_delta"]["first_printed"] == "required"
    assert record["net_printed_delta"]["last_printed"] == "optional"
    assert record["net_printed_delta"]["policy_effect_inferred"] is False


def test_inconsistent_printed_transition_is_not_connected_by_position():
    reports = [stage(0, "2026-12-20", "2026-12-25"), stage(1, "2026-12-30", "2027-01-05")]
    record = analyze_revision_chain(reports, mapping(reports))["scopes"][0]
    assert record["net_printed_delta"] is None
    assert record["pattern"] == "unresolved"
    assert any("conflicts" in message for message in record["uncertainty_reasons"])


def test_gaps_in_manually_mapped_history_prevent_false_net_change():
    reports = [
        stage(0, "2026-12-20", "2026-12-25"),
        stage(1, "2026-12-25", "2026-12-27"),
        stage(2, "2026-12-27", "2026-12-20"),
    ]
    scope = mapping(reports)
    scope["scopes"][0]["occurrences"].pop(1)
    record = analyze_revision_chain(reports, scope)["scopes"][0]
    assert record["net_printed_delta"] is None
    assert record["pattern"] == "unresolved"
    assert any("intermediate" in x for x in record["uncertainty_reasons"])


def test_semantic_pairing_remains_a_review_caveat():
    reports = [
        stage(0, "2026-12-20", "2026-12-25", method="semantic_proposal"),
        stage(1, "2026-12-25", "2026-12-20"),
    ]
    record = analyze_revision_chain(reports, mapping(reports))["scopes"][0]
    assert record["net_printed_delta"] is None
    assert any("semantic" in warning for warning in record["uncertainty_reasons"])


def test_machine_ocr_pairing_requires_visual_review_in_the_chain():
    reports = [
        stage(0, "2026-12-20", "2026-12-25", extraction="ocr"),
        stage(1, "2026-12-25", "2026-12-20"),
    ]
    record = analyze_revision_chain(reports, mapping(reports))["scopes"][0]
    assert record["net_printed_delta"] is None
    assert any("OCR" in reason for reason in record["uncertainty_reasons"])


def test_repeated_prior_canonical_value_is_an_oscillation_candidate():
    reports = [
        stage(0, "2026-12-20", "2026-12-25"),
        stage(1, "2026-12-25", "2026-12-20"),
        stage(2, "2026-12-20", "2027-01-01"),
    ]
    record = analyze_revision_chain(reports, mapping(reports))["scopes"][0]
    assert record["pattern"] == "oscillating_printed_value_candidate"
    assert record["net_printed_delta"]["calendar_day_delta"] == 12


def test_hash_continuity_is_required_before_any_scope_trend():
    reports = [stage(0, "2026-12-20", "2026-12-25"), stage(4, "2026-12-25", "2027-01-01")]
    with pytest.raises(RevisionChainError, match="hashes"):
        prepare_chain(reports)


def test_identical_hash_with_conflicting_page_count_is_rejected():
    reports = series()
    reports[1].documents[0].page_count = 2
    with pytest.raises(RevisionChainError, match="page count"):
        prepare_chain(reports)


def test_chain_digest_changes_if_a_source_pdf_fingerprint_changes():
    earlier = prepare_chain(series())
    changed = series()
    changed[1].documents[1].sha256 = "f" * 64
    later = prepare_chain(changed)
    assert earlier["chain_sha256"] != later["chain_sha256"]


def test_first_and_last_pdf_are_not_claimed_to_be_official_or_current():
    result = analyze_revision_chain(series(), mapping())
    assert result["notice_sequence_complete"] is False
    assert result["fully_independent_source_review_completed"] is False
    assert result["authority_verified"] is False
    for scope in result["scopes"]:
        assert scope["human_source_review_required"]


@pytest.mark.parametrize(
    ("change", "match"),
    [
        (lambda p: p.update(kind="official-revision-map"), "version"),
        (lambda p: p.update(schema_version=True), "version"),
        (lambda p: p.update(chain_sha256="a" * 64), "different"),
        (lambda p: p.update(human_mapping_is_authenticated=True), "identity"),
        (lambda p: p.update(issuer_authority_verified=True), "identity"),
        (lambda p: p.update(mapping_indicates_official_rule=True), "identity"),
        (lambda p: p["scopes"][0].update(manually_mapped=False), "intentionally"),
        (lambda p: p["scopes"][0].update(scope_id="../../escape"), "unique"),
        (lambda p: p["scopes"][0].update(note="x"), "note"),
        (lambda p: p["scopes"][0]["occurrences"].reverse(), "increasing"),
        (lambda p: p["scopes"][0]["occurrences"][0].update(stage=True), "stage"),
        (lambda p: p["scopes"][0]["occurrences"][0].update(stage=9), "stage"),
        (lambda p: p["scopes"][0]["occurrences"][0].update(finding_id="../../f1"), "finding"),
        (lambda p: p["scopes"][0]["occurrences"][0].update(value_index=-1), "index"),
        (lambda p: p["scopes"][0]["occurrences"][0].update(value_index=True), "index"),
        (lambda p: p["scopes"][0]["occurrences"][0].update(value_kind="secret"), "kind"),
    ],
)
def test_invalid_explicit_scope_mapping_rejected(change, match):
    source = series()
    packet = mapping(source)
    change(packet)
    with pytest.raises(RevisionChainError, match=match):
        analyze_revision_chain(source, packet)


def test_duplicate_scope_ids_are_rejected_even_with_different_occurrences():
    source = series()
    packet = mapping(source)
    packet["scopes"].append(copy.deepcopy(packet["scopes"][0]))
    with pytest.raises(RevisionChainError, match="unique"):
        validate_scope_map(packet, chain=prepare_chain(source))


def test_mapped_field_cannot_be_added_to_two_different_scope_names():
    source = series()
    packet = mapping(source)
    second = copy.deepcopy(packet["scopes"][0])
    second["scope_id"] = "separate.deadline"
    packet["scopes"].append(second)
    with pytest.raises(RevisionChainError, match="multiple scopes"):
        analyze_revision_chain(source, packet)


def test_scope_map_cannot_link_different_field_kinds():
    source = series()
    packet = mapping(source)
    packet["scopes"][0]["occurrences"][1]["value_kind"] = "amount"
    with pytest.raises(RevisionChainError, match="Cannot combine"):
        analyze_revision_chain(source, packet)


def test_scope_references_must_exist_in_original_report():
    source = series()
    packet = mapping(source)
    packet["scopes"][0]["occurrences"][0]["finding_id"] = "f123"
    with pytest.raises(RevisionChainError, match="does not uniquely exist"):
        analyze_revision_chain(source, packet)


def test_scope_references_must_use_correct_value_kind():
    source = series()
    packet = mapping(source)
    packet["scopes"][0]["occurrences"][0]["value_kind"] = "amount"
    with pytest.raises(RevisionChainError):
        analyze_revision_chain(source, packet)


def test_a_single_stage_may_be_indexed_but_cannot_support_cross_revision_trend():
    source = [stage(0, "2026-12-20", "2026-12-25")]
    packet = blank_scope_map(prepare_chain(source))
    assert analyze_revision_chain(source, packet)["scope_count"] == 0
    packet["scopes"] = [
        {
            "scope_id": "one.scope",
            "manually_mapped": True,
            "note": "One source pair cannot support a cross-report trend",
            "occurrences": [
                {"stage": 0, "finding_id": "f1", "value_index": 0, "value_kind": "date"}
            ],
        }
    ]
    with pytest.raises(RevisionChainError, match="at least two"):
        analyze_revision_chain(source, packet)


def test_unchanged_report_fields_are_preserved_but_not_called_official():
    reports = [
        stage(0, "2026-12-20", "2026-12-20", outcome="same_value"),
        stage(1, "2026-12-20", "2026-12-20", outcome="same_value"),
    ]
    scope = analyze_revision_chain(reports, mapping(reports))["scopes"][0]
    assert scope["pattern"] == "unchanged_printed_value"
    assert scope["net_printed_delta"]["same_syntactic_value"] is True


def test_no_automatic_scope_guesses_even_if_the_same_labels_repeat():
    reports = series()
    chain = analyze_revision_chain(reports, blank_scope_map(prepare_chain(reports)))
    assert chain["scope_count"] == 0
    assert chain["unmapped_source_fields"] == 2
    assert chain["pattern_counts"]["printed_value_reversion_candidate"] == 0


def test_the_mapping_report_never_copies_full_pdf_quotes_or_reviewer_notes():
    source = series()
    scope = analyze_revision_chain(source, mapping(source))
    import json

    output = json.dumps(scope)
    assert "Prior original source quote" not in output
    assert "Human reviewer manually aligned" not in output
    assert len(scope["scopes"][0]["scope_note_sha256"]) == 64
