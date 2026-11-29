"""Bind fresh relabeling to exact artifacts and the existing evaluation parser."""

from .chat_collection_audit import parse_snapshot, question_page
from .chat_collection_bundle import canonical_json, digest, fail
from .chat_collection_evaluation_audit import LABEL_POLICY, parse_labels
from .chat_collection_relabel import Seed, build_plan, emit_labels, encode_decisions
from .chat_collection_relocation import Coordinate, Pair
from .chat_collection_relocation_adapter import corpus_from_snapshot


def prepare(
    left_raw: bytes, right_raw: bytes, labels_raw: bytes, pairs: tuple[Pair, ...],
):
    left, right = parse_snapshot(left_raw), parse_snapshot(right_raw)
    labels = parse_labels(labels_raw, left)
    seeds = tuple(Seed(label.document_id, label.question, label.include_context, label.label,
                       tuple(Coordinate(label.document_id, row.page, row.ordinal)
                             for row in label.expected)) for label in labels)
    old, new = corpus_from_snapshot(left), corpus_from_snapshot(right)
    plan = build_plan(old, new, digest(labels_raw), seeds, pairs, question_page)
    return plan, right, new, seeds


def plan_from_artifacts(
    left_raw: bytes, right_raw: bytes, labels_raw: bytes, pairs: tuple[Pair, ...],
) -> dict:
    plan, _, _, _ = prepare(left_raw, right_raw, labels_raw, pairs)
    return plan


def checked_plan(plan_raw: bytes, left_raw: bytes, right_raw: bytes,
                 labels_raw: bytes, pairs: tuple[Pair, ...]):
    result = prepare(left_raw, right_raw, labels_raw, pairs)
    if canonical_json(result[0]) != plan_raw:
        fail()
    return result


def decision_template(plan_raw: bytes, left_raw: bytes, right_raw: bytes,
                      labels_raw: bytes, pairs: tuple[Pair, ...]) -> bytes:
    """An empty decision file is pending work, never a completed label set."""
    checked_plan(plan_raw, left_raw, right_raw, labels_raw, pairs)
    return encode_decisions(digest(plan_raw), ())


def apply_decisions(
    plan_raw: bytes, decisions: bytes, left_raw: bytes, right_raw: bytes,
    labels_raw: bytes, pairs: tuple[Pair, ...],
) -> tuple[bytes | None, dict]:
    plan, target_snapshot, target, seeds = checked_plan(
        plan_raw, left_raw, right_raw, labels_raw, pairs,
    )
    output, report = emit_labels(plan, decisions, target, seeds, question_page, LABEL_POLICY)
    if output is not None:
        parsed = parse_labels(output, target_snapshot)
        if len(parsed) != report["relabeled"]:
            fail()
    return output, {
        **report,
        "new_label_coordinates_checked": True,
        "new_label_file_empty": output is None,
        "complete_decision_set": report["undecided"] == 0,
    }


def verify_relabel_output(
    plan_raw: bytes, decisions: bytes, left_raw: bytes, right_raw: bytes,
    labels_raw: bytes, pairs: tuple[Pair, ...], *,
    output_raw: bytes | None, audit_raw: bytes,
) -> dict:
    output, report = apply_decisions(plan_raw, decisions, left_raw, right_raw, labels_raw, pairs)
    if output != output_raw or canonical_json(report) != audit_raw:
        fail()
    return {
        "format": "noticebridge-collection-relabel-output-verification",
        "version": 1,
        "authority_verified": False,
        "answer_accuracy_verified": False,
        "target_label_independence_verified": False,
        "previous_evaluation_reused": False,
        "relabel_output_recomputed": True,
        "audit_sha256": digest(audit_raw),
        "new_labels_sha256": report["new_labels_sha256"],
        "old_labels_sha256": report["old_labels_sha256"],
        "plan_sha256": report["plan_sha256"],
        "decisions_sha256": report["decisions_sha256"],
        "relabeled": report["relabeled"],
        "skipped": report["skipped"],
        "undecided": report["undecided"],
    }
