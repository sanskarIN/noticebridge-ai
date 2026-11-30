"""No review decision is authority proof: reconciliation and adjudication tests."""

import copy

import pytest
from test_review_packets import filled_submission, report

from noticebridge.review_packets import build_packet
from noticebridge.review_reconcile import (
    adjudication_form,
    confusion_matrix,
    reconcile,
    validate_adjudication,
)
from noticebridge.review_wire import ReviewWireError


def setup():
    source_report = report()
    from test_review_packets import source

    source_report.findings[2].revised = source("revised", "Submit documents via the portal", page=3)
    source_report.findings[3].original = source(
        "original", "Candidates must present a ticket", page=3
    )
    packet, key, _ = build_packet(source_report)
    return (
        packet,
        key,
        filled_submission(packet, "Reviewer_A"),
        filled_submission(packet, "Reviewer_B"),
    )


def decision(form, index, *, relation, kind="none", inspection="both_pages_checked"):
    form["decisions"][index].update(relation=relation, change_kind=kind, inspection=inspection)


def test_unanimous_human_review_has_only_recorded_not_official_consensus():
    packet, key, a, b = setup()
    result = reconcile(packet, a, b, coordinator_key=key)
    assert result["resolution_counts"] == {"recorded_consensus": len(packet["cases"])}
    assert result["unresolved_cases"] == 0
    assert result["case_count"] == len(packet["cases"])
    assert result["authority_verified"] is False
    assert result["independent_human_identity_verified"] is False
    assert result["source_notices_authenticated"] is False
    assert all(row["authority_verified"] is False for row in result["cases"])
    assert all(row["machine_status"] is not None for row in result["cases"])


def test_without_key_no_machine_label_is_released():
    packet, _, a, b = setup()
    result = reconcile(packet, a, b)
    assert not result["coordinator_key_included"]
    assert all(row["machine_status"] is None for row in result["cases"])
    assert all(row["coordinator_finding_id"] is None for row in result["cases"])


def test_disagreements_are_not_silently_resolved_by_first_vote():
    packet, _, a, b = setup()
    decision(b, 0, relation="same_requirement")
    result = reconcile(packet, a, b)
    conflicted = [c for c in result["cases"] if c["resolution"] == "reviewer_disagreement"]
    assert len(conflicted) == 1
    assert conflicted[0]["agreed_relation"] is None
    assert conflicted[0]["agreed_change_kind"] is None
    assert result["unresolved_cases"] == 1


def test_matching_uncertain_votes_remain_uncertain_not_consensus():
    packet, _, a, b = setup()
    for form in (a, b):
        decision(
            form, 0, relation="insufficient_context", kind="unknown", inspection="partially_checked"
        )
    result = reconcile(packet, a, b)
    assert result["resolution_counts"]["consensus_uncertain"] == 1
    assert result["unresolved_cases"] == 1


def test_same_relation_different_change_kind_is_a_disagreement():
    packet, _, a, b = setup()
    b["decisions"][0]["change_kind"] = "fee"
    result = reconcile(packet, a, b)
    assert result["resolution_counts"]["reviewer_disagreement"] == 1
    assert result["agreement_metrics"]["exact_relation_agreements"] == 5
    assert result["agreement_metrics"]["exact_label_agreements"] == 4


def test_kappa_is_undefined_for_perfectly_constant_label_distribution():
    packet, _, a, b = setup()
    result = reconcile(packet, a, b)
    metrics = result["agreement_metrics"]
    assert metrics["observed_relation_agreement"] == 1
    assert metrics["chance_relation_agreement"] == 1
    assert metrics["cohen_kappa"] is None


def test_nontrivial_kappa_is_finite_and_bounded():
    packet, _, a, b = setup()
    for form in (a, b):
        decision(form, 1, relation="same_requirement")
        decision(form, 2, relation="unrelated_passages")
    decision(b, 4, relation="same_requirement")
    result = reconcile(packet, a, b)
    assert -1 <= result["agreement_metrics"]["cohen_kappa"] <= 1
    assert result["agreement_metrics"]["exact_relation_agreements"] == 4


def test_adjudication_form_does_not_disclose_reviewers_votes():
    packet, _, a, b = setup()
    decision(b, 1, relation="same_requirement")
    form = adjudication_form(packet, a, b, "Adjudicator_C")
    assert form["independence_attested"] is False
    assert len(form["decisions"]) == 1
    assert form["decisions"][0]["relation"] == "unanswered"
    assert "Reviewer_A" not in str(form)
    assert "Reviewer_B" not in str(form)


def test_disagreement_can_be_adjudicated_with_explicit_source_check():
    packet, key, a, b = setup()
    decision(b, 1, relation="same_requirement")
    form = adjudication_form(packet, a, b, "Adjudicator_C")
    form["independence_attested"] = True
    decision(form, 0, relation="material_change", kind="fee")
    assert validate_adjudication(form, packet, a, b)
    result = reconcile(packet, a, b, coordinator_key=key, adjudication=form)
    assert result["adjudicated_cases"] == 1
    assert result["adjudication_included"]
    assert result["resolution_counts"]["recorded_adjudication"] == 1
    assert result["unresolved_cases"] == 0
    assert all(not row["source_notices_authenticated"] for row in result["cases"])


