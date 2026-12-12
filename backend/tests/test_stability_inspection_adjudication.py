"""Third-review source inspection remains blinded and review-only."""

import copy
import json
from pathlib import Path

import pytest

from noticebridge.stability_inspection import (
    StabilityInspectionError,
    make_inspection_packets,
    reconcile_inspections,
)
from noticebridge.stability_inspection_adjudication import (
    ADJUDICATION_KIND,
    ADJUDICATION_RESULT,
    prepare_adjudication,
    resolve_adjudication,
)

ROOT = Path(__file__).resolve().parents[2] / "devtools" / "run-stability"
SECRET = b"x" * 32


def source(name):
    return json.loads((ROOT / f"{name}.json").read_text())


def clone(value):
    return copy.deepcopy(value)


def fill(packet, *, quote="present", meaning="same_requirement"):
    answer = clone(packet)
    answer["completed"] = True
    for line in answer["answers"]:
        line["quotation_check"] = quote
        line["meaning_check"] = meaning
        line["source_visually_inspected"] = True
    return answer


def fixture(kind="disagree"):
    first, second, third = source("first"), source("second"), source("third")
    packets = make_inspection_packets([first, second, third], private_key=SECRET, max_cases=20)
    reviewed_a = fill(packets["reviewer_a"])
    if kind == "uncertain":
        reviewed_b = fill(packets["reviewer_b"], quote="uncertain", meaning="uncertain")
        reviewed_a = fill(packets["reviewer_a"], quote="uncertain", meaning="uncertain")
    elif kind == "agree":
        reviewed_b = fill(packets["reviewer_b"])
    else:
        reviewed_b = fill(packets["reviewer_b"], quote="absent")
    return packets, reviewed_a, reviewed_b


def source_round(packets, a, b):
    return reconcile_inspections(
        packets["coordinator"], packets["reviewer_a"], a, packets["reviewer_b"], b
    )


def prepare(kind="disagree"):
    packets, a, b = fixture(kind)
    output = prepare_adjudication(
        packets["coordinator"], packets["reviewer_a"], a, packets["reviewer_b"], b
    )
    return packets, a, b, output


def reconcile(kind="disagree", quote="present", meaning="same_requirement"):
    packets, a, b, queue = prepare(kind)
    reviewed = fill(queue["adjudicator"], quote=quote, meaning=meaning)
    result = resolve_adjudication(
        queue["coordinator"], source_round(packets, a, b), queue["adjudicator"], reviewed
    )
    return result


def test_create_third_round_only_for_unresolved_cases():
    packets, a, b, queue = prepare()
    earlier = source_round(packets, a, b)
    assert queue["coordinator"]["kind"] == ADJUDICATION_KIND
    assert queue["adjudicator"]["case_count"] == earlier["case_count"]
    assert queue["adjudicator"]["reviewer_slot"] == "adjudicator"
    assert queue["adjudicator"]["completed"] is False
    assert queue["coordinator"]["release_approved"] is False


def test_no_adjudication_when_both_reviewers_agreed():
    packets, a, b = fixture("agree")
    with pytest.raises(StabilityInspectionError, match="No bounded unresolved"):
        prepare_adjudication(
            packets["coordinator"], packets["reviewer_a"], a, packets["reviewer_b"], b
        )


def test_unfinished_first_review_cannot_generate_third_round():
    packets, a, b = fixture()
    with pytest.raises(StabilityInspectionError):
        prepare_adjudication(
            packets["coordinator"],
            packets["reviewer_a"],
            a,
            packets["reviewer_b"],
            packets["reviewer_b"],
        )


def test_third_reviewer_packet_is_blinded_to_first_votes_and_machine_status():
    _packets, _a, _b, queue = prepare()
    blob = json.dumps(queue["adjudicator"])
    for term in (
        "first_round_outcome",
        "reviewer_disagreement",
        "agreed_uncertainty",
        "confirmed_change",
        "possible_change",
        "risk_flags",
        "review_priority",
        "evidence_sha256",
        "source_cases",
    ):
        assert term not in blob
    assert queue["adjudicator"]["reanalysis_claims_disclosed"] is False
    assert queue["adjudicator"]["authority_verified"] is False


def test_third_reviewer_potentially_sees_original_printed_quotes():
    _packets, _a, _b, queue = prepare()
    for case in queue["adjudicator"]["cases"]:
        assert case["source_references"]
        for ref in case["source_references"]:
            assert ref["role"] in ("original", "revised")
            assert ref["page"] >= 1
            assert ref["quote_sha256"]
            assert ref["quote"]


def test_agreed_uncertainty_is_eligible_for_third_review():
    packets, a, b, queue = prepare("uncertain")
    assert queue["adjudicator"]["case_count"] == source_round(packets, a, b)["case_count"]
    assert all(
        case["first_round_outcome"] == "agreed_uncertainty"
        for case in queue["coordinator"]["cases"]
    )


def test_certain_third_review_can_record_source_match_without_issuer_proof():
    result = reconcile()
    assert result["kind"] == ADJUDICATION_RESULT
    assert result["counts"]["adjudicated_source_match"] == result["case_count"]
    assert result["human_review_required"] is False
    assert result["official_authority_verified"] is False
    assert result["release_approved"] is False


def test_third_review_can_report_source_defect_for_correction():
    result = reconcile(quote="absent")
    assert result["counts"]["adjudicated_source_issue"] == result["case_count"]
    assert result["human_review_required"]
    assert all(row["needs_source_correction"] for row in result["outcomes"])


def test_third_review_cannot_resolve_uncertainty_by_guess():
    result = reconcile(quote="uncertain", meaning="uncertain")
    assert result["counts"]["adjudicator_uncertain"] == result["case_count"]
    assert result["human_review_required"]
    assert all(row["needs_further_human_review"] for row in result["outcomes"])


