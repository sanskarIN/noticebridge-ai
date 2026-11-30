"""Convert independently replayed third-review results into human work queues.

The coordinator receives only source-role/page and SHA-256 locators; private
source quotations and reviewer free-text notes never enter the shareable queue.
A third reviewer may find the printed quotation but that does not authenticate
its publisher, decide the legal significance of the notice, or approve release.

This module does not edit source PDFs, machine evidence, the human review log,
or any official notice. Every corrective action must be completed manually.
"""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from typing import Any

from .review_wire import canonical_digest
from .stability_inspection import StabilityInspectionError
from .stability_inspection_adjudication import (
    ADJUDICATION_RESULT,
    resolve_adjudication,
)

FOLLOWUP_KIND = "noticebridge-private-adjudication-followup"
FOLLOWUP_VERSION = 1
MAX_FOLLOWUP_CASES = 200
MAX_REFERENCES = 14
PRIORITY = ("source_correction", "additional_source_inspection", "publisher_verification_only")
FLAGS = (
    "quote_not_present_on_page",
    "different_requirement_scope",
    "quote_uncertain",
    "requirement_scope_uncertain",
    "publisher_authenticity_not_checked",
)


class FollowupError(ValueError):
    """A mismatch in human adjudication source chain, without private text."""


def check(value: Any, reason: str) -> None:
    if not value:
        raise FollowupError(reason)


def build_followup(
    index: object,
    first_round: object,
    blank_packet: object,
    completed_packet: object,
    saved_result: object,
) -> dict:
    """Recompute source decisions before emitting a bounded, quote-free queue."""
    try:
        result = resolve_adjudication(index, first_round, blank_packet, completed_packet)
    except (StabilityInspectionError, KeyError, TypeError, ValueError, RecursionError) as exc:
        raise FollowupError("The independent human source adjudication is invalid") from exc
    check(
        type(saved_result) is dict and saved_result == result,
        "Saved adjudication differs from independent source replay",
    )
    check(
        result["kind"] == ADJUDICATION_RESULT and result["case_count"] <= MAX_FOLLOWUP_CASES,
        "Unsupported adjudication result or case count",
    )
    check(
        type(blank_packet) is dict and type(completed_packet) is dict,
        "Blinded and completed source packets are required",
    )
    check(
        type(blank_packet["cases"]) is list and len(blank_packet["cases"]) == result["case_count"],
        "Blinded packet case count differs from the resolved result",
    )
    check(
        type(completed_packet["answers"]) is list
        and len(completed_packet["answers"]) == result["case_count"],
        "Third reviewer answer count differs from the resolved result",
    )
    packet_cases = {item["case_id"]: item for item in blank_packet["cases"]}
    responses = {item["case_id"]: item for item in completed_packet["answers"]}
    check(
        len(packet_cases) == len(responses) == result["case_count"],
        "Source cases or reviewer decisions contain repeated IDs",
    )

    counters: Counter[str] = Counter()
    total_refs = 0
    rows = []
    for source in result["outcomes"]:
        case_id = source["case_id"]
        case = packet_cases.get(case_id)
        answer = responses.get(case_id)
        check(
            case is not None and answer is not None,
            "Third-review source mapping contains an unknown case",
        )
        references = case["source_references"]
        check(
            type(references) is list and 0 < len(references) <= MAX_REFERENCES,
            "One human inspection exceeds the allowed source references",
        )
        locators = []
        seen: set[tuple] = set()
        for ref in references:
            key = (ref["role"], ref["page"], ref["quote_sha256"])
            if key in seen:
                continue
            seen.add(key)
            locators.append(
                {
                    "source_role": ref["role"],
                    "source_page": ref["page"],
                    "quote_sha256": ref["quote_sha256"],
                    "extraction": ref["extraction"],
                }
            )
        check(bool(locators), "Human review must contain source page locators")
        total_refs += len(locators)
        flags = []
        if answer["quotation_check"] == "absent":
            flags.append("quote_not_present_on_page")
        elif answer["quotation_check"] == "uncertain":
            flags.append("quote_uncertain")
        if answer["meaning_check"] == "different_requirement":
            flags.append("different_requirement_scope")
        elif answer["meaning_check"] == "uncertain":
            flags.append("requirement_scope_uncertain")
        flags.append("publisher_authenticity_not_checked")
        if source["outcome"] == "adjudicated_source_issue":
            group = "source_correction"
            check(
                answer["quotation_check"] == "absent"
                or answer["meaning_check"] == "different_requirement",
                "A source defect must have a recorded human defect rationale",
            )
        elif source["outcome"] == "adjudicator_uncertain":
            group = "additional_source_inspection"
            check(
                "uncertain" in (answer["quotation_check"], answer["meaning_check"]),
                "An unresolved human judgment requires an explicit uncertainty",
            )
        else:
            group = "publisher_verification_only"
            check(
                answer["quotation_check"] == "present"
                and answer["meaning_check"] == "same_requirement",
                "Human source match is inconsistent with the recorded answer",
            )
        check(
            tuple(sorted(set(flags))) == tuple(sorted(flags)),
            "Human follow-up flags must not repeat",
        )
        counters[group] += 1
        rows.append(
            {
                "case_id": case_id,
                "evidence_sha256": source["evidence_sha256"],
                "group": group,
                "reason_flags": flags,
                "source_locators": locators,
                "recorded_human_outcome": source["outcome"],
                "requires_manual_action": True,
                "issuer_authenticity_verified": False,
                "ready_for_release": False,
            }
        )
    # Risk-first ordering, but preserve the original adjudication order within
    # each work group so users can reproduce a stable, nonrandom queue.
    order = {row["case_id"]: index for index, row in enumerate(rows)}
    rows.sort(key=lambda row: (PRIORITY.index(row["group"]), order[row["case_id"]]))
    counts = {name: counters[name] for name in PRIORITY}
    check(
        sum(counts.values()) == result["case_count"],
        "Human follow-up groups did not cover all inspected cases",
    )
    output = {
        "kind": FOLLOWUP_KIND,
        "schema_version": FOLLOWUP_VERSION,
        "source_fingerprints": deepcopy(result["source_fingerprints"]),
        "analysis_series_sha256": result["analysis_series_sha256"],
        "first_round_sha256": result["first_round_sha256"],
        "third_round_sha256": canonical_digest(result),
        "case_count": result["case_count"],
        "source_locator_count": total_refs,
        "counts": counts,
        "cases": rows,
        "human_followup_required": True,
        "official_authority_verified": False,
        "release_approved": False,
        "limitations": [
            "Source text is omitted; inspect the pinned PDFs to determine the correct passage.",
            "A reviewer source match does not verify an issuing organization or legal meaning.",
            "No remediation or release approval is performed automatically.",
        ],
    }
    return output


