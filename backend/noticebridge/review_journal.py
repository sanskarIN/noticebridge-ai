"""Local, append-only history of independent human PDF review decisions.

Each event is chained to its predecessor and to the exact blinded packet.  The
chain detects accidental edits or inconsistent merges when the trusted packet
is retained independently; it is not a digital signature, identity proof, or
anti-tampering protection against a person able to replace every artifact.

No model can sign an independence attestation on a person's behalf.  The
attestation event is accepted only after all decisions are manually completed,
and any subsequent edit revokes it.  This module never accesses a network.
"""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from typing import Any

from .review_packets import (
    blank_submission,
    validate_packet,
    validate_submission,
)
from .review_wire import (
    ReviewWireError,
    canonical_digest,
    case_id_field,
    clean_note,
    reviewer_id_field,
    sha256_field,
    strict_json,
)

JOURNAL_KIND = "noticebridge-private-review-journal"
SCHEMA_VERSION = 1
MAX_EVENTS = 16000
MAX_EVENT_NOTE = 1000
MAX_JOURNAL_BYTES = 32 * 1024 * 1024
ALLOWED_ACTIONS = frozenset({"decide", "clear", "note", "attest", "revoke"})
DECISION_FIELDS = frozenset({"relation", "change_kind", "inspection", "note"})


class JournalError(ValueError):
    """A journal is invalid; messages do not include private PDF quotations."""


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise JournalError(message)


def _fields(value: object, expected: set[str], name: str) -> dict[str, Any]:
    _check(type(value) is dict and value.keys() == expected, f"Invalid {name} fields")
    return value


def _sha(value: object) -> str:
    try:
        return sha256_field(value, label="review journal hash")
    except ReviewWireError as exc:
        raise JournalError("Invalid review journal hash") from exc


def _validate_packet(packet: object) -> dict[str, Any]:
    try:
        return validate_packet(packet)
    except ReviewWireError as exc:
        raise JournalError("Review packet is invalid") from exc


def _validate_form(form: object, packet: dict, *, complete: bool = False) -> dict:
    try:
        return validate_submission(form, packet, complete=complete)
    except ReviewWireError as exc:
        raise JournalError("Review decision is incompatible with its source packet") from exc


def genesis_digest(packet: dict[str, Any], reviewer: str) -> str:
    """Bind event zero to the entire reviewer packet, not to a mutable name."""
    _validate_packet(packet)
    try:
        reviewer_id_field(reviewer)
    except ReviewWireError as exc:
        raise JournalError("Invalid reviewer pseudonym") from exc
    return canonical_digest(
        {
            "purpose": JOURNAL_KIND,
            "schema_version": SCHEMA_VERSION,
            "packet_sha256": canonical_digest(packet),
            "source_fingerprints": packet["source_fingerprints"],
            "reviewer_pseudonym": reviewer,
        }
    )


def new_journal(packet: dict[str, Any], reviewer: str) -> dict[str, Any]:
    """Start a draft without manufacturing a decision or independence assertion."""
    validated = _validate_packet(packet)
    seed = genesis_digest(validated, reviewer)
    journal = {
        "kind": JOURNAL_KIND,
        "schema_version": SCHEMA_VERSION,
        "packet_sha256": canonical_digest(validated),
        "source_fingerprints": deepcopy(validated["source_fingerprints"]),
        "reviewer_pseudonym": reviewer,
        "genesis_sha256": seed,
        "head_sha256": seed,
        "events": [],
        "human_review_only": True,
        "authority_verified": False,
        "reviewer_identity_authenticated": False,
        "journal_chain_is_a_signature": False,
    }
    _validate_form(blank_submission(validated, reviewer), validated)
    return journal


def _event_body(
    sequence: int, predecessor: str, action: str, case_id: str | None, payload: dict[str, Any]
) -> dict[str, Any]:
    return {
        "sequence": sequence,
        "previous_sha256": predecessor,
        "action": action,
        "case_id": case_id,
        "payload": deepcopy(payload),
    }


def _decision_map(form: dict[str, Any]) -> dict[str, dict]:
    return {row["case_id"]: row for row in form["decisions"]}


