"""Finite-sample correctness, frozen cohorts, threshold tampering and privacy."""

from __future__ import annotations

import hashlib
from copy import deepcopy
from dataclasses import asdict, replace

import pytest

from noticebridge.review_wire import canonical_digest
from noticebridge.uncertainty_evaluation import (
    DATA_KIND,
    MAX_CASES,
    RESULT_KIND,
    UncertaintyEvaluationError,
    default_thresholds,
    evaluate_uncertainty,
    evaluation_summary,
    new_plan,
    thresholds_from_json,
    validate_evidence_set,
    validate_plan,
    verify_evaluation,
    wilson,
)


def sha(label: str) -> str:
    return hashlib.sha256(label.encode()).hexdigest()


def make_row(
    n: int,
    *,
    cohort: str = "heldout",
    family: str | None = None,
    issuer: str | None = None,
    human: str = "material_change",
    machine: str = "confirmed_change",
    ocr: bool = False,
    source: str = "synthetic_fixture",
    replay: bool = True,
) -> dict:
    return {
        "case_id": f"case-{n:06d}",
        "event_family": family or f"event-{n:06d}",
        "issuer_id": issuer or f"issuer-{n % 3}",
        "original_sha256": sha(f"old-{n}"),
        "revised_sha256": sha(f"new-{n}"),
        "cohort": cohort,
        "human_result": human,
        "machine_result": machine,
        "ocr_involved": ocr,
        "source_type": source,
        "exact_source_replay_recorded": replay,
    }


def make_data(n: int = 30, *, dev: int = 4, real: bool = False) -> dict:
    return {
        "kind": DATA_KIND,
        "schema_version": 1,
        "corpus_sha256": sha("fixture-corpus"),
        "split_sha256": sha("fixture-split"),
        "rows": [
            make_row(
                i,
                cohort="development" if i < dev else "heldout",
                human="material_change" if i % 2 == 0 else "same_requirement",
                machine="confirmed_change" if i % 3 == 0 else "unmatched",
                ocr=i % 4 == 0,
                source="independently_reviewed" if real else "synthetic_fixture",
            )
            for i in range(n)
        ],
        "issuer_identity_verified": False,
        "reviewer_identity_authenticated": False,
        "real_world_accuracy_proven": False,
        "release_approved": False,
    }


def evaluated(data: dict | None = None):
    data = data or make_data()
    plan = new_plan(data)
    return data, plan, evaluate_uncertainty(data, plan)


def fails(data: dict, message: str | None = None):
    with pytest.raises(UncertaintyEvaluationError, match=message):
        validate_evidence_set(data)


def test_confusion_counts_and_denominators_are_recomputed():
    data = make_data(8, dev=0)
    data["rows"][0]["human_result"] = "unresolved"
    data["rows"][0]["machine_result"] = "confirmed_change"
    data["rows"][1]["human_result"] = "same_requirement"
    data["rows"][1]["machine_result"] = "confirmed_change"
    result = evaluate_uncertainty(data, new_plan(data))
    confusion = result["micro"]["confusion"]
    assert confusion["evaluated"] == 7
    assert confusion["unresolved_human"] == 1
    assert confusion["selective_abstentions"] >= 0
    assert (
        sum(
            confusion[key]
            for key in ("true_positive", "false_positive", "false_negative", "true_negative")
        )
        == confusion["evaluated"]
    )
    assert confusion["false_positive"] >= 1
    assert not next(g for g in result["gates"] if g["name"] == "unreviewed_machine_confirmations")[
        "passed"
    ]


def test_all_predictions_abstain_without_invented_precision():
    data = make_data(8, dev=0)
    for row in data["rows"]:
        row["machine_result"] = "unmatched"
    result = evaluate_uncertainty(data, new_plan(data))
    assert result["micro"]["confirmed_precision"]["denominator"] == 0
    assert result["micro"]["confirmed_precision"]["lower_95"] is None
    assert result["micro"]["selective_abstention"]["point"] == 1
    assert not next(
        g for g in result["gates"] if g["name"] == "confirmed_precision_wilson_lower_95"
    )["passed"]


