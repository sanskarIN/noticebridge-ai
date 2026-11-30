"""Deterministic, blind paired-review routing without invented accuracy claims."""

from __future__ import annotations

import copy
import json
from collections import Counter
from pathlib import Path

import pytest

from noticebridge.review_packets import (
    blank_submission,
    validate_coordinator_key,
    validate_packet,
)
from noticebridge.review_rounds import (
    ReviewRoundsError,
    assess_round_submissions,
    derived_coordinator_key,
    make_rounds,
    verify_rounds,
)
from noticebridge.review_wire import canonical_digest

FIXTURE = Path(__file__).resolve().parents[2] / "devtools/review/synthetic-packet.json"


@pytest.fixture
def root():
    return validate_packet(json.loads(FIXTURE.read_text()))


def review_pair(batch, assigned):
    forms = [blank_submission(batch, name) for name in assigned]
    for form in forms:
        for decision in form["decisions"]:
            item = next(row for row in batch["cases"] if row["case_id"] == decision["case_id"])
            both = len({ref["role"] for ref in item["source_references"]}) == 2
            decision.update(
                relation="same_requirement" if both else "insufficient_context",
                change_kind="none" if both else "unknown",
                inspection="both_pages_checked" if both else "partially_checked",
                note="Independent source inspection",
            )
        form["independence_attested"] = True
    return tuple(forms)


def fake_coordinator(root):
    return {
        "schema_version": 1,
        "kind": "noticebridge-review-coordinator-key",
        "source_fingerprints": copy.deepcopy(root["source_fingerprints"]),
        "authority_verified": False,
        "packet_sha256": canonical_digest(root),
        "batch_key": root["batch_key"],
        "scope": root["scope"],
        "private_coordinator_key": True,
        "mapping": [
            {
                "case_id": case["case_id"],
                "finding_id": f"f{index + 1}",
                "machine_status": "possible_change",
                "machine_category": "deadline",
                "machine_match_method": "deterministic",
            }
            for index, case in enumerate(root["cases"])
        ],
    }


def test_rounds_partition_every_case_exactly_once(root):
    plan, packets = make_rounds(root, ["Reviewer_001", "Reviewer_002", "Reviewer_003"], max_cases=2)
    assert len(packets) == len(plan["rounds"]) == 3
    assigned = [case["case_id"] for packet in packets for case in packet["cases"]]
    assert sorted(assigned) == sorted(case["case_id"] for case in root["cases"])
    assert all(len(row["assigned_reviewer_pseudonyms"]) == 2 for row in plan["rounds"])
    assert all(row["reviewer_identity_authenticated"] is False for row in plan["rounds"])
    assert all(row["reviewer_independence_verified"] is False for row in plan["rounds"])
    assert plan["machine_predictions_used_for_assignment"] is False
    assert plan["source_authority_verified"] is False
    assert plan["release_approved"] is False


def test_every_derived_batch_remains_blinded_and_source_bound(root):
    plan, packets = make_rounds(root, ["Reviewer_A", "Reviewer_B"], max_cases=2)
    for round_item, batch in zip(plan["rounds"], packets, strict=True):
        assert batch["source_fingerprints"] == root["source_fingerprints"]
        assert batch["source_roles"] == root["source_roles"]
        assert batch["authority_verified"] is False
        assert batch["human_review_only"] is True
        assert canonical_digest(batch) == round_item["derived_packet_sha256"]
        for unwanted in ("machine_status", "machine_category", "machine_match_method"):
            assert unwanted not in json.dumps(batch)
        original = {case["case_id"]: case for case in root["cases"]}
        for case in batch["cases"]:
            assert case["source_references"] == original[case["case_id"]]["source_references"]


def test_assignment_deterministic_for_identical_inputs(root):
    a = make_rounds(root, ["Reviewer_A", "Reviewer_B", "Reviewer_C"], max_cases=1)
    b = make_rounds(root, ["Reviewer_A", "Reviewer_B", "Reviewer_C"], max_cases=1)
    assert a == b
    assert verify_rounds(a[0], root, a[1]) == a[0]


