"""Cross-feature integration: repeated PDF analysis -> two blind reviews -> third
review -> quote-free follow-up. Never treat synthetic tests as accuracy claims.
"""

import copy
import json
from pathlib import Path

import pytest

from noticebridge.adjudication_followup import FollowupError, build_followup
from noticebridge.review_wire import canonical_digest
from noticebridge.run_stability import compare_series
from noticebridge.stability_inspection import (
    StabilityInspectionError,
    make_inspection_packets,
    reconcile_inspections,
)
from noticebridge.stability_inspection_adjudication import (
    prepare_adjudication,
    resolve_adjudication,
)

ROOT = Path(__file__).resolve().parents[2] / "devtools" / "run-stability"


def reports():
    return [
        json.loads((ROOT / f"{name}.json").read_text()) for name in ("first", "second", "third")
    ]


def complete(packet, quote="present", meaning="same_requirement"):
    result = copy.deepcopy(packet)
    result["completed"] = True
    for answer in result["answers"]:
        answer["quotation_check"] = quote
        answer["meaning_check"] = meaning
        answer["source_visually_inspected"] = True
    return result


def chain(quote_b="absent", quote_c="present"):
    source = reports()
    packets = make_inspection_packets(source, private_key=b"p" * 32, max_cases=20)
    reviewed_a = complete(packets["reviewer_a"])
    reviewed_b = complete(packets["reviewer_b"], quote=quote_b)
    first = reconcile_inspections(
        packets["coordinator"], packets["reviewer_a"], reviewed_a, packets["reviewer_b"], reviewed_b
    )
    third = prepare_adjudication(
        packets["coordinator"], packets["reviewer_a"], reviewed_a, packets["reviewer_b"], reviewed_b
    )
    reviewed_c = complete(third["adjudicator"], quote=quote_c)
    result = resolve_adjudication(third["coordinator"], first, third["adjudicator"], reviewed_c)
    queue = build_followup(third["coordinator"], first, third["adjudicator"], reviewed_c, result)
    return source, packets, first, third, reviewed_c, result, queue


def test_cumulative_stability_analysis_and_human_reinspection_reference_same_series():
    data, packets, first, third, reviewed, result, queue = chain()
    audit = compare_series(data)
    series = audit["series_sha256"]
    assert packets["coordinator"]["analysis_series_sha256"] == series
    assert first["analysis_series_sha256"] == series
    assert third["coordinator"]["analysis_series_sha256"] == series
    assert result["analysis_series_sha256"] == series
    assert queue["analysis_series_sha256"] == series
    assert result["case_count"] == len(reviewed["answers"])


def test_first_round_coordinator_never_exposes_earlier_machine_classifications():
    _data, packets, first, third, reviewed, result, queue = chain()
    assert all("status_history" not in item for item in packets["reviewer_a"]["cases"])
    blob = json.dumps(third["adjudicator"])
    for prohibited in (
        "reviewer_disagreement",
        "agreed_uncertainty",
        "status_history",
        "risk_flags",
        "review_priority",
        "confirmed_change",
        "release_approved",
    ):
        assert prohibited not in blob
    assert reviewed["reviewer_slot"] == "adjudicator"


def test_source_chain_retains_pdf_fingerprints_across_all_stages():
    _data, packets, first, third, reviewed, result, queue = chain()
    pair = packets["coordinator"]["source_fingerprints"]
    assert first["source_fingerprints"] == pair
    assert third["coordinator"]["source_fingerprints"] == pair
    assert third["adjudicator"]["source_fingerprints"] == pair
    assert reviewed["source_fingerprints"] == pair
    assert result["source_fingerprints"] == pair
    assert queue["source_fingerprints"] == pair


def test_third_review_changes_a_human_source_judgment_not_the_original_machine_findings():
    source, packets, first, third, reviewed, result, queue = chain(quote_c="absent")
    assert result["counts"]["adjudicated_source_issue"] == result["case_count"]
    assert queue["counts"]["source_correction"] == queue["case_count"]
    assert all(row["requires_manual_action"] for row in queue["cases"])
    assert source == reports()
    assert not result["release_approved"]
    assert not queue["release_approved"]


