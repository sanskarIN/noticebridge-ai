"""Reproducible, coordinator-private traceability of PDF findings to human review.

Every case is joined through its source-derived neutral case ID, never by
position alone. A missing round, incomplete human form, disagreement, OCR-only
excerpt or unverified source prevents claims of final accuracy or authority.
The index contains machine labels and must never be given to blinded human
reviewers. The quote-free public summary omits source words and reviewer notes.

This module performs no document parsing or network requests: authoritative
PDF bytes must first be verified through the existing corpus/replay mechanisms.
It does not authenticate pseudonymous participants or issuers.
"""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from typing import Any

from .review_packets import validate_coordinator_key, validate_packet, validate_submission
from .review_reconcile import reconcile, validate_adjudication
from .review_rounds import verify_rounds
from .review_wire import ReviewWireError, canonical_digest

TRACE_KIND = "noticebridge-private-human-machine-traceability"
TRACE_VERSION = 1
ALLOWED_OUTCOMES = frozenset(
    {
        "unreviewed",
        "recorded_consensus",
        "consensus_uncertain",
        "reviewer_disagreement",
        "adjudicated_uncertain",
        "recorded_adjudication",
    }
)
MACHINE_POSITIVE = frozenset({"confirmed_change", "possible_change", "contradiction"})
HUMAN_POSITIVE = frozenset({"material_change"})


class TraceabilityError(ValueError):
    """A review source or derived artifact is invalid. Never includes private quotes."""


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise TraceabilityError(message)


def _validated_root(packet: dict, coordinator: dict | None) -> dict:
    try:
        root = validate_packet(packet)
        if coordinator is not None:
            validate_coordinator_key(coordinator, root)
        return root
    except ReviewWireError as exc:
        raise TraceabilityError("Source review packet or coordinator mapping is invalid") from exc


def _source_refs(case: dict) -> list[dict[str, Any]]:
    """Capture references without embedding the actual private PDF quotation."""
    return [
        {
            "role": ref["role"],
            "page": ref["page"],
            "quote_sha256": ref["quote_sha256"],
            "extraction": ref["extraction"],
            "bbox": deepcopy(ref["bbox"]),
        }
        for ref in case["source_references"]
    ]


def _reviewer_pair(a: dict, b: dict, packet: dict, names: list[str]) -> None:
    try:
        validate_submission(a, packet, complete=True)
        validate_submission(b, packet, complete=True)
    except ReviewWireError as exc:
        raise TraceabilityError("A linked pair has an invalid or unfinished human review") from exc
    actual = [a["reviewer_pseudonym"].casefold(), b["reviewer_pseudonym"].casefold()]
    expected = [name.casefold() for name in names]
    _check(
        len(set(actual)) == 2 and sorted(actual) == sorted(expected),
        "Human review submissions are not from the assigned distinct pseudonyms",
    )


def _risk(
    machine: dict | None, resolution: str, relation: str | None, refs: list[dict]
) -> list[str]:
    """Conservative review-priority tags, never an official recommendation."""
    signals = []
    if resolution == "unreviewed":
        signals.append("awaiting_two_human_reviews")
    elif resolution in ("reviewer_disagreement", "consensus_uncertain", "adjudicated_uncertain"):
        signals.append("unresolved_human_assessment")
    if len({source["role"] for source in refs}) < 2:
        signals.append("single_role_source_evidence")
    if any(source["extraction"] == "ocr" for source in refs):
        signals.append("ocr_transcription_must_be_checked")
    if machine is not None:
        status = machine["machine_status"]
        if status == "confirmed_change" and relation != "material_change":
            signals.append("machine_confirmation_without_resolved_human_change")
        if status in MACHINE_POSITIVE and relation in ("same_requirement", "unrelated_passages"):
            signals.append("machine_positive_conflicts_with_human_review")
        if status == "missing_information" and relation == "material_change":
            signals.append("human_change_not_identified_by_machine")
        if machine["machine_match_method"] == "semantic_proposal":
            signals.append("unverified_local_model_suggestion")
    return signals


