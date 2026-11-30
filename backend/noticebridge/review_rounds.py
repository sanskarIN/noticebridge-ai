"""Balanced, blinded human-review rounds and source-bound reconciliation.

Independent reviews are paired within the same derived packet so each pair
can be reconciled using the existing verified review contract. Assignment is
based solely on blinded source structure and pseudonym workloads; it NEVER
uses machine classifications, AI suggestions, or reviewer outcomes.

A reviewer pseudonym is not an authenticated human. Assignment does not prove
reviewers completed the task or were independent. Every batch still requires
two human-submitted, independently attested review forms before reconciliation.
"""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from itertools import combinations
from typing import Any

from .review_packets import (
    validate_coordinator_key,
    validate_packet,
    validate_submission,
)
from .review_reconcile import reconcile
from .review_wire import (
    ReviewWireError,
    canonical_digest,
    reviewer_id_field,
)

ROUND_KIND = "noticebridge-private-blinded-review-rounds"
ROUND_AUDIT_KIND = "noticebridge-private-review-round-assessment"
MAX_REVIEWERS = 32
MAX_BATCHES = 4000
MAX_BATCH_SIZE = 400
MAX_CASES = 4000
MIN_REVIEWERS = 2
REVIEWERS_PER_BATCH = 2


class ReviewRoundsError(ValueError):
    """Invalid reviewer routing, without source quotations in its message."""


def _check(ok: bool, message: str) -> None:
    if not ok:
        raise ReviewRoundsError(message)


def _packet(packet: object) -> dict:
    try:
        return validate_packet(packet)
    except ReviewWireError as exc:
        raise ReviewRoundsError("The blinded source packet is invalid") from exc


def _reviewers(values: object) -> list[str]:
    _check(
        type(values) is list and MIN_REVIEWERS <= len(values) <= MAX_REVIEWERS,
        "Supply 2–32 reviewer pseudonyms",
    )
    for value in values:
        try:
            reviewer_id_field(value)
        except ReviewWireError as exc:
            raise ReviewRoundsError("Invalid reviewer pseudonym in assignment") from exc
    _check(
        len({value.casefold() for value in values}) == len(values),
        "Reviewer pseudonyms must be distinct, ignoring case",
    )
    return list(values)


def _difficulty(case: dict) -> tuple[int, int, int]:
    refs = case["source_references"]
    return (
        sum(ref["extraction"] == "ocr" for ref in refs),
        len({ref["role"] for ref in refs}) == 1,
        len(refs),
    )


def _batch_key(root: str, index: int) -> str:
    """Derived label is deterministic, bounded, and engine-status-free."""
    suffix = f"r{index + 1:04}"
    return root[: max(1, 64 - len(suffix) - 1)] + "-" + suffix


def _subset_packet(root: dict, cases: list[dict], index: int) -> dict:
    """A complete reviewable packet containing ONLY the current blinded batch."""
    original_count = len(root["cases"])
    excluded = root["excluded_findings"] + original_count - len(cases)
    _check(excluded <= 20000, "Review source exclusions exceed the packet budget")
    out = deepcopy(root)
    out["cases"] = deepcopy(cases)
    out["batch_key"] = _batch_key(root["batch_key"], index)
    out["excluded_findings"] = excluded
    # The existing three limitations remain valid. The batch purpose is
    # expressed in the derived batch key; don't change source evidence text.
    return _packet(out)


def _stable_order(root: dict, *, seed: str) -> list[dict]:
    """Source-structure difficulty plus deterministic rotation reduce skew."""
    packet_sha = canonical_digest(root)
    return sorted(
        root["cases"],
        key=lambda case: (
            -_difficulty(case)[0],
            -_difficulty(case)[1],
            -_difficulty(case)[2],
            canonical_digest([seed, packet_sha, case["case_id"]]),
        ),
    )


def _pair_choice(
    candidates: list[str],
    *,
    loads: Counter,
    ocr_loads: Counter,
    single_loads: Counter,
    number: int,
    seed: str,
) -> tuple[str, str]:
    """Balance total load before difficult-source load; stable seed breaks ties."""
    return min(
        combinations(candidates, 2),
        key=lambda pair: (
            max(loads[pair[0]], loads[pair[1]]),
            loads[pair[0]] + loads[pair[1]],
            max(ocr_loads[pair[0]], ocr_loads[pair[1]]),
            ocr_loads[pair[0]] + ocr_loads[pair[1]],
            single_loads[pair[0]] + single_loads[pair[1]],
            canonical_digest([seed, number, pair[0], pair[1]]),
        ),
    )


