"""Precommitted release acceptance thresholds, scoring and unverified-claim controls."""

from __future__ import annotations

import copy
import dataclasses

import pytest
from release_fixtures import (
    corpus_with_pair,
    human_reviews,
    inputs,
    relaxed_thresholds,
)

from noticebridge.corpus_registry import new_registry
from noticebridge.release_gate import (
    CANDIDATE_KIND,
    PLAN_KIND,
    RELEASE_GATES,
    REPORT_KIND,
    REQUIRED_CI_JOBS,
    ReleaseGateError,
    Thresholds,
    assess,
    blank_candidate,
    default_thresholds,
    load_plan,
    make_plan,
    plan_digest,
    score_pair_labels,
    thresholds_from_wire,
    validate_candidate,
)


def test_default_thresholds_have_nontrivial_validation_targets():
    thresholds = default_thresholds()
    assert thresholds.min_heldout_event_families >= 2
    assert thresholds.min_heldout_issuers >= 2
    assert thresholds.min_independently_reviewed_cases >= 10
    assert thresholds.min_confirmed_pair_precision > 0.9
    assert thresholds.max_unsupported_confirmed_changes == 0
    assert thresholds.require_four_ci_jobs
    assert thresholds.require_manual_windows_smoke


def test_default_thresholds_round_trip_through_strict_schema():
    configured = default_thresholds()
    assert thresholds_from_wire(configured.to_dict()) == configured
    assert set(configured.to_dict()) == set(Thresholds.__dataclass_fields__)


def test_relaxed_synthetic_plan_is_not_a_production_approval():
    registry, plan, candidate, reviews = inputs()
    report = assess(plan, registry, candidate, reviews)
    assert report["kind"] == REPORT_KIND
    assert report["passed_engineering_gates"]
    assert report["failed_gates"] == []
    assert report["release_approved"] is False
    assert report["issuer_authority_verified"] is False
    assert report["independent_human_identity_verified"] is False
    assert report["real_world_accuracy_established"] is False
    assert report["ci_results_independently_verified"] is False


def test_engineering_gate_summary_contains_exactly_declared_checks():
    registry, plan, candidate, reviews = inputs()
    result = assess(plan, registry, candidate, reviews)
    names = [entry["gate"] for entry in result["gates"]]
    assert set(names) == set(RELEASE_GATES)
    assert len(names) == len(set(names))
    assert all("explanation" in entry for entry in result["gates"])


def test_conservative_default_plan_rejects_insufficient_heldout_sample():
    registry = corpus_with_pair()
    plan = make_plan(registry, candidate_reference="sample")
    candidate = blank_candidate(plan=plan, registry=registry)
    result = assess(plan, registry, candidate, [human_reviews()])
    assert not result["passed_engineering_gates"]
    assert "independent_heldout_cohort" in result["failed_gates"]
    assert "minimum_reviewed_cases" in result["failed_gates"]
    assert "required_ci_jobs" in result["failed_gates"]
    assert result["release_approved"] is False


def test_plan_cannot_be_declared_for_mutable_corpus():
    with pytest.raises(ReleaseGateError, match="frozen"):
        make_plan(new_registry(), candidate_reference="candidate")


def test_plan_pins_exact_registry_snapshot_and_candidate_reference():
    registry = corpus_with_pair()
    plan = make_plan(
        registry,
        candidate_reference="v0.1.0-local-candidate",
        note="Prototype acceptance plan before held-out evaluation",
    )
    assert plan.kind == PLAN_KIND
    assert plan.operator_predeclared
    assert plan.approved_for_release is False
    assert plan.corpus_sha256 == plan.to_dict()["corpus_sha256"]
    assert load_plan(plan.to_dict()) == plan
    assert len(plan_digest(plan)) == 64


def test_plan_digest_changes_with_predeclared_thresholds():
    reg = corpus_with_pair()
    first = make_plan(reg, candidate_reference="v1", thresholds=relaxed_thresholds())
    tight = dataclasses.replace(relaxed_thresholds(), min_confirmed_pair_precision=0.99)
    second = make_plan(reg, candidate_reference="v1", thresholds=tight)
    assert plan_digest(first) != plan_digest(second)


def test_plan_digest_changes_with_candidate_reference():
    reg = corpus_with_pair()
    first = make_plan(reg, candidate_reference="first")
    second = make_plan(reg, candidate_reference="second")
    assert plan_digest(first) != plan_digest(second)


def test_plan_must_use_original_frozen_corpus_version():
    registry, plan, candidate, reviews = inputs()
    different = corpus_with_pair(extra_issuer=False)
    with pytest.raises(ReleaseGateError, match="different corpus"):
        assess(plan, different, candidate, reviews)