def test_all_human_labels_unresolved_is_not_an_accurate_system():
    data = make_data(12, dev=0)
    for row in data["rows"]:
        row["human_result"] = "unresolved"
    result = evaluate_uncertainty(data, new_plan(data))
    assert result["micro"]["confusion"]["evaluated"] == 0
    assert result["micro"]["confirmed_precision"]["point"] is None
    assert result["micro"]["human_resolution_fraction"]["point"] == 0
    assert result["all_declared_gates_passed"] is False


def test_100_percent_precision_on_one_example_has_low_confidence():
    bound = wilson(1, 1)
    assert bound.point == 1
    assert bound.lower_95 < 0.21
    assert bound.upper_95 == 1


def test_zero_success_on_one_example_has_high_uncertainty():
    bound = wilson(0, 1)
    assert bound.point == 0
    assert bound.lower_95 == 0
    assert bound.upper_95 > 0.79


def test_wilson_empty_sample_is_unknown_not_zero():
    assert asdict(wilson(0, 0)) == {
        "numerator": 0,
        "denominator": 0,
        "point": None,
        "lower_95": None,
        "upper_95": None,
    }


@pytest.mark.parametrize(
    ("success", "count", "lower", "upper"),
    [
        (0, 2, 0.0, 0.66),
        (2, 2, 0.34, 1.0),
        (0, 10, 0.0, 0.28),
        (10, 10, 0.72, 1.0),
        (40, 100, 0.30, 0.50),
        (70, 100, 0.60, 0.79),
        (100, 100, 0.96, 1.0),
        (10, 40, 0.14, 0.40),
        (500, 1000, 0.46, 0.54),
    ],
)
def test_wilson_numeric_reference_ranges(success, count, lower, upper):
    bound = wilson(success, count)
    assert abs(bound.point - success / count) < 1e-7
    assert lower - 0.01 <= bound.lower_95 <= upper + 0.01
    assert bound.lower_95 <= bound.point <= bound.upper_95


@pytest.mark.parametrize(
    ("numerator", "denominator"),
    [
        (-1, 1),
        (2, 1),
        (1, 0),
        (0, -1),
        (True, 1),
        (1, True),
        (1.0, 1),
        (0, "1"),
        (0, MAX_CASES + 1),
    ],
)
def test_invalid_interval_parameters_rejected(numerator, denominator):
    with pytest.raises(UncertaintyEvaluationError):
        wilson(numerator, denominator)


@pytest.mark.parametrize(
    "quantile", [float("nan"), float("inf"), -1.0, 0.1, 5.001, 1, "1.96", None]
)
def test_invalid_quantile_rejected(quantile):
    with pytest.raises(UncertaintyEvaluationError):
        wilson(1, 2, quantile)


def test_frozen_plan_is_bound_to_exact_data_and_source_hashes():
    data, plan, result = evaluated()
    assert plan["dataset_sha256"] == canonical_digest(data)
    assert result["dataset_sha256"] == plan["dataset_sha256"]
    assert result["plan_sha256"] == canonical_digest(plan)
    assert result["corpus_sha256"] == data["corpus_sha256"]
    assert result["release_approved"] is False
    assert verify_evaluation(result, data, plan) == result