def make_rounds(
    packet: dict, reviewers: list[str], *, max_cases: int = 20, seed: str = "review-round-1"
) -> tuple[dict[str, Any], list[dict]]:
    """Partition all blinded cases exactly once into paired reviewer rounds."""
    root = _packet(packet)
    people = _reviewers(reviewers)
    _check(
        type(max_cases) is int and 1 <= max_cases <= MAX_BATCH_SIZE,
        "Review batch size must be between 1 and 400",
    )
    _check(
        type(seed) is str
        and 1 <= len(seed) <= 64
        and seed.isascii()
        and all(char.isalnum() or char in "_-" for char in seed),
        "Invalid reproducible review assignment seed",
    )
    shuffled = _stable_order(root, seed=seed)
    batches = [shuffled[i : i + max_cases] for i in range(0, len(shuffled), max_cases)]
    _check(len(batches) <= MAX_BATCHES, "Review assignment exceeds batch count budget")
    loads: Counter[str] = Counter()
    ocr_loads: Counter[str] = Counter()
    single_loads: Counter[str] = Counter()
    results = []
    derived = []
    for index, batch in enumerate(batches):
        round_packet = _subset_packet(root, batch, index)
        pair = _pair_choice(
            people,
            loads=loads,
            ocr_loads=ocr_loads,
            single_loads=single_loads,
            number=index,
            seed=seed,
        )
        weight = len(batch)
        ocr = sum(_difficulty(case)[0] for case in batch)
        one_role = sum(_difficulty(case)[1] for case in batch)
        for reviewer in pair:
            loads[reviewer] += weight
            ocr_loads[reviewer] += ocr
            single_loads[reviewer] += one_role
        derived.append(round_packet)
        results.append(
            {
                "round_id": f"round-{index + 1:04}",
                "derived_packet_sha256": canonical_digest(round_packet),
                "assigned_reviewer_pseudonyms": list(pair),
                "case_ids": [case["case_id"] for case in round_packet["cases"]],
                "case_count": weight,
                "ocr_reference_count": ocr,
                "single_role_case_count": one_role,
                "packet_source_fingerprints": deepcopy(root["source_fingerprints"]),
                "reviewer_identity_authenticated": False,
                "reviewer_independence_verified": False,
            }
        )
    plan = {
        "kind": ROUND_KIND,
        "schema_version": 1,
        "root_packet_sha256": canonical_digest(root),
        "source_fingerprints": deepcopy(root["source_fingerprints"]),
        "seed": seed,
        "max_cases_per_round": max_cases,
        "reviewer_pseudonyms": people,
        "reviewer_count": len(people),
        "reviews_required_per_case": REVIEWERS_PER_BATCH,
        "original_case_count": len(root["cases"]),
        "rounds": results,
        "workload_case_counts": dict(sorted(loads.items())),
        "workload_ocr_counts": dict(sorted(ocr_loads.items())),
        "machine_predictions_used_for_assignment": False,
        "reviewer_identity_authenticated": False,
        "source_authority_verified": False,
        "release_approved": False,
        "limitations": [
            "Assignments use unverified reviewer pseudonyms, not authenticated identities.",
            "Blind packets omit model labels but do not prove human independence.",
            "Each round needs distinct completed reviews of the same source-bound packet.",
        ],
    }
    return plan, derived


def verify_rounds(plan: object, root_packet: dict, round_packets: list[dict]) -> dict[str, Any]:
    """Reproduce assignment from the root packet, fail on any changed source."""
    _check(
        type(plan) is dict and type(round_packets) is list, "Review assignment inputs are invalid"
    )
    _check(
        plan.get("kind") == ROUND_KIND
        and plan.get("schema_version") == 1
        and type(plan.get("schema_version")) is int,
        "Unsupported review assignment protocol",
    )
    _check(
        type(plan.get("reviewer_pseudonyms")) is list
        and type(plan.get("max_cases_per_round")) is int
        and type(plan.get("seed")) is str,
        "Review assignment settings are invalid",
    )
    expected, source_packets = make_rounds(
        root_packet,
        plan["reviewer_pseudonyms"],
        max_cases=plan["max_cases_per_round"],
        seed=plan["seed"],
    )
    _check(plan == expected, "Review assignment differs from deterministic source routing")
    _check(
        len(round_packets) == len(source_packets),
        "Review assignment has missing or extra blinded batch packets",
    )
    for actual, frozen in zip(round_packets, source_packets, strict=True):
        _check(
            _packet(actual) == frozen,
            "Derived review packet does not match the source routing plan",
        )
    return expected