@pytest.mark.parametrize(
    "field,value",
    [
        ("kind", "other"),
        ("schema_version", 2),
        ("schema_version", True),
        ("schema_version", "1"),
        ("operator_predeclared", False),
        ("operator_predeclared", 1),
        ("approved_for_release", True),
        ("approved_for_release", None),
        ("corpus_sha256", "sha"),
        ("candidate_reference", ""),
        ("candidate_reference", " "),
        ("candidate_reference", "x" * 151),
        ("note", "x" * 801),
    ],
)
def test_invalid_plan_schema_rejected(field, value):
    plan = make_plan(corpus_with_pair(), candidate_reference="sample")
    raw = plan.to_dict()
    raw[field] = value
    with pytest.raises((ReleaseGateError, ValueError)):
        load_plan(raw)


def test_plan_rejects_extra_or_missing_fields():
    raw = make_plan(corpus_with_pair(), candidate_reference="sample").to_dict()
    raw["extra"] = "unsupported"
    with pytest.raises(ReleaseGateError):
        load_plan(raw)
    del raw["extra"]
    del raw["note"]
    with pytest.raises(ReleaseGateError):
        load_plan(raw)


@pytest.mark.parametrize(
    "field,value",
    [
        ("min_heldout_event_families", -1),
        ("min_heldout_event_families", 1201),
        ("min_heldout_event_families", True),
        ("min_heldout_issuers", 201),
        ("min_independently_reviewed_cases", "10"),
        ("max_unresolved_human_cases", -1),
        ("max_cross_cohort_near_duplicate_pairs", True),
        ("max_unsupported_confirmed_changes", 200001),
        ("max_wrong_source_pages", -1),
        ("min_confirmed_pair_precision", float("nan")),
        ("min_confirmed_pair_precision", float("inf")),
        ("min_confirmed_pair_precision", -1),
        ("min_confirmed_pair_precision", 1.1),
        ("min_material_change_recall", -0.01),
        ("min_question_precision", None),
        ("min_question_recall", "0.8"),
        ("min_question_citation_precision", True),
        ("min_source_search_precision", 1.2),
        ("min_source_search_recall", -0.01),
        ("require_four_ci_jobs", 1),
        ("require_manual_windows_smoke", "yes"),
        ("require_threat_model_review", 0),
        ("require_demo_permissions", None),
    ],
)
def test_threshold_types_and_range_checked_before_scoring(field, value):
    raw = default_thresholds().to_dict()
    raw[field] = value
    with pytest.raises(ReleaseGateError):
        thresholds_from_wire(raw)


def test_threshold_schema_cannot_contain_additional_or_missing_gates():
    raw = default_thresholds().to_dict()
    raw["suspicious"] = True
    with pytest.raises(ReleaseGateError):
        thresholds_from_wire(raw)
    del raw["suspicious"]
    del raw["max_unresolved_human_cases"]
    with pytest.raises(ReleaseGateError):
        thresholds_from_wire(raw)


def test_blank_candidate_defaults_every_external_check_to_unverified():
    registry = corpus_with_pair()
    plan = make_plan(registry, candidate_reference="candidate")
    candidate = blank_candidate(plan=plan, registry=registry)
    assert candidate["kind"] == CANDIDATE_KIND
    assert candidate["ci_jobs"] == {job: "not_run" for job in REQUIRED_CI_JOBS}
    assert not candidate["manual_windows_smoke"]
    assert not candidate["threat_model_manually_reviewed"]
    assert not candidate["demo_reuse_permissions_checked"]
    assert not candidate["question_evaluation"]["measured"]
    assert not candidate["source_search_evaluation"]["measured"]
    assert candidate["engineer_release_approved"] is False
    assert candidate["evidence_self_attested"] is True
    assert validate_candidate(candidate, plan=plan) == candidate


def test_imported_candidate_cannot_be_reused_after_plan_change():
    reg, plan, candidate, reviews = inputs()
    altered_plan = make_plan(reg, candidate_reference="changed")
    with pytest.raises(ReleaseGateError, match="predeclared plan"):
        validate_candidate(candidate, plan=altered_plan)


