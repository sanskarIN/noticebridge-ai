"""Paired descriptive metrics distinguish changes in labels from changes in retrieval."""

from dataclasses import replace
from fractions import Fraction

import pytest

from noticebridge import chat_collection_bundle as bundle
from noticebridge import chat_collection_relabel as relabel
from noticebridge import chat_collection_relabel_comparison as comparison
from noticebridge import chat_collection_relocation as move

A, B, C, D = (ch * 64 for ch in "abcd")
AUDIT = "0" * 64
SECRET = "Private fictional application question"


def case(document, question, expected, retrieved, correct, rank, *, context=False,
         page=None, coverage="some_text", pins=None):
    coordinates = tuple(move.Coordinate(document, p, o) for p, o, _ in expected)
    if pins is None:
        pins = tuple(comparison.EvidencePin(coordinate, bundle.digest(value.encode()))
                     for coordinate, (_, _, value) in zip(coordinates, expected, strict=True))
    seed = relabel.Seed(document, question, context, "evidence" if coordinates else
        "no_expected_match",
                         coordinates)
    return comparison.RecordedCase(seed, pins, page, coverage, retrieved, correct, rank)


def run(snapshot, marker, cases):
    return comparison.RecordedRun(snapshot * 64, marker * 64, "9" * 64, tuple(cases))


@pytest.fixture
def runs():
    old = run("e", "1", [
        case(A, SECRET, [(1, 1, "Old fee"), (1, 2, "Other")], 3, 1, 2),
        case(A, "Old deadline", [(1, 1, "Date")], 1, 1, 1, page=1),
        case(B, "Waiver?", [], 0, 0, None),
        case(B, "Unpaired", [(1, 1, "Source")], 0, 0, None),
    ])
    new = run("f", "2", [
        case(C, SECRET, [(1, 1, "New fee"), (2, 1, "Other")], 2, 2, 1, coverage="partial"),
        case(C, "Revised deadline", [(2, 1, "Date")], 3, 0, None, context=True, page=2),
        case(B, "Waiver?", [], 1, 0, None),
    ])
    pairing = tuple(comparison.CasePair(a.case_id, b.case_id) for a, b in zip(old.cases,
        new.cases, strict=False))
    return old, new, pairing


def compare(runs):
    return comparison.compare_recorded_runs(*runs, relabel_audit_sha256=AUDIT)


def test_comparison_counts_drift_and_unpaired_cases_without_accuracy_claim(runs):
    report = compare(runs)
    assert report["old_case_count"] == 4
    assert report["new_case_count"] == report["paired_case_count"] == 3
    assert report["unpaired_old_cases"] == [runs[0].cases[3].case_id]
    assert report["drift_counts"] == {"snapshot": 3, "document": 2, "question": 1,
                                      "context": 1, "page": 1, "label_kind": 0,
                                      "expected_coordinates": 2, "expected_text_hashes": 1,
                                      "coverage": 1}
    assert report["cohorts"]["all_pairs"]["pairs"] == 3
    assert report["cohorts"]["same_query_definition"]["pairs"] == 2
    assert report["cohorts"]["same_pinned_label_definition"]["pairs"] == 1
    assert report["cohorts"]["same_snapshot_and_label_definition"]["pairs"] == 0
    for key in ("authority_verified", "answer_accuracy_verified", "retrieval_replayed",
                "reviewer_independence_verified", "controlled_improvement_verified", \
                    "previous_evaluation_reused"):
        assert report[key] is False
    encoded = bundle.canonical_json(report)
    assert SECRET.encode() not in encoded
    assert b"Old fee" not in encoded
    assert b"Revised deadline" not in encoded


def test_paired_metrics_exclude_unpaired_old_case(runs):
    report = compare(runs)
    assert report["all_old_observations"]["cases"] == 4
    assert report["all_old_observations"]["expected_fragments"] == 4
    assert report["all_old_observations"]["micro_recall"] == .5
    cohort = report["cohorts"]["all_pairs"]
    assert cohort["old"]["expected_fragments"] == 3
    assert cohort["old"]["micro_recall"] == 2 / 3
    assert cohort["new"]["micro_recall"] == 2 / 3
    assert cohort["old"]["mean_reciprocal_rank"] == .75
    assert cohort["new"]["mean_reciprocal_rank"] == .5
    assert cohort["old"]["incomplete_coverage_cases"] == 0
    assert cohort["new"]["incomplete_coverage_cases"] == 1
    assert cohort["old"]["outcomes"]["expected_abstention"] == 1
    assert cohort["new"]["outcomes"]["unexpected_match"] == 1


def test_metric_changes_are_descriptive_and_null_for_undefined_rates(runs):
    first, second, third = compare(runs)["cases"]
    assert first["recorded_metric_changes"]["precision"] == {"direction": "higher", "delta": 2 / 3}
    assert first["recorded_metric_changes"]["recall"] == {"direction": "higher", "delta": .5}
    assert first["recorded_metric_changes"]["reciprocal_rank"] == {"direction": "higher",
        "delta": .5}
    assert second["recorded_metric_changes"]["recall"] == {"direction": "lower", "delta": -1}
    for name in comparison.METRICS:
        assert third["recorded_metric_changes"][name] == {"direction": "undefined", "delta": None}
    assert third["old"]["outcome"] == "expected_abstention"
    assert third["new"]["outcome"] == "unexpected_match"
    assert third["outcome_changed"] is True
    assert all(not row["controlled_improvement_verified"] for row in (first, second, third))


