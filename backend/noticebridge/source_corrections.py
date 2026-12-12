"""Source-linked human PDF anomaly log, separate from machine notice findings.

This log is for correcting an operator's *inspection workflow*, not changing the
original PDF, the text extractor output, human decision history or published
claims. It is bound to the blinded review packet's exact SHA-256 fingerprint.

All flag/close/reopen actions form a hash chain. Because both the event data and
hashes are local and unsigned, this detects inconsistent edits but cannot prove
who authored an entry or prevent a malicious replacement of the entire log.
Only direct inspection of the source PDF can resolve an anomaly; matching
filenames or source hashes do not establish authenticity or source rights.
"""

from __future__ import annotations

import re
from collections import Counter
from copy import deepcopy

from .review_packets import validate_packet
from .review_wire import (
    ReviewWireError,
    canonical_digest,
    case_id_field,
    clean_note,
    sha256_field,
    strict_json,
)

LEDGER_KIND = "noticebridge-private-source-correction-ledger"
LEDGER_VERSION = 1
MAX_CORRECTIONS = 4000
MAX_EVENTS = 12000
MAX_NOTE = 900
ISSUE_KINDS = frozenset(
    {
        "quote_disagrees_with_page",
        "incorrect_source_page",
        "wrong_bounding_box",
        "missing_surrounding_context",
        "ocr_transcription_uncertain",
        "source_page_unreadable",
        "missing_counterpart_evidence",
        "other_source_issue",
    }
)
ACTIONS = frozenset({"flag", "note", "close_after_manual_check", "reopen"})
CORRECTION_ID = re.compile(r"^source-issue-[0-9]{6}$", re.ASCII)
RESOLUTIONS = frozenset(
    {
        "corrected_at_source",
        "confirmed_as_recorded",
        "requires_new_extraction",
        "insufficient_visible_evidence",
    }
)


class SourceCorrectionError(ValueError):
    """Invalid private anomaly record; never exposes PDF quotations."""


def _check(value: bool, message: str) -> None:
    if not value:
        raise SourceCorrectionError(message)


def _shape(raw: object, fields: set[str], label: str) -> dict:
    _check(type(raw) is dict and raw.keys() == fields, f"Invalid {label} schema")
    return raw


def _source(packet: dict, case_id: str, index: int) -> dict:
    try:
        case_id_field(case_id)
    except ReviewWireError as exc:
        raise SourceCorrectionError("Invalid source case ID") from exc
    _check(type(index) is int and index >= 0, "Invalid source quotation index")
    matched = next((case for case in packet["cases"] if case["case_id"] == case_id), None)
    _check(matched is not None, "Anomaly is not linked to a known source case")
    _check(index < len(matched["source_references"]), "Quotation index is outside the source case")
    return matched["source_references"][index]


def _anchor(packet: dict, case_id: str, index: int) -> dict:
    ref = _source(packet, case_id, index)
    return {
        "case_id": case_id,
        "reference_index": index,
        "role": ref["role"],
        "page": ref["page"],
        "quote_sha256": ref["quote_sha256"],
        "extraction": ref["extraction"],
    }


def _genesis(packet: dict) -> str:
    return canonical_digest(
        {
            "purpose": LEDGER_KIND,
            "schema_version": LEDGER_VERSION,
            "packet_sha256": canonical_digest(packet),
            "source_fingerprints": packet["source_fingerprints"],
        }
    )


def empty_ledger(packet: dict) -> dict:
    """Start a private record without automatically asserting any source defect."""
    try:
        source = validate_packet(packet)
    except ReviewWireError as exc:
        raise SourceCorrectionError("Original source review packet is invalid") from exc
    seed = _genesis(source)
    return {
        "kind": LEDGER_KIND,
        "schema_version": LEDGER_VERSION,
        "packet_sha256": canonical_digest(source),
        "source_fingerprints": deepcopy(source["source_fingerprints"]),
        "genesis_sha256": seed,
        "head_sha256": seed,
        "events": [],
        "source_authority_verified": False,
        "source_pdf_modified": False,
        "machine_findings_modified": False,
        "reviewer_identity_authenticated": False,
        "release_approved": False,
    }


def _event(
    previous: str, sequence: int, action: str, correction_id: str, anchor: dict, data: dict
) -> dict:
    """Bind the source-case identity and anomaly payload at each chain link."""
    return {
        "sequence": sequence,
        "previous_sha256": previous,
        "action": action,
        "correction_id": correction_id,
        "anchor": deepcopy(anchor),
        "data": deepcopy(data),
    }


