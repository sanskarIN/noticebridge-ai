"""Explicit decisions on a freshly recomputed relocation plan.

Selections are never treated as human ground truth or proof of review. Queueing
only creates a request for a fresh review; existing target entries are preserved.
No old annotation status, note, citation or retrieval label is copied.
"""

import json
from dataclasses import dataclass

from .chat_collection_bundle import canonical_json, digest, fail, pairs, validate_digest
from .chat_collection_relocation import (
    MAX_REFERENCES,
    Coordinate,
    Corpus,
    index_corpus,
    validate_coordinate,
)

MAX_SELECTION_BYTES = 4 * 1024 * 1024
MAX_REVIEWS = 100
FORMAT = "noticebridge-collection-relocation-selection"
POLICY = "Explicit candidate decisions only; not a verified review or approval transfer."
REVIEW_STATUSES = ("unreviewed", "reviewed_manually", "needs_followup")


@dataclass(frozen=True)
class Decision:
    source: Coordinate
    target: Coordinate | None

    def wire(self) -> dict:
        return {
            "source": self.source.wire(),
            "action": "skip" if self.target is None else "queue",
            "target": None if self.target is None else self.target.wire(),
        }


@dataclass(frozen=True)
class Review:
    coordinate: Coordinate
    text_sha256: str
    status: str
    note: str

    def wire(self) -> dict:
        return {**self.coordinate.wire(), "text_sha256": self.text_sha256,
                "status": self.status, "note": self.note}


def coordinate_from_wire(value) -> Coordinate:
    if type(value) is not dict or set(value) != {"document_id", "page", "ordinal"}:
        fail()
    result = Coordinate(value["document_id"], value["page"], value["ordinal"])
    validate_coordinate(result)
    return result


def parse_selection(raw: bytes, plan_sha256: str) -> tuple[Decision, ...]:
    validate_digest(plan_sha256)
    if type(raw) is not bytes or not 1 <= len(raw) <= MAX_SELECTION_BYTES:
        fail()
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs,
                           parse_constant=lambda _: fail())
    except (UnicodeError, ValueError, RecursionError):
        fail()
    if type(value) is not dict or set(value) != {
        "format", "version", "policy", "authority_verified", "plan_sha256", "decisions",
    }:
        fail()
    if (value["format"] != FORMAT or type(value["version"]) is not int or value["version"] != 1
            or value["policy"] != POLICY or value["authority_verified"] is not False
            or validate_digest(value["plan_sha256"]) != plan_sha256):
        fail()
    rows = value["decisions"]
    if type(rows) is not list or len(rows) > MAX_REFERENCES:
        fail()
    decisions = []
    previous = None
    targets = set()
    for row in rows:
        if type(row) is not dict or set(row) != {"source", "action", "target"}:
            fail()
        source = coordinate_from_wire(row["source"])
        if previous is not None and source <= previous:
            fail()
        previous = source
        if row["action"] == "skip" and row["target"] is None:
            target = None
        elif row["action"] == "queue":
            target = coordinate_from_wire(row["target"])
            if target in targets:
                fail()
            targets.add(target)
        else:
            fail()
        decisions.append(Decision(source, target))
    return tuple(decisions)


def selection_bytes(plan_sha256: str, decisions: tuple[Decision, ...]) -> bytes:
    if type(decisions) is not tuple or any(not isinstance(row, Decision) for row in decisions):
        fail()
    for row in decisions:
        validate_coordinate(row.source)
        if row.target is not None:
            validate_coordinate(row.target)
    raw = canonical_json({
        "format": FORMAT,
        "version": 1,
        "policy": POLICY,
        "authority_verified": False,
        "plan_sha256": plan_sha256,
        "decisions": [row.wire() for row in sorted(decisions, key=lambda row: row.source)],
    })
    parse_selection(raw, plan_sha256)
    return raw


def candidate_index(plan: dict) -> dict[Coordinate, tuple[str, set[Coordinate]]]:
    """Accept only a freshly computed internal plan, not a user's raw report."""
    result = {}
    for row in plan["rows"]:
        source = coordinate_from_wire(row["source"])
        if source in result:
            fail()
        candidates = {coordinate_from_wire(item) for item in row["candidates"]}
        result[source] = (validate_digest(row["text_sha256"]), candidates)
    return result


def validate_decisions(plan: dict, decisions: tuple[Decision, ...]) -> dict[Coordinate, Decision]:
    # Internal plan must be produced by the independent relocation computation.
    # The public adapter below does not let a saved plan bypass recomputation.
    available = candidate_index(plan)
    result = {}
    targets = set()
    for decision in decisions:
        if not isinstance(decision, Decision):
            fail()
        validate_coordinate(decision.source)
        if decision.source not in available or decision.source in result:
            fail()
        if decision.target is not None:
            validate_coordinate(decision.target)
            if decision.target not in available[decision.source][1] or decision.target in targets:
                fail()
            targets.add(decision.target)
        result[decision.source] = decision
    return result


