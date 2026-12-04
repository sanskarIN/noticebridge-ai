"""Conservative independent-review reconciliation and disagreement auditing.

A pair of self-attested reviewer files is evidence of recorded assessments,
not proof that two different humans performed them.  Even unanimous labels do
not verify an issuing organization or replace a source authority check.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

from .review_packets import (
    CHANGE_LABELS,
    RELATION_LABELS,
    validate_coordinator_key,
    validate_packet,
    validate_submission,
)
from .review_wire import canonical_digest, manifest_header, require, reviewer_id_field

RECONCILIATION_SCHEMA = "noticebridge-human-review-reconciliation"
ADJUDICATION_SCHEMA = "noticebridge-independent-adjudication"
UNRESOLVED_LABELS = {"insufficient_context", "unreadable_source"}


@dataclass(frozen=True)
class AgreementMetrics:
    cases: int
    exact_relation_agreements: int
    exact_label_agreements: int
    observed_relation_agreement: float | None
    chance_relation_agreement: float | None
    cohen_kappa: float | None
    ambiguous_cases: int
    agreement_without_confidence: bool

    def serialize(self) -> dict[str, Any]:
        return self.__dict__.copy()


def _decision_pairs(a: dict[str, Any], b: dict[str, Any], packet: dict[str, Any]):
    left = {d["case_id"]: d for d in a["decisions"]}
    right = {d["case_id"]: d for d in b["decisions"]}
    for case in packet["cases"]:
        key = case["case_id"]
        yield key, left[key], right[key]


def _label(decision: dict[str, Any]) -> tuple[str, str]:
    return decision["relation"], (
        decision["change_kind"] if decision["relation"] == "material_change" else "none"
    )


def _agreement_metrics(pairs: list[tuple[str, dict[str, Any], dict[str, Any]]]) -> AgreementMetrics:
    if not pairs:
        return AgreementMetrics(0, 0, 0, None, None, None, 0, True)
    total = len(pairs)
    first = Counter(a["relation"] for _, a, _ in pairs)
    second = Counter(b["relation"] for _, _, b in pairs)
    same_relation = sum(a["relation"] == b["relation"] for _, a, b in pairs)
    same_label = sum(_label(a) == _label(b) for _, a, b in pairs)
    observed = same_relation / total
    chance = sum(first[label] * second[label] for label in RELATION_LABELS) / total**2
    if chance == 1:
        # Both reviewers used exactly one label for every case.  Agreement is
        # observable, but chance-corrected kappa is undefined (division by zero).
        kappa = None
    else:
        kappa = (observed - chance) / (1 - chance)
    ambiguous = sum(
        a["relation"] in UNRESOLVED_LABELS or b["relation"] in UNRESOLVED_LABELS
        for _, a, b in pairs
    )
    return AgreementMetrics(
        total,
        same_relation,
        same_label,
        round(observed, 6),
        round(chance, 6),
        None if kappa is None else round(kappa, 6),
        ambiguous,
        True,
    )


def reconciled_cases(
    packet: dict[str, Any], first: dict[str, Any], second: dict[str, Any]
) -> list[dict[str, Any]]:
    validate_packet(packet)
    validate_submission(first, packet)
    validate_submission(second, packet)
    require(
        first["reviewer_pseudonym"].casefold() != second["reviewer_pseudonym"].casefold(),
        "Independent reviews must use distinct reviewer pseudonyms",
    )
    records = []
    for key, a, b in _decision_pairs(first, second, packet):
        labels = [_label(a), _label(b)]
        agreement = labels[0] == labels[1]
        uncertain = a["relation"] in UNRESOLVED_LABELS or b["relation"] in UNRESOLVED_LABELS
        if not agreement:
            resolution = "reviewer_disagreement"
        elif uncertain:
            resolution = "consensus_uncertain"
        else:
            resolution = "recorded_consensus"
        records.append(
            {
                "case_id": key,
                "resolution": resolution,
                "agreed_relation": labels[0][0] if agreement else None,
                "agreed_change_kind": labels[0][1] if agreement else None,
                "source_roles": sorted(
                    {
                        ref["role"]
                        for case in packet["cases"]
                        if case["case_id"] == key
                        for ref in case["source_references"]
                    }
                ),
                "reviewer_labels": [
                    {
                        "reviewer": first["reviewer_pseudonym"],
                        "relation": labels[0][0],
                        "change_kind": labels[0][1],
                    },
                    {
                        "reviewer": second["reviewer_pseudonym"],
                        "relation": labels[1][0],
                        "change_kind": labels[1][1],
                    },
                ],
                "authority_verified": False,
                "source_notices_authenticated": False,
            }
        )
    return records


def reconcile(
    packet: dict[str, Any],
    first: dict[str, Any],
    second: dict[str, Any],
    *,
    coordinator_key: dict[str, Any] | None = None,
    adjudication: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Produce a private case-level report. Never silently resolve disagreements."""
    cases = reconciled_cases(packet, first, second)
    pairs = list(_decision_pairs(first, second, packet))
    metrics = _agreement_metrics(pairs)
    mapping: dict[str, dict[str, Any]] = {}
    if coordinator_key is not None:
        validate_coordinator_key(coordinator_key, packet)
        mapping = {entry["case_id"]: entry for entry in coordinator_key["mapping"]}
    counts = Counter(row["resolution"] for row in cases)
    for record in cases:
        if mapping:
            item = mapping[record["case_id"]]
            record["coordinator_finding_id"] = item["finding_id"]
            record["machine_status"] = item["machine_status"]
            record["machine_category"] = item["machine_category"]
            record["machine_match_method"] = item["machine_match_method"]
        else:
            record["coordinator_finding_id"] = None
            record["machine_status"] = None
            record["machine_category"] = None
            record["machine_match_method"] = None
    adjudicated_count = 0
    if adjudication is not None:
        checked = validate_adjudication(adjudication, packet, first, second)
        judgments = {item["case_id"]: item for item in checked["decisions"]}
        for record in cases:
            if record["resolution"] == "recorded_consensus":
                continue
            judgment = judgments.get(record["case_id"])
            if judgment is None or judgment["relation"] == "unanswered":
                continue
            if judgment["relation"] in UNRESOLVED_LABELS:
                record["resolution"] = "adjudicated_uncertain"
            else:
                record["resolution"] = "recorded_adjudication"
            record["agreed_relation"] = judgment["relation"]
            record["agreed_change_kind"] = _label(judgment)[1]
            record["adjudicator_pseudonym"] = adjudication["adjudicator_pseudonym"]
            adjudicated_count += 1
        counts = Counter(row["resolution"] for row in cases)
    unresolved = (
        counts["reviewer_disagreement"]
        + counts["consensus_uncertain"]
        + counts["adjudicated_uncertain"]
    )
    result = {
        **manifest_header(
            RECONCILIATION_SCHEMA,
            (
                packet["source_fingerprints"]["original"],
                packet["source_fingerprints"]["revised"],
            ),
        ),
        "packet_sha256": canonical_digest(packet),
        "reviewer_pseudonyms": sorted(
            [
                first["reviewer_pseudonym"],
                second["reviewer_pseudonym"],
            ]
        ),
        "review_submission_fingerprints": sorted(
            [
                canonical_digest(first),
                canonical_digest(second),
            ]
        ),
        "coordinator_key_included": bool(mapping),
        "adjudication_included": adjudication is not None,
        "adjudicated_cases": adjudicated_count,
        "agreement_metrics": metrics.serialize(),
        "resolution_counts": dict(sorted(counts.items())),
        "case_count": len(cases),
        "unresolved_cases": unresolved,
        "independent_human_identity_verified": False,
        "source_notices_authenticated": False,
        "limitations": [
            "Self-attested reviewer pseudonyms are not a verified human identity system.",
            "Agreement and adjudication record judgments, not official source authenticity.",
            "Uncertainty and disagreements are preserved; do not score them as confirmed changes.",
        ],
        "cases": cases,
    }
    return result


