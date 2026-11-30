"""Fictional source-review packets, paired human responses and non-claims."""

import copy
import hashlib
import json
from pathlib import Path

import pytest

from noticebridge.stability_inspection import (
    KIND,
    RESULT_KIND,
    StabilityInspectionError,
    make_inspection_packets,
    reconcile_inspections,
    validate_inspection_submission,
)

ROOT = Path(__file__).resolve().parents[2] / "devtools" / "run-stability"
SECRET = bytes.fromhex("2b" * 32)


def source(name):
    return json.loads((ROOT / f"{name}.json").read_text(encoding="utf8"))


def reports():
    return [source("first"), source("second"), source("third")]


def packet():
    return make_inspection_packets(reports(), private_key=SECRET, max_cases=10)


def clone(value):
    return copy.deepcopy(value)


def fill(packet, quote="present", meaning="same_requirement"):
    answer = clone(packet)
    answer["completed"] = True
    for row in answer["answers"]:
        row["quotation_check"] = quote
        row["meaning_check"] = meaning
        row["source_visually_inspected"] = True
    return answer


def reconciled(left=None, right=None):
    original = packet()
    one = left or fill(original["reviewer_a"])
    two = right or fill(original["reviewer_b"])
    return reconcile_inspections(
        original["coordinator"], original["reviewer_a"], one, original["reviewer_b"], two
    )


def test_contains_two_unfilled_independent_reviewer_packets():
    output = packet()
    assert set(output) == {"coordinator", "reviewer_a", "reviewer_b"}
    assert output["reviewer_a"]["reviewer_slot"] == "reviewer-a"
    assert output["reviewer_b"]["reviewer_slot"] == "reviewer-b"
    assert output["reviewer_a"]["completed"] is False
    assert output["reviewer_b"]["completed"] is False
    assert output["reviewer_a"]["case_count"] == output["reviewer_b"]["case_count"]
    assert output["reviewer_a"]["case_count"] > 0
    assert output["coordinator"]["case_count"] == output["reviewer_a"]["case_count"]
    assert output["coordinator"]["release_approved"] is False


def test_reviewer_sees_no_machine_predictions_risks_or_finding_ids():
    output = packet()
    for reviewer in ("reviewer_a", "reviewer_b"):
        data = output[reviewer]
        blob = json.dumps(data).lower()
        assert data["kind"] == KIND
        assert not data["reanalysis_claims_disclosed"]
        assert data["authority_verified"] is False
        assert "review_priority" not in blob
        assert "risk_flags" not in blob
        assert "latest_known_status" not in blob
        assert "evidence_sha256" not in blob
        assert "confirmed_change" not in blob
        assert "possible_change" not in blob
        assert "source_cases" not in blob
        assert "series_sha256" not in blob


def test_coordinator_has_matching_public_case_ids_without_source_quotations():
    output = packet()
    coordinator = output["coordinator"]
    ids = {case["case_id"] for case in coordinator["source_cases"]}
    for reviewer in ("reviewer_a", "reviewer_b"):
        assert {case["case_id"] for case in output[reviewer]["cases"]} == ids
    data = json.dumps(coordinator)
    for report in reports():
        for finding in report["findings"]:
            for role in ("original", "revised"):
                if finding[role]:
                    assert finding[role]["text"] not in data
    assert "original.pdf" not in data
    assert "revised.pdf" not in data


def test_each_quote_has_correct_integrity_digest():
    output = packet()
    for case in output["reviewer_a"]["cases"]:
        assert case["question"].startswith("Check the printed")
        assert len(case["source_references"]) > 0
        for row in case["source_references"]:
            assert row["quote_sha256"] == hashlib.sha256(row["quote"].encode("utf8")).hexdigest()
            assert row["role"] in ("original", "revised")
            assert row["page"] >= 1
            assert row["extraction"] in ("native", "ocr")
            assert len(row["bbox"]) == 4


def test_frozen_key_reproduces_entire_packet_exactly():
    original = packet()
    assert original == packet()


def test_different_secret_changes_public_case_ids():
    first = packet()
    second = make_inspection_packets(reports(), private_key=b"b" * 32)
    assert {x["case_id"] for x in first["reviewer_a"]["cases"]} != {
        x["case_id"] for x in second["reviewer_a"]["cases"]
    }
    assert (
        first["coordinator"]["analysis_series_sha256"]
        == second["coordinator"]["analysis_series_sha256"]
    )


def test_reviewer_case_order_does_not_disclose_priority():
    output = packet()
    selected = [case["case_id"] for case in output["coordinator"]["source_cases"]]
    displayed = [case["case_id"] for case in output["reviewer_a"]["cases"]]
    assert set(selected) == set(displayed)
    assert displayed == [case["case_id"] for case in output["reviewer_b"]["cases"]]


