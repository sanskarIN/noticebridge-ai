"""Independent-review event journal behavior, recovery and tamper resistance."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from noticebridge.review_journal import (
    JournalError,
    append_event,
    complete_submission,
    genesis_digest,
    journal_summary,
    merge_disjoint_journals,
    new_journal,
    parse_journal,
    replay_journal,
)
from noticebridge.review_packets import validate_packet
from noticebridge.review_wire import canonical_bytes, canonical_digest

FIXTURES = Path(__file__).resolve().parents[2] / "devtools" / "review"


@pytest.fixture
def packet():
    data = json.loads((FIXTURES / "synthetic-packet.json").read_text())
    return validate_packet(data)


@pytest.fixture
def journal(packet):
    return new_journal(packet, "Reviewer_001")


def cases(packet):
    one, both = [], []
    for case in packet["cases"]:
        roles = {source["role"] for source in case["source_references"]}
        (both if len(roles) == 2 else one).append(case["case_id"])
    return one, both


def material():
    return {
        "relation": "material_change",
        "change_kind": "deadline",
        "inspection": "both_pages_checked",
        "note": "Checked both documents",
    }


def missing():
    return {
        "relation": "insufficient_context",
        "change_kind": "unknown",
        "inspection": "partially_checked",
        "note": "Only one PDF page referenced",
    }


def fully_labeled(journal, packet):
    single, paired = cases(packet)
    for item in single:
        journal = append_event(journal, packet, action="decide", case_id=item, payload=missing())
    for item in paired:
        journal = append_event(journal, packet, action="decide", case_id=item, payload=material())
    return journal


def test_empty_journal_is_bound_to_packet_with_no_authentication_claims(journal, packet):
    assert journal["genesis_sha256"] == genesis_digest(packet, "Reviewer_001")
    assert journal["head_sha256"] == journal["genesis_sha256"]
    assert journal["authority_verified"] is False
    assert journal["journal_chain_is_a_signature"] is False
    assert journal["reviewer_identity_authenticated"] is False
    assert len(replay_journal(journal, packet)["decisions"]) == 5
    assert journal_summary(journal, packet)["answered_cases"] == 0


def test_decision_and_clear_roundtrip(journal, packet):
    _, paired = cases(packet)
    edited = append_event(journal, packet, action="decide", case_id=paired[0], payload=material())
    assert journal_summary(edited, packet)["answered_cases"] == 1
    reverted = append_event(edited, packet, action="clear", case_id=paired[0])
    assert journal_summary(reverted, packet)["answered_cases"] == 0
    assert len(reverted["events"]) == 2
    assert reverted["head_sha256"] != journal["head_sha256"]
    assert journal["events"] == []  # Immutable-return semantics.


def test_note_updates_existing_decision_but_not_source_evidence(journal, packet):
    _, paired = cases(packet)
    source = paired[0]
    edited = append_event(journal, packet, action="decide", case_id=source, payload=material())
    edited = append_event(
        edited,
        packet,
        action="note",
        case_id=source,
        payload={"note": " Follow-up checked against both PDFs "},
    )
    form = replay_journal(edited, packet)
    assert next(row for row in form["decisions"] if row["case_id"] == source)["note"] == (
        "Follow-up checked against both PDFs"
    )
    assert "Follow-up" not in str(packet)


def test_attest_requires_every_case_labeled(journal, packet):
    with pytest.raises(JournalError, match="incompatible"):
        append_event(journal, packet, action="attest")
    completed = fully_labeled(journal, packet)
    signed = append_event(completed, packet, action="attest")
    submission = complete_submission(signed, packet)
    assert submission["independence_attested"] is True
    assert journal_summary(signed, packet)["independence_attested"] is True


def test_mutating_after_attestation_revokes_it(journal, packet):
    _, paired = cases(packet)
    ready = append_event(fully_labeled(journal, packet), packet, action="attest")
    edited = append_event(
        ready,
        packet,
        action="note",
        case_id=paired[0],
        payload={"note": "Rechecked with both source PDFs"},
    )
    assert replay_journal(edited, packet)["independence_attested"] is False
    with pytest.raises(JournalError, match="attestation"):
        complete_submission(edited, packet)
    restored = append_event(edited, packet, action="attest")
    assert complete_submission(restored, packet)["independence_attested"] is True


def test_revoke_attestation(journal, packet):
    signed = append_event(fully_labeled(journal, packet), packet, action="attest")
    unsigned = append_event(signed, packet, action="revoke")
    assert replay_journal(unsigned, packet)["independence_attested"] is False
    assert unsigned["events"][-1]["action"] == "revoke"


def test_stale_optimistic_head_does_not_overwrite(journal, packet):
    _, paired = cases(packet)
    changed = append_event(
        journal,
        packet,
        action="decide",
        case_id=paired[0],
        payload=material(),
        expected_head=journal["head_sha256"],
    )
    with pytest.raises(JournalError, match="changed"):
        append_event(
            changed, packet, action="clear", case_id=paired[0], expected_head=journal["head_sha256"]
        )


@pytest.mark.parametrize(
    "key,value",
    [
        ("kind", "fake"),
        ("schema_version", True),
        ("authority_verified", True),
        ("reviewer_identity_authenticated", True),
        ("journal_chain_is_a_signature", True),
        ("human_review_only", False),
        ("packet_sha256", "f" * 64),
        ("genesis_sha256", "f" * 64),
        ("head_sha256", "f" * 64),
        ("source_fingerprints", {}),
        ("reviewer_pseudonym", "a"),
    ],
)
def test_header_tampering_is_rejected(journal, packet, key, value):
    tampered = copy.deepcopy(journal)
    tampered[key] = value
    with pytest.raises((JournalError, ValueError)):
        replay_journal(tampered, packet)


@pytest.mark.parametrize(
    "field,value",
    [
        ("sequence", 2),
        ("sequence", True),
        ("previous_sha256", "f" * 64),
        ("event_sha256", "f" * 64),
        ("action", "authorize_issuer"),
        ("case_id", "case-" + "f" * 24),
        ("payload", {}),
    ],
)
def test_event_tampering_is_rejected(journal, packet, field, value):
    _, paired = cases(packet)
    edited = append_event(journal, packet, action="decide", case_id=paired[0], payload=material())
    damaged = copy.deepcopy(edited)
    damaged["events"][0][field] = value
    with pytest.raises(JournalError):
        replay_journal(damaged, packet)


def test_duplicate_event_rejected(journal, packet):
    _, paired = cases(packet)
    edited = append_event(journal, packet, action="decide", case_id=paired[0], payload=material())
    damaged = copy.deepcopy(edited)
    damaged["events"].append(copy.deepcopy(damaged["events"][0]))
    with pytest.raises(JournalError):
        replay_journal(damaged, packet)


def test_missing_event_rejected(journal, packet):
    _, paired = cases(packet)
    edited = append_event(journal, packet, action="decide", case_id=paired[0], payload=material())
    edited = append_event(
        edited, packet, action="note", case_id=paired[0], payload={"note": "Checked again"}
    )
    damaged = copy.deepcopy(edited)
    damaged["events"].pop(0)
    with pytest.raises(JournalError):
        replay_journal(damaged, packet)


@pytest.mark.parametrize(
    "bad",
    [
        b'{"schema_version":1,"schema_version":1}',
        b'{"x":NaN}',
        b'{"x":1e999}',
        b"not-json",
        b"\xff",
        b"",
    ],
)
def test_invalid_wire_formats_rejected(journal, packet, bad):
    with pytest.raises(JournalError):
        parse_journal(bad, packet)


def test_parse_roundtrip_requires_valid_event_digest(journal, packet):
    _, paired = cases(packet)
    edited = append_event(journal, packet, action="decide", case_id=paired[0], payload=material())
    assert parse_journal(canonical_bytes(edited), packet) == edited


def test_disjoint_offline_forks_merge_without_attestation(journal, packet):
    _, paired = cases(packet)
    first = append_event(journal, packet, action="decide", case_id=paired[0], payload=material())
    second = append_event(journal, packet, action="decide", case_id=paired[1], payload=material())
    merged = merge_disjoint_journals(journal, first, second, packet)
    assert journal_summary(merged, packet)["answered_cases"] == 2
    assert len(merged["events"]) == 2
    assert merged["events"][0]["case_id"] == paired[0]
    assert merged["events"][1]["case_id"] == paired[1]


def test_colliding_offline_edits_require_manual_resolution(journal, packet):
    _, paired = cases(packet)
    first = append_event(journal, packet, action="decide", case_id=paired[0], payload=material())
    second = append_event(journal, packet, action="clear", case_id=paired[0])
    with pytest.raises(JournalError, match="same case"):
        merge_disjoint_journals(journal, first, second, packet)


def test_branched_without_base_is_rejected(journal, packet):
    _, paired = cases(packet)
    first = append_event(journal, packet, action="decide", case_id=paired[0], payload=material())
    second = append_event(journal, packet, action="decide", case_id=paired[1], payload=material())
    with pytest.raises(JournalError, match="share"):
        merge_disjoint_journals(first, first, second, packet)


def test_attested_forks_never_transfer_an_attestation(journal, packet):
    completed = fully_labeled(journal, packet)
    first = append_event(completed, packet, action="attest")
    second = append_event(completed, packet, action="revoke")
    result = merge_disjoint_journals(completed, first, second, packet)
    assert result == completed
    assert journal_summary(result, packet)["independence_attested"] is False


def test_changes_do_not_mutate_caller_objects(journal, packet):
    _, paired = cases(packet)
    payload = material()
    original = copy.deepcopy(payload)
    snapshot = copy.deepcopy(packet)
    edited = append_event(journal, packet, action="decide", case_id=paired[0], payload=payload)
    edited["events"][0]["payload"]["note"] = "Modified copy"
    assert payload == original and packet == snapshot
    assert journal["events"] == []


def test_summary_has_no_quoted_pdf_text(journal, packet):
    _, paired = cases(packet)
    edited = append_event(journal, packet, action="decide", case_id=paired[0], payload=material())
    text = json.dumps(journal_summary(edited, packet), ensure_ascii=False)
    assert "Application deadline" not in text
    assert "hall ticket" not in text
    assert "Checked both documents" not in text


def test_can_check_chain_hashes_without_trusting_a_self_certified_head(journal, packet):
    _, paired = cases(packet)
    edited = append_event(journal, packet, action="decide", case_id=paired[0], payload=material())
    body = {key: value for key, value in edited["events"][0].items() if key != "event_sha256"}
    assert canonical_digest(body) == edited["events"][0]["event_sha256"]
    assert edited["head_sha256"] == edited["events"][0]["event_sha256"]
