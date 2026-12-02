"""Export the selected held-out retrieval as an independently checked evaluation."""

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
from .chat_collection_relocation import Coordinate
from .chat_collection_relocation_adapter import corpus_from_snapshot
from .chat_collection_retrieval_experiment import run_experiment


def seeds_for(labels) -> tuple[Seed, ...]:
    return tuple(Seed(label.document_id, label.question, label.include_context, label.label,
                      tuple(Coordinate(label.document_id, fragment.page, fragment.ordinal)
                            for fragment in label.expected)) for label in labels)


def evaluate_experiment(
    development_snapshot: bytes, development_labels: bytes,
    heldout_snapshot: bytes, heldout_labels: bytes, profiles: tuple[str, ...],
) -> tuple[bytes, dict]:
    dev = parse_snapshot(development_snapshot)
    hold = parse_snapshot(heldout_snapshot)
    dev_labels = parse_labels(development_labels, dev)
    hold_labels = parse_labels(heldout_labels, hold)
    result = run_experiment(corpus_from_snapshot(dev), seeds_for(dev_labels),
        corpus_from_snapshot(hold),
                            seeds_for(hold_labels), profiles, question_page)
    observations = [score(label, hold.sources[label.document_id], retrieved.coordinates())
                    for label, retrieved in zip(hold_labels, result.heldout_retrieval, strict=True)]
    evaluation = encode_audit({
        "format": "noticebridge-collection-retrieval-evaluation",
        "version": 1,
        "policy": LABEL_POLICY,
        "authority_verified": False,
        "labels_sha256": digest(heldout_labels),
        "metrics": summarize(observations),
        "observations": [observation.evaluation_wire() for observation in observations],
    })
    verified = audit_evaluation(evaluation, heldout_labels, heldout_snapshot)
    return evaluation, {
        **result.report,
        "development_labels_sha256": digest(development_labels),
        "heldout_labels_sha256": digest(heldout_labels),
        "heldout_evaluation_sha256": digest(evaluation),
        "heldout_evaluation_metrics_recomputed": verified["metrics_recomputed"],
        "heldout_source_coordinates_checked": verified["source_coordinates_checked"],
        "heldout_standard_metrics": verified["metrics"],
    }


def verify_experiment(
    development_snapshot: bytes, development_labels: bytes,
    heldout_snapshot: bytes, heldout_labels: bytes, profiles: tuple[str, ...],
    evaluation: bytes, report: bytes,
) -> dict:
    expected, diagnostics = evaluate_experiment(development_snapshot, development_labels,
                                               heldout_snapshot, heldout_labels, profiles)
    if expected != evaluation or canonical_json(diagnostics) != report:
        fail()
    return {
        "format": "noticebridge-collection-lexical-experiment-verification",
        "version": 1,
        "authority_verified": False,
        "answer_accuracy_verified": False,
        "human_label_independence_verified": False,
        "event_family_disjointness_verified": False,
        "near_duplicate_exclusion_verified": False,
        "experiment_recomputed": True,
        "selected_profile": diagnostics["selected_profile"],
        "selected_config_sha256": diagnostics["selected_config_sha256"],
        "report_sha256": digest(report),
        "heldout_evaluation_sha256": digest(evaluation),
        "heldout_standard_metrics": diagnostics["heldout_standard_metrics"],
    }