def validate_reviews(existing: tuple[Review, ...], fragments: dict) -> dict[Coordinate, Review]:
    if type(existing) is not tuple or len(existing) > MAX_REVIEWS:
        fail()
    result = {}
    for row in existing:
        if not isinstance(row, Review):
            fail()
        validate_coordinate(row.coordinate)
        fragment = fragments.get(row.coordinate)
        if (fragment is None or row.coordinate in result or row.status not in REVIEW_STATUSES
                or validate_digest(row.text_sha256) != fragment.text_sha256
                or type(row.note) is not str):
            fail()
        try:
            units = len(row.note.encode("utf-16-le")) // 2
        except UnicodeError:
            fail()
        if units > 500 or any(ord(ch) < 32 and ch not in "\t\n" or ord(ch) == 127 for ch
            in row.note):
            fail()
        result[row.coordinate] = row
    return result


def queue_reviews(
    plan: dict, selections: bytes, target: Corpus, existing: tuple[Review, ...] = (),
) -> tuple[tuple[Review, ...], dict]:
    """Validate exact selected candidates, preserve target notes, and queue new work."""
    plan_sha256 = digest(canonical_json(plan))
    decisions = parse_selection(selections, plan_sha256)
    if plan["right_snapshot_sha256"] != target.sha256:
        fail()
    _, fragments = index_corpus(target)
    available = candidate_index(plan)
    chosen = validate_decisions(plan, decisions)
    notebook = validate_reviews(existing, fragments)
    additions = []
    preserved = []
    for decision in decisions:
        if decision.target is None:
            continue
        fragment = fragments.get(decision.target)
        if fragment is None or fragment.text_sha256 != available[decision.source][0]:
            fail()
        if decision.target in notebook:
            preserved.append(decision.target)
        else:
            additions.append(Review(decision.target, fragment.text_sha256, "needs_followup", ""))
    if len(notebook) + len(additions) > MAX_REVIEWS:
        fail()
    # Existing review order stays intact, even when a queued item already exists.
    output = (*existing, *additions)
    report = {
        "format": "noticebridge-collection-relocation-queue-audit",
        "version": 1,
        "policy": \
            "Selected literal candidates queued for fresh review; existing target notes retained.",
        "authority_verified": False,
        "semantic_equivalence_verified": False,
        "previous_approval_transferred": False,
        "previous_evaluation_reused": False,
        "human_review_completed": False,
        "target_snapshot_sha256": target.sha256,
        "plan_sha256": plan_sha256,
        "selection_sha256": digest(selections),
        "decided": len(chosen),
        "undecided": len(available) - len(chosen),
        "skipped": sum(row.target is None for row in decisions),
        "queued": len(additions),
        "already_present": len(preserved),
        "existing_entries": len(existing),
        "output_entries": len(output),
        "queued_coordinates": [row.coordinate.wire() for row in additions],
        "preserved_coordinates": [row.wire() for row in preserved],
    }
    return output, report


def reconcile_selections(plan: dict, left: bytes, right: bytes) -> tuple[bytes, dict]:
    """Keep only identical explicit decisions; conflicting choices remain undecided.

    Equality of two files is not proof that two independent humans created them.
    Neither input has priority and neither can change an existing target review.
    """
    fingerprint = digest(canonical_json(plan))
    first = validate_decisions(plan, parse_selection(left, fingerprint))
    second = validate_decisions(plan, parse_selection(right, fingerprint))
    agreed = []
    conflicts = []
    left_only = []
    right_only = []
    for source in sorted(first.keys() | second.keys()):
        if source not in first:
            right_only.append(source)
        elif source not in second:
            left_only.append(source)
        elif first[source] == second[source]:
            agreed.append(first[source])
        else:
            conflicts.append(source)
    # The intersection of individually collision-free decision sets cannot
    # introduce duplicate target coordinates. Preserve the validation anyway.
    raw = selection_bytes(fingerprint, tuple(agreed))
    return raw, {
        "format": "noticebridge-collection-relocation-reconciliation",
        "version": 1,
        "authority_verified": False,
        "reviewer_independence_verified": False,
        "human_review_completed": False,
        "previous_approval_transferred": False,
        "plan_sha256": fingerprint,
        "left_selection_sha256": digest(left),
        "right_selection_sha256": digest(right),
        "result_selection_sha256": digest(raw),
        "agreed": len(agreed),
        "conflicting": len(conflicts),
        "left_only": len(left_only),
        "right_only": len(right_only),
        "undecided": len(plan["rows"]) - len(agreed),
        "conflict_coordinates": [row.wire() for row in conflicts],
        "left_only_coordinates": [row.wire() for row in left_only],
        "right_only_coordinates": [row.wire() for row in right_only],
    }
