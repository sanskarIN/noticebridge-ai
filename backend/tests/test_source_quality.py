"""Conservative source quality triage, citation joins, privacy, and tampering."""

import hashlib
import json
from pathlib import Path

import pytest

from noticebridge.review_wire import canonical_bytes, canonical_digest
from noticebridge.source_corrections import append_correction, empty_ledger
from noticebridge.source_quality import (
    PRIORITIES,
    SIGNAL_WEIGHTS,
    SourceQualityError,
    build_quality_assessment,
    quality_summary,
    verify_quality_assessment,
)

DATA = Path(__file__).resolve().parents[2] / "devtools"


@pytest.fixture
def packet():
    return json.loads((DATA / "review/synthetic-packet.json").read_text())


@pytest.fixture
def ledger(packet):
    return empty_ledger(packet)


@pytest.fixture
def trace():
    return json.loads((DATA / "traceability/partial.json").read_text())


def flag(
    source,
    packet,
    *,
    index=0,
    ref=0,
    kind="missing_surrounding_context",
    note="Source check needed",
):
    return append_correction(
        source,
        packet,
        action="flag",
        case_id=packet["cases"][index]["case_id"],
        reference_index=ref,
        issue_kind=kind,
        note=note,
    )


def review_close(record, packet, *, resolution="confirmed_as_recorded"):
    issue = record["events"][0]["correction_id"]
    return append_correction(
        record,
        packet,
        action="close_after_manual_check",
        correction_id=issue,
        resolution=resolution,
        source_manually_inspected=True,
        note="Verified the exact PDF page",
    )


def assert_cannot_assert_authority(value):
    for field in (
        "source_authority_verified",
        "release_approved",
        "human_identity_authenticated",
        "real_world_accuracy_proven",
    ):
        assert value[field] is False


def test_empty_corpus_has_review_pending_rows(packet, ledger):
    output = build_quality_assessment(packet, ledger)
    assert output["source_fingerprints"] == packet["source_fingerprints"]
    assert output["case_count"] == len(packet["cases"])
    assert output["anomaly_count"] == 0
    assert output["open_anomaly_count"] == 0
    assert sum(output["priority_counts"].values()) == len(packet["cases"])
    assert len(output["cases"]) == len(packet["cases"])
    assert all(row["risk_flags"] for row in output["cases"])
    assert all(row["traceability_present"] is False for row in output["cases"])
    assert output["all_source_issues_cleared"] is False
    assert_cannot_assert_authority(output)


def test_source_pages_and_quote_fingerprints_follow_exact_packet(packet, ledger):
    output = build_quality_assessment(packet, ledger)
    indexed = {row["case_id"]: row for row in output["cases"]}
    for case in packet["cases"]:
        row = indexed[case["case_id"]]
        assert row["source_quote_fingerprints"] == [
            r["quote_sha256"] for r in case["source_references"]
        ]
        assert row["source_roles"] == sorted({r["role"] for r in case["source_references"]})
        for role in ("original", "revised"):
            assert row["source_pages"][role] == sorted(
                {r["page"] for r in case["source_references"] if r["role"] == role}
            )


def test_fresh_flag_blocks_affected_case_without_blocking_unrelated(packet, ledger):
    output = build_quality_assessment(packet, flag(ledger, packet))
    case_id = packet["cases"][0]["case_id"]
    assert output["cases"][0]["case_id"] == case_id
    assert output["cases"][0]["source_audit_status"] == "blocked"
    assert output["cases"][0]["open_anomaly_count"] == 1
    assert output["open_anomaly_count"] == 1
    assert output["priority_counts"]["blocked"] == 1
    assert output["cases"][0]["risk_flags"][0] == "open_source_anomaly"
    assert all(row["source_audit_status"] != "blocked" for row in output["cases"][1:])


def test_closed_record_as_printed_lowers_but_does_not_certify(packet, ledger):
    closed = review_close(flag(ledger, packet), packet)
    output = build_quality_assessment(packet, closed)
    assert output["open_anomaly_count"] == 0
    row = next(row for row in output["cases"] if row["case_id"] == packet["cases"][0]["case_id"])
    assert row["closed_anomaly_count"] == 1
    assert "open_source_anomaly" not in row["risk_flags"]
    assert row["source_authority_verified"] is False
    assert output["all_source_issues_cleared"] is False