def adjudication_form(
    packet: dict[str, Any], first: dict[str, Any], second: dict[str, Any], adjudicator_id: str
) -> dict[str, Any]:
    """Generate neutral questions for only unresolved cases, without exposing votes."""
    reviewer_id_field(adjudicator_id)
    cases = reconciled_cases(packet, first, second)
    require(
        adjudicator_id.casefold()
        not in (
            first["reviewer_pseudonym"].casefold(),
            second["reviewer_pseudonym"].casefold(),
        ),
        "Adjudicator must use a distinct reviewer pseudonym",
    )
    unresolved_ids = [
        item["case_id"] for item in cases if item["resolution"] != "recorded_consensus"
    ]
    return {
        **manifest_header(
            ADJUDICATION_SCHEMA,
            (
                packet["source_fingerprints"]["original"],
                packet["source_fingerprints"]["revised"],
            ),
        ),
        "packet_sha256": canonical_digest(packet),
        "adjudicator_pseudonym": adjudicator_id,
        "method": "independent_manual_pdf_inspection",
        "independence_attested": False,
        "decisions": [
            {
                "case_id": case_id,
                "relation": "unanswered",
                "change_kind": "unknown",
                "inspection": "not_checked",
                "note": "",
            }
            for case_id in unresolved_ids
        ],
        "unresolved_case_count": len(unresolved_ids),
    }