def test_different_requirement_is_a_source_issue():
    result = reconcile(quote="present", meaning="different_requirement")
    assert result["counts"]["adjudicated_source_issue"] == result["case_count"]
    assert result["human_review_required"]


def test_empty_or_unanswered_third_review_is_rejected():
    packets, a, b, queue = prepare()
    previous = source_round(packets, a, b)
    with pytest.raises(StabilityInspectionError):
        resolve_adjudication(
            queue["coordinator"], previous, queue["adjudicator"], queue["adjudicator"]
        )


def test_third_packet_must_match_original_coordinator_fingerprint():
    packets, a, b, queue = prepare()
    previous = source_round(packets, a, b)
    altered = clone(queue["adjudicator"])
    altered["cases"][0]["source_references"][0]["quote"] = "spoof"
    with pytest.raises(StabilityInspectionError):
        resolve_adjudication(queue["coordinator"], previous, altered, fill(altered))


def test_changed_first_round_report_rejected_even_if_case_ids_same():
    packets, a, b, queue = prepare()
    previous = source_round(packets, a, b)
    previous["counts"]["reviewer_disagreement"] = 0
    with pytest.raises(StabilityInspectionError):
        resolve_adjudication(
            queue["coordinator"], previous, queue["adjudicator"], fill(queue["adjudicator"])
        )


def test_changed_source_pair_cannot_be_accepted():
    packets, a, b, queue = prepare()
    previous = source_round(packets, a, b)
    previous["source_fingerprints"]["original"] = "e" * 64
    with pytest.raises(StabilityInspectionError):
        resolve_adjudication(
            queue["coordinator"], previous, queue["adjudicator"], fill(queue["adjudicator"])
        )


def test_changed_case_mapping_is_detected():
    packets, a, b, queue = prepare()
    previous = source_round(packets, a, b)
    key = clone(queue["coordinator"])
    key["cases"][0]["evidence_sha256"] = "f" * 64
    with pytest.raises(StabilityInspectionError):
        resolve_adjudication(key, previous, queue["adjudicator"], fill(queue["adjudicator"]))


def test_coordinator_release_approval_cannot_be_made_true():
    packets, a, b, queue = prepare()
    previous = source_round(packets, a, b)
    key = clone(queue["coordinator"])
    key["release_approved"] = True
    with pytest.raises(StabilityInspectionError):
        resolve_adjudication(key, previous, queue["adjudicator"], fill(queue["adjudicator"]))


def test_cannot_substitute_original_second_reviewer_form():
    packets, a, b, queue = prepare()
    previous = source_round(packets, a, b)
    with pytest.raises(StabilityInspectionError):
        resolve_adjudication(
            queue["coordinator"], previous, queue["adjudicator"], fill(packets["reviewer_b"])
        )


def test_extra_coordinator_fields_cannot_grant_authority():
    packets, a, b, queue = prepare()
    previous = source_round(packets, a, b)
    key = clone(queue["coordinator"])
    key["human_verified"] = True
    with pytest.raises(StabilityInspectionError):
        resolve_adjudication(key, previous, queue["adjudicator"], fill(queue["adjudicator"]))


def test_reconciled_output_never_contains_original_quoted_pdf_text():
    result = reconcile()
    serialized = json.dumps(result)
    for name in ("first", "second", "third"):
        for finding in source(name)["findings"]:
            for role in ("original", "revised"):
                if finding[role]:
                    assert finding[role]["text"] not in serialized
    assert "original.pdf" not in serialized
    assert "updated.pdf" not in serialized


def test_outcomes_match_only_unresolved_case_identifiers():
    packets, a, b, queue = prepare()
    previous = source_round(packets, a, b)
    result = resolve_adjudication(
        queue["coordinator"], previous, queue["adjudicator"], fill(queue["adjudicator"])
    )
    unresolved = {x["case_id"] for x in previous["outcomes"] if x["outcome"] != "agreement"}
    assert {x["case_id"] for x in result["outcomes"]} == unresolved


def test_adjudicator_result_is_deterministic_for_same_input():
    assert reconcile() == reconcile()


@pytest.mark.parametrize(
    "field,value",
    [
        ("kind", "fake"),
        ("schema_version", 2),
        ("case_count", 0),
        ("source_fingerprints", {"original": "0" * 64}),
        ("authority_verified", True),
        ("release_approved", True),
        ("case_map_sha256", "0" * 64),
        ("blinded_packet_sha256", "0" * 64),
        ("first_round_sha256", "1" * 64),
    ],
)
def test_invalid_coordinator_claim_rejected(field, value):
    packets, a, b, queue = prepare()
    previous = source_round(packets, a, b)
    key = clone(queue["coordinator"])
    key[field] = value
    with pytest.raises(StabilityInspectionError):
        resolve_adjudication(key, previous, queue["adjudicator"], fill(queue["adjudicator"]))


@pytest.mark.parametrize(
    "field,value",
    [
        ("quotation_check", "unanswered"),
        ("meaning_check", "unanswered"),
        ("source_visually_inspected", False),
        ("note", "x" * 1201),
        ("case_id", "unrelated"),
    ],
)
def test_incomplete_or_invalid_adjudicator_answer_rejected(field, value):
    packets, a, b, queue = prepare()
    previous = source_round(packets, a, b)
    submitted = fill(queue["adjudicator"])
    submitted["answers"][0][field] = value
    with pytest.raises(StabilityInspectionError):
        resolve_adjudication(queue["coordinator"], previous, queue["adjudicator"], submitted)


def test_no_human_identity_is_claimed_in_output():
    result = reconcile()
    assert "human_identity_verified" not in result
    assert "adjudicator_email" not in result
    assert "signature" not in result
    assert result["limitations"]
