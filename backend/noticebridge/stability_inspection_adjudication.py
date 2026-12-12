"""Blinded third inspection for unresolved two-reviewer source disagreement.

The adjudicator never receives the first reviewers' answers, a machine
classification or the coordinator's risk-ranked evidence identity.  Only
cases that are unresolved in a separately validated two-review reconciliation
are exported. An adjudicator's answer is a recorded human judgment, not a
cryptographic signature, notice authority certificate or release approval.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from .review_wire import canonical_digest
from .stability_inspection import (
    KIND,
    MAX_CASES,
    RESULT_KIND,
    StabilityInspectionError,
    reconcile_inspections,
    validate_inspection_submission,
)

ADJUDICATION_KIND = "noticebridge-private-stability-adjudication"
ADJUDICATION_RESULT = "noticebridge-private-stability-adjudication-result"
SCHEMA_VERSION = 1
UNRESOLVED = ("agreed_uncertainty", "reviewer_disagreement")


def require(ok: Any, reason: str) -> None:
    if not ok:
        raise StabilityInspectionError(reason)


def mapping(value: object, required: set[str], label: str) -> dict:
    require(
        type(value) is dict and value.keys() == required, f"{label} has unsupported protocol fields"
    )
    return value


def prepare_adjudication(
    coordinator: object,
    packet_a: object,
    completed_a: object,
    packet_b: object,
    completed_b: object,
) -> dict:
    """Build a new source-only third-review packet for unresolved human cases."""
    original = reconcile_inspections(coordinator, packet_a, completed_a, packet_b, completed_b)
    require(original["kind"] == RESULT_KIND, "Unsupported first-round reconciliation")
    unresolved = [row for row in original["outcomes"] if row["outcome"] in UNRESOLVED]
    require(
        0 < len(unresolved) <= MAX_CASES, "No bounded unresolved inspection cases need adjudication"
    )
    case_by_id = {row["case_id"]: row for row in packet_a["cases"]}
    require(
        len(case_by_id) == len(packet_a["cases"]),
        "First-round review packet has duplicate case IDs",
    )
    choices = []
    for row in unresolved:
        source = case_by_id.get(row["case_id"])
        require(source is not None, "Unresolved case does not match original source packet")
        choices.append(deepcopy(source))
    packet = {
        "kind": KIND,
        "schema_version": SCHEMA_VERSION,
        "source_fingerprints": deepcopy(packet_a["source_fingerprints"]),
        "page_counts": deepcopy(packet_a["page_counts"]),
        "case_count": len(choices),
        "cases": choices,
        "authority_verified": False,
        "reanalysis_claims_disclosed": False,
        "reviewer_slot": "adjudicator",
        "answers": [
            {
                "case_id": case["case_id"],
                "quotation_check": "unanswered",
                "meaning_check": "unanswered",
                "note": "",
                "source_visually_inspected": False,
            }
            for case in choices
        ],
        "completed": False,
    }
    selected = [
        dict(
            case_id=row["case_id"],
            evidence_sha256=row["evidence_sha256"],
            first_round_outcome=row["outcome"],
        )
        for row in unresolved
    ]
    index = {
        "kind": ADJUDICATION_KIND,
        "schema_version": SCHEMA_VERSION,
        "source_fingerprints": deepcopy(original["source_fingerprints"]),
        "analysis_series_sha256": original["analysis_series_sha256"],
        "first_round_sha256": canonical_digest(original),
        "case_count": len(selected),
        "cases": selected,
        "case_map_sha256": canonical_digest(selected),
        "blinded_packet_sha256": canonical_digest(packet),
        "authority_verified": False,
        "release_approved": False,
    }
    return {"coordinator": index, "adjudicator": packet}


def resolve_adjudication(
    index: object,
    original_reconciliation: object,
    original_packet: object,
    completed_packet: object,
) -> dict:
    """Record third-round judgments with exact source and protocol binding."""
    key = mapping(
        index,
        {
            "kind",
            "schema_version",
            "source_fingerprints",
            "analysis_series_sha256",
            "first_round_sha256",
            "case_count",
            "cases",
            "case_map_sha256",
            "blinded_packet_sha256",
            "authority_verified",
            "release_approved",
        },
        "Adjudication coordinator",
    )
    require(
        key["kind"] == ADJUDICATION_KIND and key["schema_version"] == SCHEMA_VERSION,
        "Unsupported source adjudication protocol",
    )
    require(
        key["authority_verified"] is False and key["release_approved"] is False,
        "Adjudication index cannot grant source authority or release approval",
    )
    first = mapping(
        original_reconciliation,
        {
            "kind",
            "schema_version",
            "source_fingerprints",
            "analysis_series_sha256",
            "case_count",
            "counts",
            "outcomes",
            "human_review_required",
            "official_authority_verified",
            "release_approved",
            "limitations",
        },
        "First-round result",
    )
    require(
        first["kind"] == RESULT_KIND and first["schema_version"] == SCHEMA_VERSION,
        "First-round reconciliation must be a supported inspection result",
    )
    require(
        first["official_authority_verified"] is False and first["release_approved"] is False,
        "First round cannot authenticate source issuers or approve release",
    )
    require(
        canonical_digest(first) == key["first_round_sha256"],
        "Earlier reconciliation differs from the adjudication queue origin",
    )
    require(
        first["source_fingerprints"] == key["source_fingerprints"]
        and first["analysis_series_sha256"] == key["analysis_series_sha256"],
        "Adjudication refers to a different PDF pair or analysis series",
    )
    require(
        type(key["cases"]) is list
        and 0 < len(key["cases"]) <= MAX_CASES
        and type(key["case_count"]) is int
        and key["case_count"] == len(key["cases"]),
        "Adjudication selection exceeds case budget",
    )
    require(
        canonical_digest(key["cases"]) == key["case_map_sha256"],
        "Adjudication case mapping was altered",
    )
    source_outcomes = {row["case_id"]: row for row in first["outcomes"]}
    require(
        len(source_outcomes) == len(first["outcomes"]),
        "First-round reconciliation contains duplicate cases",
    )
    for case in key["cases"]:
        need = mapping(
            case, {"case_id", "evidence_sha256", "first_round_outcome"}, "Adjudication source case"
        )
        previous = source_outcomes.get(need["case_id"])
        require(
            previous is not None
            and previous["outcome"] in UNRESOLVED
            and need["evidence_sha256"] == previous["evidence_sha256"]
            and need["first_round_outcome"] == previous["outcome"],
            "Adjudication case was not an unresolved first-round outcome",
        )
    require(
        len({row["case_id"] for row in key["cases"]}) == len(key["cases"]),
        "Adjudication source cases were duplicated",
    )
    require(
        canonical_digest(original_packet) == key["blinded_packet_sha256"],
        "Blinded adjudication packet does not match coordinator mapping",
    )
    reviewer = validate_inspection_submission(original_packet, completed_packet)
    require(
        reviewer["reviewer_slot"] == "adjudicator" and reviewer["completed"],
        "Only a completed independent adjudicator form is accepted",
    )
    require(
        reviewer["case_count"] == len(key["cases"])
        and set(reviewer["decisions"]) == {item["case_id"] for item in key["cases"]},
        "Adjudicator answers do not match the unresolved case selection",
    )
    outcomes = []
    counts = {
        "adjudicated_source_match": 0,
        "adjudicated_source_issue": 0,
        "adjudicator_uncertain": 0,
    }
    for case in key["cases"]:
        answer = reviewer["decisions"][case["case_id"]]
        quote = answer["quotation_check"]
        meaning = answer["meaning_check"]
        if "uncertain" in (quote, meaning):
            outcome = "adjudicator_uncertain"
        elif quote == "absent" or meaning == "different_requirement":
            outcome = "adjudicated_source_issue"
        else:
            outcome = "adjudicated_source_match"
        counts[outcome] += 1
        outcomes.append(
            {
                "case_id": case["case_id"],
                "evidence_sha256": case["evidence_sha256"],
                "outcome": outcome,
                "needs_source_correction": outcome == "adjudicated_source_issue",
                "needs_further_human_review": outcome != "adjudicated_source_match",
                "source_authority_verified": False,
            }
        )
    return {
        "kind": ADJUDICATION_RESULT,
        "schema_version": SCHEMA_VERSION,
        "source_fingerprints": deepcopy(key["source_fingerprints"]),
        "analysis_series_sha256": key["analysis_series_sha256"],
        "first_round_sha256": key["first_round_sha256"],
        "case_count": key["case_count"],
        "counts": counts,
        "outcomes": outcomes,
        "human_review_required": any(x["needs_further_human_review"] for x in outcomes),
        "official_authority_verified": False,
        "release_approved": False,
        "limitations": [
            "A third reviewer judgment is not publisher authentication.",
            "An absent or mismatched quote requires source correction, not automatic approval.",
            "The reviewer identity and independence are not cryptographically attested.",
        ],
    }