def validate_adjudication(
    value: object, packet: dict[str, Any], first: dict[str, Any], second: dict[str, Any]
) -> dict[str, Any]:
    """Adjudicator must not overwrite original reviewers' submissions."""
    packet_valid = validate_packet(packet)
    reconciled = reconciled_cases(packet_valid, first, second)
    record = value
    from .review_wire import case_id_field, clean_note, shape

    form = shape(
        record,
        (
            "schema_version",
            "kind",
            "source_fingerprints",
            "authority_verified",
            "packet_sha256",
            "adjudicator_pseudonym",
            "method",
            "independence_attested",
            "decisions",
            "unresolved_case_count",
        ),
        label="adjudication",
    )
    require(
        type(form["schema_version"]) is int
        and form["schema_version"] == 1
        and form["kind"] == ADJUDICATION_SCHEMA
        and form["authority_verified"] is False,
        "Invalid adjudication schema",
    )
    require(
        form["source_fingerprints"] == packet["source_fingerprints"]
        and form["packet_sha256"] == canonical_digest(packet),
        "Adjudication source packet mismatch",
    )
    reviewer_id_field(form["adjudicator_pseudonym"])
    require(
        form["adjudicator_pseudonym"].casefold()
        not in {first["reviewer_pseudonym"].casefold(), second["reviewer_pseudonym"].casefold()},
        "Adjudicator cannot be one of the initial reviewer pseudonyms",
    )
    require(
        form["method"] == "independent_manual_pdf_inspection"
        and form["independence_attested"] is True,
        "Adjudication requires independently attested manual PDF inspection",
    )
    unresolved = {
        item["case_id"] for item in reconciled if item["resolution"] != "recorded_consensus"
    }
    require(
        type(form["unresolved_case_count"]) is int
        and form["unresolved_case_count"] == len(unresolved),
        "Adjudication unresolved-case count differs",
    )
    decisions = form["decisions"]
    require(
        type(decisions) is list and len(decisions) == len(unresolved),
        "Adjudication must cover the outstanding cases exactly",
    )
    case_by_id = {case["case_id"]: case for case in packet["cases"]}
    seen: set[str] = set()
    for item in decisions:
        d = shape(
            item,
            ("case_id", "relation", "change_kind", "inspection", "note"),
            label="adjudication decision",
        )
        cid = case_id_field(d["case_id"])
        require(cid in unresolved and cid not in seen, "Adjudication case was not unresolved")
        seen.add(cid)
        require(d["relation"] in (*RELATION_LABELS, "unanswered"), "Invalid adjudication relation")
        if len({ref["role"] for ref in case_by_id[cid]["source_references"]}) < 2:
            require(
                d["relation"] in ("unanswered", "insufficient_context", "unreadable_source")
                and d["inspection"] != "both_pages_checked",
                "One-sided adjudication cannot confirm a paired source change",
            )
        require(d["change_kind"] in CHANGE_LABELS, "Invalid adjudication category")
        require(
            d["inspection"]
            in (
                "both_pages_checked",
                "partially_checked",
                "not_checked",
            ),
            "Invalid adjudication inspection",
        )
        clean_note(d["note"])
        if d["relation"] == "material_change":
            require(
                d["change_kind"] not in ("none", "unknown")
                and d["inspection"] == "both_pages_checked",
                "Adjudicated change requires inspected PDF sources",
            )
        elif d["relation"] in ("same_requirement", "unrelated_passages"):
            require(
                d["change_kind"] in ("none", "unknown") and d["inspection"] == "both_pages_checked",
                "Adjudicated no-change requires both pages inspected",
            )
        else:
            require(
                d["change_kind"] == "unknown",
                "Uncertain adjudication must not assign a change category",
            )
    require(seen == unresolved, "Missing adjudication decisions")
    return form


def confusion_matrix(reconciliation: dict[str, Any]) -> dict[str, Any]:
    """Inspect agreement against machine statuses only on resolved human labels.

    This is **not** a real-world accuracy estimate unless source selection,
    reviewer independence and held-out adjudication were independently proven.
    """
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    counted = 0
    skipped = 0
    for row in reconciliation["cases"]:
        machine = row.get("machine_status")
        relation = row.get("agreed_relation")
        if (
            not machine
            or row["resolution"] not in ("recorded_consensus", "recorded_adjudication")
            or relation in (None, *UNRESOLVED_LABELS)
        ):
            skipped += 1
            continue
        counts[machine][relation] += 1
        counted += 1
    return {
        "matrix": {
            status: dict(sorted(values.items())) for status, values in sorted(counts.items())
        },
        "included_cases": counted,
        "excluded_unresolved_or_unmapped": skipped,
        "source_notices_authenticated": False,
        "real_world_accuracy_proven": False,
    }