def test_default_selection_favors_unstable_source_evidence():
    output = packet()
    assert all(row["risk_flags"] for row in output["coordinator"]["source_cases"])


def test_can_include_a_stable_control_case_without_disclosing_status():
    output = make_inspection_packets(reports(), private_key=SECRET, max_cases=4, stable_controls=1)
    controls = [row for row in output["coordinator"]["source_cases"] if not row["risk_flags"]]
    assert len(controls) == 1
    public_blob = json.dumps(output["reviewer_a"])
    assert "stable_controls" not in public_blob
    assert "risk_flags" not in public_blob


def test_zero_inspection_cases_rejected():
    first = source("first")
    first["findings"] = []
    first["checklist"] = []
    with pytest.raises(StabilityInspectionError, match="eligible"):
        make_inspection_packets([first, clone(first)], private_key=SECRET)


def test_partially_completed_answer_cannot_claim_completeness():
    output = packet()
    review = clone(output["reviewer_a"])
    review["completed"] = True
    with pytest.raises(StabilityInspectionError):
        validate_inspection_submission(output["reviewer_a"], review)


def test_complete_answer_requires_page_inspection_attestation():
    output = packet()
    review = fill(output["reviewer_a"])
    review["answers"][0]["source_visually_inspected"] = False
    with pytest.raises(StabilityInspectionError):
        validate_inspection_submission(output["reviewer_a"], review)


def test_a_valid_completed_review_can_be_verified_against_source_packet():
    output = packet()
    review = fill(output["reviewer_a"])
    result = validate_inspection_submission(output["reviewer_a"], review)
    assert result["reviewer_slot"] == "reviewer-a"
    assert result["completed"]
    assert result["case_count"] == output["reviewer_a"]["case_count"]
    assert result["source_authority_verified"] is False


def test_two_independent_complete_reviews_can_agree_without_issuer_authority():
    result = reconciled()
    assert result["kind"] == RESULT_KIND
    assert result["counts"]["agreement"] == result["case_count"]
    assert result["counts"]["reviewer_disagreement"] == 0
    assert result["human_review_required"] is False
    assert result["official_authority_verified"] is False
    assert result["release_approved"] is False
    assert all(outcome["issuer_authority_verified"] is False for outcome in result["outcomes"])


def test_reviewer_disagreement_remains_open():
    original = packet()
    one = fill(original["reviewer_a"], quote="present")
    two = fill(original["reviewer_b"], quote="absent")
    result = reconciled(one, two)
    assert result["counts"]["reviewer_disagreement"] == result["case_count"]
    assert result["human_review_required"]
    assert all(x["human_verification_required"] for x in result["outcomes"])


def test_independent_agreement_on_uncertainty_remains_open():
    original = packet()
    one = fill(original["reviewer_a"], quote="uncertain", meaning="uncertain")
    two = fill(original["reviewer_b"], quote="uncertain", meaning="uncertain")
    result = reconciled(one, two)
    assert result["counts"]["agreed_uncertainty"] == result["case_count"]
    assert result["human_review_required"]


def test_coordinator_source_pair_is_preserved_during_reconciliation():
    result = reconciled()
    assert result["source_fingerprints"]["original"] == source("first")["documents"][0]["sha256"]
    assert result["source_fingerprints"]["revised"] == source("first")["documents"][1]["sha256"]


@pytest.mark.parametrize("size", [0, -1, True, "ten", None, 201])
def test_invalid_sample_budget_fails_closed(size):
    with pytest.raises(StabilityInspectionError):
        make_inspection_packets(reports(), private_key=SECRET, max_cases=size)


@pytest.mark.parametrize("controls", [-1, 2, True, "two", None, 10])
def test_invalid_stable_control_budget_fails_closed(controls):
    with pytest.raises(StabilityInspectionError):
        make_inspection_packets(
            reports(), private_key=SECRET, max_cases=3, stable_controls=controls
        )


@pytest.mark.parametrize("secret", ["", b"", b"abc", b"0" * 31, b"0" * 33, 17, [], None])
def test_invalid_key_rejected_except_random_default(secret):
    if secret is None:
        assert make_inspection_packets(reports(), private_key=secret)["coordinator"]
    else:
        with pytest.raises(StabilityInspectionError):
            make_inspection_packets(reports(), private_key=secret)


def test_swapped_source_pdf_hash_does_not_produce_any_packet():
    altered = reports()
    altered[1]["documents"][0]["sha256"] = "9" * 64
    with pytest.raises(StabilityInspectionError):
        make_inspection_packets(altered, private_key=SECRET)


@pytest.mark.parametrize(
    "field,value",
    [
        ("completed", "yes"),
        ("completed", 1),
        ("authority_verified", True),
        ("reanalysis_claims_disclosed", True),
        ("reviewer_slot", "admin"),
        ("schema_version", 2),
        ("kind", "official-review-approval"),
    ],
)
def test_forged_reviewer_packet_cannot_claim_authority(field, value):
    output = packet()
    review = fill(output["reviewer_a"])
    review[field] = value
    with pytest.raises(StabilityInspectionError):
        validate_inspection_submission(output["reviewer_a"], review)


