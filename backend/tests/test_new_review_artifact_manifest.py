"""Private evidence inventory of new human-review protocol artifacts."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from noticebridge.evidence_manifest import (
    EvidenceManifestError,
    create_manifest,
    validate_manifest,
    verify_manifest,
)
from noticebridge.review_journal import append_event, new_journal
from noticebridge.review_rounds import assess_round_submissions, make_rounds
from noticebridge.review_wire import canonical_bytes

SOURCE = Path(__file__).resolve().parents[2] / "devtools/review/synthetic-packet.json"


@pytest.fixture
def material(tmp_path):
    packet = json.loads(SOURCE.read_text())
    journal = new_journal(packet, "Reviewer_001")
    selected = packet["cases"][0]["case_id"]
    journal = append_event(
        journal, packet, action="note", case_id=selected, payload={"note": "Rechecked the PDF page"}
    )
    plan, rounds = make_rounds(packet, ["Reviewer_001", "Reviewer_002"], max_cases=2)
    assessment = assess_round_submissions(plan, packet, rounds, [None] * len(rounds))
    samples = [
        ("review_journal", journal),
        ("review_round_plan", plan),
        ("review_round_assessment", assessment),
    ]
    paths = []
    for index, (role, item) in enumerate(samples):
        target = tmp_path / f"artifact-{index}.json"
        target.write_bytes(canonical_bytes(item) + b"\n")
        paths.append((role, target))
    return paths


def test_new_review_artifacts_inventory_without_source_quotes(material):
    inventory = create_manifest(material)
    assert len(inventory["entries"]) == 3
    assert inventory["issuer_identity_verified"] is False
    assert inventory["reviewer_identity_verified"] is False
    assert inventory["release_approved"] is False
    assert inventory["manifest_sha256"]
    assert validate_manifest(inventory) == inventory
    assert verify_manifest(inventory, material)["hashes_rechecked"] is True
    assert "Rechecked the PDF page" not in json.dumps(inventory)
    assert "Application deadline" not in json.dumps(inventory)


def test_manifest_records_original_packet_reference(material):
    manifest = create_manifest(material)
    entries = {entry["role"]: entry for entry in manifest["entries"]}
    journal = entries["review_journal"]
    rounds = entries["review_round_plan"]
    assessment = entries["review_round_assessment"]
    assert "packet_sha256" in journal["related_digests"]
    assert "root_packet_sha256" in rounds["related_digests"]
    assert "root_packet_sha256" in assessment["related_digests"]
    assert "plan_sha256" in assessment["related_digests"]
    assert all(entry["identity_authenticated"] is False for entry in entries.values())


@pytest.mark.parametrize(
    ("role", "field", "value"),
    [
        ("review_journal", "journal_chain_is_a_signature", True),
        ("review_journal", "reviewer_identity_authenticated", True),
        ("review_journal", "human_review_only", False),
        ("review_round_plan", "source_authority_verified", True),
        ("review_round_plan", "machine_predictions_used_for_assignment", True),
        ("review_round_assessment", "real_world_accuracy_proven", True),
        ("review_round_assessment", "release_approved", True),
    ],
)
def test_artifact_self_certification_is_refused(material, role, field, value):
    entry = next(path for current, path in material if current == role)
    raw = json.loads(entry.read_text())
    raw[field] = value
    entry.write_bytes(canonical_bytes(raw))
    with pytest.raises(EvidenceManifestError):
        create_manifest(material)


def test_modified_journal_event_is_rejected_without_packet(material):
    entry = next(path for role, path in material if role == "review_journal")
    raw = json.loads(entry.read_text())
    raw["events"][0]["payload"]["note"] = "Tampered private note"
    entry.write_bytes(canonical_bytes(raw))
    with pytest.raises(EvidenceManifestError, match="digest"):
        create_manifest(material)


def test_changed_journal_head_is_rejected(material):
    entry = next(path for role, path in material if role == "review_journal")
    raw = json.loads(entry.read_text())
    raw["head_sha256"] = "0" * 64
    entry.write_bytes(canonical_bytes(raw))
    with pytest.raises(EvidenceManifestError, match="head"):
        create_manifest(material)


def test_changed_round_plan_is_detected_during_manifest_verification(material):
    original = create_manifest(material)
    entry = next(path for role, path in material if role == "review_round_plan")
    payload = json.loads(entry.read_text())
    payload["seed"] = "different"
    entry.write_bytes(canonical_bytes(payload))
    with pytest.raises(EvidenceManifestError):
        verify_manifest(original, material)


def test_inventory_digest_cannot_be_modified_without_rejection(material):
    original = create_manifest(material)
    tampered = copy.deepcopy(original)
    tampered["manifest_sha256"] = "0" * 64
    with pytest.raises(EvidenceManifestError):
        validate_manifest(tampered)


def test_source_correction_ledger_fingerprints_and_event_chain_are_inventoried(tmp_path):
    from noticebridge.source_corrections import append_correction, empty_ledger

    packet = json.loads(SOURCE.read_text())
    sample = empty_ledger(packet)
    sample = append_correction(
        sample,
        packet,
        action="flag",
        case_id=packet["cases"][0]["case_id"],
        reference_index=0,
        issue_kind="missing_surrounding_context",
        note="Inspect the source page rather than trusting the quote",
    )
    ledger = tmp_path / "private.json"
    ledger.write_bytes(canonical_bytes(sample))
    inventory = create_manifest([("source_correction_ledger", ledger)])
    record = inventory["entries"][0]
    assert record["related_digests"]["packet_sha256"] == sample["packet_sha256"]
    assert (
        record["related_digests"]["source_original_sha256"]
        == (sample["source_fingerprints"]["original"])
    )
    assert (
        record["related_digests"]["source_revised_sha256"]
        == (sample["source_fingerprints"]["revised"])
    )
    assert "Inspect the source page" not in json.dumps(inventory)
    assert (
        verify_manifest(inventory, [("source_correction_ledger", ledger)])["hashes_rechecked"]
        is True
    )


@pytest.mark.parametrize(
    "tamper",
    [
        lambda obj: obj["events"][0]["data"].update({"note": "Corrupted note"}),
        lambda obj: obj.update(head_sha256="0" * 64),
        lambda obj: obj.update(release_approved=True),
        lambda obj: obj["source_fingerprints"].update(original="not-a-hash"),
        lambda obj: obj["events"][0].update(sequence=True),
        lambda obj: obj["events"][0]["anchor"].update(role="untrusted"),
    ],
)
def test_source_correction_manifest_rejects_inconsistent_content(tmp_path, tamper):
    from noticebridge.source_corrections import append_correction, empty_ledger

    packet = json.loads(SOURCE.read_text())
    sample = append_correction(
        empty_ledger(packet),
        packet,
        action="flag",
        case_id=packet["cases"][0]["case_id"],
        reference_index=0,
        issue_kind="missing_surrounding_context",
        note="Verify the PDF source",
    )
    tamper(sample)
    path = tmp_path / "bad.json"
    path.write_bytes(canonical_bytes(sample))
    with pytest.raises(EvidenceManifestError):
        create_manifest([("source_correction_ledger", path)])


def test_source_quality_assessment_is_included_without_private_source_quotes(tmp_path):
    from noticebridge.source_corrections import empty_ledger
    from noticebridge.source_quality import build_quality_assessment

    packet = json.loads(SOURCE.read_text())
    result = build_quality_assessment(packet, empty_ledger(packet))
    path = tmp_path / "assessment.json"
    path.write_bytes(canonical_bytes(result))
    inventory = create_manifest([("source_quality_assessment", path)])
    row = inventory["entries"][0]
    assert row["role"] == "source_quality_assessment"
    assert row["source_kind"] == "noticebridge-private-source-quality-assessment"
    assert (
        row["related_digests"]["source_original_sha256"]
        == (packet["source_fingerprints"]["original"])
    )
    assert (
        row["related_digests"]["source_revised_sha256"]
        == (packet["source_fingerprints"]["revised"])
    )
    assert inventory["issuer_identity_verified"] is False
    assert (
        verify_manifest(inventory, [("source_quality_assessment", path)])["hashes_rechecked"]
        is True
    )
    assert "source_references" not in json.dumps(inventory)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda value: value.update(source_authority_verified=True),
        lambda value: value.update(real_world_accuracy_proven=True),
        lambda value: value.update(all_source_issues_cleared=True),
        lambda value: value.update(case_count=False),
        lambda value: value.update(anomaly_count=-1),
        lambda value: value.update(priority_counts={"blocked": 999}),
        lambda value: value["cases"][0].update(source_audit_status="official"),
        lambda value: value["cases"][0].update(reviewer_identity_authenticated=True),
        lambda value: value["cases"][0]["source_quote_fingerprints"].__setitem__(0, "bad"),
    ],
)
def test_manifest_rejects_source_quality_authority_tampering(tmp_path, mutation):
    from noticebridge.source_corrections import empty_ledger
    from noticebridge.source_quality import build_quality_assessment

    packet = json.loads(SOURCE.read_text())
    record = build_quality_assessment(packet, empty_ledger(packet))
    mutation(record)
    path = tmp_path / "untrusted.json"
    path.write_bytes(canonical_bytes(record))
    with pytest.raises(EvidenceManifestError):
        create_manifest([("source_quality_assessment", path)])