def _state_step(state: dict[str, dict], event: dict) -> None:
    action = event["action"]
    identifier = event["correction_id"]
    source = event["anchor"]
    data = event["data"]
    _check(action in ACTIONS, "Unknown source anomaly action")
    if action == "flag":
        _shape(data, {"issue_kind", "note"}, "anomaly flag")
        _check(identifier not in state, "Duplicate source anomaly identifier")
        _check(data["issue_kind"] in ISSUE_KINDS, "Unsupported source anomaly category")
        try:
            note = clean_note(data["note"], limit=MAX_NOTE)
        except ReviewWireError as exc:
            raise SourceCorrectionError("Source anomaly note is invalid") from exc
        _check(bool(note), "Initial anomaly note cannot be empty")
        state[identifier] = {
            "correction_id": identifier,
            "anchor": deepcopy(source),
            "issue_kind": data["issue_kind"],
            "notes": [note],
            "status": "open",
            "resolution": None,
            "opened_at_sequence": event["sequence"],
            "latest_sequence": event["sequence"],
        }
    else:
        _check(identifier in state, "Anomaly action refers to an unknown prior flag")
        item = state[identifier]
        _check(len(item["notes"]) < 32, "Anomaly has too many notes")
        _check(item["anchor"] == source, "Anomaly changed its original source quotation")
        if action == "note":
            _shape(data, {"note"}, "anomaly note")
            try:
                note = clean_note(data["note"], limit=MAX_NOTE)
            except ReviewWireError as exc:
                raise SourceCorrectionError("Anomaly note is invalid") from exc
            _check(bool(note), "Anomaly note cannot be empty")
            item["notes"].append(note)
        elif action == "close_after_manual_check":
            _shape(
                data, {"resolution", "note", "source_manually_inspected"}, "manual anomaly closure"
            )
            _check(item["status"] == "open", "An already closed anomaly cannot be closed again")
            _check(
                data["source_manually_inspected"] is True,
                "Closing an anomaly requires explicit human source inspection",
            )
            _check(data["resolution"] in RESOLUTIONS, "Anomaly resolution is not supported")
            try:
                note = clean_note(data["note"], limit=MAX_NOTE)
            except ReviewWireError as exc:
                raise SourceCorrectionError("Resolution note is invalid") from exc
            _check(bool(note), "A resolution must include an explanation")
            item["notes"].append(note)
            item["status"] = "closed"
            item["resolution"] = data["resolution"]
        elif action == "reopen":
            _shape(data, {"note"}, "anomaly reopening")
            _check(item["status"] == "closed", "Only a closed source anomaly may be reopened")
            try:
                note = clean_note(data["note"], limit=MAX_NOTE)
            except ReviewWireError as exc:
                raise SourceCorrectionError("Reopening note is invalid") from exc
            _check(bool(note), "Reopening an anomaly requires an explanation")
            item["notes"].append(note)
            item["status"] = "open"
            item["resolution"] = None
        item["latest_sequence"] = event["sequence"]
    _check(len(state) <= MAX_CORRECTIONS, "Source anomalies exceed the correction budget")


def replay_ledger(raw: object, packet: dict) -> dict[str, dict]:
    """Verify the entire event history against independently retained source cases."""
    try:
        source = validate_packet(packet)
    except ReviewWireError as exc:
        raise SourceCorrectionError("The source review packet is invalid") from exc
    record = _shape(
        raw,
        {
            "kind",
            "schema_version",
            "packet_sha256",
            "source_fingerprints",
            "genesis_sha256",
            "head_sha256",
            "events",
            "source_authority_verified",
            "source_pdf_modified",
            "machine_findings_modified",
            "reviewer_identity_authenticated",
            "release_approved",
        },
        "source correction ledger",
    )
    _check(
        record["kind"] == LEDGER_KIND
        and type(record["schema_version"]) is int
        and record["schema_version"] == LEDGER_VERSION,
        "Unsupported source anomaly ledger version",
    )
    _check(
        record["packet_sha256"] == canonical_digest(source)
        and record["source_fingerprints"] == source["source_fingerprints"],
        "Anomaly ledger refers to a different source PDF pair",
    )
    for name in (
        "source_authority_verified",
        "source_pdf_modified",
        "machine_findings_modified",
        "reviewer_identity_authenticated",
        "release_approved",
    ):
        _check(record[name] is False, "Anomaly ledger asserts an unsupported authority or mutation")
    seed = _genesis(source)
    try:
        _check(
            sha256_field(record["genesis_sha256"], label="genesis") == seed,
            "Anomaly genesis hash differs",
        )
    except ReviewWireError as exc:
        raise SourceCorrectionError("Invalid genesis digest") from exc
    rows = record["events"]
    _check(type(rows) is list and len(rows) <= MAX_EVENTS, "Source anomaly event limit exceeded")
    state: dict[str, dict] = {}
    head = seed
    for index, raw_event in enumerate(rows, start=1):
        row = _shape(
            raw_event,
            {
                "sequence",
                "previous_sha256",
                "action",
                "correction_id",
                "anchor",
                "data",
                "event_sha256",
            },
            "source anomaly event",
        )
        _check(
            type(row["sequence"]) is int and row["sequence"] == index,
            "Anomaly event sequence is inconsistent",
        )
        try:
            _check(
                sha256_field(row["previous_sha256"], label="predecessor") == head,
                "Anomaly event chain predecessor differs",
            )
            sha256_field(row["event_sha256"], label="event")
        except ReviewWireError as exc:
            raise SourceCorrectionError("Anomaly event fingerprint is invalid") from exc
        _check(
            type(row["action"]) is str and row["action"] in ACTIONS,
            "Unsupported source anomaly event action",
        )
        _check(
            type(row["correction_id"]) is str
            and CORRECTION_ID.fullmatch(row["correction_id"]) is not None,
            "Source anomaly identifier is malformed",
        )
        if row["action"] == "flag":
            _check(
                row["correction_id"] == f"source-issue-{index:06d}",
                "A new anomaly ID must match its creation event sequence",
            )
        anchor = _shape(
            row["anchor"],
            {
                "case_id",
                "reference_index",
                "role",
                "page",
                "quote_sha256",
                "extraction",
            },
            "source anomaly reference",
        )
        expected = _anchor(source, anchor["case_id"], anchor["reference_index"])
        _check(anchor == expected, "Anomaly source quotation has changed")
        _check(type(row["data"]) is dict, "Source anomaly event data is invalid")
        body = _event(head, index, row["action"], row["correction_id"], anchor, row["data"])
        _check(
            canonical_digest(body) == row["event_sha256"],
            "Anomaly event payload does not match its chained digest",
        )
        _state_step(state, body)
        head = row["event_sha256"]
    try:
        _check(
            sha256_field(record["head_sha256"], label="head") == head,
            "Source anomaly ledger head differs from its events",
        )
    except ReviewWireError as exc:
        raise SourceCorrectionError("Invalid anomaly head digest") from exc
    return state