@pytest.mark.parametrize(
    "resolution",
    [
        "requires_new_extraction",
        "insufficient_visible_evidence",
    ],
)
def test_closed_but_unresolved_source_issue_remains_blocked(packet, ledger, resolution):
    closed = review_close(flag(ledger, packet), packet, resolution=resolution)
    result = build_quality_assessment(packet, closed)
    item = next(row for row in result["cases"] if row["anomaly_ids"])
    assert item["source_audit_status"] == "blocked"
    assert item["open_anomaly_count"] == 0
    assert "unresolved_source_reinspection" in item["risk_flags"]


@pytest.mark.parametrize(
    "kind",
    [
        "quote_disagrees_with_page",
        "incorrect_source_page",
        "wrong_bounding_box",
        "missing_surrounding_context",
        "ocr_transcription_uncertain",
        "source_page_unreadable",
        "missing_counterpart_evidence",
        "other_source_issue",
    ],
)
def test_flag_category_maps_to_source_quality_signal(packet, ledger, kind):
    row = build_quality_assessment(packet, flag(ledger, packet, kind=kind))["cases"][0]
    assert kind in row["risk_flags"]
    assert row["source_audit_status"] == "blocked"
    assert SIGNAL_WEIGHTS[kind] >= 7


def test_unrelated_source_issues_are_separated(packet, ledger):
    first = flag(ledger, packet, index=0)
    second = flag(first, packet, index=1, kind="source_page_unreadable")
    result = build_quality_assessment(packet, second)
    assert result["open_anomaly_count"] == 2
    assert result["anomaly_count"] == 2
    assert result["priority_counts"]["blocked"] == 2
    assert {row["case_id"] for row in result["cases"][:2]} == {
        packet["cases"][0]["case_id"],
        packet["cases"][1]["case_id"],
    }
    assert any("source_page_unreadable" in row["risk_flags"] for row in result["cases"][:2])


def test_trusted_import_of_matching_traceability_is_descriptive_only(packet, ledger, trace):
    result = build_quality_assessment(packet, ledger, traceability=trace)
    assert result["traceability_sha256"] == canonical_digest(trace)
    assert all(row["traceability_present"] for row in result["cases"])
    assert result["release_approved"] is False
    assert result["real_world_accuracy_proven"] is False


def test_traceability_risk_row_prevents_relabeling(packet, ledger, trace):
    trace["cases"][0]["review_priority_signals"] = []
    with pytest.raises(SourceQualityError, match="priority"):
        build_quality_assessment(packet, ledger, traceability=trace)


@pytest.mark.parametrize(
    "tamper",
    [
        lambda obj: obj.update(root_packet_sha256="0" * 64),
        lambda obj: obj.update(source_authority_verified=True),
        lambda obj: obj.update(release_approved=True),
        lambda obj: obj.update(human_identity_authenticated=True),
        lambda obj: obj.update(schema_version=2),
        lambda obj: obj["source_fingerprints"].update(original="0" * 64),
        lambda obj: obj["cases"].pop(),
        lambda obj: obj["cases"][0].update(case_id="case-" + ("0" * 24)),
        lambda obj: obj["cases"][0]["source_references"][0].update(page=999),
        lambda obj: obj["cases"][0]["source_references"][0].update(quote_sha256="0" * 64),
        lambda obj: obj["cases"][0]["source_references"][0].update(extraction="ocr"),
        lambda obj: obj["cases"][0].update(human_resolution="unsupported_label"),
        lambda obj: obj["cases"][0].update(machine_status="official_verified"),
        lambda obj: obj["cases"][0].update(human_review_pair_recorded=1),
        lambda obj: obj["cases"][0].update(independent_adjudication_recorded="no"),
    ],
)
def test_traceability_tampering_is_rejected(packet, ledger, trace, tamper):
    tamper(trace)
    with pytest.raises(SourceQualityError):
        build_quality_assessment(packet, ledger, traceability=trace)


