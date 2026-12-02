"""Predeclared profile selection never uses held-out outcomes to choose a winner."""

from dataclasses import replace
from fractions import Fraction

import pytest

from noticebridge import chat_collection_bundle as bundle
from noticebridge import chat_collection_relabel as relabel
from noticebridge import chat_collection_relocation as move
from noticebridge import chat_collection_retrieval_experiment as experiment

A, B, C = (key * 64 for key in "abc")


def make_cohort(key, marker, *, positive="Application fee", negative="waiver fee"):
    coords = [move.Coordinate(key, 1, ordinal) for ordinal in range(1, 4)]
    doc = move.Document(key, tuple(move.Fragment(coordinate, value) for coordinate, value in zip(
        coords, ("Application fee", "Application form", "Fee fee fee"), strict=True)), True)
    corpus = move.Corpus(marker * 64, (doc,))
    labels = (relabel.Seed(key, positive, False, "evidence", (coords[0],)),
              relabel.Seed(key, negative, False, "no_expected_match", ()))
    return corpus, labels


def page(_question):
    return None


@pytest.fixture
def data():
    dev, dev_labels = make_cohort(A, "e")
    hold, hold_labels = make_cohort(B, "f")
    return dev, dev_labels, hold, hold_labels


def run(data, profiles=("default", "all-terms", "majority")):
    return experiment.run_experiment(*data, profiles, page)


def test_dev_only_selection_with_heldout_single_profile(data, monkeypatch):
    calls = []
    real = experiment.run_baseline

    def tracked(corpus, labels, parser, config):
        calls.append((corpus.sha256, config))
        return real(corpus, labels, parser, config)

    monkeypatch.setattr(experiment, "run_baseline", tracked)
    result = run(data)
    report = result.report
    assert result.chosen_profile == "all-terms"
    assert report["heldout_profiles_executed"] == ["all-terms"]
    assert [key for key, _ in calls] == [data[0].sha256] * 3 + [data[2].sha256]
    assert calls[-1][1] == experiment.PROFILE_CONFIGS[result.chosen_profile]
    assert report["profile_selected_on_development_only"] is True
    assert report["development"]["documents"] == [A]
    assert report["heldout"]["documents"] == [B]
    assert report["heldout_result"]["metrics"]["macro_recall"] == 1
    assert report["heldout_result"]["metrics"]["correct_abstention_rate"] == 1
    assert report["heldout_result"]["metrics"]["micro_precision"] == 1
    assert len(result.heldout_retrieval) == 2
    assert report["claimed_source_fingerprints_disjoint"] is True
    for key in ("human_label_independence_verified", "event_family_disjointness_verified",
                "near_duplicate_exclusion_verified", "prior_holdout_exposure_checked",
                "controlled_improvement_verified", "answer_accuracy_verified", \
                    "authority_verified"):
        assert report[key] is False
    raw = bundle.canonical_json(report)
    assert b"Application fee" not in raw
    assert b"waiver fee" not in raw


def test_holdout_labels_cannot_change_development_winner(data):
    dev, dev_labels, hold, hold_labels = data
    changed = (replace(hold_labels[0], expected=(move.Coordinate(B, 1, 2),)),
               replace(hold_labels[1], question="Application fee impossible"))
    original = run(data)
    alternative = run((dev, dev_labels, hold, changed))
    assert alternative.chosen_profile == original.chosen_profile
    assert alternative.report["development_runs"] == original.report["development_runs"]
    assert alternative.report["heldout_result"] != original.report["heldout_result"]


def test_tie_uses_declared_profile_order(data):
    dev, dev_labels, hold, hold_labels = data
    simple = tuple(replace(seed, question="fee" if seed.label == "evidence" else
        "missing") for seed in dev_labels)
    first = run((dev, simple, hold, hold_labels), ("all-terms", "majority"))
    second = run((dev, simple, hold, hold_labels), ("majority", "all-terms"))
    assert first.chosen_profile == "all-terms"
    assert second.chosen_profile == "majority"
    assert first.report["tie_break"] == "first-declared-profile"


def test_disjoint_claimed_sources_checked_before_any_profile(data, monkeypatch):
    dev, dev_labels, _, _ = data
    duplicate, duplicate_labels = make_cohort(A, "f")
    called = []
    monkeypatch.setattr(experiment, "run_baseline", lambda *args: called.append(args))
    with pytest.raises(bundle.BundleError):
        run((dev, dev_labels, duplicate, duplicate_labels))
    assert called == []


def test_unlabeled_overlap_is_also_rejected(data):
    dev, dev_labels, hold, hold_labels = data
    mixed = replace(hold, documents=(*hold.documents, dev.documents[0]))
    with pytest.raises(bundle.BundleError):
        run((dev, dev_labels, mixed, hold_labels))


@pytest.mark.parametrize("profiles", [(), [], ("unknown",), ("default", "default"), (True,)])
def test_invalid_profiles_are_rejected(data, profiles):
    with pytest.raises(bundle.BundleError):
        run(data, profiles)


@pytest.mark.parametrize("cohort,positive", [("development", True), ("development", False),
                                              ("heldout", True), ("heldout", False)])
def test_both_cohorts_require_positive_and_negative_cases(data, cohort, positive):
    dev, dev_labels, hold, hold_labels = data
    selection = 0 if positive else 1
    if cohort == "development":
        dev_labels = (dev_labels[selection],)
    else:
        hold_labels = (hold_labels[selection],)
    with pytest.raises(bundle.BundleError):
        run((dev, dev_labels, hold, hold_labels))


def test_unavailable_precision_is_null_but_selection_key_is_orderable(data):
    dev, labels, hold, hold_labels = data
    revised = (replace(labels[0], question="unobtainium"), labels[1])
    result = run((dev, revised, hold, hold_labels), ("all-terms",))
    metrics = result.report["development_runs"][0]["metrics"]
    assert metrics["macro_recall"] == 0
    assert metrics["micro_precision"] is None
    assert metrics["correct_abstention_rate"] == 1
    assert result.report["undefined_precision_selection_value"] == 0


def test_fraction_selection_objective_does_not_round_ties():
    a = experiment.Metrics(2, 1, 1, 3, 3, 1, 1, Fraction(1, 3), Fraction(1), Fraction(1,
        3), Fraction(1, 2))
    b = replace(a, macro_recall=Fraction(2, 6))
    assert a.selection_key() == b.selection_key()
    assert a.wire()["macro_recall"] == 1 / 3


def test_limited_coverage_is_disclosed(data):
    dev, labels, hold, hold_labels = data
    limited = replace(hold, documents=(replace(hold.documents[0], unlimited=False),))
    assert run((dev, labels, limited,
        hold_labels)).report["heldout"]["limited_native_coverage_cases"] == 2


def test_experiment_is_deterministic(data):
    assert run(data) == run(data)


def test_report_budget(data, monkeypatch):
    monkeypatch.setattr(experiment, "MAX_REPORT_BYTES", 1)
    with pytest.raises(bundle.BundleError):
        run(data)