@pytest.mark.parametrize(
    "field",
    [
        "case_id",
        "event_family",
        "issuer_id",
        "cohort",
        "human_result",
        "machine_result",
        "ocr_involved",
        "source_type",
        "exact_source_replay_recorded",
        "original_sha256",
        "revised_sha256",
    ],
)
def test_changing_any_evidence_field_invalidates_existing_plan(field):
    data, plan, _ = evaluated()
    modified = deepcopy(data)
    if field == "case_id":
        modified["rows"][0][field] = "case-substituted"
    elif field == "event_family":
        modified["rows"][0][field] = "event-substituted"
    elif field == "issuer_id":
        modified["rows"][0][field] = "issuer-substituted"
    elif field == "cohort":
        modified["rows"][0][field] = "heldout"
    elif field == "human_result":
        modified["rows"][0][field] = "unresolved"
    elif field == "machine_result":
        modified["rows"][0][field] = "possible_change"
    elif field == "ocr_involved":
        modified["rows"][0][field] = not modified["rows"][0][field]
    elif field == "source_type":
        modified["rows"][0][field] = "independently_reviewed"
    elif field == "exact_source_replay_recorded":
        modified["rows"][0][field] = False
    else:
        modified["rows"][0][field] = sha(field)
    # A cohort edit could introduce event-family leakage, itself a valid rejection.
    with pytest.raises(UncertaintyEvaluationError):
        evaluate_uncertainty(modified, plan)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("kind", "something_else"),
        ("schema_version", True),
        ("schema_version", 2),
        ("corpus_sha256", "wrong"),
        ("split_sha256", "x" * 64),
        ("issuer_identity_verified", True),
        ("reviewer_identity_authenticated", True),
        ("real_world_accuracy_proven", True),
        ("release_approved", True),
    ],
)
def test_dataset_header_is_fail_closed(field, value):
    data = make_data()
    data[field] = value
    fails(data)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("case_id", "private file path"),
        ("case_id", "../traversal"),
        ("event_family", "Other Organization Name!"),
        ("issuer_id", "a" * 90),
        ("original_sha256", "0" * 64),
        ("revised_sha256", 3),
        ("cohort", "unknown"),
        ("human_result", "machine_verified"),
        ("machine_result", "verified"),
        ("source_type", "trusted_issuer"),
        ("ocr_involved", 1),
        ("exact_source_replay_recorded", 1),
    ],
)
def test_row_schema_rejects_unsafe_evidence_fields(field, value):
    data = make_data()
    data["rows"][0][field] = value
    if field == "original_sha256":
        # A syntactically valid substituted SHA must still invalidate a frozen plan.
        plan = new_plan(make_data())
        with pytest.raises(UncertaintyEvaluationError):
            validate_plan(plan, data)
    else:
        fails(data)


def test_cannot_inflate_sample_with_identical_pdf_pair():
    data = make_data()
    data["rows"][1]["original_sha256"] = data["rows"][0]["original_sha256"]
    data["rows"][1]["revised_sha256"] = data["rows"][0]["revised_sha256"]
    fails(data, "Duplicate PDF pairs")


def test_cannot_place_same_event_family_in_dev_and_holdout():
    data = make_data()
    data["rows"][0]["event_family"] = data["rows"][-1]["event_family"]
    fails(data, "same event family")


def test_cannot_accept_identical_old_and_revised_pdf():
    data = make_data()
    data["rows"][1]["revised_sha256"] = data["rows"][1]["original_sha256"]
    fails(data, "unchanged PDF")


def test_cannot_accept_duplicate_case_ids():
    data = make_data()
    data["rows"][1]["case_id"] = data["rows"][0]["case_id"]
    fails(data, "Duplicate uncertainty")


def test_empty_and_oversized_case_sets_fail():
    data = make_data()
    data["rows"] = []
    fails(data)
    data["rows"] = [make_row(i) for i in range(MAX_CASES + 1)]
    fails(data)


def test_row_extra_claims_and_missing_fields_fail():
    data = make_data()
    data["rows"][0]["authoritative"] = True
    fails(data)
    data["rows"][0].pop("authoritative")
    del data["rows"][0]["machine_result"]
    fails(data)