def test_quality_summary_omits_source_pages_private_remarks_and_machine_labels(
    packet, ledger, trace
):
    result = build_quality_assessment(
        packet, flag(ledger, packet, note="PRIVATE TEST SECRET"), traceability=trace
    )
    summary = quality_summary(result)
    assert summary["open_anomaly_count"] == 1
    assert "cases" not in summary
    assert summary["release_approved"] is False
    assert summary["reviewer_identity_authenticated"] is False
    encoded = json.dumps(summary)
    assert "PRIVATE TEST SECRET" not in encoded
    assert "source_quote_fingerprints" not in encoded
    assert "human_resolution" not in encoded


def test_assessment_is_exactly_replayable(packet, ledger):
    output = build_quality_assessment(packet, ledger)
    assert verify_quality_assessment(output, packet, ledger) == output


@pytest.mark.parametrize(
    "tamper",
    [
        lambda obj: obj.update(anomaly_count=42),
        lambda obj: obj.update(all_source_issues_cleared=True),
        lambda obj: obj.update(release_approved=True),
        lambda obj: obj.update(ledger_head_sha256="0" * 64),
        lambda obj: obj["cases"][0].update(source_audit_status="source_review_pending"),
        lambda obj: obj["cases"][0].update(source_authority_verified=True),
        lambda obj: obj["cases"][0].update(risk_flags=[]),
        lambda obj: obj["cases"][0]["source_quote_fingerprints"].__setitem__(0, "0" * 64),
        lambda obj: obj.update(priority_counts={}),
    ],
)
def test_quality_replay_rejects_modified_derived_claim(packet, ledger, tamper):
    output = build_quality_assessment(packet, ledger)
    tamper(output)
    with pytest.raises(SourceQualityError):
        verify_quality_assessment(output, packet, ledger)


def test_changing_private_ledger_input_invalidates_prior_assessment(packet, ledger):
    original = build_quality_assessment(packet, ledger)
    modified = flag(ledger, packet)
    with pytest.raises(SourceQualityError):
        verify_quality_assessment(original, packet, modified)


def test_reopening_closed_issue_changes_source_priority(packet, ledger):
    closed = review_close(flag(ledger, packet), packet)
    first = build_quality_assessment(packet, closed)
    reopened = append_correction(
        closed,
        packet,
        action="reopen",
        correction_id=closed["events"][0]["correction_id"],
        note="More source inspection is necessary",
    )
    second = build_quality_assessment(packet, reopened)
    case_id = packet["cases"][0]["case_id"]
    first_row = next(row for row in first["cases"] if row["case_id"] == case_id)
    second_row = next(row for row in second["cases"] if row["case_id"] == case_id)
    assert first_row["source_audit_status"] != "blocked"
    assert second_row["source_audit_status"] == "blocked"


def test_changes_in_pdf_quote_digest_in_packet_invalidate_ledger(packet, ledger):
    packet["cases"][0]["source_references"][0]["quote_sha256"] = "0" * 64
    with pytest.raises(SourceQualityError):
        build_quality_assessment(packet, ledger)


def test_priority_severity_contract_is_unique_and_deterministic():
    assert PRIORITIES == {
        "blocked": 0,
        "reinspection_required": 1,
        "verify_source": 2,
        "source_review_pending": 3,
    }
    assert len(set(SIGNAL_WEIGHTS)) == len(SIGNAL_WEIGHTS)
    assert all(isinstance(weight, int) and weight > 0 for weight in SIGNAL_WEIGHTS.values())


def test_canonical_quality_output_contains_no_source_quote_text(packet, ledger):
    result = build_quality_assessment(packet, ledger)
    blob = canonical_bytes(result)
    assert hashlib.sha256(blob).hexdigest()
    for case in packet["cases"]:
        for ref in case["source_references"]:
            assert ref["quote"].encode() not in blob


def test_repeated_evaluation_is_deterministic(packet, ledger, trace):
    expected = canonical_bytes(build_quality_assessment(packet, ledger, traceability=trace))
    assert all(
        canonical_bytes(build_quality_assessment(packet, ledger, traceability=trace)) == expected
        for _ in range(3)
    )
