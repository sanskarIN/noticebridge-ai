"""Verify both recorded retrieval runs and the exact fresh-label output first."""

from .chat_collection_audit import decode, parse_snapshot
from .chat_collection_bundle import canonical_json, digest, fail
from .chat_collection_evaluation_audit import (
    MAX_EVALUATION_BYTES,
    audit_evaluation,
    parse_labels,
    score,
)
from .chat_collection_relabel import NewLabel, Seed, parse_decisions
from .chat_collection_relabel_adapter import apply_decisions
from .chat_collection_relabel_comparison import (
    CasePair,
    EvidencePin,
    RecordedCase,
    RecordedRun,
    compare_recorded_runs,
)
from .chat_collection_relocation import Coordinate, Pair


def recorded_run(snapshot_raw: bytes, labels_raw: bytes, report_raw: bytes) -> RecordedRun:
    # Existing independent auditor checks exact label hashes, all coordinates,
    # coverage, metrics, and outcomes. Do not admit variant reports here.
    checked = audit_evaluation(report_raw, labels_raw, snapshot_raw)
    if checked["report_format"] != "noticebridge-collection-retrieval-evaluation":
        fail()
    snapshot = parse_snapshot(snapshot_raw)
    labels = parse_labels(labels_raw, snapshot)
    observations = decode(report_raw, MAX_EVALUATION_BYTES)["observations"]
    cases = []
    for label, observation in zip(labels, observations, strict=True):
        result = score(label, snapshot.sources[label.document_id], observation["retrieved"])
        expected = tuple(EvidencePin(Coordinate(label.document_id, row.page, row.ordinal),
                                     row.text_sha256) for row in label.expected)
        seed = Seed(label.document_id, label.question, label.include_context, label.label,
                    tuple(pin.coordinate for pin in expected))
        found = {(row.page, row.ordinal) for row in result.found}
        first = next((rank for rank, row in enumerate(result.retrieved, 1)
                      if (row.page, row.ordinal) in found), None)
        cases.append(RecordedCase(seed, expected, label.page, result.coverage,
                                  len(result.retrieved), len(result.found), first))
    return RecordedRun(snapshot.sha256, digest(labels_raw), digest(report_raw), tuple(cases))


def comparison_from_artifacts(
    left_raw: bytes, right_raw: bytes, old_labels: bytes, new_labels: bytes,
    old_report: bytes, new_report: bytes, relabel_plan: bytes, decisions: bytes,
    relabel_audit: bytes, pairs: tuple[Pair, ...],
) -> dict:
    output, audit = apply_decisions(relabel_plan, decisions, left_raw, right_raw, old_labels, pairs)
    if output is None or output != new_labels or canonical_json(audit) != relabel_audit:
        fail()
    old = recorded_run(left_raw, old_labels, old_report)
    new = recorded_run(right_raw, new_labels, new_report)
    chosen = {row.case_id: row for row in parse_decisions(decisions, digest(relabel_plan))}
    mapping = []
    new_cases = iter(new.cases)
    for row in audit["cases"]:
        if row["state"] != "relabeled":
            continue
        decision = chosen[row["case_id"]]
        if not isinstance(decision, NewLabel):
            fail()
        case = next(new_cases, None)
        if case is None:
            fail()
        if (case.seed.document_id != row["document_id"] or case.seed.question != decision.question
                or case.seed.include_context != decision.include_context
                or case.seed.label != decision.label or case.seed.expected != decision.expected):
            fail()
        mapping.append(CasePair(row["case_id"], case.case_id))
    if next(new_cases, None) is not None:
        fail()
    result = compare_recorded_runs(old, new, tuple(mapping),
        relabel_audit_sha256=digest(relabel_audit))
    return {**result, "both_recorded_metric_audits_performed": True,
            "relabel_output_recomputed": True, "relabel_decisions_sha256": digest(decisions),
            "relabel_plan_sha256": digest(relabel_plan)}


def verify_comparison(report_raw: bytes, *args, **kwargs) -> dict:
    result = comparison_from_artifacts(*args, **kwargs)
    if canonical_json(result) != report_raw:
        fail()
    return {
        "format": "noticebridge-collection-relabel-comparison-audit",
        "version": 1,
        "authority_verified": False,
        "answer_accuracy_verified": False,
        "retrieval_replayed": False,
        "controlled_improvement_verified": False,
        "comparison_recomputed": True,
        "comparison_sha256": digest(report_raw),
        "old_report_sha256": result["old_report_sha256"],
        "new_report_sha256": result["new_report_sha256"],
        "paired_case_count": result["paired_case_count"],
        "drift_counts": result["drift_counts"],
    }