def build_traceability(
    root_packet: dict,
    plan: dict,
    round_packets: list[dict],
    submissions: list[tuple[dict, dict] | None],
    *,
    coordinator_key: dict | None = None,
    adjudications: dict[str, dict] | None = None,
) -> dict[str, Any]:
    """Join frozen source cases, assignment and paired human outcomes exactly.

    Incomplete rounds are represented as `unreviewed`, never silently omitted.
    An optional adjudicator decision is accepted only through the existing
    complete adjudication validator, not a hand-made final label.
    """
    root = _validated_root(root_packet, coordinator_key)
    try:
        verified = verify_rounds(plan, root, round_packets)
    except (ReviewWireError, ValueError, KeyError, TypeError) as exc:
        raise TraceabilityError("Blinded review routing does not replay from the source") from exc
    _check(
        type(submissions) is list and len(submissions) == len(round_packets),
        "One complete or explicitly missing review pair is required per round",
    )
    decisions = adjudications if adjudications is not None else {}
    _check(
        type(decisions) is dict
        and len(decisions) <= len(round_packets)
        and all(type(key) is str and type(value) is dict for key, value in decisions.items()),
        "Invalid adjudication round mapping",
    )
    known_rounds = {item["round_id"] for item in verified["rounds"]}
    _check(set(decisions).issubset(known_rounds), "Adjudication refers to an unknown round")
    machine = (
        {row["case_id"]: row for row in coordinator_key["mapping"]}
        if coordinator_key is not None
        else {}
    )
    citations = {row["case_id"]: _source_refs(row) for row in root["cases"]}
    source_cases = {row["case_id"]: row for row in root["cases"]}
    assembled: dict[str, dict] = {}
    round_summaries = []
    outcome_counts: Counter[str] = Counter()
    risk_counts: Counter[str] = Counter()
    pair_count = 0
    third_count = 0

    for assignment, packet, pair in zip(
        verified["rounds"], round_packets, submissions, strict=True
    ):
        round_id = assignment["round_id"]
        adjudication = decisions.get(round_id)
        if pair is None:
            _check(adjudication is None, "An unreviewed round cannot have an adjudication")
            inspected = None
            mapped: dict[str, dict] = {}
        else:
            _check(
                type(pair) is tuple and len(pair) == 2,
                "A completed review round requires two independently completed forms",
            )
            first, second = pair
            _reviewer_pair(first, second, packet, assignment["assigned_reviewer_pseudonyms"])
            try:
                if adjudication is not None:
                    validate_adjudication(adjudication, packet, first, second)
                inspected = reconcile(packet, first, second, adjudication=adjudication)
            except (ReviewWireError, ValueError, TypeError, KeyError) as exc:
                raise TraceabilityError(
                    "Human review or adjudication cannot be reconciled"
                ) from exc
            mapped = {row["case_id"]: row for row in inspected["cases"]}
            _check(
                len(mapped) == assignment["case_count"],
                "Human reconciliation covers an unexpected number of cases",
            )
            pair_count += 1
            third_count += adjudication is not None

        risk_round = 0
        for case_id in assignment["case_ids"]:
            _check(
                case_id not in assembled and case_id in source_cases,
                "A source case is missing or duplicated in traceability",
            )
            raw = mapped.get(case_id)
            resolution = raw["resolution"] if raw else "unreviewed"
            _check(resolution in ALLOWED_OUTCOMES, "Unrecognized human review resolution")
            relation = raw["agreed_relation"] if raw else None
            kind = raw["agreed_change_kind"] if raw else None
            refs = citations[case_id]
            labels = machine.get(case_id)
            risk = _risk(labels, resolution, relation, refs)
            for label in risk:
                risk_counts[label] += 1
            risk_round += bool(risk)
            assembled[case_id] = {
                "case_id": case_id,
                "round_id": round_id,
                "coordinator_finding_id": labels["finding_id"] if labels else None,
                "machine_status": labels["machine_status"] if labels else None,
                "machine_category": labels["machine_category"] if labels else None,
                "machine_match_method": labels["machine_match_method"] if labels else None,
                "human_resolution": resolution,
                "resolved_relation": relation,
                "resolved_change_kind": kind,
                "human_review_pair_recorded": pair is not None,
                "independent_adjudication_recorded": adjudication is not None,
                "source_references": deepcopy(refs),
                "review_priority_signals": risk,
                "source_authority_verified": False,
                "human_identity_authenticated": False,
            }
            outcome_counts[resolution] += 1
        round_summaries.append(
            {
                "round_id": round_id,
                "case_count": assignment["case_count"],
                "human_pair_recorded": pair is not None,
                "adjudication_recorded": adjudication is not None,
                "needs_manual_review_count": risk_round,
                "reconciliation_sha256": canonical_digest(inspected) if inspected else None,
                "source_packet_sha256": canonical_digest(packet),
            }
        )

    _check(
        len(assembled) == len(root["cases"]),
        "Every source case must have one and only one traceability row",
    )
    rows = [assembled[item["case_id"]] for item in root["cases"]]
    return {
        "kind": TRACE_KIND,
        "schema_version": TRACE_VERSION,
        "root_packet_sha256": canonical_digest(root),
        "review_plan_sha256": canonical_digest(verified),
        "coordinator_key_sha256": canonical_digest(coordinator_key)
        if coordinator_key is not None
        else None,
        "source_fingerprints": deepcopy(root["source_fingerprints"]),
        "source_case_count": len(root["cases"]),
        "round_count": len(round_packets),
        "completed_review_pair_count": pair_count,
        "completed_adjudication_count": third_count,
        "human_resolution_counts": dict(sorted(outcome_counts.items())),
        "review_priority_counts": dict(sorted(risk_counts.items())),
        "rounds": round_summaries,
        "cases": rows,
        "private_coordinator_only": coordinator_key is not None,
        "source_authority_verified": False,
        "human_identity_authenticated": False,
        "real_world_accuracy_proven": False,
        "release_approved": False,
        "limitations": [
            "Recorded human labels are not proof of publisher authenticity or current policy.",
            "The quoted source PDFs and participant identities require independent validation.",
            "Unfinished review rounds and unresolved cases are not counted as confirmed changes.",
        ],
    }