def test_human_uncertainty_remains_unresolved_from_first_round_to_final_queue():
    _source, _packets, first, third, reviewed, result, queue = chain(
        quote_b="uncertain", quote_c="uncertain"
    )
    assert first["human_review_required"] is True
    assert result["human_review_required"] is True
    assert queue["counts"]["additional_source_inspection"] == queue["case_count"]
    assert all("quote_uncertain" in row["reason_flags"] for row in queue["cases"])


def test_two_matching_first_round_reviews_have_no_third_review_task():
    source = reports()
    packets = make_inspection_packets(source, private_key=b"p" * 32, max_cases=20)
    reviewed_a = complete(packets["reviewer_a"])
    reviewed_b = complete(packets["reviewer_b"])
    first = reconcile_inspections(
        packets["coordinator"], packets["reviewer_a"], reviewed_a, packets["reviewer_b"], reviewed_b
    )
    assert first["counts"]["agreement"] == first["case_count"]
    with pytest.raises(Exception, match="No bounded unresolved"):
        prepare_adjudication(
            packets["coordinator"],
            packets["reviewer_a"],
            reviewed_a,
            packets["reviewer_b"],
            reviewed_b,
        )


def test_a_saved_result_from_another_completed_third_review_cannot_be_reused():
    _source, _packets, first, third, reviewed, result, _queue = chain()
    changed = complete(third["adjudicator"], quote="absent")
    assert canonical_digest(changed) != canonical_digest(reviewed)
    with pytest.raises(FollowupError):
        build_followup(third["coordinator"], first, third["adjudicator"], changed, result)


def test_an_altered_original_comparison_sha_is_rejected_before_blinding():
    source = reports()
    source[1]["documents"][0]["sha256"] = "e" * 64
    with pytest.raises(StabilityInspectionError):
        make_inspection_packets(source, private_key=b"p" * 32, max_cases=20)


def test_a_duplicated_source_pair_still_cannot_prove_official_authority():
    _source, packets, first, third, reviewed, result, queue = chain()
    assert all(
        "source_authority_verified" not in row or row["source_authority_verified"] is False
        for row in queue["cases"]
    )
    assert packets["coordinator"]["release_approved"] is False
    assert third["coordinator"]["release_approved"] is False
    assert result["official_authority_verified"] is False
    assert queue["official_authority_verified"] is False


def test_imported_result_altered_without_concurrent_third_packet_update_is_rejected():
    _source, _packets, first, third, reviewed, result, _queue = chain()
    result = copy.deepcopy(result)
    result["outcomes"][0]["needs_source_correction"] = True
    with pytest.raises(FollowupError):
        build_followup(third["coordinator"], first, third["adjudicator"], reviewed, result)


def test_reconciliation_and_adjudication_blind_packets_are_not_interchangeable():
    _source, packets, first, third, reviewed, result, _queue = chain()
    with pytest.raises(StabilityInspectionError):
        resolve_adjudication(third["coordinator"], first, packets["reviewer_b"], reviewed)
    with pytest.raises(StabilityInspectionError):
        resolve_adjudication(
            third["coordinator"], first, third["adjudicator"], packets["reviewer_a"]
        )


def test_final_queue_includes_no_human_note_even_when_adjudicator_wrote_private_notes():
    _source, _packets, first, third, reviewed, result, _queue = chain()
    reviewed = copy.deepcopy(reviewed)
    reviewed["answers"][0]["note"] = "PRIVATE REVIEW: source page was hard to read"
    result = resolve_adjudication(third["coordinator"], first, third["adjudicator"], reviewed)
    queue = build_followup(third["coordinator"], first, third["adjudicator"], reviewed, result)
    assert "PRIVATE REVIEW" not in json.dumps(queue)
    assert result["case_count"] == queue["case_count"]


def test_case_identity_survives_complete_chain_and_quote_free_followup():
    _source, _packets, first, third, reviewed, result, queue = chain()
    source_ids = {case["case_id"] for case in third["adjudicator"]["cases"]}
    assert source_ids == {case["case_id"] for case in reviewed["answers"]}
    assert source_ids == {case["case_id"] for case in result["outcomes"]}
    assert source_ids == {case["case_id"] for case in queue["cases"]}
    assert source_ids.issubset({case["case_id"] for case in first["outcomes"]})