def derived_coordinator_key(
    root_key: dict, root_packet: dict, round_packet: dict
) -> dict[str, Any]:
    """Rebind coordinator-only machine labels to a derived blinded round.

    NEVER give this key to the independent reviewers. They receive only the
    blinded packet. This enables scoring against frozen model predictions
    only after both human submissions have been independently collected.
    """
    root = _packet(root_packet)
    target = _packet(round_packet)
    try:
        validate_coordinator_key(root_key, root)
    except ReviewWireError as exc:
        raise ReviewRoundsError("Original private coordinator key is invalid") from exc
    _check(
        target["source_fingerprints"] == root["source_fingerprints"],
        "Derived coordinator key source pair changed",
    )
    mapping = {item["case_id"]: item for item in root_key["mapping"]}
    _check(
        all(case["case_id"] in mapping for case in target["cases"]),
        "Derived round contains a case outside the root coordinator key",
    )
    return {
        "schema_version": 1,
        "kind": "noticebridge-review-coordinator-key",
        "source_fingerprints": deepcopy(target["source_fingerprints"]),
        "authority_verified": False,
        "packet_sha256": canonical_digest(target),
        "mapping": [deepcopy(mapping[case["case_id"]]) for case in target["cases"]],
        "batch_key": target["batch_key"],
        "scope": target["scope"],
        "private_coordinator_key": True,
    }


def assess_round_submissions(
    plan: dict,
    root_packet: dict,
    rounds: list[dict],
    review_pairs: list[tuple[dict, dict] | None],
    *,
    original_key: dict | None = None,
) -> dict[str, Any]:
    """Quote-free assessment of complete two-review rounds.

    Missing rounds remain explicit and block the completeness gate. No
    automated release decision, official source authentication, or human
    identity assertion can result from a high agreement score.
    """
    verify_rounds(plan, root_packet, rounds)
    _check(
        type(review_pairs) is list and len(review_pairs) == len(rounds),
        "One optional review pair is required for every assigned round",
    )
    if original_key is not None:
        try:
            validate_coordinator_key(original_key, root_packet)
        except ReviewWireError as exc:
            raise ReviewRoundsError(
                "Original private coordinator key does not match the packet"
            ) from exc
    records = []
    counts: Counter[str] = Counter()
    labels = 0
    completed_cases = 0
    fully_reviewed = 0
    for index, (assignment, packet, pair) in enumerate(
        zip(
            plan["rounds"],
            rounds,
            review_pairs,
            strict=True,
        )
    ):
        if pair is None:
            records.append(
                {
                    "round_id": assignment["round_id"],
                    "status": "awaiting_two_reviews",
                    "case_count": assignment["case_count"],
                    "unresolved_cases": None,
                    "reconciliation_sha256": None,
                }
            )
            continue
        _check(
            type(pair) is tuple and len(pair) == 2,
            "Every complete round requires exactly two submissions",
        )
        a, b = pair
        try:
            validate_submission(a, packet)
            validate_submission(b, packet)
        except ReviewWireError as exc:
            raise ReviewRoundsError("A round has an invalid or unfinished human review") from exc
        pseudonyms = {a["reviewer_pseudonym"].casefold(), b["reviewer_pseudonym"].casefold()}
        expected = {value.casefold() for value in assignment["assigned_reviewer_pseudonyms"]}
        _check(
            pseudonyms == expected and len(pseudonyms) == 2,
            "Round review submissions differ from assigned reviewer pseudonyms",
        )
        key = derived_coordinator_key(original_key, root_packet, packet) if original_key else None
        result = reconcile(packet, a, b, coordinator_key=key)
        counts.update(result["resolution_counts"])
        labels += result["agreement_metrics"]["exact_label_agreements"]
        completed_cases += result["case_count"]
        if result["unresolved_cases"] == 0:
            fully_reviewed += result["case_count"]
        records.append(
            {
                "round_id": assignment["round_id"],
                "status": "two_reviews_recorded",
                "case_count": result["case_count"],
                "unresolved_cases": result["unresolved_cases"],
                "reconciliation_sha256": canonical_digest(result),
            }
        )
    completed = sum(row["status"] == "two_reviews_recorded" for row in records)
    return {
        "kind": ROUND_AUDIT_KIND,
        "schema_version": 1,
        "root_packet_sha256": canonical_digest(root_packet),
        "source_fingerprints": deepcopy(root_packet["source_fingerprints"]),
        "plan_sha256": canonical_digest(plan),
        "round_count": len(records),
        "completed_round_count": completed,
        "unreviewed_round_count": len(records) - completed,
        "assigned_case_count": len(root_packet["cases"]),
        "completed_case_count": completed_cases,
        "all_assigned_cases_have_two_review_submissions": completed == len(records),
        "cases_with_recorded_label_agreement": labels,
        "cases_without_unresolved_review_outcomes": fully_reviewed,
        "resolution_counts": dict(sorted(counts.items())),
        "rounds": records,
        "reviewer_identity_authenticated": False,
        "source_authority_verified": False,
        "real_world_accuracy_proven": False,
        "release_approved": False,
    }
