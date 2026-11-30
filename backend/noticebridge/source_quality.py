"""Deterministic source-quality triage across blinded PDF cases and anomalies.

This is a coordinator-local *review queue*, never an inference of which notice
is authentic, correct, current, or actionable. Human issue closure is recorded
provenance of an inspection, not an authority signature. Even when no anomalies
were reported, absent reports are not proof that a PDF page was inspected.

An optional traceability index is only checked for source consistency. Without
its original review forms we cannot independently verify its human outcome
counts: such rows remain descriptive, not an acceptance or accuracy assertion.
"""

from __future__ import annotations

from collections import Counter
from copy import deepcopy

from .review_packets import validate_packet
from .review_traceability import ALLOWED_OUTCOMES, TRACE_KIND, _risk
from .review_wire import ReviewWireError, canonical_digest
from .source_corrections import SourceCorrectionError, replay_ledger

QUALITY_KIND = "noticebridge-private-source-quality-assessment"
QUALITY_VERSION = 1
MAX_CASES = 4000
MAX_FLAGS = 20
PRIORITIES = {
    "blocked": 0,
    "reinspection_required": 1,
    "verify_source": 2,
    "source_review_pending": 3,
}
SIGNAL_WEIGHTS = {
    "open_source_anomaly": 10,
    "unresolved_source_reinspection": 10,
    "source_page_unreadable": 9,
    "quote_disagrees_with_page": 9,
    "incorrect_source_page": 9,
    "wrong_bounding_box": 9,
    "missing_counterpart_evidence": 8,
    "ocr_transcription_uncertain": 8,
    "missing_surrounding_context": 7,
    "other_source_issue": 7,
    "source_ocr_needs_manual_check": 6,
    "only_one_source_role": 5,
    "human_traceability_source_mismatch": 10,
    "human_review_unresolved": 8,
    "machine_review_conflict": 7,
    "no_recorded_source_anomaly_review": 2,
}
QUALITY_FLAGS = frozenset(SIGNAL_WEIGHTS)


class SourceQualityError(ValueError):
    """Private source triage is inconsistent; no quotations in errors."""


def _require(condition: object, message: str) -> None:
    if not condition:
        raise SourceQualityError(message)


def _fingerprints(root: dict) -> dict:
    return deepcopy(root["source_fingerprints"])


def _reference_key(ref: dict) -> tuple:
    return (ref["role"], ref["page"], ref["quote_sha256"], ref["extraction"], tuple(ref["bbox"]))


def _source_linked_trace(root: dict, trace: object) -> dict[str, dict]:
    """Validate provenance references while keeping model outcomes untrusted."""
    _require(
        type(trace) is dict and trace.get("kind") == TRACE_KIND,
        "Traceability input is not a supported coordinator artifact",
    )
    _require(
        trace.get("schema_version") == 1
        and trace.get("root_packet_sha256") == canonical_digest(root)
        and trace.get("source_fingerprints") == root["source_fingerprints"],
        "Traceability refers to a different source PDF pair or packet",
    )
    for field in (
        "source_authority_verified",
        "human_identity_authenticated",
        "real_world_accuracy_proven",
        "release_approved",
    ):
        _require(trace.get(field) is False, "Traceability attempts to assert unsupported authority")
    rows = trace.get("cases")
    _require(
        type(rows) is list and len(rows) == len(root["cases"]),
        "Traceability must cover each source case exactly once",
    )
    result = {}
    for original, row in zip(root["cases"], rows, strict=True):
        _require(
            type(row) is dict
            and row.get("case_id") == original["case_id"]
            and row["case_id"] not in result,
            "Traceability case ordering differs from the blinded packet",
        )
        refs = row.get("source_references")
        _require(
            type(refs) is list and len(refs) == len(original["source_references"]),
            "Traceability source quotation count differs",
        )
        for quoted, expected in zip(refs, original["source_references"], strict=True):
            _require(
                type(quoted) is dict
                and set(quoted) == {"role", "page", "quote_sha256", "extraction", "bbox"}
                and _reference_key(quoted) == _reference_key(expected),
                "Traceability changed an exact source quotation reference",
            )
        _require(
            row.get("human_resolution") in ALLOWED_OUTCOMES,
            "Traceability has an unsupported human resolution",
        )
        risks = row.get("review_priority_signals")
        _require(
            type(risks) is list
            and len(risks) <= MAX_FLAGS
            and all(type(r) is str and len(r) <= 90 for r in risks),
            "Traceability review priorities are malformed",
        )
        _require(
            type(row.get("human_review_pair_recorded")) is bool
            and type(row.get("independent_adjudication_recorded")) is bool
            and row.get("source_authority_verified") is False
            and row.get("human_identity_authenticated") is False,
            "Traceability contains invalid review provenance flags",
        )
        _require(
            row.get("machine_status")
            in (
                None,
                "confirmed_change",
                "possible_change",
                "contradiction",
                "missing_information",
            ),
            "Traceability contains an unknown machine label",
        )
        _require(
            row.get("machine_match_method")
            in (None, "deterministic", "semantic_proposal", "explicit_amendment"),
            "Traceability contains an unknown matching method",
        )
        machine = None
        if row.get("machine_status") is not None:
            machine = {
                "machine_status": row["machine_status"],
                "machine_match_method": row["machine_match_method"],
            }
        # An imported file may claim a low risk. Recompute the priority flags
        # from the actual source references and declared review status.
        expected_risk = _risk(machine, row["human_resolution"], row.get("resolved_relation"), refs)
        _require(
            risks == expected_risk,
            "Traceability review priority signals differ from its source rows",
        )
        result[row["case_id"]] = row
    return result


