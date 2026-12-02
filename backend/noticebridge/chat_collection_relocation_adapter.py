"""Connect literal relocation to existing independently validated artifacts."""

from .chat_collection_audit import (
    MAX_PACKET_BYTES,
    Snapshot,
    audit_packet,
    decode,
    parse_snapshot,
)
from .chat_collection_bundle import canonical_json, digest, fail
from .chat_collection_evaluation_audit import parse_labels
from .chat_collection_relocation import (
    Coordinate,
    Corpus,
    Document,
    Fragment,
    Pair,
    Reference,
    plan_relocation,
)


def corpus_from_snapshot(snapshot: Snapshot) -> Corpus:
    return Corpus(snapshot.sha256, tuple(
        Document(key, tuple(
            Fragment(Coordinate(key, fragment.page, fragment.ordinal), fragment.text)
            for fragment in source.fragments.values()
        ), not (source.limited or source.missing or source.limited_pages
                or source.processed_pages != source.physical_pages))
        for key, source in snapshot.sources.items()
    ))


def packet_references(packet: bytes, snapshot: bytes) -> list[Reference]:
    audit_packet(packet, snapshot)
    parsed = decode(packet, MAX_PACKET_BYTES)
    references = [Reference(Coordinate(row["document_id"], row["page"], row["ordinal"]),
        "annotation")
                  for row in parsed["review_quotes"]]
    evidence = parsed["evidence_report"]
    if evidence is not None:
        for turn in evidence["questions"]:
            for side in turn["results"]:
                for part in side["parts"]:
                    references.extend(Reference(
                        Coordinate(side["document_id"], row["page"], row["ordinal"]), "citation",
                    ) for row in part["citations"])
    return references


def label_references(labels: bytes, snapshot: Snapshot) -> list[Reference]:
    return [Reference(Coordinate(label.document_id, fragment.page, fragment.ordinal), "label")
            for label in parse_labels(labels, snapshot) for fragment in label.expected]


def relocation_from_artifacts(
    left_raw: bytes, right_raw: bytes, pairs: tuple[Pair, ...], *,
    packet: bytes | None = None, labels: bytes | None = None,
) -> dict:
    if packet is None and labels is None:
        fail()
    left, right = parse_snapshot(left_raw), parse_snapshot(right_raw)
    references = []
    if packet is not None:
        references.extend(packet_references(packet, left_raw))
    if labels is not None:
        references.extend(label_references(labels, left))
    report = plan_relocation(corpus_from_snapshot(left), corpus_from_snapshot(right),
                             pairs, tuple(references))
    return {
        **report,
        "packet_sha256": None if packet is None else digest(packet),
        "labels_sha256": None if labels is None else digest(labels),
        "packet_structural_audit_performed": packet is not None,
        "label_coordinates_checked": labels is not None,
    }


def verify_relocation(
    report: bytes, left_raw: bytes, right_raw: bytes, pairs: tuple[Pair, ...], *,
    packet: bytes | None = None, labels: bytes | None = None,
) -> dict:
    """Recompute exact canonical report bytes; no arbitrary report parsing required."""
    expected = relocation_from_artifacts(left_raw, right_raw, pairs, packet=packet, labels=labels)
    if canonical_json(expected) != report:
        fail()
    return {
        "format": "noticebridge-collection-evidence-relocation-audit",
        "version": 1,
        "authority_verified": False,
        "answer_accuracy_verified": False,
        "semantic_equivalence_verified": False,
        "previous_approval_transferred": False,
        "relocation_recomputed": True,
        "report_sha256": digest(report),
        "left_snapshot_sha256": expected["left_snapshot_sha256"],
        "right_snapshot_sha256": expected["right_snapshot_sha256"],
        "packet_sha256": expected["packet_sha256"],
        "labels_sha256": expected["labels_sha256"],
        "counts": expected["counts"],
        "collision_rows": expected["collision_rows"],
        "truncated_rows": expected["truncated_rows"],
    }


def queue_from_artifacts(
    report_raw: bytes, selections: bytes, left_raw: bytes, right_raw: bytes,
    pairs: tuple[Pair, ...], *, packet: bytes | None = None, labels: bytes | None = None,
    existing_review: bytes | None = None,
) -> tuple[bytes | None, dict]:
    """Recompute the plan, then emit canonical browser-compatible review JSON.

    The existing native review is independently validated against the target
    snapshot. An empty notebook is represented by None, since the existing
    native-review schema deliberately rejects empty entry arrays.
    """
    from .chat_collection_audit import REVIEW_POLICY, encode_audit, parse_reviews
    from .chat_collection_relocation_selection import Review, queue_reviews

    plan = relocation_from_artifacts(left_raw, right_raw, pairs, packet=packet, labels=labels)
    if canonical_json(plan) != report_raw:
        fail()
    target = parse_snapshot(right_raw)
    existing = ()
    if existing_review is not None:
        value = decode(existing_review, 384 * 1024)
        parse_reviews(value, target)
        existing = tuple(Review(
            Coordinate(row["document_id"], row["page"], row["ordinal"]),
            row["text_sha256"], row["status"], row["note"],
        ) for row in value["entries"])
    entries, summary = queue_reviews(plan, selections, corpus_from_snapshot(target), existing)
    output = None
    if entries:
        wire = {
            "format": "noticebridge-collection-native-review",
            "version": 1,
            "policy": REVIEW_POLICY,
            "authority_verified": False,
            "source_ids": target.ids,
            "entries": [entry.wire() for entry in entries],
        }
        parse_reviews(wire, target)
        output = encode_audit(wire)
        if len(output) > 384 * 1024:
            fail()
    return output, {
        **summary,
        "existing_review_sha256": None if existing_review is None else digest(existing_review),
        "output_review_sha256": None if output is None else digest(output),
        "output_review_empty": output is None,
        "output_review_coordinates_checked": True,
    }


def reconcile_from_artifacts(
    report_raw: bytes, first_selection: bytes, second_selection: bytes,
    left_raw: bytes, right_raw: bytes, pairs: tuple[Pair, ...], *,
    packet: bytes | None = None, labels: bytes | None = None,
) -> tuple[bytes, dict]:
    from .chat_collection_relocation_selection import reconcile_selections

    plan = relocation_from_artifacts(left_raw, right_raw, pairs, packet=packet, labels=labels)
    if canonical_json(plan) != report_raw:
        fail()
    return reconcile_selections(plan, first_selection, second_selection)
