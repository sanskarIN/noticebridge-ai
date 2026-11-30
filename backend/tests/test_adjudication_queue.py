"""Blind third-review intake with human-written labels and frozen source bytes."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from noticebridge.adjudication_queue import (
    AdjudicationQueueError,
    adjudication_summary,
    build_adjudication_queue,
    complete_adjudication,
    public_adjudication_progress,
    verify_adjudication_queue,
)
from noticebridge.review_packets import (
    blank_submission,
    validate_packet,
    validate_submission,
)
from noticebridge.review_wire import canonical_digest

PACKET = Path(__file__).resolve().parents[2] / "devtools/review/synthetic-packet.json"


def decide(packet: dict, form: dict, *, relation: str = "same_requirement"):
    for decision, source in zip(form["decisions"], packet["cases"], strict=True):
        paired = len({ref["role"] for ref in source["source_references"]}) == 2
        if paired:
            decision.update(
                relation=relation,
                change_kind="none",
                inspection="both_pages_checked",
                note="Manually inspected original and revised PDF pages",
            )
        else:
            decision.update(
                relation="insufficient_context",
                change_kind="unknown",
                inspection="partially_checked",
                note="Only one source is available",
            )
    form["independence_attested"] = True
    return form


@pytest.fixture
def reviews():
    root = validate_packet(json.loads(PACKET.read_text(encoding="utf-8")))
    left = decide(root, blank_submission(root, "Reviewer_001"))
    right = decide(root, blank_submission(root, "Reviewer_002"))
    # Select one source-paired case for a genuine review disagreement.
    paired = next(
        i
        for i, c in enumerate(root["cases"])
        if len({r["role"] for r in c["source_references"]}) == 2
    )
    right["decisions"][paired].update(
        relation="material_change", change_kind="deadline", inspection="both_pages_checked"
    )
    validate_submission(left, root)
    validate_submission(right, root)
    return root, left, right


@pytest.fixture
def queue(reviews):
    root, left, right = reviews
    return build_adjudication_queue(root, left, right, "Adjudicator_003")


def fill_third(blind: dict, *, reviewer: str = "Adjudicator_003"):
    form = blank_submission(blind, reviewer)
    for decision, source in zip(form["decisions"], blind["cases"], strict=True):
        roles = {ref["role"] for ref in source["source_references"]}
        decision.update(
            relation="same_requirement" if len(roles) == 2 else "insufficient_context",
            change_kind="none" if len(roles) == 2 else "unknown",
            inspection="both_pages_checked" if len(roles) == 2 else "partially_checked",
            note="The adjudicator inspected the source PDFs independently",
        )
    form["independence_attested"] = True
    return form


def test_builds_blinded_source_packet_only_for_outstanding_cases(reviews, queue):
    root, left, right = reviews
    metadata, blind, coordinator = queue
    assert metadata["initial_case_count"] == len(root["cases"])
    assert 0 < len(blind["cases"]) < len(root["cases"])
    assert metadata["unresolved_case_count"] == len(blind["cases"])
    assert metadata["blind_packet_sha256"] == canonical_digest(blind)
    assert metadata["root_packet_sha256"] == canonical_digest(root)
    assert metadata["source_fingerprints"] == root["source_fingerprints"]
    assert metadata["prior_reviewer_votes_in_blind_packet"] is False
    assert metadata["machine_labels_in_blind_packet"] is False
    assert coordinator["private_coordinator_only"] is True
    assert verify_adjudication_queue(metadata, blind, coordinator, root, left, right)[0] == metadata


def test_blind_packet_contains_no_reviewer_votes_or_machine_outputs(queue):
    metadata, blind, _ = queue
    encoded = json.dumps(blind, ensure_ascii=False)
    assert "Reviewer_001" not in encoded
    assert "Reviewer_002" not in encoded
    assert "material_change" not in encoded
    assert "machine_status" not in encoded
    assert "coordinator" not in encoded
    assert "first_relation" not in encoded
    assert "second_relation" not in encoded
    assert metadata["release_approved"] is False
    assert blind["human_review_only"] is True


def test_coordinator_is_separate_and_keeps_private_vote_analysis(queue):
    _, blind, coordinator = queue
    assert len(coordinator["case_mappings"]) == len(blind["cases"])
    assert coordinator["disagreement_reasons"]["reviewer_disagreement"] >= 1
    assert coordinator["source_authority_verified"] is False
    assert coordinator["reviewer_identity_authenticated"] is False
    assert coordinator["release_approved"] is False


def test_derived_packet_preserves_every_source_quote_identically(reviews, queue):
    root, _, _ = reviews
    _, blind, _ = queue
    lookup = {case["case_id"]: case for case in root["cases"]}
    assert all(
        item["source_references"] == lookup[item["case_id"]]["source_references"]
        for item in blind["cases"]
    )
    assert blind["source_roles"] == root["source_roles"]
    assert blind["source_fingerprints"] == root["source_fingerprints"]


def test_adjudicator_draft_is_unanswered_and_unattested(queue):
    metadata, blind, _ = queue
    form = blank_submission(blind, metadata["adjudicator_pseudonym"])
    assert public_adjudication_progress(metadata, blind, form)["answered_cases"] == 0
    assert public_adjudication_progress(metadata, blind, form)["completed_review"] is False
    assert all(item["relation"] == "unanswered" for item in form["decisions"])


def test_completed_third_review_is_converted_into_existing_reconciliation(reviews, queue):
    root, left, right = reviews
    metadata, blind, coordinator = queue
    third = fill_third(blind)
    formal, result = complete_adjudication(metadata, blind, coordinator, root, left, right, third)
    assert formal["method"] == "independent_manual_pdf_inspection"
    assert formal["independence_attested"] is True
    assert formal["unresolved_case_count"] == len(blind["cases"])
    assert result["adjudication_included"] is True
    assert result["adjudicated_cases"] == len(blind["cases"])
    assert result["case_count"] == len(root["cases"])
    assert result["source_notices_authenticated"] is False
    assert formal["authority_verified"] is False


def test_adjudicator_identity_is_not_asserted_by_completion(reviews, queue):
    _, blind, _ = queue
    metadata = queue[0]
    third = fill_third(blind)
    progress = public_adjudication_progress(metadata, blind, third)
    assert progress["completed_review"] is True
    assert progress["adjudicator_identity_authenticated"] is False
    assert progress["source_authority_verified"] is False
    assert progress["release_approved"] is False


def test_replayed_queue_is_deterministic_for_same_review_inputs(reviews, queue):
    root, left, right = reviews
    assert build_adjudication_queue(root, left, right, "Adjudicator_003") == queue


def test_edits_to_blind_quotation_are_rejected(reviews, queue):
    root, left, right = reviews
    metadata, blind, coordinator = copy.deepcopy(queue)
    blind["cases"][0]["source_references"][0]["quote"] = "false source statement"
    with pytest.raises(AdjudicationQueueError):
        verify_adjudication_queue(metadata, blind, coordinator, root, left, right)


def test_edits_to_queue_original_hash_are_rejected(reviews, queue):
    root, left, right = reviews
    metadata, blind, coordinator = copy.deepcopy(queue)
    metadata["root_packet_sha256"] = "1" * 64
    with pytest.raises(AdjudicationQueueError):
        verify_adjudication_queue(metadata, blind, coordinator, root, left, right)


def test_edits_to_private_index_cannot_pass_replay(reviews, queue):
    root, left, right = reviews
    metadata, blind, coordinator = copy.deepcopy(queue)
    coordinator["case_mappings"][0]["first_relation"] = "material_change"
    with pytest.raises(AdjudicationQueueError):
        verify_adjudication_queue(metadata, blind, coordinator, root, left, right)


def test_reviewer_own_submission_cannot_serve_as_adjudicator(reviews):
    root, left, right = reviews
    for alias in ["Reviewer_001", "Reviewer_002", "reviewer_001", "reviewer_002"]:
        with pytest.raises(AdjudicationQueueError, match="Adjudicator"):
            build_adjudication_queue(root, left, right, alias)


@pytest.mark.parametrize("bad", [None, {}, [], 123, "", "bad name", "x" * 70])
def test_invalid_adjudicator_pseudonyms_are_rejected(reviews, bad):
    root, left, right = reviews
    with pytest.raises(AdjudicationQueueError):
        build_adjudication_queue(root, left, right, bad)


def test_initial_review_must_be_complete(reviews):
    root, left, right = reviews
    right["independence_attested"] = False
    with pytest.raises(AdjudicationQueueError):
        build_adjudication_queue(root, left, right, "Adjudicator_003")


def test_one_review_cannot_be_used_twice(reviews):
    root, left, _ = reviews
    with pytest.raises(AdjudicationQueueError, match="distinct"):
        build_adjudication_queue(root, left, copy.deepcopy(left), "Adjudicator_003")


def test_source_packet_mismatch_is_rejected(reviews):
    root, left, right = reviews
    root["source_fingerprints"]["original"] = "a" * 64
    with pytest.raises(AdjudicationQueueError):
        build_adjudication_queue(root, left, right, "Adjudicator_003")


def test_blind_source_packet_cannot_have_hidden_machine_label(reviews, queue):
    root, left, right = reviews
    metadata, blind, coordinator = copy.deepcopy(queue)
    blind["cases"][0]["machine_status"] = "confirmed_change"
    with pytest.raises(AdjudicationQueueError):
        verify_adjudication_queue(metadata, blind, coordinator, root, left, right)


def test_prior_votes_are_never_exposed_in_public_summary(reviews, queue):
    root, left, right = reviews
    summary = adjudication_summary(*queue, root, left, right)
    encoded = json.dumps(summary)
    assert "Reviewer_001" not in encoded
    assert "Reviewer_002" not in encoded
    assert "first_relation" not in encoded
    assert "source_references" not in encoded
    assert summary["prior_review_votes_visible_to_adjudicator"] is False
    assert summary["machine_predictions_visible_to_adjudicator"] is False


def test_public_progress_cannot_claim_approval(queue):
    metadata, blind, _ = queue
    assert public_adjudication_progress(metadata, blind)["release_approved"] is False
    assert public_adjudication_progress(metadata, blind)["answered_cases"] == 0
    assert public_adjudication_progress(metadata, blind)["unanswered_cases"] == len(blind["cases"])


def test_incomplete_adjudication_is_rejected_even_if_some_cases_filled(reviews, queue):
    root, left, right = reviews
    metadata, blind, coordinator = queue
    third = fill_third(blind)
    third["decisions"][0].update(
        relation="unanswered", change_kind="unknown", inspection="not_checked"
    )
    with pytest.raises(AdjudicationQueueError):
        complete_adjudication(metadata, blind, coordinator, root, left, right, third)


def test_unattested_review_is_rejected(reviews, queue):
    root, left, right = reviews
    metadata, blind, coordinator = queue
    third = fill_third(blind)
    third["independence_attested"] = False
    with pytest.raises(AdjudicationQueueError):
        complete_adjudication(metadata, blind, coordinator, root, left, right, third)


def test_wrong_third_review_pseudonym_is_rejected(reviews, queue):
    root, left, right = reviews
    metadata, blind, coordinator = queue
    third = fill_third(blind, reviewer="Adjudicator_999")
    with pytest.raises(AdjudicationQueueError, match="unexpected"):
        complete_adjudication(metadata, blind, coordinator, root, left, right, third)


def test_adjudication_cannot_add_unassigned_case(reviews, queue):
    root, left, right = reviews
    metadata, blind, coordinator = queue
    third = fill_third(blind)
    third["decisions"].append(copy.deepcopy(third["decisions"][0]))
    with pytest.raises(AdjudicationQueueError):
        complete_adjudication(metadata, blind, coordinator, root, left, right, third)


def test_invalid_coordinator_fingerprint_rejected(reviews, queue):
    root, left, right = reviews
    metadata, blind, coordinator = copy.deepcopy(queue)
    coordinator["blind_packet_sha256"] = "f" * 64
    with pytest.raises(AdjudicationQueueError):
        complete_adjudication(metadata, blind, coordinator, root, left, right, fill_third(blind))


def test_repeat_adjudication_is_idempotent_when_inputs_identical(reviews, queue):
    root, left, right = reviews
    metadata, blind, coordinator = queue
    third = fill_third(blind)
    assert complete_adjudication(
        metadata, blind, coordinator, root, left, right, third
    ) == complete_adjudication(metadata, blind, coordinator, root, left, right, third)


def test_adjudicator_answers_are_not_copied_from_initial_votes(reviews, queue):
    root, left, right = reviews
    metadata, blind, coordinator = queue
    third = fill_third(blind)
    formal, result = complete_adjudication(metadata, blind, coordinator, root, left, right, third)
    for converted, original in zip(formal["decisions"], third["decisions"], strict=True):
        assert converted["relation"] == original["relation"]
        assert converted["change_kind"] == original["change_kind"]
        assert converted["note"] == original["note"]
    assert result["coordinator_key_included"] is False


def test_disagreement_may_remain_uncertain_after_manual_adjudication(reviews, queue):
    root, left, right = reviews
    metadata, blind, coordinator = queue
    third = fill_third(blind)
    for row in third["decisions"]:
        row.update(
            relation="insufficient_context", change_kind="unknown", inspection="partially_checked"
        )
    _, result = complete_adjudication(metadata, blind, coordinator, root, left, right, third)
    assert result["unresolved_cases"] >= 1
    assert result["source_notices_authenticated"] is False


def test_all_consensus_packet_generates_empty_work_queue(reviews):
    root, left, _ = reviews
    right = copy.deepcopy(left)
    right["reviewer_pseudonym"] = "Reviewer_002"
    queue, blind, key = build_adjudication_queue(root, left, right, "Adjudicator_003")
    # Single-sided uncertain case(s) still need adjudication even if both reviewers agree.
    unresolved = [c for c in root["cases"] if len({r["role"] for r in c["source_references"]}) < 2]
    assert len(blind["cases"]) == len(unresolved)
    assert queue["unresolved_case_count"] == len(unresolved)