@pytest.mark.parametrize(
    "field,value",
    [
        ("quotation_check", "approved"),
        ("quotation_check", None),
        ("meaning_check", "officially_verified"),
        ("meaning_check", 1),
        ("note", None),
        ("note", "a" * 1201),
        ("source_visually_inspected", "yes"),
        ("source_visually_inspected", 1),
        ("case_id", "different-id"),
    ],
)
def test_invalid_reviewer_answer_cannot_be_accepted(field, value):
    output = packet()
    review = fill(output["reviewer_a"])
    review["answers"][0][field] = value
    with pytest.raises(StabilityInspectionError):
        validate_inspection_submission(output["reviewer_a"], review)


def test_source_packet_quotation_must_not_be_edited_to_get_an_acceptance():
    output = packet()
    review = fill(output["reviewer_a"])
    review["cases"][0]["source_references"][0]["quote"] = "tampered text"
    with pytest.raises(StabilityInspectionError):
        validate_inspection_submission(output["reviewer_a"], review)


def test_reviewer_cannot_add_approval_field_to_submission():
    output = packet()
    review = fill(output["reviewer_a"])
    review["official_approval"] = True
    with pytest.raises(StabilityInspectionError):
        validate_inspection_submission(output["reviewer_a"], review)


def test_reviewer_cannot_skip_earlier_case():
    output = packet()
    review = fill(output["reviewer_a"])
    review["answers"] = review["answers"][1:]
    with pytest.raises(StabilityInspectionError):
        validate_inspection_submission(output["reviewer_a"], review)


def test_reviewer_cannot_repeat_one_answer_instead_of_second():
    output = packet()
    if output["reviewer_a"]["case_count"] < 2:
        pytest.skip("Synthetic case contains only one source question")
    review = fill(output["reviewer_a"])
    review["answers"][1] = clone(review["answers"][0])
    with pytest.raises(StabilityInspectionError):
        validate_inspection_submission(output["reviewer_a"], review)


def test_a_reviewer_cannot_impersonate_the_other_assignment():
    output = packet()
    filled = fill(output["reviewer_b"])
    with pytest.raises(StabilityInspectionError):
        validate_inspection_submission(output["reviewer_a"], filled)


def test_incomplete_second_review_never_counts_as_human_consensus():
    output = packet()
    with pytest.raises(StabilityInspectionError):
        reconcile_inspections(
            output["coordinator"],
            output["reviewer_a"],
            fill(output["reviewer_a"]),
            output["reviewer_b"],
            output["reviewer_b"],
        )


def test_wrong_coordinator_source_map_rejected():
    output = packet()
    altered = clone(output["coordinator"])
    altered["packet_fingerprints"]["reviewer-a"] = "0" * 64
    with pytest.raises(StabilityInspectionError):
        reconcile_inspections(
            altered,
            output["reviewer_a"],
            fill(output["reviewer_a"]),
            output["reviewer_b"],
            fill(output["reviewer_b"]),
        )


def test_reconciliation_does_not_include_private_pdf_quotations():
    result = reconciled()
    encoded = json.dumps(result)
    for report in reports():
        for finding in report["findings"]:
            for side in ("original", "revised"):
                if finding[side]:
                    assert finding[side]["text"] not in encoded
    assert "original.pdf" not in encoded
    assert "revised.pdf" not in encoded


def test_reconciliation_never_generates_human_name_or_authentication_claim():
    result = reconciled()
    assert not any(
        key in result
        for key in (
            "reviewer_name",
            "verified_identity",
            "issuer_signature",
            "authenticated_source",
        )
    )
    assert result["limitations"]


def test_original_payload_not_mutated_by_validation():
    original = packet()
    snapshot = clone(original)
    review = fill(original["reviewer_a"])
    validate_inspection_submission(original["reviewer_a"], review)
    assert original == snapshot


def test_packet_case_count_is_exact_and_not_outside_budget():
    output = packet()
    for side in ("reviewer_a", "reviewer_b"):
        assert 1 <= output[side]["case_count"] <= 200
        assert len(output[side]["answers"]) == output[side]["case_count"]
        assert len(output[side]["cases"]) == output[side]["case_count"]


def test_consistent_packet_hmac_is_not_a_public_source_hash():
    output = packet()
    key = output["coordinator"]["source_cases"][0]
    first = output["reviewer_a"]["cases"][0]
    assert first["case_id"] not in {
        row["evidence_sha256"] for row in output["coordinator"]["source_cases"]
    }
    assert len(key["evidence_sha256"]) == 64
    assert first["case_id"].startswith("inspection-")
