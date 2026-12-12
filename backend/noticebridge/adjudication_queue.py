"""Bias-resistant, private handoff of disputed PDF evidence to a third reviewer.

Initial reviewer votes, machine classifications, confidence scores and any
coordinator mapping are excluded from the adjudicator's blinded source packet.
The source-only packet can be reviewed through the existing independent-review
UI, and its completed form can be converted to the existing adjudication wire
protocol only after both original submissions and all hashes are reverified.

This is a procedural separation aid. Pseudonyms are not human identities;
three matching labels do not authenticate PDF publishers or verify the law.
"""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from typing import Any

from .review_packets import (
    validate_packet,
    validate_submission,
)
from .review_reconcile import (
    adjudication_form,
    reconcile,
    reconciled_cases,
    validate_adjudication,
)
from .review_wire import (
    ReviewWireError,
    canonical_digest,
    reviewer_id_field,
)

QUEUE_KIND = "noticebridge-private-blind-adjudication-queue"
COORDINATOR_KIND = "noticebridge-private-adjudication-index"
QUEUE_VERSION = 1
MAX_DISAGREEMENTS = 4000


class AdjudicationQueueError(ValueError):
    """An evidence review is invalid; never echo a PDF quote or human note."""


def _check(value: bool, message: str) -> None:
    if not value:
        raise AdjudicationQueueError(message)


def _input(packet: object, first: object, second: object) -> tuple[dict, dict, dict]:
    try:
        root = validate_packet(packet)
        a = validate_submission(first, root, complete=True)
        b = validate_submission(second, root, complete=True)
        _check(
            a["reviewer_pseudonym"].casefold() != b["reviewer_pseudonym"].casefold(),
            "Independent reviewers must use distinct pseudonyms",
        )
        return root, a, b
    except ReviewWireError as exc:
        raise AdjudicationQueueError("Independent review inputs are invalid") from exc


def _adjudicator(value: object, reviewers: tuple[str, str]) -> str:
    try:
        person = reviewer_id_field(value)
    except ReviewWireError as exc:
        raise AdjudicationQueueError("Adjudicator pseudonym is malformed") from exc
    _check(
        person.casefold() not in {name.casefold() for name in reviewers},
        "Adjudicator cannot reuse either original reviewer pseudonym",
    )
    return person


def _blinded_packet(root: dict, unresolved: set[str]) -> dict:
    subset = deepcopy(root)
    subset["cases"] = [deepcopy(case) for case in root["cases"] if case["case_id"] in unresolved]
    subset["excluded_findings"] = root["excluded_findings"] + (
        len(root["cases"]) - len(subset["cases"])
    )
    _check(subset["excluded_findings"] <= 20000, "Adjudication packet exceeds its exclusion budget")
    # Keep the same independent source-inspection wording and source quotes.
    # Only the batch identifier changes to make this a separate review scope.
    suffix = "-adjudication"
    subset["batch_key"] = root["batch_key"][: 64 - len(suffix)] + suffix
    return validate_packet(subset)


def build_adjudication_queue(
    packet: dict, first: dict, second: dict, adjudicator: str
) -> tuple[dict, dict, dict]:
    """Prepare an unbiased third-review packet with a separate private index."""
    root, a, b = _input(packet, first, second)
    person = _adjudicator(adjudicator, (a["reviewer_pseudonym"], b["reviewer_pseudonym"]))
    records = reconciled_cases(root, a, b)
    unresolved = {item["case_id"] for item in records if item["resolution"] != "recorded_consensus"}
    _check(len(unresolved) <= MAX_DISAGREEMENTS, "Too many unresolved cases for adjudication")
    blind = _blinded_packet(root, unresolved)
    input_refs = sorted([canonical_digest(a), canonical_digest(b)])
    queue = {
        "kind": QUEUE_KIND,
        "schema_version": QUEUE_VERSION,
        "root_packet_sha256": canonical_digest(root),
        "blind_packet_sha256": canonical_digest(blind),
        "source_fingerprints": deepcopy(root["source_fingerprints"]),
        "original_submission_sha256": input_refs,
        "adjudicator_pseudonym": person,
        "initial_case_count": len(root["cases"]),
        "unresolved_case_count": len(unresolved),
        "case_ids": [case["case_id"] for case in blind["cases"]],
        "prior_reviewer_votes_in_blind_packet": False,
        "machine_labels_in_blind_packet": False,
        "reviewer_identity_authenticated": False,
        "source_authority_verified": False,
        "release_approved": False,
    }
    coordinator = {
        "kind": COORDINATOR_KIND,
        "schema_version": QUEUE_VERSION,
        "queue_sha256": canonical_digest(queue),
        "root_packet_sha256": canonical_digest(root),
        "blind_packet_sha256": canonical_digest(blind),
        "original_submission_sha256": input_refs,
        "source_fingerprints": deepcopy(root["source_fingerprints"]),
        "reviewer_pseudonyms": sorted([a["reviewer_pseudonym"], b["reviewer_pseudonym"]]),
        "disagreement_reasons": dict(
            sorted(
                Counter(
                    row["resolution"] for row in records if row["case_id"] in unresolved
                ).items()
            )
        ),
        "case_mappings": [
            {
                "case_id": row["case_id"],
                "resolution": row["resolution"],
                "first_relation": row["reviewer_labels"][0]["relation"],
                "first_change_kind": row["reviewer_labels"][0]["change_kind"],
                "second_relation": row["reviewer_labels"][1]["relation"],
                "second_change_kind": row["reviewer_labels"][1]["change_kind"],
            }
            for row in records
            if row["case_id"] in unresolved
        ],
        "private_coordinator_only": True,
        "reviewer_identity_authenticated": False,
        "source_authority_verified": False,
        "release_approved": False,
    }
    return queue, blind, coordinator


