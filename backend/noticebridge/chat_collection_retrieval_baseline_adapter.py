"""Execute lexical retrieval and export the existing private evaluation schema."""

from .chat_collection_audit import encode_audit, parse_snapshot, question_page
from .chat_collection_bundle import canonical_json, digest, fail
from .chat_collection_evaluation_audit import (
    LABEL_POLICY,
    audit_evaluation,
    parse_labels,
    score,
    summarize,
)
from .chat_collection_relabel import Seed
from .chat_collection_relabel_comparison import cohort, pair_row, validate_run
from .chat_collection_relabel_comparison_adapter import recorded_run
from .chat_collection_relocation import Coordinate
from .chat_collection_relocation_adapter import corpus_from_snapshot
from .chat_collection_retrieval_baseline import Config, config_sha256, run_baseline


def evaluate_baseline(snapshot_raw: bytes, labels_raw: bytes, config: Config | None =
    None) -> tuple[bytes, dict]:
    """Run actual independent ranking, then cross-check with the established auditor."""
    if config is None:
        config = Config()
    snapshot = parse_snapshot(snapshot_raw)
    labels = parse_labels(labels_raw, snapshot)
    seeds = tuple(Seed(label.document_id, label.question, label.include_context, label.label,
                       tuple(Coordinate(label.document_id, row.page, row.ordinal)
                             for row in label.expected)) for label in labels)
    retrieved, report = run_baseline(corpus_from_snapshot(snapshot), seeds, question_page, config)
    observations = [score(label, snapshot.sources[label.document_id], result.coordinates())
                    for label, result in zip(labels, retrieved, strict=True)]
    evaluation = encode_audit({
        "format": "noticebridge-collection-retrieval-evaluation",
        "version": 1,
        "policy": LABEL_POLICY,
        "authority_verified": False,
        "labels_sha256": digest(labels_raw),
        "metrics": summarize(observations),
        "observations": [observation.evaluation_wire() for observation in observations],
    })
    checked = audit_evaluation(evaluation, labels_raw, snapshot_raw)
    return evaluation, {
        **report,
        "labels_sha256": digest(labels_raw),
        "evaluation_sha256": digest(evaluation),
        "config_sha256": config_sha256(config),
        "evaluation_metrics_recomputed": checked["metrics_recomputed"],
        "source_coordinates_checked": checked["source_coordinates_checked"],
        "human_label_independence_verified": False,
        "metrics": checked["metrics"],
    }


def verify_baseline(
    snapshot_raw: bytes, labels_raw: bytes, evaluation: bytes, diagnostics: bytes,
    config: Config | None = None,
) -> dict:
    computed, report = evaluate_baseline(snapshot_raw, labels_raw, config)
    if computed != evaluation or canonical_json(report) != diagnostics:
        fail()
    return {
        "format": "noticebridge-collection-lexical-baseline-verification",
        "version": 1,
        "authority_verified": False,
        "answer_accuracy_verified": False,
        "browser_ranker_replayed": False,
        "native_extraction_replayed": False,
        "independent_lexical_retrieval_replayed": True,
        "evaluation_sha256": digest(evaluation),
        "diagnostics_sha256": digest(diagnostics),
        "snapshot_sha256": report["snapshot_sha256"],
        "labels_sha256": report["labels_sha256"],
        "config_sha256": report["config_sha256"],
        "case_count": report["case_count"],
        "metrics": report["metrics"],
    }


def compare_baseline(
    snapshot_raw: bytes, labels_raw: bytes, baseline_evaluation: bytes,
    diagnostics: bytes, alternative_evaluation: bytes, config: Config | None = None,
) -> dict:
    """Compare on exact same native and label bytes without replaying the alternative ranker."""
    verification = verify_baseline(snapshot_raw, labels_raw, baseline_evaluation,
        diagnostics, config)
    old = recorded_run(snapshot_raw, labels_raw, baseline_evaluation)
    new = recorded_run(snapshot_raw, labels_raw, alternative_evaluation)
    a, b = validate_run(old), validate_run(new)
    if (old.snapshot_sha256 != new.snapshot_sha256 or old.labels_sha256 != new.labels_sha256
            or a.keys() != b.keys()):
        fail()
    rows = []
    for key, left in a.items():
        right = b[key]
        row = pair_row(left, right, True)
        if not row["same_snapshot_and_label_definition"]:
            fail()
        rows.append((left, right, row))
    return {
        "format": "noticebridge-collection-lexical-baseline-comparison",
        "version": 1,
        "policy": \
            "Same pinned labels and native corpus; alternative ranking execution not verified.",
        "authority_verified": False,
        "answer_accuracy_verified": False,
        "human_label_independence_verified": False,
        "controlled_improvement_verified": False,
        "native_extraction_replayed": False,
        "independent_lexical_retrieval_replayed": True,
        "alternative_retrieval_replayed": False,
        "snapshot_sha256": old.snapshot_sha256,
        "labels_sha256": old.labels_sha256,
        "baseline_evaluation_sha256": old.report_sha256,
        "alternative_evaluation_sha256": new.report_sha256,
        "baseline_diagnostics_sha256": verification["diagnostics_sha256"],
        "config_sha256": verification["config_sha256"],
        "same_pinned_inputs": True,
        "paired_case_count": len(rows),
        "summary": cohort(rows),
        "cases": [row for _, _, row in rows],
    }
