"""Source-bound, append-only human anomaly annotation for PDF review."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from noticebridge.review_wire import canonical_bytes, canonical_digest
from noticebridge.source_corrections import (
    ISSUE_KINDS,
    LEDGER_KIND,
    RESOLUTIONS,
    SourceCorrectionError,
    append_correction,
    empty_ledger,
    ledger_summary,
    parse_ledger,
    replay_ledger,
)

SOURCE = Path(__file__).resolve().parents[2] / "devtools/review/synthetic-packet.json"


@pytest.fixture
def packet():
    return json.loads(SOURCE.read_text(encoding="utf8"))


@pytest.fixture
def flagged(packet):
    return append_correction(
        empty_ledger(packet),
        packet,
        action="flag",
        case_id=packet["cases"][0]["case_id"],
        reference_index=0,
        issue_kind="quote_disagrees_with_page",
        note="Source excerpt appears incomplete",
    )


def edit_record(record, edit):
    forged = copy.deepcopy(record)
    edit(forged)
    return forged


def test_new_ledger_is_a_source_bound_empty_not_a_decision(packet):
    record = empty_ledger(packet)
    assert record["kind"] == LEDGER_KIND
    assert record["events"] == []
    assert record["head_sha256"] == record["genesis_sha256"]
    assert replay_ledger(record, packet) == {}
    assert record["source_authority_verified"] is False
    assert record["reviewer_identity_authenticated"] is False
    assert record["machine_findings_modified"] is False
    assert record["release_approved"] is False


def test_new_ledger_ignores_no_source_case(packet):
    assert empty_ledger(packet)["events"] == []
    assert ledger_summary(empty_ledger(packet), packet)["anomaly_count"] == 0


def test_flag_one_exact_case_source(packet, flagged):
    state = replay_ledger(flagged, packet)
    assert len(state) == 1
    issue = state["source-issue-000001"]
    assert issue["issue_kind"] == "quote_disagrees_with_page"
    assert issue["status"] == "open"
    assert issue["resolution"] is None
    assert issue["anchor"]["case_id"] == packet["cases"][0]["case_id"]
    assert (
        issue["anchor"]["quote_sha256"]
        == packet["cases"][0]["source_references"][0]["quote_sha256"]
    )
    assert issue["notes"] == ["Source excerpt appears incomplete"]
    assert issue["opened_at_sequence"] == 1
    assert issue["latest_sequence"] == 1


def test_hash_chain_commits_event_contents(packet, flagged):
    event = flagged["events"][0]
    body = {k: v for k, v in event.items() if k != "event_sha256"}
    assert event["event_sha256"] == canonical_digest(body)
    assert event["previous_sha256"] == flagged["genesis_sha256"]
    assert flagged["head_sha256"] == event["event_sha256"]
    assert flagged["packet_sha256"] == canonical_digest(packet)


def test_multiple_flags_have_deterministic_ids_and_no_previous_mutation(packet):
    first = empty_ledger(packet)
    second = append_correction(
        first,
        packet,
        action="flag",
        case_id=packet["cases"][0]["case_id"],
        reference_index=0,
        issue_kind="incorrect_source_page",
        note="Recheck page",
    )
    third = append_correction(
        second,
        packet,
        action="flag",
        case_id=packet["cases"][1]["case_id"],
        reference_index=0,
        issue_kind="wrong_bounding_box",
        note="Recheck box",
    )
    assert len(first["events"]) == 0
    assert len(second["events"]) == 1
    assert len(third["events"]) == 2
    assert sorted(replay_ledger(third, packet)) == ["source-issue-000001", "source-issue-000002"]
    assert third["events"][1]["previous_sha256"] == third["events"][0]["event_sha256"]


def test_review_note_never_modifies_original_source(packet, flagged):
    before = copy.deepcopy(packet)
    next_ = append_correction(
        flagged,
        packet,
        action="note",
        correction_id="source-issue-000001",
        note="The visible PDF has a cropped table header",
    )
    assert packet == before
    assert replay_ledger(next_, packet)["source-issue-000001"]["notes"][-1].startswith(
        "The visible"
    )
    assert replay_ledger(flagged, packet)["source-issue-000001"]["notes"] == [
        "Source excerpt appears incomplete"
    ]


def test_close_after_human_page_check_only(packet, flagged):
    closed = append_correction(
        flagged,
        packet,
        action="close_after_manual_check",
        correction_id="source-issue-000001",
        resolution="requires_new_extraction",
        source_manually_inspected=True,
        note="Confirmed OCR needs a manual rerun",
    )
    state = replay_ledger(closed, packet)["source-issue-000001"]
    assert state["status"] == "closed"
    assert state["resolution"] == "requires_new_extraction"
    assert state["latest_sequence"] == 2
    assert closed["events"][-1]["action"] == "close_after_manual_check"


def test_reopen_closed_after_new_information(packet, flagged):
    closed = append_correction(
        flagged,
        packet,
        action="close_after_manual_check",
        correction_id="source-issue-000001",
        resolution="confirmed_as_recorded",
        source_manually_inspected=True,
        note="Manually checked the PDF",
    )
    reopened = append_correction(
        closed,
        packet,
        action="reopen",
        correction_id="source-issue-000001",
        note="Found an image covering the text",
    )
    assert replay_ledger(reopened, packet)["source-issue-000001"]["status"] == "open"
    assert replay_ledger(reopened, packet)["source-issue-000001"]["resolution"] is None
    assert closed["head_sha256"] != reopened["head_sha256"]


def test_summary_is_quote_free_and_does_not_claim_release(packet, flagged):
    summary = ledger_summary(flagged, packet)
    assert summary["anomaly_count"] == 1
    assert summary["open_anomalies"] == 1
    assert summary["closed_anomalies"] == 0
    assert summary["event_count"] == 1
    assert summary["release_approved"] is False
    assert summary["issuer_authority_verified"] is False
    serialized = json.dumps(summary)
    assert "Source excerpt appears incomplete" not in serialized
    assert "quote_sha256" not in serialized
    assert "source_references" not in serialized


def test_strict_serialization_round_trip(packet, flagged):
    raw = canonical_bytes(flagged) + b"\n"
    assert parse_ledger(raw, packet) == flagged
    assert ledger_summary(parse_ledger(raw, packet), packet) == ledger_summary(flagged, packet)


@pytest.mark.parametrize("kind", sorted(ISSUE_KINDS))
def test_supported_issue_type_has_stable_summary(packet, kind):
    case = packet["cases"][0]
    ledger = append_correction(
        empty_ledger(packet),
        packet,
        action="flag",
        case_id=case["case_id"],
        reference_index=0,
        issue_kind=kind,
        note="Human reviewer requests source verification",
    )
    assert ledger_summary(ledger, packet)["issue_counts"] == {kind: 1}


@pytest.mark.parametrize("resolution", sorted(RESOLUTIONS))
def test_supported_resolution_does_not_assert_accuracy(packet, flagged, resolution):
    ledger = append_correction(
        flagged,
        packet,
        action="close_after_manual_check",
        correction_id="source-issue-000001",
        resolution=resolution,
        note="Visual PDF page was checked",
        source_manually_inspected=True,
    )
    assert ledger_summary(ledger, packet)["release_approved"] is False
    assert ledger_summary(ledger, packet)["closed_anomalies"] == 1


@pytest.mark.parametrize("bad", [None, 42, False, [], {}, "not-an-action"])
def test_invalid_action_rejected_without_mutation(packet, flagged, bad):
    previous = copy.deepcopy(flagged)
    with pytest.raises(SourceCorrectionError):
        append_correction(flagged, packet, action=bad)
    assert flagged == previous


@pytest.mark.parametrize("bad", [-1, True, "0", None, 10000000])
def test_nonexistent_or_invalid_source_reference_rejected(packet, bad):
    with pytest.raises(SourceCorrectionError):
        append_correction(
            empty_ledger(packet),
            packet,
            action="flag",
            case_id=packet["cases"][0]["case_id"],
            reference_index=bad,
            issue_kind="incorrect_source_page",
            note="Recheck",
        )


@pytest.mark.parametrize("bad", ["", "missing", "case-bad", "case-" + "0" * 24])
def test_unrecognized_case_id_is_rejected(packet, bad):
    with pytest.raises(SourceCorrectionError):
        append_correction(
            empty_ledger(packet),
            packet,
            action="flag",
            case_id=bad,
            reference_index=0,
            issue_kind="incorrect_source_page",
            note="Recheck",
        )


def test_unrecognized_issue_category_rejected(packet):
    with pytest.raises(SourceCorrectionError):
        append_correction(
            empty_ledger(packet),
            packet,
            action="flag",
            case_id=packet["cases"][0]["case_id"],
            reference_index=0,
            issue_kind="verified_authentic",
            note="Recheck",
        )


@pytest.mark.parametrize("bad", ["", " ", "\x00", "\u202e spoof", "a" * 901])
def test_flag_refuses_unusable_private_notes(packet, bad):
    with pytest.raises(SourceCorrectionError):
        append_correction(
            empty_ledger(packet),
            packet,
            action="flag",
            case_id=packet["cases"][0]["case_id"],
            reference_index=0,
            issue_kind="other_source_issue",
            note=bad,
        )


def test_not_closed_without_explicit_page_inspection(packet, flagged):
    with pytest.raises(SourceCorrectionError, match="explicit human"):
        append_correction(
            flagged,
            packet,
            action="close_after_manual_check",
            correction_id="source-issue-000001",
            resolution="confirmed_as_recorded",
            source_manually_inspected=False,
            note="This does not prove review",
        )


def test_not_closed_without_explanation(packet, flagged):
    with pytest.raises(SourceCorrectionError, match="explanation"):
        append_correction(
            flagged,
            packet,
            action="close_after_manual_check",
            correction_id="source-issue-000001",
            resolution="confirmed_as_recorded",
            source_manually_inspected=True,
            note="",
        )


def test_not_closed_twice(packet, flagged):
    closed = append_correction(
        flagged,
        packet,
        action="close_after_manual_check",
        correction_id="source-issue-000001",
        resolution="confirmed_as_recorded",
        source_manually_inspected=True,
        note="Manual inspection completed",
    )
    with pytest.raises(SourceCorrectionError, match="already closed"):
        append_correction(
            closed,
            packet,
            action="close_after_manual_check",
            correction_id="source-issue-000001",
            resolution="confirmed_as_recorded",
            source_manually_inspected=True,
            note="Again",
        )


def test_cannot_reopen_an_unresolved_anomaly(packet, flagged):
    with pytest.raises(SourceCorrectionError, match="Only a closed"):
        append_correction(
            flagged, packet, action="reopen", correction_id="source-issue-000001", note="Recheck"
        )


def test_unknown_anomaly_id_rejected(packet, flagged):
    with pytest.raises(SourceCorrectionError, match="does not exist"):
        append_correction(
            flagged, packet, action="note", correction_id="source-issue-999999", note="Recheck"
        )


def test_fork_conflict_prevents_stale_changes(packet, flagged):
    with pytest.raises(SourceCorrectionError, match="history changed"):
        append_correction(
            flagged,
            packet,
            action="note",
            correction_id="source-issue-000001",
            note="Recheck",
            expected_head="0" * 64,
        )


def test_can_apply_using_current_expected_head(packet, flagged):
    updated = append_correction(
        flagged,
        packet,
        action="note",
        correction_id="source-issue-000001",
        note="Recheck",
        expected_head=flagged["head_sha256"],
    )
    assert len(updated["events"]) == 2


@pytest.mark.parametrize(
    ("path", "replace", "match"),
    [
        ("head_sha256", lambda x: "f" * 64, "head"),
        ("packet_sha256", lambda x: "f" * 64, "different source"),
        ("source_authority_verified", lambda x: True, "unsupported authority"),
        ("source_pdf_modified", lambda x: True, "unsupported authority"),
        ("machine_findings_modified", lambda x: True, "unsupported authority"),
        ("reviewer_identity_authenticated", lambda x: True, "unsupported authority"),
        ("release_approved", lambda x: True, "unsupported authority"),
        ("kind", lambda x: "not-a-ledger", "version"),
        ("schema_version", lambda x: True, "version"),
    ],
)
def test_tampered_top_level_claim_rejected(packet, flagged, path, replace, match):
    changed = edit_record(flagged, lambda data: data.__setitem__(path, replace(data[path])))
    with pytest.raises(SourceCorrectionError, match=match):
        replay_ledger(changed, packet)


def test_packet_source_replacement_invalidates_ledger(packet, flagged):
    changed = copy.deepcopy(packet)
    changed["source_fingerprints"]["original"] = "a" * 64
    with pytest.raises(SourceCorrectionError):
        replay_ledger(flagged, changed)


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("sequence", 2),
        ("sequence", True),
        ("previous_sha256", "f" * 64),
        ("event_sha256", "a" * 64),
        ("action", "claim_authority"),
        ("correction_id", "../private"),
    ],
)
def test_tampered_event_rejected(packet, flagged, field, replacement):
    changed = edit_record(flagged, lambda data: data["events"][0].__setitem__(field, replacement))
    with pytest.raises(SourceCorrectionError):
        replay_ledger(changed, packet)


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("case_id", "case-" + "f" * 24),
        ("role", "other"),
        ("page", 999),
        ("reference_index", 99),
        ("quote_sha256", "f" * 64),
        ("extraction", "invalid"),
    ],
)
def test_tampered_quote_anchor_rejected(packet, flagged, field, replacement):
    changed = edit_record(
        flagged, lambda data: data["events"][0]["anchor"].__setitem__(field, replacement)
    )
    with pytest.raises(SourceCorrectionError):
        replay_ledger(changed, packet)


def test_event_body_must_not_accept_unrecognized_fields(packet, flagged):
    changed = edit_record(
        flagged, lambda data: data["events"][0]["data"].update({"official": True})
    )
    with pytest.raises(SourceCorrectionError):
        replay_ledger(changed, packet)


def test_reject_duplicate_json_keys_before_replay(packet, flagged):
    content = canonical_bytes(flagged).decode("utf8")
    content = content.replace(
        '"release_approved":false', '"release_approved":true,"release_approved":false'
    )
    with pytest.raises(SourceCorrectionError, match="JSON"):
        parse_ledger(content.encode("utf8"), packet)


def test_reject_nonfinite_number(packet, flagged):
    content = canonical_bytes(flagged).decode("utf8")
    content = content.replace('"sequence":1', '"sequence":NaN')
    with pytest.raises(SourceCorrectionError):
        parse_ledger(content.encode("utf8"), packet)


def test_replay_never_changes_user_packet(packet, flagged):
    before = copy.deepcopy(packet)
    replay_ledger(flagged, packet)
    assert packet == before


def test_ledger_summary_does_not_disclose_notes(packet, flagged):
    prior = ledger_summary(flagged, packet)
    extended = append_correction(
        flagged,
        packet,
        action="note",
        correction_id="source-issue-000001",
        note="Private source detail",
    )
    after = ledger_summary(extended, packet)
    assert after["issue_counts"] == prior["issue_counts"]
    assert after["event_count"] == prior["event_count"] + 1
    assert "Private source detail" not in json.dumps(after)