def append_correction(
    raw: dict,
    packet: dict,
    *,
    action: str,
    correction_id: str | None = None,
    case_id: str | None = None,
    reference_index: int | None = None,
    issue_kind: str | None = None,
    note: str = "",
    resolution: str | None = None,
    source_manually_inspected: bool = False,
    expected_head: str | None = None,
) -> dict:
    """Return a new immutable record, failing closed on stale parent history."""
    current = replay_ledger(raw, packet)
    _check(type(action) is str and action in ACTIONS, "Unknown anomaly ledger action")
    if expected_head is not None:
        _check(expected_head == raw["head_sha256"], "Anomaly history changed since last read")
    _check(len(raw["events"]) < MAX_EVENTS, "No additional source-anomaly events are allowed")
    index = len(raw["events"]) + 1
    if action == "flag":
        _check(
            case_id is not None and reference_index is not None and issue_kind in ISSUE_KINDS,
            "New anomaly requires an exact source and issue kind",
        )
        _check(correction_id is None, "Anomaly IDs are generated, not caller-selected")
        identifier = f"source-issue-{index:06d}"
        anchor = _anchor(packet, case_id, reference_index)
        data = {"issue_kind": issue_kind, "note": note}
    else:
        _check(
            type(correction_id) is str and correction_id in current,
            "Source anomaly identifier does not exist",
        )
        identifier = correction_id
        anchor = deepcopy(current[identifier]["anchor"])
        if action == "note":
            data = {"note": note}
        elif action == "close_after_manual_check":
            data = {
                "resolution": resolution,
                "note": note,
                "source_manually_inspected": source_manually_inspected,
            }
        else:
            data = {"note": note}
    body = _event(raw["head_sha256"], index, action, identifier, anchor, data)
    _state_step(current, body)
    event = {**body, "event_sha256": canonical_digest(body)}
    result = deepcopy(raw)
    result["events"].append(event)
    result["head_sha256"] = event["event_sha256"]
    replay_ledger(result, packet)
    return result


def ledger_summary(record: dict, packet: dict) -> dict:
    """Quote-free, identity-free summary for terminal diagnostics."""
    rows = replay_ledger(record, packet)
    counts = Counter(item["issue_kind"] for item in rows.values())
    statuses = Counter(item["status"] for item in rows.values())
    roles = Counter(item["anchor"]["role"] for item in rows.values())
    return {
        "kind": "noticebridge-source-correction-summary",
        "packet_sha256": record["packet_sha256"],
        "source_fingerprints": deepcopy(record["source_fingerprints"]),
        "event_count": len(record["events"]),
        "anomaly_count": len(rows),
        "open_anomalies": statuses.get("open", 0),
        "closed_anomalies": statuses.get("closed", 0),
        "issue_counts": dict(sorted(counts.items())),
        "role_counts": dict(sorted(roles.items())),
        "source_pdf_modified": False,
        "machine_findings_modified": False,
        "issuer_authority_verified": False,
        "reviewer_identity_authenticated": False,
        "release_approved": False,
    }


def parse_ledger(raw: bytes, packet: dict) -> dict:
    try:
        record = strict_json(raw, limit=32 * 1024 * 1024)
    except ReviewWireError as exc:
        raise SourceCorrectionError("Source correction JSON is invalid") from exc
    replay_ledger(record, packet)
    return record