def traceability_summary(result: dict) -> dict[str, Any]:
    """Quote-free public summary; no reviewer pseudonyms, notes or model verdict rows."""
    _check(
        type(result) is dict and result.get("kind") == TRACE_KIND,
        "Traceability index has an unsupported format",
    )
    _check(
        result.get("release_approved") is False
        and result.get("source_authority_verified") is False
        and result.get("real_world_accuracy_proven") is False,
        "Traceability export asserts unsupported authority",
    )
    _check(
        type(result.get("source_case_count")) is int
        and type(result.get("cases")) is list
        and len(result["cases"]) == result["source_case_count"],
        "Traceability source case ledger is inconsistent",
    )
    return {
        "format": "noticebridge-human-machine-traceability-summary",
        "source_fingerprints": deepcopy(result["source_fingerprints"]),
        "root_packet_sha256": result["root_packet_sha256"],
        "review_plan_sha256": result["review_plan_sha256"],
        "case_count": result["source_case_count"],
        "round_count": result["round_count"],
        "review_pairs_recorded": result["completed_review_pair_count"],
        "adjudications_recorded": result["completed_adjudication_count"],
        "resolution_counts": deepcopy(result["human_resolution_counts"]),
        "priority_counts": deepcopy(result["review_priority_counts"]),
        "all_cases_have_two_reviews": result["source_case_count"] > 0
        and all(row["human_review_pair_recorded"] is True for row in result["cases"]),
        "source_authority_verified": False,
        "reviewer_identity_authenticated": False,
        "real_world_accuracy_proven": False,
        "release_approved": False,
    }


def verify_traceability(
    result: object,
    root_packet: dict,
    plan: dict,
    round_packets: list[dict],
    submissions: list[tuple[dict, dict] | None],
    *,
    coordinator_key: dict | None = None,
    adjudications: dict[str, dict] | None = None,
) -> dict:
    """Rebuild every row from frozen source submissions and compare exact shape."""
    _check(type(result) is dict, "Traceability result must be a private JSON object")
    expected = build_traceability(
        root_packet,
        plan,
        round_packets,
        submissions,
        coordinator_key=coordinator_key,
        adjudications=adjudications,
    )
    _check(result == expected, "Traceability index differs from frozen source review records")
    return expected