def safe_followup_summary(queue: object) -> dict:
    """Quote-free operational counts, independently bounded and non-authoritative."""
    check(
        type(queue) is dict
        and queue.get("kind") == FOLLOWUP_KIND
        and queue.get("schema_version") == FOLLOWUP_VERSION
        and queue.get("official_authority_verified") is False
        and queue.get("release_approved") is False,
        "Unsupported source follow-up summary",
    )
    counts = queue.get("counts")
    check(
        type(counts) is dict
        and counts.keys() == set(PRIORITY)
        and all(type(n) is int and 0 <= n <= MAX_FOLLOWUP_CASES for n in counts.values()),
        "Human follow-up counts are invalid",
    )
    check(
        type(queue.get("case_count")) is int and sum(counts.values()) == queue["case_count"],
        "Human follow-up case count is inconsistent",
    )
    return {
        "kind": FOLLOWUP_KIND,
        "case_count": queue["case_count"],
        "counts": deepcopy(counts),
        "human_followup_required": True,
        "official_authority_verified": False,
        "release_approved": False,
    }


def verify_saved_followup(
    index: object,
    first_round: object,
    blank_packet: object,
    completed_packet: object,
    saved_result: object,
    saved_followup: object,
) -> dict:
    """Replay *all six* private files to detect case, risk and output tampering.

    A saved follow-up is untrusted. It cannot self-assert that its own counts,
    timestamps or digest represent a reproducible human evaluation. Recompute
    every source locator and flag from the five original adjudication records.
    Canonical bytes (not permissive Python object equality) also reject fields
    changed from `False` to `0`, `True` to `1`, or an integer to a float.
    """
    try:
        from .review_wire import canonical_bytes

        expected = build_followup(index, first_round, blank_packet, completed_packet, saved_result)
        check(
            type(saved_followup) is dict,
            "Saved follow-up must be a structured source-linked document",
        )
        check(
            canonical_bytes(saved_followup) == canonical_bytes(expected),
            "Saved human follow-up differs from independent adjudication replay",
        )
    except (ValueError, TypeError, OverflowError, RecursionError) as exc:
        if isinstance(exc, FollowupError):
            raise
        raise FollowupError("Saved human follow-up has invalid JSON value types") from exc
    return safe_followup_summary(expected)