def _signals(source: dict, correction: list[dict], trace: dict | None) -> list[str]:
    flags: set[str] = set()
    if not correction:
        flags.add("no_recorded_source_anomaly_review")
    if len({ref["role"] for ref in source["source_references"]}) < 2:
        flags.add("only_one_source_role")
    if any(ref["extraction"] == "ocr" for ref in source["source_references"]):
        flags.add("source_ocr_needs_manual_check")
    for issue in correction:
        if issue["status"] == "open":
            flags.add("open_source_anomaly")
            flags.add(issue["issue_kind"])
        elif issue["resolution"] in ("requires_new_extraction", "insufficient_visible_evidence"):
            flags.add("unresolved_source_reinspection")
    if trace is not None:
        if trace["human_resolution"] in (
            "unreviewed",
            "reviewer_disagreement",
            "consensus_uncertain",
            "adjudicated_uncertain",
        ):
            flags.add("human_review_unresolved")
        if trace["machine_status"] in (
            "confirmed_change",
            "possible_change",
            "contradiction",
        ) and trace.get("resolved_relation") in ("same_requirement", "unrelated_passages"):
            flags.add("machine_review_conflict")
    return sorted(flags, key=lambda s: (-SIGNAL_WEIGHTS[s], s))


def _priority(flags: list[str]) -> str:
    if "open_source_anomaly" in flags or "unresolved_source_reinspection" in flags:
        return "blocked"
    if "human_review_unresolved" in flags or "machine_review_conflict" in flags:
        return "reinspection_required"
    if any(flag not in ("no_recorded_source_anomaly_review",) for flag in flags):
        return "verify_source"
    return "source_review_pending"