def test_uncertain_adjudication_does_not_clear_release_gates():
    packet, _, a, b = setup()
    decision(b, 2, relation="same_requirement")
    form = adjudication_form(packet, a, b, "Adjudicator_C")
    form["independence_attested"] = True
    decision(form, 0, relation="unreadable_source", kind="unknown", inspection="partially_checked")
    result = reconcile(packet, a, b, adjudication=form)
    assert result["resolution_counts"]["adjudicated_uncertain"] == 1
    assert result["unresolved_cases"] == 1


def test_adjudication_cannot_replace_agreed_cases():
    packet, _, a, b = setup()
    form = adjudication_form(packet, a, b, "Adjudicator_C")
    assert form["decisions"] == []
    form["independence_attested"] = True
    form["decisions"].append(copy.deepcopy(a["decisions"][0]))
    with pytest.raises(ReviewWireError):
        validate_adjudication(form, packet, a, b)


def test_adjudicator_cannot_be_either_initial_reviewer():
    packet, _, a, b = setup()
    for name in ("Reviewer_A", "reviewer_a", "Reviewer_B"):
        with pytest.raises(ReviewWireError):
            adjudication_form(packet, a, b, name)


def test_duplicate_reviewer_pseudonyms_are_rejected_case_insensitively():
    packet, _, a, b = setup()
    b["reviewer_pseudonym"] = "reviewer_a"
    with pytest.raises(ReviewWireError, match="distinct"):
        reconcile(packet, a, b)


def test_unattested_submission_cannot_be_reconciled():
    packet, _, a, b = setup()
    b["independence_attested"] = False
    with pytest.raises(ReviewWireError, match="attest"):
        reconcile(packet, a, b)


def test_machine_confusion_matrix_omits_unmapped_and_unresolved():
    packet, key, a, b = setup()
    decision(b, 0, relation="same_requirement")
    result = reconcile(packet, a, b, coordinator_key=key)
    matrix = confusion_matrix(result)
    assert matrix["included_cases"] == 4
    assert matrix["excluded_unresolved_or_unmapped"] == 1
    assert matrix["real_world_accuracy_proven"] is False
    assert sum(sum(row.values()) for row in matrix["matrix"].values()) == 4


def test_machine_matrix_without_key_has_no_scored_cases():
    packet, _, a, b = setup()
    matrix = confusion_matrix(reconcile(packet, a, b))
    assert matrix["included_cases"] == 0
    assert matrix["excluded_unresolved_or_unmapped"] == 5


def test_coordinator_key_cannot_be_substituted_from_a_different_batch():
    packet, _, a, b = setup()
    from test_review_packets import source

    source_report = report()
    source_report.findings[2].revised = source("revised", "Submit documents via the portal", page=3)
    source_report.findings[3].original = source(
        "original", "Candidates must present a ticket", page=3
    )
    changed_packet, different_key, _ = build_packet(source_report, batch_key="different")
    assert packet != changed_packet
    with pytest.raises(ReviewWireError):
        reconcile(packet, a, b, coordinator_key=different_key)


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema_version", 3),
        ("kind", "other"),
        ("authority_verified", True),
        ("independence_attested", False),
        ("method", "model_generated"),
        ("adjudicator_pseudonym", "Reviewer_A"),
        ("packet_sha256", "a" * 64),
        ("unresolved_case_count", 999),
    ],
)
def test_invalid_adjudicator_root_fields_fail_closed(field, value):
    packet, _, a, b = setup()
    decision(b, 0, relation="same_requirement")
    form = adjudication_form(packet, a, b, "Adjudicator_C")
    form["independence_attested"] = True
    decision(form, 0, relation="same_requirement")
    form[field] = value
    with pytest.raises(ReviewWireError):
        validate_adjudication(form, packet, a, b)


@pytest.mark.parametrize(
    "field,value",
    [
        ("case_id", "case-" + "9" * 24),
        ("relation", "confirmed"),
        ("change_kind", "unsupported"),
        ("inspection", "automatic"),
        ("note", "\u202e hidden"),
    ],
)
def test_adjudicator_answer_must_be_valid_and_known(field, value):
    packet, _, a, b = setup()
    decision(b, 0, relation="same_requirement")
    form = adjudication_form(packet, a, b, "Adjudicator_C")
    form["independence_attested"] = True
    decision(form, 0, relation="same_requirement")
    form["decisions"][0][field] = value
    with pytest.raises(ReviewWireError):
        validate_adjudication(form, packet, a, b)


def test_case_order_not_dependent_on_reviewer_list_order():
    packet, _, a, b = setup()
    a["decisions"].reverse()
    b["decisions"].reverse()
    result = reconcile(packet, a, b)
    assert [c["case_id"] for c in result["cases"]] == [case["case_id"] for case in packet["cases"]]


def test_source_label_values_cannot_be_changed_after_reconciliation():
    packet, key, a, b = setup()
    record = reconcile(packet, a, b, coordinator_key=key)
    assert record["source_fingerprints"] == packet["source_fingerprints"]
    assert record["packet_sha256"] == key["packet_sha256"]
    assert record["review_submission_fingerprints"]