def test_same_snapshot_and_pinned_label_is_strictest_cohort(runs):
    old = runs[0]
    new = replace(old, labels_sha256="3" * 64, report_sha256="4" * 64)
    pairs = tuple(comparison.CasePair(row.case_id, row.case_id) for row in old.cases)
    report = compare((old, new, pairs))
    assert report["cohorts"]["same_snapshot_and_label_definition"]["pairs"] == 4
    assert not any(report["drift_counts"].values())
    assert not report["controlled_improvement_verified"]
    changed_snapshot = replace(new, snapshot_sha256="f" * 64)
    report = compare((old, changed_snapshot, pairs))
    assert report["cohorts"]["same_pinned_label_definition"]["pairs"] == 4
    assert report["cohorts"]["same_snapshot_and_label_definition"]["pairs"] == 0


def test_empty_cohorts_have_undefined_rates_not_zero_scores(runs):
    cohort = compare(runs)["cohorts"]["same_snapshot_and_label_definition"]
    assert cohort["pairs"] == 0
    for side in ("old", "new"):
        assert cohort[side]["micro_precision"] is None
        assert cohort[side]["micro_recall"] is None
        assert cohort[side]["mean_reciprocal_rank"] is None
    assert cohort["outcome_transitions"] == []


def test_exact_fraction_direction_avoids_float_rounding():
    assert comparison.direction(Fraction(2, 6), Fraction(1, 3)) == "equal"
    assert comparison.metric_delta(Fraction(2, 6), Fraction(1, 3)) == 0
    assert comparison.direction(None, Fraction(0)) == "undefined"


def test_label_kind_change_is_not_controlled_comparison(runs):
    old = runs[0].cases[0]
    new = case(A, SECRET, [], 0, 0, None)
    row = comparison.pair_row(old, new, True)
    assert row["input_drift"]["label_kind"] is True
    assert row["same_query_definition"] is True
    assert row["same_pinned_label_definition"] is False
    assert row["recorded_metric_changes"]["recall"]["direction"] == "undefined"


@pytest.mark.parametrize("change", [
    lambda row: replace(row, retrieved_count=True), lambda row: replace(row, retrieved_count=5),
    lambda row: replace(row, correct_count=4), lambda row: replace(row, correct_count=-1),
    lambda row: replace(row, first_hit_rank=None), lambda row: replace(row, first_hit_rank=0),
    lambda row: replace(row, first_hit_rank=4), lambda row: replace(row, coverage="complete"),
    lambda row: replace(row, expected=()), lambda row: replace(row, expected=list(row.expected)),
    lambda row: replace(row, expected=(*row.expected, row.expected[-1])),
    lambda row: replace(row, expected=(replace(row.expected[0], text_sha256="invalid"),
        *row.expected[1:])),
    lambda row: replace(row, page=True), lambda row: replace(row, page=2),
    lambda row: replace(row, seed=replace(row.seed, include_context=1)),
    lambda row: replace(row, seed=replace(row.seed, label="verified")),
    lambda row: replace(row, seed=replace(row.seed, question="")),
])
def test_reject_impossible_recorded_observation(runs, change):
    old, new, pairing = runs
    modified = replace(old, cases=(change(old.cases[0]), *old.cases[1:]))
    with pytest.raises(bundle.BundleError):
        compare((modified, new, pairing))


def test_rank_must_leave_room_for_all_correct_fragments(runs):
    row = replace(runs[0].cases[0], correct_count=2, first_hit_rank=3)
    with pytest.raises(bundle.BundleError):
        comparison.validate_case(row)


def test_no_first_hit_for_negative_or_empty_result(runs):
    with pytest.raises(bundle.BundleError):
        comparison.validate_case(replace(runs[0].cases[2], first_hit_rank=1))


@pytest.mark.parametrize("change", [
    lambda pair: (), lambda pair: list(pair), lambda pair: (*pair, pair[0]),
    lambda pair: (pair[0], pair[0], pair[2]),
    lambda pair: (replace(pair[0], old_case_id="0" * 64), *pair[1:]),
    lambda pair: (replace(pair[0], new_case_id=pair[1].new_case_id), *pair[1:]),
])
def test_pairing_must_map_every_new_case_exactly_once(runs, change):
    old, new, pairing = runs
    with pytest.raises(bundle.BundleError):
        compare((old, new, change(pairing)))


def test_pair_order_does_not_change_result(runs):
    old, new, pairing = runs
    assert compare(runs) == compare((old, new, pairing[::-1]))


def test_run_hashes_and_duplicate_case_ids_are_checked(runs):
    old, new, pairing = runs
    for changed in (replace(old, report_sha256="bad"), replace(old, cases=()),
                    replace(old, cases=(*old.cases, old.cases[0]))):
        with pytest.raises(bundle.BundleError):
            compare((changed, new, pairing))


def test_report_size_budget(runs, monkeypatch):
    monkeypatch.setattr(comparison, "MAX_REPORT_BYTES", 1)
    with pytest.raises(bundle.BundleError):
        compare(runs)