@pytest.mark.parametrize(
    ("name", "new_value"),
    [
        ("min_heldout_cases", -1),
        ("min_heldout_cases", True),
        ("min_event_families", MAX_CASES + 1),
        ("min_source_issuers", 1.3),
        ("min_resolved_fraction", 1.01),
        ("min_resolved_fraction", float("nan")),
        ("min_confirmed_precision_lower_95", "0.9"),
        ("min_material_recall_lower_95", -0.1),
        ("max_unsupported_confirmed", -1),
        ("max_ocr_precision_gap", None),
        ("max_group_precision_spread", float("inf")),
        ("require_independent_real_sources", 1),
        ("require_all_source_replay", "false"),
    ],
)
def test_thresholds_reject_unsafe_types_or_values(name, new_value):
    thresholds = asdict(default_thresholds())
    thresholds[name] = new_value
    with pytest.raises(UncertaintyEvaluationError):
        thresholds_from_json(thresholds)


def test_user_controlled_thresholds_are_not_authority():
    data = make_data(32, dev=1)
    thresholds = replace(
        default_thresholds(),
        min_heldout_cases=0,
        min_event_families=0,
        min_source_issuers=0,
        min_resolved_fraction=0.0,
        min_confirmed_precision_lower_95=0.0,
        min_material_recall_lower_95=0.0,
        max_unsupported_confirmed=MAX_CASES,
        max_ocr_precision_gap=1.0,
        max_group_precision_spread=1.0,
        require_independent_real_sources=False,
        require_all_source_replay=False,
    )
    result = evaluate_uncertainty(data, new_plan(data, thresholds=thresholds))
    assert result["all_declared_gates_passed"] is True
    assert result["release_approved"] is False
    assert result["independent_real_world_accuracy_proven"] is False


def test_synthetic_fixtures_always_fail_the_real_source_gate():
    _, _, result = evaluated()
    gate = next(g for g in result["gates"] if g["name"] == "independent_real_sources")
    assert gate["passed"] is False


def test_real_source_type_is_only_operator_metadata_not_authentication():
    data = make_data(40, dev=5, real=True)
    result = evaluate_uncertainty(data, new_plan(data))
    assert next(g for g in result["gates"] if g["name"] == "independent_real_sources")["passed"]
    assert result["issuer_identity_verified"] is False
    assert result["reviewer_identity_authenticated"] is False
    assert result["independent_real_world_accuracy_proven"] is False


def test_human_unresolved_does_not_count_in_precision_denominator():
    data = make_data(6, dev=0)
    for row in data["rows"]:
        row["human_result"] = "unresolved"
    data["rows"][0]["machine_result"] = "confirmed_change"
    result = evaluate_uncertainty(data, new_plan(data))
    assert result["micro"]["confusion"]["unresolved_human"] == 6
    assert result["micro"]["confirmed_precision"]["denominator"] == 0
    assert (
        next(g for g in result["gates"] if g["name"] == "unreviewed_machine_confirmations")[
            "observed"
        ]
        == 2
    )


def test_source_replay_requirement_cannot_be_passed_without_all_replays():
    data = make_data(40, dev=0, real=True)
    data["rows"][12]["exact_source_replay_recorded"] = False
    result = evaluate_uncertainty(data, new_plan(data))
    assert result["heldout_source_replay_count"] == 39
    assert not next(g for g in result["gates"] if g["name"] == "every_heldout_source_replayed")[
        "passed"
    ]


def test_ocr_gap_unknown_when_no_ocr_candidates():
    data = make_data(12, dev=0)
    for row in data["rows"]:
        row["ocr_involved"] = False
    result = evaluate_uncertainty(data, new_plan(data))
    assert result["ocr_native_precision_gap"] is None
    assert result["ocr"]["cases"] == 0
    assert not next(g for g in result["gates"] if g["name"] == "ocr_vs_native_precision_gap")[
        "passed"
    ]


def test_event_family_spread_unknown_when_one_group():
    data = make_data(8, dev=0)
    for row in data["rows"]:
        row["event_family"] = "event-one"
    result = evaluate_uncertainty(data, new_plan(data))
    assert result["event_family_count"] == 1
    assert result["event_family_precision_spread"] is None
    assert not next(g for g in result["gates"] if g["name"] == "event_family_precision_spread")[
        "passed"
    ]


