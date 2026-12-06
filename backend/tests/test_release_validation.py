"""Fail-closed admission of human-review reconciliations into release scoring."""

import copy

import pytest
from release_fixtures import corpus_with_pair, human_reviews

from noticebridge.release_validation import (
    ReconciliationError,
    validate_reconciliation,
)


def check(review=None, registry=None):
    return validate_reconciliation(review or human_reviews(), registry or corpus_with_pair())


def mutation_test(fn):
    corrupted = copy.deepcopy(human_reviews())
    fn(corrupted)
    with pytest.raises((ReconciliationError, ValueError)):
        check(corrupted)


def test_original_reconciliation_passes_exact_source_and_label_checks():
    report = human_reviews()
    registry = corpus_with_pair()
    assert check(report, registry) == report
    assert len(report["cases"]) == 5
    assert report["independent_human_identity_verified"] is False


def test_adjudication_preserves_source_identity_and_is_revalidated():
    reviewed = human_reviews(second_same=False, adjudicate=True)
    result = check(reviewed)
    assert result["adjudication_included"] is True
    assert result["adjudicated_cases"] == 1
    assert result["unresolved_cases"] == 0


def test_plain_disagreement_is_preserved_as_unresolved():
    review = human_reviews(second_same=False)
    result = check(review)
    assert result["unresolved_cases"] == 1
    assert any(case["resolution"] == "reviewer_disagreement" for case in result["cases"])


def test_review_without_coordinator_key_cannot_be_scored():
    review = human_reviews(key=False)
    with pytest.raises(ReconciliationError, match="coordinator"):
        check(review)


def test_missing_heldout_sources_are_not_inferred_from_filename():
    from noticebridge.corpus_registry import new_registry

    with pytest.raises((ReconciliationError, ValueError), match="held-out"):
        check(registry=new_registry())


def test_original_and_revised_must_be_registered_under_same_event_family():
    from dataclasses import replace

    reg = corpus_with_pair()
    modified = tuple(
        replace(item, event_family="other-event") if item.notice_role == "revised" else item
        for item in reg.sources
    )
    mismatched = replace(reg, sources=modified)
    with pytest.raises(ReconciliationError, match="family"):
        check(registry=mismatched)


@pytest.mark.parametrize(
    "field,value",
    [
        ("kind", "unexpected"),
        ("schema_version", "1"),
        ("schema_version", True),
        ("schema_version", 9),
        ("authority_verified", True),
        ("independent_human_identity_verified", True),
        ("source_notices_authenticated", True),
        ("coordinator_key_included", False),
        ("adjudication_included", "yes"),
        ("packet_sha256", "missing"),
        ("packet_sha256", "A" * 64),
        ("reviewer_pseudonyms", []),
        ("reviewer_pseudonyms", ["Reviewer_A", "reviewer_a"]),
        ("reviewer_pseudonyms", ["Reviewer_B", "Reviewer_A"]),
        ("reviewer_pseudonyms", ["Reviewer_A", "Reviewer_B", "extra"]),
        ("review_submission_fingerprints", []),
        ("review_submission_fingerprints", ["bad", "other"]),
        ("case_count", True),
        ("case_count", -1),
        ("case_count", 5000),
        ("unresolved_cases", True),
        ("unresolved_cases", -1),
        ("unresolved_cases", 4),
        ("adjudicated_cases", 1),
        ("adjudicated_cases", False),
        ("resolution_counts", {}),
        ("limitations", []),
        ("limitations", ["X"]),
        ("cases", "invalid"),
        ("cases", []),
    ],
)
def test_imports_cannot_override_global_review_contract(field, value):
    mutation_test(lambda report: report.update({field: value}))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda a: a.update(original="f" * 64),
        lambda a: a.update(revised="f" * 64),
        lambda a: a.update(original="notsha"),
        lambda a: a.update(revised=10),
        lambda a: a.update(revised=a["original"]),
        lambda a: a.update(extra="field"),
        lambda a: a.pop("original"),
    ],
)
def test_import_rejects_swapped_or_tampered_pdf_fingerprints(mutate):
    mutation_test(lambda report: mutate(report["source_fingerprints"]))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda c: c.update(case_id="case-invalid"),
        lambda c: c.update(case_id="case-" + "A" * 24),
        lambda c: c.update(case_id=True),
        lambda c: c.update(resolution="unknown"),
        lambda c: c.update(resolution="recorded_adjudication"),
        lambda c: c.update(resolution="recorded_consensus", agreed_relation=None),
        lambda c: c.update(agreed_relation="made_up"),
        lambda c: c.update(agreed_change_kind="unknown"),
        lambda c: c.update(source_roles=[]),
        lambda c: c.update(source_roles=["revised", "original"]),
        lambda c: c.update(source_roles=["official"]),
        lambda c: c.update(source_roles=["original", "original"]),
        lambda c: c.update(authority_verified=True),
        lambda c: c.update(source_notices_authenticated=True),
        lambda c: c.update(coordinator_finding_id=None),
        lambda c: c.update(coordinator_finding_id="f/1"),
        lambda c: c.update(machine_status="verified"),
        lambda c: c.update(machine_category="source_authority"),
        lambda c: c.update(machine_match_method="local_ai_verified"),
        lambda c: c.update(extra="unexpected"),
        lambda c: c.pop("reviewer_labels"),
    ],
)
def test_import_rejects_tampered_review_case(mutate):
    mutation_test(lambda report: mutate(report["cases"][0]))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(reviewer="OtherReviewer"),
        lambda r: r.update(reviewer=10),
        lambda r: r.update(relation="officially_true"),
        lambda r: r.update(relation="unanswered"),
        lambda r: r.update(relation="same_requirement"),
        lambda r: r.update(change_kind="unknown"),
        lambda r: r.update(change_kind="none"),
        lambda r: r.update(change_kind="unsupported_type"),
        lambda r: r.update(extra="injected"),
        lambda r: r.pop("relation"),
    ],
)
def test_reviewers_cannot_supply_unrelated_labels_or_kinds(mutate):
    mutation_test(lambda report: mutate(report["cases"][0]["reviewer_labels"][0]))