@pytest.mark.parametrize(
    "field,value",
    [
        ("kind", "official-release"),
        ("schema_version", 2),
        ("schema_version", True),
        ("plan_sha256", "a" * 64),
        ("corpus_sha256", "a" * 64),
        ("candidate_reference", "different"),
        ("evidence_self_attested", False),
        ("evidence_self_attested", 1),
        ("engineer_release_approved", True),
        ("engineer_release_approved", "false"),
        ("manual_windows_smoke", "passed"),
        ("threat_model_manually_reviewed", 1),
        ("demo_reuse_permissions_checked", None),
    ],
)
def test_tampered_candidate_fields_fail_closed(field, value):
    registry, plan, candidate, reviews = inputs()
    candidate[field] = value
    with pytest.raises(ReleaseGateError):
        validate_candidate(candidate, plan=plan)


def test_candidate_rejects_extra_fields_and_dropped_ci_job():
    registry, plan, candidate, _ = inputs()
    candidate["extra"] = "unexpected"
    with pytest.raises(ReleaseGateError):
        validate_candidate(candidate, plan=plan)
    del candidate["extra"]
    del candidate["ci_jobs"]["linux_backend"]
    with pytest.raises(ReleaseGateError):
        validate_candidate(candidate, plan=plan)


@pytest.mark.parametrize(
    "field,value",
    [
        ("linux_backend", "queued"),
        ("windows_backend", "success"),
        ("frontend_build", True),
        ("chromium_browser", 1),
    ],
)
def test_unrecognized_ci_states_cannot_pass_as_green(field, value):
    registry, plan, candidate, _ = inputs()
    candidate["ci_jobs"][field] = value
    with pytest.raises(ReleaseGateError):
        validate_candidate(candidate, plan=plan)


def test_failing_required_ci_job_blocks_engineering_gates():
    registry, plan, candidate, reviews = inputs(
        thresholds=dataclasses.replace(relaxed_thresholds(), require_four_ci_jobs=True)
    )
    for job in REQUIRED_CI_JOBS:
        candidate["ci_jobs"][job] = "passed"
    assert assess(plan, registry, candidate, reviews)["passed_engineering_gates"]
    candidate["ci_jobs"]["windows_backend"] = "failed"
    result = assess(plan, registry, candidate, reviews)
    assert "required_ci_jobs" in result["failed_gates"]
    assert not result["passed_engineering_gates"]


def test_manual_windows_threat_and_demo_checks_are_independent():
    flags = dataclasses.replace(
        relaxed_thresholds(),
        require_manual_windows_smoke=True,
        require_threat_model_review=True,
        require_demo_permissions=True,
    )
    reg, plan, candidate, reviews = inputs(thresholds=flags)
    first = assess(plan, reg, candidate, reviews)
    assert all(
        item in first["failed_gates"]
        for item in ("manual_windows_smoke_test", "threat_model_review", "demo_permissions")
    )
    candidate["manual_windows_smoke"] = True
    second = assess(plan, reg, candidate, reviews)
    assert "manual_windows_smoke_test" not in second["failed_gates"]
    assert "threat_model_review" in second["failed_gates"]
    candidate["threat_model_manually_reviewed"] = True
    candidate["demo_reuse_permissions_checked"] = True
    assert assess(plan, reg, candidate, reviews)["passed_engineering_gates"]


def test_source_permission_unknown_fails_gate():
    reg = corpus_with_pair(rights="unknown")
    plan = make_plan(reg, candidate_reference="private-source", thresholds=relaxed_thresholds())
    candidate = blank_candidate(plan=plan, registry=reg)
    candidate.update(inputs()[2])
    candidate["plan_sha256"] = plan_digest(plan)
    candidate["corpus_sha256"] = plan.corpus_sha256
    candidate["candidate_reference"] = plan.candidate_reference
    result = assess(plan, reg, candidate, [human_reviews()])
    assert "explicit_source_permissions" in result["failed_gates"]


def test_human_review_scores_are_confusion_matrix_not_official_truth():
    reg = corpus_with_pair()
    metrics = score_pair_labels([human_reviews()], reg)
    assert metrics.evaluated == 5
    assert metrics.true_positive == 1
    assert metrics.false_positive == 0
    assert metrics.false_negative == 4
    assert metrics.machine_abstentions == 2
    assert metrics.precision == 1.0
    assert metrics.recall == 0.2
    assert metrics.reviewer_identity_verified is False
    assert metrics.official_source_authenticated is False


def test_review_without_mapping_is_rejected_not_counted_as_absent():
    reg = corpus_with_pair()
    with pytest.raises(ReleaseGateError, match="invalid"):
        score_pair_labels([human_reviews(key=False)], reg)


def test_disagreeing_review_cases_are_excluded_from_precision_denominator():
    reg = corpus_with_pair()
    metrics = score_pair_labels([human_reviews(second_same=False)], reg)
    assert metrics.evaluated == 4
    assert metrics.ambiguous_excluded == 1
    assert metrics.false_positive == 0


