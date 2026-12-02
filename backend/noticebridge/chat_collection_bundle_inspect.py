"""Bridge a pinned bundle to the existing independent collection auditors."""

from pathlib import Path

from .chat_collection_audit import MAX_PACKET_BYTES, audit_packet, decode, parse_snapshot
from .chat_collection_bundle import BundleError, Check, Inspection
from .chat_collection_evaluation_audit import audit_evaluation, parse_labels
from .chat_collection_overlap import audit_overlap
from .chat_collection_quality_audit import audit_quality
from .chat_collection_question_audit import BRIEF_FORMAT, DIFF_FORMAT, audit_question_artifact
from .chat_collection_reference_audit import audit_reference_index
from .chat_collection_usage_audit import audit_usage


def inspect_collection(artifacts: dict[str, bytes], pdfs: list[Path] | None) -> Inspection:
    raw = artifacts["snapshot"]
    snapshot = parse_snapshot(raw)
    ids = set(snapshot.ids)
    limited = any(
        source.limited or source.missing or source.limited_pages
        or source.processed_pages != source.physical_pages
        for source in snapshot.sources.values()
    )
    checks = [Check("snapshot", review_required=limited)]
    pdf_match = None
    question_turns = None
    packet = artifacts.get("packet")
    if packet is not None:
        result = audit_packet(packet, raw, pdfs)
        pdf_match = result["pdf_byte_set_matches"]
        counts = result["counts"]
        question_turns = counts.get("question_turns", 0)
        review_counts = decode(packet, MAX_PACKET_BYTES)["review_counts"]
        checks.append(Check("packet", review_required=bool(
            counts.get("limited_parts", 0) or counts.get("insufficient_parts", 0)
            or review_counts["needs_followup"] or review_counts["unreviewed"]
        )))
    if "quality" in artifacts:
        quality = audit_quality(artifacts["quality"], raw)
        checks.append(Check("quality", set(quality["source_ids"]) == ids,
                            quality["flagged_fragments"] > 0))
    if "references" in artifacts:
        references = audit_reference_index(artifacts["references"], raw)
        checks.append(Check("references", set(references["source_ids"]) == ids
                            and not references["occurrence_budget_reached"],
                            references["occurrence_budget_reached"]))
    if "overlap" in artifacts:
        overlap = audit_overlap(artifacts["overlap"], raw)
        scope = overlap["scope"]
        checks.append(Check("overlap", set(scope["documentIds"]) == ids
                            and scope["physicalPage"] is None and scope["minimumLength"] == 1))
    if "usage" in artifacts:
        usage = audit_usage(artifacts["usage"], artifacts["packet"], raw)
        checks.append(Check("usage", review_required=usage["counts"]["unmatched"] > 0))
    for role, expected in (("question_brief", BRIEF_FORMAT), ("question_difference", DIFF_FORMAT)):
        if role in artifacts:
            result = audit_question_artifact(artifacts[role], artifacts["packet"], raw)
            if result["artifact_format"] != expected:
                raise BundleError("Incorrect artifact type for bundle role.")
            checks.append(Check(role))
    if "labels" in artifacts:
        # A valid label file is not evidence of independent human labeling.
        parse_labels(artifacts["labels"], snapshot)
        checks.append(Check("labels"))
    for role, expected in (
        ("evaluation", "noticebridge-collection-retrieval-evaluation"),
        ("variants", "noticebridge-collection-question-variants"),
    ):
        if role in artifacts:
            result = audit_evaluation(artifacts[role], artifacts["labels"], raw)
            if result["report_format"] != expected:
                raise BundleError("Incorrect artifact type for bundle role.")
            checks.append(Check(role))
    return Inspection(len(ids), limited, pdf_match, tuple(checks), question_turns)
