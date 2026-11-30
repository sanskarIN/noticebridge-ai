"""Finite-sample uncertainty for *independently labeled* notice comparisons.

This module deliberately separates point estimates from statistical evidence.
A model can achieve 100% observed precision on one positive case, but its
one-sided and two-sided confidence bounds are far from 100%; release gates must
not confuse the observation with proven reliability. Issuer/event families
are kept intact between development and held-out cohorts. Human decisions are
recorded annotations, never signatures of identity or issuer authenticity.

No source PDF quotations, free-text claims, reviewer names, network requests,
model invocations or signed attestations occur in this module. Synthetic
fixtures are for regression only and cannot be used to claim real-world model
performance. All thresholds must be supplied independently of scoring and
are bound to the frozen evaluation data via SHA-256 for reproducibility.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import asdict, dataclass
from typing import Literal

from .review_wire import ReviewWireError, canonical_digest, sha256_field, token_field

DATA_KIND = "noticebridge-private-uncertainty-evidence-set"
PLAN_KIND = "noticebridge-predeclared-uncertainty-plan"
RESULT_KIND = "noticebridge-private-uncertainty-assessment"
DATA_VERSION = 1
MAX_CASES = 20000
MAX_GROUPS = 5000
MAX_ISSUERS = 1000
Z_95 = 1.959963984540054
PARTITIONS = frozenset({"development", "heldout"})
HUMAN = frozenset({"material_change", "same_requirement", "unresolved"})
MACHINE = frozenset({"confirmed_change", "possible_change", "unmatched"})
SOURCE_TYPES = frozenset({"synthetic_fixture", "independently_reviewed"})
TEST_ROLES = ("original_sha256", "revised_sha256")


class UncertaintyEvaluationError(ValueError):
    """Invalid evaluation input. Source text is never included in diagnostics."""


@dataclass(frozen=True)
class EvaluationRow:
    case_id: str
    event_family: str
    issuer_id: str
    original_sha256: str
    revised_sha256: str
    cohort: Literal["development", "heldout"]
    human_result: Literal["material_change", "same_requirement", "unresolved"]
    machine_result: Literal["confirmed_change", "possible_change", "unmatched"]
    ocr_involved: bool
    source_type: Literal["synthetic_fixture", "independently_reviewed"]
    exact_source_replay_recorded: bool


@dataclass(frozen=True)
class UncertaintyThresholds:
    min_heldout_cases: int
    min_event_families: int
    min_source_issuers: int
    min_resolved_fraction: float
    min_confirmed_precision_lower_95: float
    min_material_recall_lower_95: float
    max_unsupported_confirmed: int
    max_ocr_precision_gap: float
    max_group_precision_spread: float
    require_independent_real_sources: bool
    require_all_source_replay: bool


@dataclass(frozen=True)
class Confusion:
    evaluated: int
    true_positive: int
    false_positive: int
    false_negative: int
    true_negative: int
    selective_abstentions: int
    unresolved_human: int


@dataclass(frozen=True)
class Interval:
    numerator: int
    denominator: int
    point: float | None
    lower_95: float | None
    upper_95: float | None


@dataclass(frozen=True)
class Gate:
    name: str
    passed: bool
    observed: int | float | bool | None
    required: int | float | bool
    comparison: str
    reason: str


def _require(condition: object, message: str) -> None:
    if not condition:
        raise UncertaintyEvaluationError(message)


def _shape(raw: object, fields: set[str], label: str) -> dict:
    _require(type(raw) is dict and raw.keys() == fields, f"Invalid {label} fields")
    return raw


def _whole(value: object, label: str, upper: int) -> int:
    _require(type(value) is int and 0 <= value <= upper, f"{label} is not a bounded whole number")
    return value


def _rate(value: object, label: str) -> float:
    _require(
        type(value) in (float, int) and math.isfinite(value) and 0 <= value <= 1,
        f"Invalid {label} threshold",
    )
    return float(value)


def _digest(value: object, label: str) -> str:
    try:
        return sha256_field(value, label=label)
    except ReviewWireError as exc:
        raise UncertaintyEvaluationError(f"Invalid {label} fingerprint") from exc


def _token(value: object, label: str) -> str:
    try:
        return token_field(value, label=label)
    except ReviewWireError as exc:
        raise UncertaintyEvaluationError(f"Invalid {label} token") from exc


def validate_evidence_set(value: object) -> dict:
    """Reject cohort leakage, case duplication and unsafe authority claims."""
    data = _shape(
        value,
        {
            "kind",
            "schema_version",
            "corpus_sha256",
            "split_sha256",
            "rows",
            "issuer_identity_verified",
            "reviewer_identity_authenticated",
            "real_world_accuracy_proven",
            "release_approved",
        },
        "frozen uncertainty evaluation set",
    )
    _require(
        data["kind"] == DATA_KIND
        and type(data["schema_version"]) is int
        and data["schema_version"] == DATA_VERSION,
        "Unsupported uncertainty dataset version",
    )
    _digest(data["corpus_sha256"], "source corpus")
    _digest(data["split_sha256"], "held-out split")
    for field in (
        "issuer_identity_verified",
        "reviewer_identity_authenticated",
        "real_world_accuracy_proven",
        "release_approved",
    ):
        _require(data[field] is False, "Frozen uncertainty data asserts unsupported authority")
    entries = data["rows"]
    _require(
        type(entries) is list and 1 <= len(entries) <= MAX_CASES,
        "Uncertainty dataset case count is invalid",
    )
    case_ids: set[str] = set()
    families: dict[str, set[str]] = defaultdict(set)
    fingerprint_pairs: set[tuple[str, str]] = set()
    issuer_ids: set[str] = set()
    for entry in entries:
        item = _shape(entry, set(EvaluationRow.__dataclass_fields__), "evaluation row")
        key = _token(item["case_id"], "case")
        _require(key not in case_ids, "Duplicate uncertainty evaluation case ID")
        case_ids.add(key)
        family = _token(item["event_family"], "event family")
        issuer = _token(item["issuer_id"], "source issuer")
        issuer_ids.add(issuer)
        old = _digest(item["original_sha256"], "original PDF")
        new = _digest(item["revised_sha256"], "revised PDF")
        _require(old != new, "An unchanged PDF pair is not an evaluation contrast")
        cohort = item["cohort"]
        _require(
            type(cohort) is str and cohort in PARTITIONS,
            "Evaluation cohort must be development or heldout",
        )
        _require(
            type(item["human_result"]) is str and item["human_result"] in HUMAN,
            "Unsupported human evaluation label",
        )
        _require(
            type(item["machine_result"]) is str and item["machine_result"] in MACHINE,
            "Unsupported machine prediction label",
        )
        _require(
            type(item["ocr_involved"]) is bool
            and type(item["exact_source_replay_recorded"]) is bool,
            "Evaluation source coverage flags must be boolean",
        )
        _require(
            type(item["source_type"]) is str and item["source_type"] in SOURCE_TYPES,
            "Unknown evaluation source provenance type",
        )
        families[family].add(cohort)
        _require(
            (old, new) not in fingerprint_pairs,
            "Duplicate PDF pairs cannot inflate held-out case counts",
        )
        fingerprint_pairs.add((old, new))
    _require(
        len(issuer_ids) <= MAX_ISSUERS and len(families) <= MAX_GROUPS,
        "Uncertainty dataset exceeds issuer or event-family limits",
    )
    _require(
        all(len(partitions) == 1 for partitions in families.values()),
        "The same event family appears in development and held-out data",
    )
    return data


def thresholds_from_json(raw: object) -> UncertaintyThresholds:
    keys = set(UncertaintyThresholds.__dataclass_fields__)
    item = _shape(raw, keys, "predeclared statistical thresholds")
    return UncertaintyThresholds(
        min_heldout_cases=_whole(item["min_heldout_cases"], "heldout case minimum", MAX_CASES),
        min_event_families=_whole(item["min_event_families"], "event-family minimum", MAX_GROUPS),
        min_source_issuers=_whole(item["min_source_issuers"], "issuer minimum", MAX_ISSUERS),
        min_resolved_fraction=_rate(item["min_resolved_fraction"], "resolved fraction"),
        min_confirmed_precision_lower_95=_rate(
            item["min_confirmed_precision_lower_95"], "precision lower bound"
        ),
        min_material_recall_lower_95=_rate(
            item["min_material_recall_lower_95"], "recall lower bound"
        ),
        max_unsupported_confirmed=_whole(
            item["max_unsupported_confirmed"], "unsupported confirmation maximum", MAX_CASES
        ),
        max_ocr_precision_gap=_rate(item["max_ocr_precision_gap"], "OCR gap"),
        max_group_precision_spread=_rate(
            item["max_group_precision_spread"], "group precision spread"
        ),
        require_independent_real_sources=_boolean(
            item["require_independent_real_sources"], "independent real source flag"
        ),
        require_all_source_replay=_boolean(
            item["require_all_source_replay"], "source replay requirement"
        ),
    )


def _boolean(value: object, label: str) -> bool:
    _require(type(value) is bool, f"Invalid {label}")
    return value


def default_thresholds() -> UncertaintyThresholds:
    """Illustrative guardrails; not externally validated acceptance criteria."""
    return UncertaintyThresholds(
        min_heldout_cases=30,
        min_event_families=6,
        min_source_issuers=2,
        min_resolved_fraction=0.95,
        min_confirmed_precision_lower_95=0.80,
        min_material_recall_lower_95=0.70,
        max_unsupported_confirmed=0,
        max_ocr_precision_gap=0.15,
        max_group_precision_spread=0.30,
        require_independent_real_sources=True,
        require_all_source_replay=True,
    )


def new_plan(
    evidence_set: dict,
    *,
    thresholds: UncertaintyThresholds | None = None,
    note: str = "Acceptance thresholds must be set before inspecting held-out labels.",
) -> dict:
    root = validate_evidence_set(evidence_set)
    values = thresholds or default_thresholds()
    checked = thresholds_from_json(asdict(values))
    _require(
        type(note) is str
        and 1 <= len(note.strip()) <= 500
        and not any(ord(c) < 32 and c not in "\t\n" for c in note),
        "Predeclared evaluation note is invalid",
    )
    return {
        "kind": PLAN_KIND,
        "schema_version": 1,
        "corpus_sha256": root["corpus_sha256"],
        "split_sha256": root["split_sha256"],
        "dataset_sha256": canonical_digest(root),
        "thresholds": asdict(checked),
        "operator_predeclared": True,
        "note": note.strip(),
        "release_approved": False,
    }


def validate_plan(raw: object, dataset: dict) -> dict:
    data = _shape(
        raw,
        {
            "kind",
            "schema_version",
            "corpus_sha256",
            "split_sha256",
            "dataset_sha256",
            "thresholds",
            "operator_predeclared",
            "note",
            "release_approved",
        },
        "predeclared uncertainty evaluation plan",
    )
    root = validate_evidence_set(dataset)
    _require(
        data["kind"] == PLAN_KIND
        and type(data["schema_version"]) is int
        and data["schema_version"] == 1,
        "Unsupported uncertainty plan version",
    )
    _require(
        data["corpus_sha256"] == root["corpus_sha256"]
        and data["split_sha256"] == root["split_sha256"]
        and data["dataset_sha256"] == canonical_digest(root),
        "Uncertainty plan refers to a different frozen evaluation dataset",
    )
    _require(
        data["operator_predeclared"] is True and data["release_approved"] is False,
        "Uncertainty plan cannot be post-declared or used as release approval",
    )
    _require(
        type(data["note"]) is str and 1 <= len(data["note"]) <= 500,
        "Uncertainty plan note is invalid",
    )
    thresholds_from_json(data["thresholds"])
    return data


def wilson(success: int, total: int, z: float = Z_95) -> Interval:
    """Two-sided Wilson score interval; avoids falsely certain tiny samples."""
    _require(
        type(success) is int and type(total) is int and 0 <= success <= total <= MAX_CASES,
        "Invalid proportion numerator or denominator",
    )
    _require(
        type(z) is float and math.isfinite(z) and 1.0 <= z <= 5.0,
        "Unsupported confidence interval quantile",
    )
    if total == 0:
        return Interval(success, total, None, None, None)
    observed = success / total
    zz = z * z
    denominator = 1 + zz / total
    midpoint = (observed + zz / (2 * total)) / denominator
    margin = z * math.sqrt((observed * (1 - observed) + zz / (4 * total)) / total) / denominator
    return Interval(
        success,
        total,
        round(observed, 8),
        round(max(0.0, midpoint - margin), 8),
        round(min(1.0, midpoint + margin), 8),
    )


def _confusion(rows: list[dict]) -> Confusion:
    counters = Counter()
    for row in rows:
        human, machine = row["human_result"], row["machine_result"]
        if human == "unresolved":
            counters["unresolved_human"] += 1
            continue
        counters["evaluated"] += 1
        positive = human == "material_change"
        matched = machine == "confirmed_change"
        if matched and positive:
            counters["true_positive"] += 1
        elif matched:
            counters["false_positive"] += 1
        elif positive:
            counters["false_negative"] += 1
        else:
            counters["true_negative"] += 1
        if machine != "confirmed_change":
            counters["selective_abstentions"] += 1
    return Confusion(**{name: counters[name] for name in Confusion.__dataclass_fields__})


def _metrics(rows: list[dict]) -> dict:
    outcome = _confusion(rows)
    tp, fp, fn = outcome.true_positive, outcome.false_positive, outcome.false_negative
    precision = wilson(tp, tp + fp)
    recall = wilson(tp, tp + fn)
    abstention = wilson(outcome.selective_abstentions, outcome.evaluated)
    resolved = wilson(outcome.evaluated, len(rows))
    return {
        "cases": len(rows),
        "confusion": asdict(outcome),
        "confirmed_precision": asdict(precision),
        "material_recall": asdict(recall),
        "selective_abstention": asdict(abstention),
        "human_resolution_fraction": asdict(resolved),
        "issuer_identity_verified": False,
        "reviewer_identity_authenticated": False,
        "real_world_accuracy_proven": False,
    }


def _groups(rows: list[dict], label: str) -> list[dict]:
    by_group: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_group[row[label]].append(row)
    return [
        {
            "name": name,
            **_metrics(group),
            "source_type_counts": dict(
                sorted(Counter(row["source_type"] for row in group).items())
            ),
            "ocr_case_count": sum(row["ocr_involved"] for row in group),
        }
        for name, group in sorted(by_group.items())
    ]


def _spread(groups: list[dict]) -> float | None:
    values = [entry["confirmed_precision"]["point"] for entry in groups]
    values = [value for value in values if value is not None]
    if len(values) < 2:
        return None
    return round(max(values) - min(values), 8)


def _gap(ocr: dict, plain: dict) -> float | None:
    a = ocr["confirmed_precision"]["point"]
    b = plain["confirmed_precision"]["point"]
    return round(abs(a - b), 8) if a is not None and b is not None else None


def _gate(name: str, observed: object, required: object, comparison: str, reason: str) -> dict:
    _require(comparison in ("ge", "le", "eq"), "Unknown uncertainty gate comparison")
    if observed is None:
        passed = False
    elif type(required) is bool:
        passed = type(observed) is bool and observed == required
    elif type(observed) in (int, float):
        passed = (
            observed >= required
            if comparison == "ge"
            else observed <= required
            if comparison == "le"
            else observed == required
        )
    else:
        passed = False
    return asdict(Gate(name, passed, observed, required, comparison, reason))


def evaluate_uncertainty(data: dict, plan: dict) -> dict:
    """Evaluate only the frozen held-out cohort and expose finite sample limits."""
    root = validate_evidence_set(data)
    verified = validate_plan(plan, root)
    limit = thresholds_from_json(verified["thresholds"])
    heldout = [row for row in root["rows"] if row["cohort"] == "heldout"]
    development = [row for row in root["rows"] if row["cohort"] == "development"]
    summary = _metrics(heldout)
    groups = _groups(heldout, "event_family")
    issuers = _groups(heldout, "issuer_id")
    ocr_rows = [row for row in heldout if row["ocr_involved"]]
    plain_rows = [row for row in heldout if not row["ocr_involved"]]
    ocr = _metrics(ocr_rows)
    plain = _metrics(plain_rows)
    gap = _gap(ocr, plain)
    spread = _spread(groups)
    source_counts = Counter(row["source_type"] for row in heldout)
    replayed = sum(row["exact_source_replay_recorded"] for row in heldout)
    real_sources = bool(heldout) and source_counts["independently_reviewed"] == len(heldout)
    source_replay = bool(heldout) and replayed == len(heldout)
    unreviewed_confirmed = sum(
        row["human_result"] == "unresolved" and row["machine_result"] == "confirmed_change"
        for row in heldout
    )
    observed_precision = summary["confirmed_precision"]["lower_95"]
    observed_recall = summary["material_recall"]["lower_95"]
    resolved = summary["human_resolution_fraction"]["point"]
    false_positive = summary["confusion"]["false_positive"]
    gates = [
        _gate(
            "minimum_heldout_cases",
            len(heldout),
            limit.min_heldout_cases,
            "ge",
            "More independent held-out cases reduce small-sample uncertainty.",
        ),
        _gate(
            "minimum_event_families",
            len(groups),
            limit.min_event_families,
            "ge",
            "Events must remain separate between development and held-out datasets.",
        ),
        _gate(
            "minimum_issuers",
            len(issuers),
            limit.min_source_issuers,
            "ge",
            "A single source issuer cannot characterize cross-issuer reliability.",
        ),
        _gate(
            "minimum_human_resolved_fraction",
            resolved,
            limit.min_resolved_fraction,
            "ge",
            "Unresolved human labels are excluded from precision and recall.",
        ),
        _gate(
            "confirmed_precision_wilson_lower_95",
            observed_precision,
            limit.min_confirmed_precision_lower_95,
            "ge",
            "Use the 95% Wilson lower bound, not the observed point precision.",
        ),
        _gate(
            "material_change_recall_wilson_lower_95",
            observed_recall,
            limit.min_material_recall_lower_95,
            "ge",
            "Use the 95% Wilson lower bound, not the observed point recall.",
        ),
        _gate(
            "unsupported_confirmed_changes",
            false_positive,
            limit.max_unsupported_confirmed,
            "le",
            "A machine-confirmed change without matching human label is unsupported.",
        ),
        _gate(
            "unreviewed_machine_confirmations",
            unreviewed_confirmed,
            0,
            "le",
            "Never treat a machine-confirmed value as verified when human labeling is unresolved.",
        ),
        _gate(
            "ocr_vs_native_precision_gap",
            gap,
            limit.max_ocr_precision_gap,
            "le",
            "If either subgroup lacks confirmed predictions, the gap is unknown.",
        ),
        _gate(
            "event_family_precision_spread",
            spread,
            limit.max_group_precision_spread,
            "le",
            "Compare more than one event-family precision; absent denominators stay unknown.",
        ),
        _gate(
            "independent_real_sources",
            real_sources if limit.require_independent_real_sources else True,
            True,
            "eq",
            "Synthetic fixtures cannot establish accuracy on genuine notices.",
        ),
        _gate(
            "every_heldout_source_replayed",
            source_replay if limit.require_all_source_replay else True,
            True,
            "eq",
            "PDF byte fingerprints need separately recorded local replay.",
        ),
    ]
    return {
        "kind": RESULT_KIND,
        "schema_version": 1,
        "corpus_sha256": root["corpus_sha256"],
        "split_sha256": root["split_sha256"],
        "dataset_sha256": canonical_digest(root),
        "plan_sha256": canonical_digest(verified),
        "heldout_cases": len(heldout),
        "development_cases_not_scored": len(development),
        "event_family_count": len(groups),
        "issuer_count": len(issuers),
        "grouping_conflicts_detected": 0,
        "heldout_source_type_counts": dict(sorted(source_counts.items())),
        "heldout_source_replay_count": replayed,
        "micro": summary,
        "by_event_family": groups,
        "by_issuer": issuers,
        "ocr": ocr,
        "native_only": plain,
        "ocr_native_precision_gap": gap,
        "event_family_precision_spread": spread,
        "gates": gates,
        "all_declared_gates_passed": all(row["passed"] for row in gates),
        "issuer_identity_verified": False,
        "reviewer_identity_authenticated": False,
        "independent_real_world_accuracy_proven": False,
        "release_approved": False,
        "limitations": [
            "Wilson intervals quantify finite-sample uncertainty, not model calibration.",
            "Recorded human reviews and source fingerprints do not authenticate issuers.",
            "Individually grouped event families may not represent future notice types.",
            "Synthetic regression rows cannot be treated as held-out real-world performance.",
            "Passing declared thresholds never grants publication or deployment approval.",
        ],
    }


def evaluation_summary(result: dict) -> dict:
    _require(
        type(result) is dict and result.get("kind") == RESULT_KIND,
        "Uncertainty assessment is not supported",
    )
    for key in (
        "issuer_identity_verified",
        "reviewer_identity_authenticated",
        "independent_real_world_accuracy_proven",
        "release_approved",
    ):
        _require(result.get(key) is False, "Uncertainty assessment asserts authority")
    return {
        "kind": "noticebridge-uncertainty-summary",
        "corpus_sha256": result["corpus_sha256"],
        "split_sha256": result["split_sha256"],
        "plan_sha256": result["plan_sha256"],
        "heldout_cases": result["heldout_cases"],
        "event_family_count": result["event_family_count"],
        "issuer_count": result["issuer_count"],
        "confirmed_precision": deepcopy(result["micro"]["confirmed_precision"]),
        "material_change_recall": deepcopy(result["micro"]["material_recall"]),
        "unresolved_human": result["micro"]["confusion"]["unresolved_human"],
        "failed_gates": [item["name"] for item in result["gates"] if not item["passed"]],
        "issuer_identity_verified": False,
        "reviewer_identity_authenticated": False,
        "real_world_accuracy_proven": False,
        "release_approved": False,
    }


def verify_evaluation(raw: object, data: dict, plan: dict) -> dict:
    """Recompute all thresholds and confidence intervals from frozen input."""
    expected = evaluate_uncertainty(data, plan)
    _require(
        type(raw) is dict and raw == expected,
        "Uncertainty assessment differs from frozen dataset and plan",
    )
    return expected