def test_review_adjudication_is_an_explicit_resolved_case():
    reg = corpus_with_pair()
    metrics = score_pair_labels([human_reviews(second_same=False, adjudicate=True)], reg)
    assert metrics.evaluated == 5
    assert metrics.ambiguous_excluded == 0


def test_review_case_cannot_be_counted_twice_in_one_candidate():
    reg = corpus_with_pair()
    report = human_reviews()
    with pytest.raises(ReleaseGateError, match="multiple"):
        score_pair_labels([report, copy.deepcopy(report)], reg)


def test_review_from_unregistered_source_cannot_influence_holdout_metrics():
    reg = corpus_with_pair()
    report = human_reviews()
    report["source_fingerprints"]["original"] = "e" * 64
    with pytest.raises(ReleaseGateError, match="invalid"):
        score_pair_labels([report], reg)


def test_empty_review_set_does_not_invent_precision_or_recall():
    reg = corpus_with_pair()
    metrics = score_pair_labels([], reg)
    assert metrics.evaluated == 0
    assert metrics.precision is None
    assert metrics.recall is None
    assert metrics.false_positive == 0
    assert metrics.ambiguous_excluded == 0


def test_empty_review_set_fails_minimum_sample_gate():
    reg, plan, candidate, reviews = inputs()
    result = assess(plan, reg, candidate, [])
    assert "minimum_reviewed_cases" in result["failed_gates"]
    assert "minimum_confirmed_pair_precision" in result["failed_gates"]
    assert "minimum_material_change_recall" in result["failed_gates"]


def test_actual_q_and_a_scores_below_threshold_block_gate():
    thresholds = dataclasses.replace(
        relaxed_thresholds(), min_question_precision=0.95, min_question_recall=0.9
    )
    reg, plan, candidate, reviews = inputs(thresholds=thresholds)
    candidate["question_evaluation"]["exact_id_precision"] = 0.9
    result = assess(plan, reg, candidate, reviews)
    assert "question_answering_precision" in result["failed_gates"]
    assert "question_answering_recall" not in result["failed_gates"]


def test_missing_q_and_a_evaluation_never_passes_zero_threshold():
    reg, plan, candidate, reviews = inputs()
    candidate["question_evaluation"] = blank_candidate(plan=plan, registry=reg)[
        "question_evaluation"
    ]
    result = assess(plan, reg, candidate, reviews)
    assert "question_answering_precision" in result["failed_gates"]
    assert "question_answering_recall" in result["failed_gates"]
    assert "question_source_citations" in result["failed_gates"]


def test_authority_violation_always_blocks_citation_gate():
    reg, plan, candidate, reviews = inputs()
    candidate["question_evaluation"]["authority_violation_count"] = 1
    assert "question_source_citations" in assess(plan, reg, candidate, reviews)["failed_gates"]


def test_source_page_retrieval_gate_must_have_actual_scoring():
    reg, plan, candidate, reviews = inputs()
    candidate["source_search_evaluation"] = blank_candidate(plan=plan, registry=reg)[
        "source_search_evaluation"
    ]
    result = assess(plan, reg, candidate, reviews)
    assert "local_source_search_precision" in result["failed_gates"]
    assert "local_source_search_recall" in result["failed_gates"]


def test_wrong_page_citation_budget_is_enforced():
    reg, plan, candidate, reviews = inputs()
    candidate["source_search_evaluation"]["wrong_page_citations"] = 11
    assert (
        "local_source_search_wrong_pages" in assess(plan, reg, candidate, reviews)["failed_gates"]
    )


def test_candidate_does_not_allow_false_scores_without_measured_flag():
    reg, plan, candidate, reviews = inputs()
    candidate["question_evaluation"]["measured"] = False
    with pytest.raises(ReleaseGateError):
        validate_candidate(candidate, plan=plan)
    candidate["question_evaluation"]["measured"] = True
    candidate["source_search_evaluation"]["measured"] = False
    with pytest.raises(ReleaseGateError):
        validate_candidate(candidate, plan=plan)


def test_repeated_assessments_are_deterministic_for_identical_evidence():
    reg, plan, candidate, reviews = inputs()
    first = assess(plan, reg, candidate, reviews)
    second = assess(plan, reg, candidate, reviews)
    assert first == second
    assert first["failed_gates"] == []
    assert first["release_approved"] is False


def test_no_pdf_source_quotations_in_release_report():
    reg, plan, candidate, reviews = inputs()
    result = assess(plan, reg, candidate, reviews)
    text = str(result)
    assert "Application deadline" not in text
    assert "Present the admission ticket" not in text
    assert "frozen" in text