def _apply_event(form: dict, event: dict, packet: dict) -> None:
    action = event["action"]
    case = event["case_id"]
    payload = event["payload"]
    _check(action in ALLOWED_ACTIONS, "Unknown review journal action")
    if action in {"decide", "clear", "note"}:
        try:
            case_id_field(case)
        except ReviewWireError as exc:
            raise JournalError("Review journal event has an invalid case") from exc
        cases = _decision_map(form)
        _check(case in cases, "Review journal references an unknown case")
        target = cases[case]
        if action == "decide":
            _fields(payload, set(DECISION_FIELDS), "decision event")
            for key in DECISION_FIELDS:
                target[key] = payload[key]
        elif action == "clear":
            _fields(payload, set(), "clear event")
            target.update(
                relation="unanswered", change_kind="unknown", inspection="not_checked", note=""
            )
        else:
            _fields(payload, {"note"}, "note event")
            try:
                target["note"] = clean_note(payload["note"], limit=MAX_EVENT_NOTE)
            except ReviewWireError as exc:
                raise JournalError("Review note is malformed") from exc
        # Once any source decision changes, the previous independent-completion
        # attestation is no longer valid and must be consciously renewed.
        form["independence_attested"] = False
    elif action == "attest":
        _check(case is None, "Attestation cannot reference an individual case")
        _fields(payload, set(), "attestation event")
        # Do not permit a self-certifying event before every source was checked.
        form["independence_attested"] = True
        _validate_form(form, packet, complete=True)
    else:
        _check(case is None, "Revocation cannot reference an individual case")
        _fields(payload, set(), "revocation event")
        form["independence_attested"] = False
    _validate_form(form, packet, complete=False)


def _validate_event(
    event: object, *, index: int, predecessor: str, form: dict, packet: dict
) -> str:
    row = _fields(
        event,
        {
            "sequence",
            "previous_sha256",
            "action",
            "case_id",
            "payload",
            "event_sha256",
        },
        "review journal event",
    )
    _check(
        type(row["sequence"]) is int and row["sequence"] == index,
        "Review journal event sequence is missing or out of order",
    )
    _check(_sha(row["previous_sha256"]) == predecessor, "Review journal chain predecessor differs")
    _check(
        type(row["action"]) is str and row["action"] in ALLOWED_ACTIONS, "Invalid journal action"
    )
    _check(row["case_id"] is None or type(row["case_id"]) is str, "Invalid event case reference")
    _check(type(row["payload"]) is dict, "Invalid journal event payload")
    body = _event_body(index, predecessor, row["action"], row["case_id"], row["payload"])
    _check(
        _sha(row["event_sha256"]) == canonical_digest(body),
        "Review journal event fingerprint differs",
    )
    _apply_event(form, body, packet)
    return row["event_sha256"]


def replay_journal(
    journal: object, packet: dict[str, Any], *, max_events: int = MAX_EVENTS
) -> dict[str, Any]:
    """Validate every event and recreate a form without trusting stored state."""
    checked_packet = _validate_packet(packet)
    record = _fields(
        journal,
        {
            "kind",
            "schema_version",
            "packet_sha256",
            "source_fingerprints",
            "reviewer_pseudonym",
            "genesis_sha256",
            "head_sha256",
            "events",
            "human_review_only",
            "authority_verified",
            "reviewer_identity_authenticated",
            "journal_chain_is_a_signature",
        },
        "review journal",
    )
    _check(
        record["kind"] == JOURNAL_KIND
        and type(record["schema_version"]) is int
        and record["schema_version"] == SCHEMA_VERSION,
        "Unsupported journal schema",
    )
    _check(
        record["packet_sha256"] == canonical_digest(checked_packet)
        and record["source_fingerprints"] == checked_packet["source_fingerprints"],
        "Review journal is bound to a different packet or PDF pair",
    )
    _check(
        all(
            record[key] is False
            for key in (
                "authority_verified",
                "reviewer_identity_authenticated",
                "journal_chain_is_a_signature",
            )
        )
        and record["human_review_only"] is True,
        "Review journal asserts unverified identity or authority",
    )
    reviewer = record["reviewer_pseudonym"]
    seed = genesis_digest(checked_packet, reviewer)
    _check(
        _sha(record["genesis_sha256"]) == seed,
        "Review journal genesis does not match source packet",
    )
    events = record["events"]
    _check(
        type(events) is list and len(events) <= MAX_EVENTS and len(events) <= max_events,
        "Review journal exceeds the event budget",
    )
    form = blank_submission(checked_packet, reviewer)
    head = seed
    for i, event in enumerate(events, start=1):
        head = _validate_event(event, index=i, predecessor=head, form=form, packet=checked_packet)
    _check(_sha(record["head_sha256"]) == head, "Review journal head does not match event history")
    return form


