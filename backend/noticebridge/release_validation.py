"""Strict checks for imported independent-review reconciliations.

The reconciliation is self-recorded evidence, not human-identity or issuer
verification. Structural checks prevent fabricated summary counters, swapped
PDF roles, duplicate review cases and self-certifying statuses from silently
passing the release evaluation. An adversary with control of every input can
still fabricate the entire dataset; the release owner must inspect originals.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from .corpus_registry import CorpusRegistry
from .review_packets import CHANGE_LABELS, RELATION_LABELS
from .review_reconcile import RECONCILIATION_SCHEMA, UNRESOLVED_LABELS
from .review_wire import sha256_field

CASE_ID = re.compile(r"^case-[0-9a-f]{24}$", re.ASCII)
FINDING_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$", re.ASCII)
RESOLUTION = frozenset(
    {
        "recorded_consensus",
        "consensus_uncertain",
        "reviewer_disagreement",
        "recorded_adjudication",
        "adjudicated_uncertain",
    }
)
MACHINE_STATUSES = frozenset(
    {
        "confirmed_change",
        "possible_change",
        "contradiction",
        "missing_information",
    }
)
CATEGORIES = frozenset(
    {
        "deadline", "exam_date", "correction_window", "fee", "vacancy",
        "time", "eligibility", "instruction", "general",
    }
)
METHODS = frozenset({"deterministic", "semantic_proposal", "explicit_amendment"})
MAX_REVIEW_CASES = 4000


class ReconciliationError(ValueError):
    """Quote-free rejection of contradictory imported review reports."""


def _check(condition: bool, message: str):
    if not condition:
        raise ReconciliationError(message)


def _exact(record: object, keys: set[str], name: str) -> dict[str, Any]:
    _check(type(record) is dict and record.keys() == keys, f"Invalid {name} schema")
    return record


def _bounded(value: object, max_value: int, name: str) -> int:
    _check(type(value) is int and 0 <= value <= max_value, f"Invalid {name} counter")
    return value


def _rate(value: object, name: str, *, optional: bool = False) -> float | None:
    if optional and value is None:
        return None
    _check(
        type(value) in (float, int) and math.isfinite(value) and -1 <= value <= 1,
        f"Invalid {name} agreement metric",
    )
    return float(value)


def _validate_source_pair(fingerprints: dict[str, Any], registry: CorpusRegistry) -> None:
    old_hash = sha256_field(fingerprints["original"], label="original PDF fingerprint")
    new_hash = sha256_field(fingerprints["revised"], label="revised PDF fingerprint")
    pair = [
        source
        for source in registry.sources
        if source.cohort == "holdout" and source.sha256 in {old_hash, new_hash}
    ]
    # The same bytes cannot represent two independent revision roles.
    _check(old_hash != new_hash, "Original and revised PDF fingerprints must differ")
    old = [item for item in pair if item.sha256 == old_hash and item.notice_role == "original"]
    new = [item for item in pair if item.sha256 == new_hash and item.notice_role == "revised"]
    _check(bool(old) and bool(new), "Review pair is not registered as held-out revisions")
    _check(
        any(
            a.issuer_id == b.issuer_id and a.event_family == b.event_family
            for a in old
            for b in new
        ),
        "Review PDF pair does not share a declared event family",
    )


def _labels(item: object, reviewers: tuple[str, str]) -> list[tuple[str, str]]:
    rows = item["reviewer_labels"]
    _check(type(rows) is list and len(rows) == 2, "Expected two reviewer labels per case")
    result = []
    for row in rows:
        _exact(row, {"reviewer", "relation", "change_kind"}, "reviewer label")
        _check(
            type(row["reviewer"]) is str and row["reviewer"] in reviewers,
            "Review label references an unknown reviewer",
        )
        _check(
            type(row["relation"]) is str and row["relation"] in RELATION_LABELS,
            "Unsupported human relation label",
        )
        _check(
            type(row["change_kind"]) is str and row["change_kind"] in CHANGE_LABELS,
            "Unsupported human change kind",
        )
        if row["relation"] == "material_change":
            _check(
                row["change_kind"] not in ("none", "unknown"),
                "Material change requires an explicit change kind",
            )
        else:
            _check(row["change_kind"] == "none", "Nonchange relation uses invalid change kind")
        result.append((row["reviewer"], row["relation"], row["change_kind"]))
    _check(
        {row[0] for row in result} == set(reviewers),
        "Review case has duplicate or missing reviewer labels",
    )
    return [(row[1], row[2]) for row in result]


def _case(record: object, reviewers: tuple[str, str]) -> tuple[dict, list[tuple[str, str]]]:
    fields = {
        "case_id",
        "resolution",
        "agreed_relation",
        "agreed_change_kind",
        "source_roles",
        "reviewer_labels",
        "authority_verified",
        "source_notices_authenticated",
        "coordinator_finding_id",
        "machine_status",
        "machine_category",
        "machine_match_method",
    }
    if type(record) is dict and "adjudicator_pseudonym" in record:
        fields.add("adjudicator_pseudonym")
    entry = _exact(record, fields, "review case")
    _check(
        type(entry["case_id"]) is str and CASE_ID.fullmatch(entry["case_id"]) is not None,
        "Invalid review case identifier",
    )
    _check(
        entry["authority_verified"] is False and entry["source_notices_authenticated"] is False,
        "Human review case claims unverified issuer authority",
    )
    roles = entry["source_roles"]
    _check(
        type(roles) is list and roles in (["original"], ["revised"], ["original", "revised"]),
        "Review case has invalid source roles",
    )
    _check(
        type(entry["resolution"]) is str and entry["resolution"] in RESOLUTION,
        "Review case has an unsupported resolution",
    )
    _check(
        type(entry["coordinator_finding_id"]) is str
        and FINDING_ID.fullmatch(entry["coordinator_finding_id"]) is not None,
        "Case is missing a coordinator finding mapping",
    )
    _check(
        entry["machine_status"] in MACHINE_STATUSES
        and entry["machine_category"] in CATEGORIES
        and entry["machine_match_method"] in METHODS,
        "Review case has unsupported machine metadata",
    )
    labels = _labels(entry, reviewers)
    relation = entry["agreed_relation"]
    kind = entry["agreed_change_kind"]
    state = entry["resolution"]
    if state in ("recorded_consensus", "consensus_uncertain"):
        _check(labels[0] == labels[1], "Consensual label differs between reviewers")
        _check(
            relation == labels[0][0] and kind == labels[0][1],
            "Recorded consensus differs from reviewer labels",
        )
        _check(
            (relation in UNRESOLVED_LABELS) == (state == "consensus_uncertain"),
            "Ambiguous consensus has unsupported resolution",
        )
    elif state == "reviewer_disagreement":
        _check(labels[0] != labels[1], "Review disagreement has identical labels")
        _check(
            relation is None and kind is None,
            "Unresolved disagreement cannot specify a resolved label",
        )
    else:
        _check(
            type(entry.get("adjudicator_pseudonym")) is str
            and entry["adjudicator_pseudonym"].casefold()
            not in {name.casefold() for name in reviewers},
            "Adjudicator pseudonym must be distinct",
        )
        _check(
            type(relation) is str
            and relation in RELATION_LABELS
            and type(kind) is str
            and kind in CHANGE_LABELS,
            "Adjudicated case has invalid final label",
        )
        _check(
            (relation in UNRESOLVED_LABELS) == (state == "adjudicated_uncertain"),
            "Adjudication resolution contradicts final label",
        )
    if relation == "material_change":
        _check(
            roles == ["original", "revised"],
            "Single-sided evidence cannot support a material change",
        )
        _check(kind not in ("none", "unknown"), "Material change kind cannot be empty")
    if relation not in ("material_change", None):
        _check(kind == "none", "Nonchange judgment has an inconsistent change kind")
    return entry, labels


def _agreement_report(report: dict, labels: list[list[tuple[str, str]]]) -> None:
    expected_fields = {
        "cases",
        "exact_relation_agreements",
        "exact_label_agreements",
        "observed_relation_agreement",
        "chance_relation_agreement",
        "cohen_kappa",
        "ambiguous_cases",
        "agreement_without_confidence",
    }
    metrics = _exact(report["agreement_metrics"], expected_fields, "agreement metrics")
    count = len(labels)
    _check(
        _bounded(metrics["cases"], MAX_REVIEW_CASES, "agreement cases") == count,
        "Reported human agreement case count differs from review data",
    )
    relations = sum(a[0] == b[0] for a, b in labels)
    exact = sum(a == b for a, b in labels)
    uncertain = sum(a[0] in UNRESOLVED_LABELS or b[0] in UNRESOLVED_LABELS for a, b in labels)
    _check(
        _bounded(metrics["exact_relation_agreements"], count, "relation agreements") == relations,
        "Human relation agreement counter contradicts review labels",
    )
    _check(
        _bounded(metrics["exact_label_agreements"], count, "label agreements") == exact,
        "Human label agreement counter contradicts review labels",
    )
    _check(
        _bounded(metrics["ambiguous_cases"], count, "ambiguous cases") == uncertain,
        "Ambiguous human review count contradicts review labels",
    )
    _check(
        metrics["agreement_without_confidence"] is True,
        "Self-recorded reviewer agreement is not calibrated confidence",
    )
    if count == 0:
        _check(
            metrics["observed_relation_agreement"] is None
            and metrics["chance_relation_agreement"] is None
            and metrics["cohen_kappa"] is None,
            "An empty review batch cannot declare agreement",
        )
        return
    observed = round(relations / count, 6)
    before = Counter(a[0] for a, b in labels)
    after = Counter(b[0] for a, b in labels)
    unrounded_observed = relations / count
    unrounded_chance = sum(before[r] * after[r] for r in RELATION_LABELS) / count**2
    chance = round(unrounded_chance, 6)
    kappa = (
        None
        if unrounded_chance == 1
        else round((unrounded_observed - unrounded_chance) / (1 - unrounded_chance), 6)
    )
    for key, expected in (
        ("observed_relation_agreement", observed),
        ("chance_relation_agreement", chance),
        ("cohen_kappa", kappa),
    ):
        actual = _rate(metrics[key], key, optional=True)
        _check(actual == expected, f"Human {key} differs from recorded assessments")


def validate_reconciliation(report: object, registry: CorpusRegistry) -> dict[str, Any]:
    """Validate summary counts, source provenance and self-attested reviewer labels."""
    fields = {
        "schema_version",
        "kind",
        "source_fingerprints",
        "authority_verified",
        "packet_sha256",
        "reviewer_pseudonyms",
        "review_submission_fingerprints",
        "coordinator_key_included",
        "adjudication_included",
        "adjudicated_cases",
        "agreement_metrics",
        "resolution_counts",
        "case_count",
        "unresolved_cases",
        "independent_human_identity_verified",
        "source_notices_authenticated",
        "limitations",
        "cases",
    }
    record = _exact(report, fields, "reconciled review")
    _check(
        record["kind"] == RECONCILIATION_SCHEMA
        and type(record["schema_version"]) is int
        and record["schema_version"] == 1,
        "Unsupported reconciliation protocol",
    )
    _check(
        record["authority_verified"] is False
        and record["independent_human_identity_verified"] is False
        and record["source_notices_authenticated"] is False,
        "Reconciliation cannot authenticate publisher or reviewer identities",
    )
    _check(
        record["coordinator_key_included"] is True
        and type(record["adjudication_included"]) is bool,
        "Reconciliation needs a private coordinator mapping",
    )
    source_hashes = _exact(
        record["source_fingerprints"], {"original", "revised"}, "source fingerprint"
    )
    _validate_source_pair(source_hashes, registry)
    sha256_field(record["packet_sha256"], label="review packet SHA")
    names = record["reviewer_pseudonyms"]
    _check(
        type(names) is list
        and len(names) == 2
        and all(type(x) is str and 3 <= len(x) <= 64 for x in names)
        and names[0].casefold() != names[1].casefold()
        and names == sorted(names),
        "Reconciliation must have two distinct reviewer pseudonyms",
    )
    fingerprints = record["review_submission_fingerprints"]
    _check(
        type(fingerprints) is list
        and len(fingerprints) == 2
        and all(type(x) is str and len(x) == 64 for x in fingerprints)
        and fingerprints == sorted(fingerprints),
        "Invalid reviewer submission fingerprints",
    )
    for digest in fingerprints:
        sha256_field(digest, label="reviewer submission fingerprint")
    _check(
        type(record["limitations"]) is list
        and 1 <= len(record["limitations"]) <= 8
        and all(type(x) is str and 5 <= len(x) <= 300 for x in record["limitations"]),
        "Missing human review limitations",
    )
    count = _bounded(record["case_count"], MAX_REVIEW_CASES, "review cases")
    cases = record["cases"]
    _check(
        type(cases) is list and len(cases) == count,
        "Review case count differs from stored source judgments",
    )
    seen: set[str] = set()
    labels: list[list[tuple[str, str]]] = []
    resolutions: Counter[str] = Counter()
    for raw in cases:
        case, decisions = _case(raw, tuple(names))
        key = case["case_id"]
        _check(key not in seen, "Duplicate review case identifier")
        seen.add(key)
        labels.append(decisions)
        resolutions[case["resolution"]] += 1
    _agreement_report(record, labels)
    expected_counts = dict(sorted(resolutions.items()))
    _check(
        type(record["resolution_counts"]) is dict
        and record["resolution_counts"] == expected_counts,
        "Reported case resolution counts do not match review judgments",
    )
    unresolved = sum(
        resolutions[key]
        for key in ("reviewer_disagreement", "consensus_uncertain", "adjudicated_uncertain")
    )
    adjudicated = resolutions["recorded_adjudication"] + resolutions["adjudicated_uncertain"]
    _check(
        _bounded(record["unresolved_cases"], count, "unresolved review cases") == unresolved,
        "Unresolved case count differs from stored review labels",
    )
    _check(
        _bounded(record["adjudicated_cases"], count, "adjudicated review cases") == adjudicated,
        "Adjudicated case count differs from stored final labels",
    )
    _check(
        not adjudicated or record["adjudication_included"],
        "Adjudicated judgment requires an explicit adjudication record",
    )
    return record
