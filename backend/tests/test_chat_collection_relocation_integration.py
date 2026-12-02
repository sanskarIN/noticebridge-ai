"""Integration against the repository's actual structural packet and label auditors."""

import copy
import json

import pytest
from test_chat_collection_audit import artifacts as artifacts
from test_chat_collection_audit import encode

from noticebridge import chat_collection_audit as audit
from noticebridge import chat_collection_bundle as bundle
from noticebridge import chat_collection_relocation as move
from noticebridge import chat_collection_relocation_adapter as adapter
from noticebridge import chat_collection_relocation_cli as cli
from noticebridge import chat_collection_relocation_review_cli as review_cli
from noticebridge import chat_collection_relocation_selection as select
from noticebridge.chat_collection_evaluation_audit import LABEL_POLICY


@pytest.fixture
def relocation(artifacts):
    snapshot, packet, _ = artifacts
    old = encode(snapshot)
    left = audit.parse_snapshot(old)
    right = copy.deepcopy(snapshot)
    first = next(item["sources"][0] for item in right["sources"]
                 if item["sources"][0]["sha256"] == packet["review_quotes"][0]["document_id"])
    old_id = first["sha256"]
    new_id = "f" * 64
    first["sha256"] = new_id
    for passage in first["passages"]:
        passage["ordinal"] += 1
    right["sources"].sort(key=lambda item: item["sources"][0]["sha256"])
    new = encode(right)
    pairs = tuple(move.Pair(key, new_id if key == old_id else key) for key in left.ids)
    labels = encode({
        "format": "noticebridge-collection-retrieval-labels",
        "version": 1,
        "policy": LABEL_POLICY,
        "authority_verified": False,
        "source_ids": left.ids,
        "cases": [{
            "document_id": old_id,
            "question": "Application fee on page 1?",
            "include_context": False,
            "label": "evidence",
            "note": "Private original evaluation note",
            "expected": [{"page": 1, "ordinal": 1,
                          "text_sha256": left.sources[old_id].fragments[(1, 1)].text_sha256}],
        }],
    })
    return old, new, encode(packet), labels, pairs, old_id, new_id


def plan_for(relocation):
    left, right, packet, labels, pairs, _, _ = relocation
    return adapter.relocation_from_artifacts(left, right, pairs, packet=packet, labels=labels)


def test_real_packet_citations_annotations_and_labels_grouped(relocation):
    report = plan_for(relocation)
    left, right, packet, labels, pairs, old_id, new_id = relocation
    assert report["packet_structural_audit_performed"]
    assert report["label_coordinates_checked"]
    row = next(row for row in report["rows"] if row["source"]["document_id"] == old_id)
    assert row["reference_counts"] == {"annotation": 1, "citation": 1, "label": 1}
    assert row["state"] == "unique_literal"
    assert row["candidates"] == [move.Coordinate(new_id, 1, 2).wire()]
    raw = bundle.canonical_json(report)
    assert b"INR" not in raw
    assert b"Private" not in raw
    assert adapter.verify_relocation(raw, left, right, pairs, packet=packet, labels=labels)[
        "relocation_recomputed"]


def test_saved_fabricated_plan_rejected_even_if_valid_json(relocation):
    left, right, packet, labels, pairs, _, _ = relocation
    report = plan_for(relocation)
    report["rows"][0]["candidate_count"] += 1
    with pytest.raises(bundle.BundleError):
        adapter.verify_relocation(bundle.canonical_json(report), left, right, pairs,
                                  packet=packet, labels=labels)


def test_queue_produces_native_review_accepted_by_existing_parser(relocation):
    left, right, packet, labels, pairs, old_id, new_id = relocation
    raw = bundle.canonical_json(plan_for(relocation))
    choices = select.selection_bytes(bundle.digest(raw), (select.Decision(
        move.Coordinate(old_id, 1, 1), move.Coordinate(new_id, 1, 2),
    ),))
    review, summary = adapter.queue_from_artifacts(raw, choices, left, right, pairs,
                                                   packet=packet, labels=labels)
    assert summary["queued"] == 1
    target = audit.parse_snapshot(right)
    quotes, counts = audit.parse_reviews(json.loads(review), target)
    assert counts["needs_followup"] == 1
    assert quotes[0]["note"] == ""
    assert quotes[0]["document_id"] == new_id
    assert quotes[0]["ordinal"] == 2
    assert quotes[0]["native_text"] == "Application fee: INR 500"
    repeated, summary = adapter.queue_from_artifacts(raw, choices, left, right, pairs,
                                                     packet=packet, labels=labels, \
                                                         existing_review=review)
    assert repeated == review
    assert summary["already_present"] == 1
    assert summary["queued"] == 0


def test_no_selection_emits_no_empty_invalid_review(relocation):
    left, right, packet, labels, pairs, _, _ = relocation
    raw = bundle.canonical_json(plan_for(relocation))
    choices = select.selection_bytes(bundle.digest(raw), ())
    review, summary = adapter.queue_from_artifacts(raw, choices, left, right, pairs,
                                                   packet=packet, labels=labels)
    assert review is None
    assert summary["output_review_empty"]


def test_actual_cli_plan_verify_and_queue(relocation, tmp_path):
    left, right, packet, labels, pairs, old_id, new_id = relocation
    paths = [tmp_path / name for name in ("left.json", "right.json", "packet.json", "labels.json")]
    for path, value in zip(paths, (left, right, packet, labels), strict=True):
        path.write_bytes(value)
    inputs = [str(paths[0]), str(paths[1])]
    flags = ["--packet", str(paths[2]), "--labels", str(paths[3])]
    for pair in pairs:
        flags.extend(["--pair", pair.left, pair.right])
    plan = tmp_path / "plan.json"
    result = tmp_path / "verification.json"
    assert cli.main(["plan", *inputs, *flags, "--output", str(plan)]) == 0
    assert cli.main(["verify", *inputs, str(plan), *flags, "--output", str(result)]) == 0
    selection = tmp_path / "selection.json"
    selection.write_bytes(select.selection_bytes(bundle.digest(plan.read_bytes()), (select.Decision(
        move.Coordinate(old_id, 1, 1), move.Coordinate(new_id, 1, 2),
    ),)))
    destination = tmp_path / "review"
    args = ["queue", *inputs, str(plan), str(selection), str(destination), *flags]
    assert review_cli.main(args) == 0
    assert review_cli.main(args) == 2
    assert json.loads((destination / "audit.json").read_bytes())["queued"] == 1
    assert (destination / "review.json").exists()