def build_quality_assessment(
    packet: dict, ledger: dict, *, traceability: dict | None = None
) -> dict:
    """Create a SHA-bound quote-free triage queue from locally frozen inputs."""
    try:
        root = validate_packet(packet)
        issues = replay_ledger(ledger, root)
    except (ReviewWireError, SourceCorrectionError, TypeError, KeyError) as exc:
        raise SourceQualityError("Source packet or correction history is invalid") from exc
    _require(len(root["cases"]) <= MAX_CASES, "Too many source cases to triage")
    trace = _source_linked_trace(root, traceability) if traceability is not None else {}
    by_case: dict[str, list[dict]] = {}
    for issue in issues.values():
        by_case.setdefault(issue["anchor"]["case_id"], []).append(issue)
    counts: Counter[str] = Counter()
    flags: Counter[str] = Counter()
    rows = []
    source_order = {entry["case_id"]: index for index, entry in enumerate(root["cases"])}
    for order, source in enumerate(root["cases"]):
        case_id = source["case_id"]
        anomalies = sorted(by_case.get(case_id, []), key=lambda item: item["opened_at_sequence"])
        row_flags = _signals(source, anomalies, trace.get(case_id))
        priority = _priority(row_flags)
        counts[priority] += 1
        flags.update(row_flags)
        rows.append(
            {
                "case_id": case_id,
                "source_quote_fingerprints": [
                    ref["quote_sha256"] for ref in source["source_references"]
                ],
                "source_roles": sorted({ref["role"] for ref in source["source_references"]}),
                "source_pages": {
                    role: sorted(
                        {ref["page"] for ref in source["source_references"] if ref["role"] == role}
                    )
                    for role in ("original", "revised")
                },
                "anomaly_ids": [item["correction_id"] for item in anomalies],
                "open_anomaly_count": sum(item["status"] == "open" for item in anomalies),
                "closed_anomaly_count": sum(item["status"] == "closed" for item in anomalies),
                "source_audit_status": priority,
                "risk_flags": row_flags,
                "traceability_present": case_id in trace,
                "traceability_human_outcome": trace.get(case_id, {}).get("human_resolution"),
                "source_authority_verified": False,
                "reviewer_identity_authenticated": False,
            }
        )
    rows.sort(
        key=lambda row: (
            PRIORITIES[row["source_audit_status"]],
            -sum(SIGNAL_WEIGHTS[flag] for flag in row["risk_flags"]),
            source_order[row["case_id"]],
        )
    )
    return {
        "kind": QUALITY_KIND,
        "schema_version": QUALITY_VERSION,
        "packet_sha256": canonical_digest(root),
        "ledger_head_sha256": ledger["head_sha256"],
        "ledger_sha256": canonical_digest(ledger),
        "traceability_sha256": canonical_digest(traceability) if traceability is not None else None,
        "source_fingerprints": _fingerprints(root),
        "case_count": len(root["cases"]),
        "anomaly_count": len(issues),
        "open_anomaly_count": sum(item["status"] == "open" for item in issues.values()),
        "priority_counts": dict(sorted(counts.items())),
        "risk_flag_counts": dict(sorted(flags.items())),
        "cases": rows,
        "all_source_issues_cleared": False,
        "source_authority_verified": False,
        "human_identity_authenticated": False,
        "real_world_accuracy_proven": False,
        "release_approved": False,
        "limitations": [
            "No logged anomaly does not prove that the PDF page was fully inspected.",
            "Closed anomaly events are unsigned human statements, not independent proof.",
            "A traceability import is not replay-verified without the original reviews.",
            "No automated output establishes notice issuer authority or release approval.",
        ],
    }


def quality_summary(record: dict) -> dict:
    """A minimal overview without quote digests, source pages, or machine labels."""
    _require(
        type(record) is dict and record.get("kind") == QUALITY_KIND,
        "Source quality assessment kind is invalid",
    )
    _require(
        record.get("release_approved") is False
        and record.get("source_authority_verified") is False
        and record.get("all_source_issues_cleared") is False,
        "Source quality assessment asserts unsupported authority",
    )
    _require(
        type(record.get("priority_counts")) is dict
        and type(record.get("risk_flag_counts")) is dict,
        "Source quality risk counters are not available",
    )
    return {
        "kind": "noticebridge-source-quality-summary",
        "packet_sha256": record["packet_sha256"],
        "ledger_sha256": record["ledger_sha256"],
        "traceability_sha256": record["traceability_sha256"],
        "case_count": record["case_count"],
        "anomaly_count": record["anomaly_count"],
        "open_anomaly_count": record["open_anomaly_count"],
        "priority_counts": deepcopy(record["priority_counts"]),
        "risk_flag_counts": deepcopy(record["risk_flag_counts"]),
        "issuer_authority_verified": False,
        "reviewer_identity_authenticated": False,
        "release_approved": False,
    }


def verify_quality_assessment(
    record: object, packet: dict, ledger: dict, *, traceability: dict | None = None
) -> dict:
    """Replay from stored sources, including per-case priorities and hashes."""
    expected = build_quality_assessment(packet, ledger, traceability=traceability)
    _require(
        type(record) is dict and record == expected,
        "Source quality output differs from its frozen private inputs",
    )
    return expected