def test_assignment_seed_changes_order_but_not_case_set(root):
    first, packets_a = make_rounds(
        root, ["Reviewer_A", "Reviewer_B"], max_cases=1, seed="first-seed"
    )
    second, packets_b = make_rounds(
        root, ["Reviewer_A", "Reviewer_B"], max_cases=1, seed="second-seed"
    )
    assert first["seed"] != second["seed"]
    assert {c["case_id"] for p in packets_a for c in p["cases"]} == {
        c["case_id"] for p in packets_b for c in p["cases"]
    }


def test_reviewer_loads_account_for_two_assessments_per_case(root):
    people = [f"Reviewer_{n:03}" for n in range(1, 7)]
    plan, _ = make_rounds(root, people, max_cases=1)
    assert sum(plan["workload_case_counts"].values()) == 2 * len(root["cases"])
    assert all(name in people for name in plan["workload_case_counts"])
    assert all(count <= len(root["cases"]) for count in plan["workload_case_counts"].values())


@pytest.mark.parametrize(
    "reviewers",
    [
        [],
        ["Reviewer_001"],
        ["Reviewer_001", "reviewer_001"],
        ["Reviewer_001", "Reviewer_001"],
        ["bad/role", "Reviewer_002"],
        ["Reviewer_001", ""],
        ["Reviewer_001", 23],
        [f"Reviewer_{index:03}" for index in range(35)],
    ],
)
def test_invalid_reviewer_sets_are_rejected(root, reviewers):
    with pytest.raises(ReviewRoundsError):
        make_rounds(root, reviewers)


@pytest.mark.parametrize("batch_size", [-1, 0, True, 401, 9999, "20"])
def test_invalid_batch_limits_are_rejected(root, batch_size):
    with pytest.raises(ReviewRoundsError):
        make_rounds(root, ["Reviewer_001", "Reviewer_002"], max_cases=batch_size)


@pytest.mark.parametrize("seed", ["", "space here", "../../data", "😎", "x" * 65])
def test_unbounded_or_unsafe_assignment_seeds_are_rejected(root, seed):
    with pytest.raises(ReviewRoundsError):
        make_rounds(root, ["Reviewer_001", "Reviewer_002"], seed=seed)


def test_derived_source_packet_mutation_is_rejected(root):
    plan, packets = make_rounds(root, ["Reviewer_001", "Reviewer_002"], max_cases=2)
    modified = copy.deepcopy(packets)
    modified[0]["cases"][0]["source_references"][0]["quote"] = "Forged quotation"
    with pytest.raises(ReviewRoundsError):
        verify_rounds(plan, root, modified)


def test_duplicate_round_case_is_rejected(root):
    plan, packets = make_rounds(root, ["Reviewer_001", "Reviewer_002"], max_cases=2)
    modified = copy.deepcopy(packets)
    modified[0]["cases"][0] = copy.deepcopy(modified[0]["cases"][1])
    with pytest.raises(ReviewRoundsError):
        verify_rounds(plan, root, modified)


def test_routing_plan_cannot_be_self_approved(root):
    plan, packets = make_rounds(root, ["Reviewer_001", "Reviewer_002"])
    plan["release_approved"] = True
    with pytest.raises(ReviewRoundsError):
        verify_rounds(plan, root, packets)


def test_missing_rounds_block_readiness_and_are_not_invented(root):
    plan, packets = make_rounds(root, ["Reviewer_001", "Reviewer_002"], max_cases=2)
    audit = assess_round_submissions(plan, root, packets, [None] * len(packets))
    assert audit["completed_case_count"] == 0
    assert audit["unreviewed_round_count"] == len(packets)
    assert audit["all_assigned_cases_have_two_review_submissions"] is False
    assert audit["release_approved"] is False
    assert audit["source_authority_verified"] is False


def test_complete_rounds_are_reconciled_without_authenticity_claim(root):
    plan, packets = make_rounds(root, ["Reviewer_001", "Reviewer_002", "Reviewer_003"], max_cases=2)
    submissions = [
        review_pair(batch, item["assigned_reviewer_pseudonyms"])
        for batch, item in zip(packets, plan["rounds"], strict=True)
    ]
    audit = assess_round_submissions(plan, root, packets, submissions)
    assert audit["completed_case_count"] == len(root["cases"])
    assert audit["completed_round_count"] == len(packets)
    assert audit["all_assigned_cases_have_two_review_submissions"] is True
    assert audit["cases_with_recorded_label_agreement"] == len(root["cases"])
    assert audit["real_world_accuracy_proven"] is False
    assert audit["reviewer_identity_authenticated"] is False
    assert audit["release_approved"] is False