def append_event(
    journal: dict[str, Any],
    packet: dict[str, Any],
    *,
    action: str,
    case_id: str | None = None,
    payload: dict | None = None,
    expected_head: str | None = None,
) -> dict[str, Any]:
    """Return an updated journal; the caller must explicitly save it privately.

    ``expected_head`` is an optimistic-concurrency guard.  A fork must be
    resolved rather than silently overwriting another reviewer's edits.
    """
    _check(type(action) is str and action in ALLOWED_ACTIONS, "Invalid journal action")
    form = replay_journal(journal, packet)
    _check(len(journal["events"]) < MAX_EVENTS, "Review journal event budget reached")
    if expected_head is not None:
        _check(
            _sha(expected_head) == journal["head_sha256"],
            "Review journal changed since the operator loaded it",
        )
    _check(payload is None or type(payload) is dict, "Journal event payload must be an object")
    body = _event_body(
        len(journal["events"]) + 1, journal["head_sha256"], action, case_id, payload or {}
    )
    _apply_event(form, body, packet)
    next_sha = canonical_digest(body)
    event = {**body, "event_sha256": next_sha}
    result = deepcopy(journal)
    result["events"].append(event)
    result["head_sha256"] = next_sha
    return result


def complete_submission(journal: dict, packet: dict) -> dict:
    """Return a submitted form only if its final event explicitly attests."""
    form = replay_journal(journal, packet)
    _check(
        bool(journal["events"])
        and journal["events"][-1]["action"] == "attest"
        and form["independence_attested"] is True,
        "A final explicit independence attestation is required",
    )
    _validate_form(form, packet, complete=True)
    return form


def journal_summary(journal: dict, packet: dict) -> dict[str, Any]:
    """Quote-free review progress counters; no source passages or personal notes."""
    form = replay_journal(journal, packet)
    statuses = Counter(row["relation"] for row in form["decisions"])
    inspections = Counter(row["inspection"] for row in form["decisions"])
    return {
        "packet_sha256": journal["packet_sha256"],
        "head_sha256": journal["head_sha256"],
        "event_count": len(journal["events"]),
        "total_cases": len(form["decisions"]),
        "answered_cases": len(form["decisions"]) - statuses["unanswered"],
        "relation_counts": dict(sorted(statuses.items())),
        "inspection_counts": dict(sorted(inspections.items())),
        "independence_attested": form["independence_attested"],
        "authority_verified": False,
        "reviewer_authenticated": False,
    }


def _divergent_events(base: dict, candidate: dict) -> list[dict]:
    _check(
        candidate["events"][: len(base["events"])] == base["events"],
        "Review branches do not share the supplied base",
    )
    return candidate["events"][len(base["events"]) :]


def merge_disjoint_journals(base: dict, first: dict, second: dict, packet: dict) -> dict:
    """Merge compatible offline forks with no lost case updates.

    Independent, different decisions on the same case are a conflict, even if
    they happen to have identical final values.  Human choice is required.
    Attestations are never imported from either fork; the merged reviewer must
    independently inspect and attest after resolving both branches.
    """
    for candidate in (base, first, second):
        replay_journal(candidate, packet)
    for candidate in (first, second):
        _check(
            candidate["reviewer_pseudonym"] == base["reviewer_pseudonym"]
            and candidate["packet_sha256"] == base["packet_sha256"],
            "Cannot merge journals from separate reviewers or packets",
        )
    a = _divergent_events(base, first)
    b = _divergent_events(base, second)
    a_cases = {event["case_id"] for event in a if event["case_id"] is not None}
    b_cases = {event["case_id"] for event in b if event["case_id"] is not None}
    _check(
        not (a_cases & b_cases),
        "Both offline review branches edited the same case; manual resolution required",
    )
    result = deepcopy(base)
    # Merge only case edits, not attestation/revocation from a fork. Attesting
    # on the merged version requires a new explicit human action.
    for event in [*a, *b]:
        if event["action"] in {"decide", "clear", "note"}:
            result = append_event(
                result,
                packet,
                action=event["action"],
                case_id=event["case_id"],
                payload=event["payload"],
            )
    return result


def parse_journal(raw: bytes, packet: dict) -> dict[str, Any]:
    """Bound strict JSON decoding before replaying untrusted local review data."""
    try:
        candidate = strict_json(raw, limit=MAX_JOURNAL_BYTES)
    except ReviewWireError as exc:
        raise JournalError("Private review journal JSON is invalid") from exc
    replay_journal(candidate, packet)
    return candidate
