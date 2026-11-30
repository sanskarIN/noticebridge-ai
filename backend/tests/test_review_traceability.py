"""Exact source-case traceability across paired blind human reviews and engine labels."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from noticebridge.review_packets import blank_submission, validate_packet
from noticebridge.review_reconcile import adjudication_form
from noticebridge.review_rounds import make_rounds
from noticebridge.review_traceability import (
    TRACE_KIND,
    TraceabilityError,
    build_traceability,
    traceability_summary,
    verify_traceability,
)
from noticebridge.review_wire import canonical_digest

SOURCE = Path(__file__).resolve().parents[2] / "devtools/review/synthetic-packet.json"


def human_form(packet, reviewer):
    form = blank_submission(packet, reviewer)
    for case, row in zip(packet["cases"], form["decisions"], strict=True):
        both = len({ref["role"] for ref in case["source_references"]}) == 2
        row.update(
            relation="same_requirement" if both else "insufficient_context",
            change_kind="none" if both else "unknown",
            inspection="both_pages_checked" if both else "partially_checked",
            note="Source PDFs were manually inspected",
        )
    form["independence_attested"] = True
    return form


def machine_key(root):
    return {
        "kind": "noticebridge-review-coordinator-key",
        "schema_version": 1,
        "source_fingerprints": root["source_fingerprints"],
        "authority_verified": False,
        "packet_sha256": canonical_digest(root),
        "batch_key": root["batch_key"],
        "scope": root["scope"],
        "private_coordinator_key": True,
        "mapping": [
            {
                "case_id": case["case_id"],
                "finding_id": f"f{i + 1}",
                "machine_status": "confirmed_change" if i == 0 else "missing_information",
                "machine_category": "deadline" if i == 0 else "general",
                "machine_match_method": "deterministic",
            }
            for i, case in enumerate(root["cases"])
        ],
    }


@pytest.fixture
def fixture():
    root = validate_packet(json.loads(SOURCE.read_text()))
    plan, rounds = make_rounds(root, ["Reviewer_001", "Reviewer_002", "Reviewer_003"], max_cases=2)
    pairs = []
    for assignment, packet in zip(plan["rounds"], rounds, strict=True):
        names = assignment["assigned_reviewer_pseudonyms"]
        pairs.append((human_form(packet, names[0]), human_form(packet, names[1])))
    return root, plan, rounds, pairs, machine_key(root)


def unreviewed(fixture):
    root, plan, rounds, _, key = fixture
    return build_traceability(root, plan, rounds, [None] * len(rounds), coordinator_key=key)


def complete(fixture):
    root, plan, rounds, pairs, key = fixture
    return build_traceability(root, plan, rounds, pairs, coordinator_key=key)


def test_no_review_round_silently_disappears(fixture):
    trace = unreviewed(fixture)
    assert trace["kind"] == TRACE_KIND
    assert trace["source_case_count"] == len(fixture[0]["cases"])
    assert all(c["human_resolution"] == "unreviewed" for c in trace["cases"])
    assert trace["human_resolution_counts"]["unreviewed"] == trace["source_case_count"]
    assert trace["completed_review_pair_count"] == 0
    assert trace["release_approved"] is False


def test_exactly_two_assigned_human_forms_are_recognized(fixture):
    trace = complete(fixture)
    assert trace["completed_review_pair_count"] == len(fixture[2])
    assert trace["round_count"] == len(fixture[2])
    assert trace["source_case_count"] == len(fixture[0]["cases"])
    assert len(set(c["case_id"] for c in trace["cases"])) == len(trace["cases"])
    assert all(c["human_review_pair_recorded"] for c in trace["cases"])
    assert trace["human_identity_authenticated"] is False
    assert trace["source_authority_verified"] is False


def test_every_case_has_source_page_and_quote_digest_but_not_words(fixture):
    trace = complete(fixture)
    encoded = json.dumps(trace)
    assert "quote_sha256" in encoded
    assert "source_references" in encoded
    assert "review_instruction" not in encoded
    assert "Source PDFs were manually inspected" not in encoded
    assert all(
        ref["page"] >= 1 and len(ref["quote_sha256"]) == 64
        for case in trace["cases"]
        for ref in case["source_references"]
    )


def test_frozen_machine_predictions_are_only_in_private_index(fixture):
    trace = complete(fixture)
    assert trace["private_coordinator_only"] is True
    assert [c["machine_status"] for c in trace["cases"]] == [
        m["machine_status"] for m in fixture[4]["mapping"]
    ]
    summary = traceability_summary(trace)
    assert "machine_status" not in json.dumps(summary)
    assert "coordinator_finding_id" not in json.dumps(summary)
    assert summary["source_authority_verified"] is False


def test_missing_private_key_preserves_human_only_traceability(fixture):
    root, plan, rounds, pairs, _ = fixture
    trace = build_traceability(root, plan, rounds, pairs)
    assert trace["private_coordinator_only"] is False
    assert trace["coordinator_key_sha256"] is None
    assert all(row["machine_status"] is None for row in trace["cases"])
    assert (
        "machine_confirmation_without_resolved_human_change" not in trace["review_priority_counts"]
    )


def test_unreviewed_machine_confirmation_is_not_labeled_human_verified(fixture):
    trace = unreviewed(fixture)
    confirmed = trace["cases"][0]
    assert confirmed["machine_status"] == "confirmed_change"
    assert confirmed["resolved_relation"] is None
    assert confirmed["human_resolution"] == "unreviewed"
    assert (
        "machine_confirmation_without_resolved_human_change" in confirmed["review_priority_signals"]
    )


def test_machine_positive_human_same_requirement_is_a_conflict(fixture):
    trace = complete(fixture)
    entry = trace["cases"][0]
    if len({r["role"] for r in entry["source_references"]}) == 2:
        assert entry["resolved_relation"] == "same_requirement"
        assert "machine_positive_conflicts_with_human_review" in entry["review_priority_signals"]
        assert (
            "machine_confirmation_without_resolved_human_change" in entry["review_priority_signals"]
        )


def test_single_role_sources_cannot_be_treated_as_paired_confirmation(fixture):
    trace = complete(fixture)
    one_sided = [c for c in trace["cases"] if len({r["role"] for r in c["source_references"]}) < 2]
    assert one_sided
    assert all("single_role_source_evidence" in c["review_priority_signals"] for c in one_sided)
    assert all(c["resolved_relation"] != "material_change" for c in one_sided)


def test_ocr_evidence_is_flagged_without_guessing_text(fixture):
    trace = complete(fixture)
    with_ocr = [
        c for c in trace["cases"] if any(r["extraction"] == "ocr" for r in c["source_references"])
    ]
    assert with_ocr
    assert all(
        "ocr_transcription_must_be_checked" in c["review_priority_signals"] for c in with_ocr
    )


def test_round_summary_is_quote_free_and_review_complete(fixture):
    summary = traceability_summary(complete(fixture))
    assert summary["all_cases_have_two_reviews"] is True
    assert summary["review_pairs_recorded"] == len(fixture[2])
    assert summary["adjudications_recorded"] == 0
    assert summary["release_approved"] is False
    assert summary["real_world_accuracy_proven"] is False
    assert "Reviewer_001" not in json.dumps(summary)


def test_rounds_incomplete_summary_cannot_claim_all_reviewed(fixture):
    summary = traceability_summary(unreviewed(fixture))
    assert summary["all_cases_have_two_reviews"] is False
    assert summary["review_pairs_recorded"] == 0


def test_partial_rounds_count_only_completed_pairs(fixture):
    root, plan, rounds, pairs, key = fixture
    partial = [pairs[0], None, *([None] * (len(rounds) - 2))]
    trace = build_traceability(root, plan, rounds, partial, coordinator_key=key)
    assert trace["completed_review_pair_count"] == 1
    assert trace["human_resolution_counts"]["unreviewed"] == len(root["cases"]) - len(
        rounds[0]["cases"]
    )
    assert traceability_summary(trace)["all_cases_have_two_reviews"] is False


def test_reviewers_cannot_swap_assigned_pseudonyms(fixture):
    root, plan, rounds, pairs, key = fixture
    altered = copy.deepcopy(pairs)
    altered[0][0]["reviewer_pseudonym"] = "Reviewer_999"
    with pytest.raises(TraceabilityError, match="assigned"):
        build_traceability(root, plan, rounds, altered, coordinator_key=key)


def test_same_reviewer_twice_is_rejected(fixture):
    root, plan, rounds, pairs, key = fixture
    altered = copy.deepcopy(pairs)
    altered[0] = (altered[0][0], copy.deepcopy(altered[0][0]))
    with pytest.raises(TraceabilityError, match="distinct"):
        build_traceability(root, plan, rounds, altered, coordinator_key=key)


def test_review_pair_tuple_must_have_exactly_two_forms(fixture):
    root, plan, rounds, pairs, key = fixture
    altered = [(pairs[0][0],), *pairs[1:]]
    with pytest.raises(TraceabilityError, match="two"):
        build_traceability(root, plan, rounds, altered, coordinator_key=key)


def test_unattested_form_is_rejected(fixture):
    root, plan, rounds, pairs, key = fixture
    altered = copy.deepcopy(pairs)
    altered[0][0]["independence_attested"] = False
    with pytest.raises(TraceabilityError, match="unfinished"):
        build_traceability(root, plan, rounds, altered, coordinator_key=key)


def test_missing_review_pairs_are_not_implicitly_consensus(fixture):
    root, plan, rounds, pairs, key = fixture
    with pytest.raises(TraceabilityError):
        build_traceability(root, plan, rounds, pairs[:1], coordinator_key=key)


def test_unknown_adjudication_round_rejected(fixture):
    root, plan, rounds, pairs, key = fixture
    with pytest.raises(TraceabilityError, match="unknown"):
        build_traceability(
            root, plan, rounds, pairs, coordinator_key=key, adjudications={"round-9999": {}}
        )


def test_one_sided_unreviewed_round_cannot_be_adjudicated(fixture):
    root, plan, rounds, pairs, key = fixture
    with pytest.raises(TraceabilityError, match="unreviewed"):
        build_traceability(
            root,
            plan,
            rounds,
            [None] * len(rounds),
            coordinator_key=key,
            adjudications={plan["rounds"][0]["round_id"]: {}},
        )


def test_invalid_coordinator_key_fails_closed(fixture):
    root, plan, rounds, pairs, key = fixture
    key = copy.deepcopy(key)
    key["mapping"][0]["machine_status"] = "whatever"
    with pytest.raises(TraceabilityError):
        build_traceability(root, plan, rounds, pairs, coordinator_key=key)


def test_missing_route_packet_fails_closed(fixture):
    root, plan, rounds, pairs, key = fixture
    with pytest.raises(TraceabilityError):
        build_traceability(root, plan, rounds[:-1], pairs, coordinator_key=key)


def test_invalid_machine_claim_flag_cannot_pass_summary(fixture):
    trace = complete(fixture)
    trace["release_approved"] = True
    with pytest.raises(TraceabilityError, match="unsupported"):
        traceability_summary(trace)


def test_invalid_source_case_count_cannot_pass_summary(fixture):
    trace = complete(fixture)
    trace["source_case_count"] += 1
    with pytest.raises(TraceabilityError):
        traceability_summary(trace)


def test_traceability_exact_replay_does_not_trust_saved_field(fixture):
    root, plan, rounds, pairs, key = fixture
    result = complete(fixture)
    assert verify_traceability(result, root, plan, rounds, pairs, coordinator_key=key) == result
    result["cases"][0]["resolved_relation"] = "material_change"
    with pytest.raises(TraceabilityError, match="differs"):
        verify_traceability(result, root, plan, rounds, pairs, coordinator_key=key)


def test_case_resolution_cannot_be_reassigned_across_rounds(fixture):
    root, plan, rounds, pairs, key = fixture
    result = complete(fixture)
    result["cases"][0]["round_id"] = "round-9999"
    with pytest.raises(TraceabilityError, match="differs"):
        verify_traceability(result, root, plan, rounds, pairs, coordinator_key=key)


def test_shuffled_root_case_order_invalidates_source_packet_digest(fixture):
    root, plan, rounds, pairs, key = fixture
    root = copy.deepcopy(root)
    root["cases"].reverse()
    with pytest.raises(TraceabilityError):
        build_traceability(root, plan, rounds, pairs, coordinator_key=key)


def test_reconciled_uncertainty_is_explicit(fixture):
    trace = complete(fixture)
    assert any(row["human_resolution"] == "consensus_uncertain" for row in trace["cases"])
    assert trace["review_priority_counts"].get("unresolved_human_assessment", 0) >= 1


def test_adjudicator_can_resolve_manual_disagreements(fixture):
    root, plan, rounds, pairs, key = fixture
    copy_pairs = copy.deepcopy(pairs)
    # Make a paired source case disagree on relation and leave other cases unchanged.
    for index, batch in enumerate(rounds):
        paired = next(
            (c for c in batch["cases"] if len({r["role"] for r in c["source_references"]}) == 2),
            None,
        )
        if paired:
            right = copy_pairs[index][1]
            row = next(d for d in right["decisions"] if d["case_id"] == paired["case_id"])
            row.update(
                relation="material_change", change_kind="deadline", inspection="both_pages_checked"
            )
            adjud = adjudication_form(
                batch, copy_pairs[index][0], copy_pairs[index][1], "Adjudicator_999"
            )
            for d in adjud["decisions"]:
                case = next(c for c in batch["cases"] if c["case_id"] == d["case_id"])
                two = len({r["role"] for r in case["source_references"]}) == 2
                d.update(
                    relation="same_requirement" if two else "insufficient_context",
                    change_kind="none" if two else "unknown",
                    inspection="both_pages_checked" if two else "partially_checked",
                )
            adjud["independence_attested"] = True
            trace = build_traceability(
                root,
                plan,
                rounds,
                copy_pairs,
                coordinator_key=key,
                adjudications={plan["rounds"][index]["round_id"]: adjud},
            )
            assert trace["completed_adjudication_count"] == 1
            assert trace["human_resolution_counts"].get("recorded_adjudication", 0) >= 1
            assert trace["release_approved"] is False
            return
    pytest.fail("No paired-source case in synthetic review fixture")


def test_output_is_deterministic_and_includes_no_private_notes(fixture):
    a = complete(fixture)
    b = complete(fixture)
    assert a == b
    assert "Source PDFs were manually inspected" not in json.dumps(a)
    assert a["coordinator_key_sha256"] == canonical_digest(fixture[4])


def test_no_logs_emit_source_quotes(fixture, capsys):
    result = complete(fixture)
    summary = traceability_summary(result)
    assert result and summary
    captured = capsys.readouterr()
    assert not captured.out and not captured.err