def verify_adjudication_queue(
    queue: object, blind: object, coordinator: object, packet: dict, first: dict, second: dict
) -> tuple[dict, dict]:
    """Regenerate queue from the two original completed reviews, fail closed."""
    _check(
        type(queue) is dict and type(blind) is dict and type(coordinator) is dict,
        "Adjudication queue files have invalid JSON types",
    )
    expected, expected_blind, expected_private = build_adjudication_queue(
        packet, first, second, queue.get("adjudicator_pseudonym")
    )
    _check(
        queue == expected and blind == expected_blind and coordinator == expected_private,
        "Adjudication queue differs from frozen independent review sources",
    )
    return expected, expected_blind


def public_adjudication_progress(
    queue: dict, blind_packet: dict, submission: dict | None = None
) -> dict[str, Any]:
    """Count third-review completeness without revealing initial reviewer votes."""
    _check(
        type(queue) is dict and queue.get("kind") == QUEUE_KIND, "An adjudication queue is required"
    )
    try:
        packet = validate_packet(blind_packet)
        _check(
            queue.get("blind_packet_sha256") == canonical_digest(packet),
            "Adjudication progress is bound to a different blinded source packet",
        )
        _check(
            queue.get("case_ids") == [c["case_id"] for c in packet["cases"]],
            "Adjudication queue case IDs differ",
        )
    except ReviewWireError as exc:
        raise AdjudicationQueueError("Adjudication source packet is invalid") from exc
    decisions = []
    attested = False
    if submission is not None:
        try:
            form = validate_submission(submission, packet, complete=False)
        except ReviewWireError as exc:
            raise AdjudicationQueueError("Adjudicator submission is invalid") from exc
        _check(
            form["reviewer_pseudonym"] == queue.get("adjudicator_pseudonym"),
            "Adjudication draft belongs to a different pseudonym",
        )
        decisions = form["decisions"]
        attested = form["independence_attested"]
    answered = sum(row["relation"] != "unanswered" for row in decisions)
    return {
        "queue_sha256": canonical_digest(queue),
        "source_fingerprints": deepcopy(packet["source_fingerprints"]),
        "required_cases": len(packet["cases"]),
        "answered_cases": answered,
        "unanswered_cases": len(packet["cases"]) - answered,
        "completed_review": bool(
            submission is not None and attested and answered == len(packet["cases"])
        ),
        "prior_reviewer_votes_exposed": False,
        "machine_labels_exposed": False,
        "adjudicator_identity_authenticated": False,
        "source_authority_verified": False,
        "release_approved": False,
    }


def complete_adjudication(
    queue: dict,
    blind: dict,
    coordinator: dict,
    root: dict,
    first: dict,
    second: dict,
    third_form: dict,
) -> tuple[dict, dict]:
    """Convert an independently completed third review to official schema.

    This conversion only copies manually recorded labels. It never substitutes
    an AI inference, agreement score or previous reviewers' hidden votes.
    """
    checked_queue, checked_blind = verify_adjudication_queue(
        queue, blind, coordinator, root, first, second
    )
    _check(bool(checked_blind["cases"]), "No unresolved cases require adjudication")
    try:
        form = validate_submission(third_form, checked_blind, complete=True)
    except ReviewWireError as exc:
        raise AdjudicationQueueError("Third review is unfinished or invalid") from exc
    _check(
        form["reviewer_pseudonym"] == checked_queue["adjudicator_pseudonym"],
        "Third review uses an unexpected adjudicator pseudonym",
    )
    adjudicated = adjudication_form(root, first, second, form["reviewer_pseudonym"])
    mapped = {row["case_id"]: row for row in form["decisions"]}
    for decision in adjudicated["decisions"]:
        source = mapped[decision["case_id"]]
        decision.update(
            {
                key: source[key]
                for key in (
                    "relation",
                    "change_kind",
                    "inspection",
                    "note",
                )
            }
        )
    adjudicated["independence_attested"] = True
    try:
        validate_adjudication(adjudicated, root, first, second)
    except ReviewWireError as exc:
        raise AdjudicationQueueError("Third-review labels fail the adjudication contract") from exc
    reconciled = reconcile(root, first, second, adjudication=adjudicated)
    _check(
        reconciled["case_count"] == len(root["cases"]),
        "Adjudication changed the frozen source case count",
    )
    return adjudicated, reconciled


def adjudication_summary(
    queue: dict, blind: dict, coordinator: dict, root: dict, first: dict, second: dict
) -> dict[str, Any]:
    """A quote-free export stating what was presented to the adjudicator."""
    checked, source = verify_adjudication_queue(queue, blind, coordinator, root, first, second)
    return {
        "kind": QUEUE_KIND,
        "queue_sha256": canonical_digest(checked),
        "root_packet_sha256": checked["root_packet_sha256"],
        "blind_packet_sha256": checked["blind_packet_sha256"],
        "source_fingerprints": checked["source_fingerprints"],
        "original_cases": checked["initial_case_count"],
        "unresolved_cases": len(source["cases"]),
        "prior_review_votes_visible_to_adjudicator": False,
        "machine_predictions_visible_to_adjudicator": False,
        "adjudicator_identity_authenticated": False,
        "source_authority_verified": False,
        "release_approved": False,
    }