def test_incomplete_review_cannot_be_counted_as_completed(root):
    plan, packets = make_rounds(root, ["Reviewer_001", "Reviewer_002"])
    a, b = review_pair(packets[0], plan["rounds"][0]["assigned_reviewer_pseudonyms"])
    b["independence_attested"] = False
    with pytest.raises(ReviewRoundsError):
        assess_round_submissions(plan, root, packets, [(a, b)])


def test_wrong_reviewer_cannot_be_substituted_into_assigned_round(root):
    plan, packets = make_rounds(root, ["Reviewer_001", "Reviewer_002"])
    a, b = review_pair(packets[0], ["Reviewer_001", "Reviewer_999"])
    with pytest.raises(ReviewRoundsError, match="assigned"):
        assess_round_submissions(plan, root, packets, [(a, b)])


def test_cannot_use_same_pseudonym_twice_for_independence(root):
    plan, packets = make_rounds(root, ["Reviewer_001", "Reviewer_002"])
    a, _ = review_pair(packets[0], plan["rounds"][0]["assigned_reviewer_pseudonyms"])
    with pytest.raises(ReviewRoundsError, match="assigned"):
        assess_round_submissions(plan, root, packets, [(a, copy.deepcopy(a))])


def test_missing_one_or_more_review_pairs_is_explicitly_blocked(root):
    plan, packets = make_rounds(root, ["Reviewer_001", "Reviewer_002"], max_cases=2)
    first = review_pair(packets[0], plan["rounds"][0]["assigned_reviewer_pseudonyms"])
    audit = assess_round_submissions(plan, root, packets, [first, None, None])
    assert audit["completed_round_count"] == 1
    assert audit["completed_case_count"] == len(packets[0]["cases"])
    assert audit["unreviewed_round_count"] == 2
    assert audit["release_approved"] is False


def test_source_key_can_be_rebound_only_for_coordinator_after_review(root):
    key = fake_coordinator(root)
    validate_coordinator_key(key, root)
    plan, packets = make_rounds(root, ["Reviewer_001", "Reviewer_002"], max_cases=2)
    for batch in packets:
        derived = derived_coordinator_key(key, root, batch)
        assert validate_coordinator_key(derived, batch) == derived
        assert derived["packet_sha256"] == canonical_digest(batch)
        assert all(
            item["case_id"] in {case["case_id"] for case in batch["cases"]}
            for item in derived["mapping"]
        )
    submissions = [
        review_pair(batch, item["assigned_reviewer_pseudonyms"])
        for batch, item in zip(packets, plan["rounds"], strict=True)
    ]
    audit = assess_round_submissions(plan, root, packets, submissions, original_key=key)
    assert audit["completed_case_count"] == len(root["cases"])


def test_tampered_coordinator_key_rejected(root):
    key = fake_coordinator(root)
    key["mapping"][0]["machine_status"] = "official_confirmed"
    _, packets = make_rounds(root, ["Reviewer_001", "Reviewer_002"])
    with pytest.raises(ReviewRoundsError):
        derived_coordinator_key(key, root, packets[0])


def test_assignment_input_packet_must_match_saved_root(root):
    plan, packets = make_rounds(root, ["Reviewer_001", "Reviewer_002"])
    swapped = copy.deepcopy(root)
    swapped["source_fingerprints"]["revised"] = "f" * 64
    with pytest.raises(ReviewRoundsError):
        verify_rounds(plan, swapped, packets)


def test_case_order_is_source_structure_based_not_model_prediction(root):
    edited = copy.deepcopy(root)
    # Root packet has no machine metadata and therefore routing is independent.
    plan, packets = make_rounds(edited, ["Reviewer_001", "Reviewer_002"], max_cases=1)
    assert plan["machine_predictions_used_for_assignment"] is False
    assert len(packets) == len(root["cases"])
    assert len(Counter(case["case_id"] for packet in packets for case in packet["cases"])) == len(
        root["cases"]
    )


def test_oversized_exclusion_count_fails_closed(root):
    changed = copy.deepcopy(root)
    changed["excluded_findings"] = 20000
    with pytest.raises(ReviewRoundsError, match="exclusions"):
        make_rounds(changed, ["Reviewer_001", "Reviewer_002"], max_cases=2)