def test_groups_and_issuers_partition_only_heldout():
    data = make_data(35, dev=7)
    result = evaluate_uncertainty(data, new_plan(data))
    assert result["development_cases_not_scored"] == 7
    assert sum(group["cases"] for group in result["by_event_family"]) == 28
    assert sum(group["cases"] for group in result["by_issuer"]) == 28
    assert result["ocr"]["cases"] + result["native_only"]["cases"] == 28
    assert all("release_approved" not in group for group in result["by_issuer"])


def test_exact_replay_rejects_altered_metrics_gates_and_claims():
    data, plan, original = evaluated()
    for field, replacement in [
        ("heldout_cases", 0),
        ("dataset_sha256", sha("wrong")),
        ("event_family_count", 0),
        ("release_approved", True),
        ("independent_real_world_accuracy_proven", True),
        ("ocr_native_precision_gap", 0.0),
    ]:
        modified = deepcopy(original)
        modified[field] = replacement
        with pytest.raises(UncertaintyEvaluationError):
            verify_evaluation(modified, data, plan)
    modified = deepcopy(original)
    modified["micro"]["confirmed_precision"]["lower_95"] = 1.0
    with pytest.raises(UncertaintyEvaluationError):
        verify_evaluation(modified, data, plan)
    modified = deepcopy(original)
    modified["gates"][0]["passed"] = True
    with pytest.raises(UncertaintyEvaluationError):
        verify_evaluation(modified, data, plan)


def test_saved_report_cannot_fake_a_verified_release():
    _, _, result = evaluated()
    for field in (
        "issuer_identity_verified",
        "reviewer_identity_authenticated",
        "independent_real_world_accuracy_proven",
        "release_approved",
    ):
        modified = deepcopy(result)
        modified[field] = True
        with pytest.raises(UncertaintyEvaluationError):
            evaluation_summary(modified)


def test_private_summary_excludes_raw_cases_reviewer_notes_and_sources():
    data, _, result = evaluated()
    summary = evaluation_summary(result)
    assert "rows" not in summary
    assert "by_event_family" not in summary
    assert "human_result" not in str(summary)
    assert "machine_result" not in str(summary)
    assert data["rows"][0]["case_id"] not in str(summary)
    assert summary["release_approved"] is False
    assert summary["failed_gates"]


def test_plan_invalid_note_does_not_leak_private_text():
    data = make_data()
    with pytest.raises(UncertaintyEvaluationError, match="note"):
        new_plan(data, note="")
    with pytest.raises(UncertaintyEvaluationError, match="note"):
        new_plan(data, note="x" * 501)
    with pytest.raises(UncertaintyEvaluationError, match="note"):
        new_plan(data, note="unsafe\x00control")


def test_plan_flags_cannot_certify_approval_or_prove_timing():
    data = make_data()
    plan = new_plan(data)
    plan["release_approved"] = True
    with pytest.raises(UncertaintyEvaluationError):
        validate_plan(plan, data)
    plan["release_approved"] = False
    plan["operator_predeclared"] = False
    with pytest.raises(UncertaintyEvaluationError):
        validate_plan(plan, data)


def test_valid_wilson_bounds_are_monotonic_and_contained():
    for n in (1, 2, 3, 5, 10, 20, 100, 1000):
        previous_lower = -1
        previous_upper = -1
        for passed in range(n + 1):
            interval = wilson(passed, n)
            assert 0 <= interval.lower_95 <= interval.point <= interval.upper_95 <= 1
            assert interval.lower_95 >= previous_lower
            assert interval.upper_95 >= previous_upper
            previous_lower = interval.lower_95
            previous_upper = interval.upper_95


def test_confusion_and_wilson_never_claim_release_approval():
    _, _, result = evaluated()
    assert result["kind"] == RESULT_KIND
    assert result["all_declared_gates_passed"] is False
    assert result["release_approved"] is False
    assert all(
        "score" not in item["reason"].lower() or "authority" not in item["reason"].lower()
        for item in result["gates"]
    )