@pytest.mark.parametrize("category", ["exam_date", "correction_window", "vacancy"])
def test_first_class_category_and_human_label_are_supported_end_to_end(category):
    reviewed = human_reviews()
    row = reviewed["cases"][0]
    row["machine_category"] = category
    row["agreed_change_kind"] = category
    for label in row["reviewer_labels"]:
        label["change_kind"] = category
    assert check(reviewed)["cases"][0]["agreed_change_kind"] == category


def test_reviewers_cannot_be_duplicate_with_different_row_order():
    def change(report):
        rows = report["cases"][0]["reviewer_labels"]
        rows[1]["reviewer"] = rows[0]["reviewer"]

    mutation_test(change)


def test_case_repeated_under_two_positions_is_rejected():
    def change(report):
        report["cases"][1]["case_id"] = report["cases"][0]["case_id"]

    mutation_test(change)


def test_non_material_judgment_with_money_kind_is_rejected():
    def change(report):
        row = report["cases"][0]
        row["resolution"] = "recorded_consensus"
        row["agreed_relation"] = "same_requirement"
        row["agreed_change_kind"] = "fee"
        for label in row["reviewer_labels"]:
            label["relation"] = "same_requirement"
            label["change_kind"] = "fee"

    mutation_test(change)


def test_one_sided_source_cannot_be_material_change():
    mutation_test(lambda report: report["cases"][0].update(source_roles=["original"]))


def test_case_cannot_fabricate_adjudication_pseudonym():
    def change(report):
        row = report["cases"][0]
        row["resolution"] = "recorded_adjudication"
        row["adjudicator_pseudonym"] = "Reviewer_A"

    mutation_test(change)


def test_case_cannot_claim_adjudication_without_report_flag():
    reviewed = human_reviews(second_same=False, adjudicate=True)
    reviewed["adjudication_included"] = False
    with pytest.raises(ReconciliationError):
        check(reviewed)


@pytest.mark.parametrize(
    "field,value",
    [
        ("cases", 4),
        ("exact_relation_agreements", 4),
        ("exact_label_agreements", 4),
        ("ambiguous_cases", 1),
        ("observed_relation_agreement", 0.9),
        ("chance_relation_agreement", 0.9),
        ("cohen_kappa", 0.5),
        ("agreement_without_confidence", False),
    ],
)
def test_reported_agreement_metrics_must_match_source_votes(field, value):
    mutation_test(lambda report: report["agreement_metrics"].update({field: value}))


def test_reported_cases_must_have_exact_review_schema():
    mutation_test(lambda report: report.update(cases=[{"case_id": "not enough"}]))


def test_reported_resolution_counter_can_never_be_manually_padded():
    mutation_test(lambda report: report["resolution_counts"].update(recorded_consensus=99))


def test_reviewer_label_mismatches_inconsistently_reported_as_consensus_rejected():
    def change(report):
        row = report["cases"][0]
        row["reviewer_labels"][1].update(relation="same_requirement", change_kind="none")

    mutation_test(change)


def test_reviewer_disagreement_cannot_claim_a_resolved_label():
    report = human_reviews(second_same=False)
    conflicting = [
        item for item in report["cases"] if item["resolution"] == "reviewer_disagreement"
    ][0]
    conflicting["agreed_relation"] = "material_change"
    with pytest.raises(ReconciliationError):
        check(report)


def test_unresolved_disagreement_must_not_have_copied_first_vote():
    report = human_reviews(second_same=False)
    conflicting = [
        item for item in report["cases"] if item["resolution"] == "reviewer_disagreement"
    ][0]
    conflicting["agreed_change_kind"] = "deadline"
    with pytest.raises(ReconciliationError):
        check(report)


def test_report_does_not_contain_private_source_passages():
    report = human_reviews()
    assert "Application deadline" not in str(report)
    assert "source_notices_authenticated" in report


def test_same_report_is_deterministic_on_repeated_validation():
    report = human_reviews()
    registry = corpus_with_pair()
    assert validate_reconciliation(report, registry) == validate_reconciliation(report, registry)
