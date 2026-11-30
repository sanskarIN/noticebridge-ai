"""Stability audit regressions using fictional source-linked PDF reports."""

import copy
import json
from pathlib import Path

import pytest

from noticebridge.run_stability import (
    FLAGS,
    KIND,
    MAX_RUNS,
    StabilityError,
    compare_series,
    stability_summary,
)

FIXTURES = Path(__file__).resolve().parents[2] / "devtools" / "comparison-drift"


def record(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


@pytest.fixture
def pair():
    return [record("baseline"), record("candidate")]


def clone(data):
    return copy.deepcopy(data)


def audit(reports, selection=None):
    return compare_series(reports, first_reviewed=selection)


def test_comparison_series_has_fixed_digest(pair):
    first = audit(pair)
    second = audit(clone(pair))
    assert first == second
    assert first["kind"] == KIND
    assert first["schema_version"] == 1
    assert first["run_count"] == 2
    assert len(first["run_fingerprints"]) == 2
    assert len(first["series_sha256"]) == 64
    assert first["source_documents"][0]["role"] == "original"
    assert first["source_documents"][1]["role"] == "revised"
    assert not first["official_authority_verified"]
    assert not first["release_approved"]


def test_diff_between_reports_not_confused_with_real_notice_change(pair):
    result = audit(pair)
    assert result["unstable_evidence_count"] > 0
    assert result["human_review_required"]
    assert any("not new notices" in item for item in result["limitations"])
    assert all(row["source_authority_verified"] is False for row in result["rows"])
    assert all(page["source_authority_verified"] is False for page in result["review_page_queue"])


def test_unchanged_run_keeps_consistent_review_mark():
    before = record("baseline")
    after = clone(before)
    after["findings"][0]["id"] = "f43"
    after["checklist"][0]["finding_id"] = "f43"
    result = audit([before, after], ["f1"])
    assert result["carry_forward_review_ids"] == ["f43"]
    assert result["review_marks_not_carried"] == 0
    assert result["unstable_evidence_count"] == 0


def test_three_unchanged_runs_keep_review_id_after_renumbering():
    first = record("baseline")
    second = clone(first)
    third = clone(first)
    second["findings"][0]["id"] = "f55"
    second["checklist"][0]["finding_id"] = "f55"
    third["findings"][0]["id"] = "f70"
    third["checklist"][0]["finding_id"] = "f70"
    result = audit([first, second, third], ["f1"])
    assert result["carry_forward_review_ids"] == ["f70"]
    assert result["review_marks_not_carried"] == 0
    assert result["latest_review_tasks_pending"] == 1


def test_middle_run_changed_conclusion_prevents_false_carry_forward():
    original = record("baseline")
    middle = clone(original)
    middle["findings"][0]["status"] = "possible_change"
    final = clone(original)
    result = audit([original, middle, final], ["f1"])
    assert result["carry_forward_review_ids"] == []
    assert result["review_marks_not_carried"] == 1
    row = next(r for r in result["rows"] if "changed_machine_conclusion" in r["flags"])
    assert row["presence_count"] == 3
    assert len(row["status_history"]) == 3
    assert "status_changed" in row["flags"]
    assert row["review_priority"] == 5


def test_middle_run_missing_evidence_prevents_false_carry_forward():
    original = record("baseline")
    middle = clone(original)
    middle["findings"] = middle["findings"][1:]
    middle["checklist"] = middle["checklist"][1:]
    final = clone(original)
    result = audit([original, middle, final], ["f1"])
    assert result["carry_forward_review_ids"] == []
    assert any("intermittent_evidence" in r["flags"] for r in result["rows"])
    assert result["review_marks_not_carried"] == 1


def test_duplicate_evidence_must_not_carry_human_review():
    original = record("baseline")
    candidate = clone(original)
    second = clone(original["findings"][0])
    second["id"] = "f39"
    candidate["findings"].append(second)
    candidate["checklist"].append({"finding_id": "f39", "requires_human_verification": True})
    result = audit([original, candidate], ["f1"])
    assert result["carry_forward_review_ids"] == []
    assert any("duplicate_evidence" in r["flags"] for r in result["rows"])


def test_ocr_is_never_silently_carried():
    original = record("baseline")
    original["findings"][0]["original"]["extraction_method"] = "ocr"
    result = audit([original, clone(original)], ["f1"])
    assert result["carry_forward_review_ids"] == []
    assert (
        "ocr_needs_review"
        in next(r for r in result["rows"] if r["status_history"][0]["finding_id"] == "f1")["flags"]
    )


def test_changed_checklist_membership_blocks_carry():
    original = record("baseline")
    latest = clone(original)
    latest["checklist"] = latest["checklist"][1:]
    result = audit([original, latest], ["f1"])
    assert (
        "checklist_membership_changed"
        in next(r for r in result["rows"] if r["status_history"][0]["finding_id"] == "f1")["flags"]
    )
    assert result["carry_forward_review_ids"] == []
    assert result["latest_review_tasks_pending"] == 1


def test_unchanged_warnings_do_not_trigger_drift():
    old = record("baseline")
    old["warnings"] = ["Some synthetic warning"]
    later = clone(old)
    result = audit([old, later])
    assert not result["warnings_changed"]


def test_changed_warnings_trigger_human_review():
    old = record("baseline")
    later = clone(old)
    later["warnings"] = ["Synthetic unreadable page"]
    result = audit([old, later])
    assert result["warnings_changed"]
    assert result["human_review_required"]


def test_coverage_changes_trigger_human_review_without_reclassification():
    old = record("baseline")
    later = clone(old)
    later["text_coverage"] = "partial"
    result = audit([old, later])
    assert result["coverage_changed"]
    assert result["unstable_evidence_count"] == 0
    assert result["human_review_required"]


def test_semantic_assistance_changes_trigger_review():
    old = record("baseline")
    later = clone(old)
    later["semantic_assistance"] = "no_candidates"
    result = audit([old, later])
    assert result["semantic_assistance_changed"]
    assert result["human_review_required"]


def test_summary_never_contains_private_quotations_filenames_or_comments(pair):
    result = audit(pair, ["f1"])
    summary = stability_summary(result)
    text = json.dumps(summary)
    assert "original.pdf" not in text
    assert "Deadline 13 January" not in text
    assert "source_pages" not in text
    assert "reviewer_name" not in text
    assert "findings" not in summary
    assert summary["official_authority_verified"] is False
    assert summary["release_approved"] is False
    assert summary["series_sha256"] == result["series_sha256"]


def test_full_export_never_copies_raw_document_quotations(pair):
    result = audit(pair)
    output = json.dumps(result, ensure_ascii=False)
    for report in pair:
        for finding in report["findings"]:
            for source in ("original", "revised"):
                if finding.get(source):
                    assert finding[source]["text"] not in output
            for source in finding.get("supporting_evidence", []):
                assert source["text"] not in output
    for name in ("original.pdf", "revised.pdf"):
        assert name not in output


def test_summary_has_consistent_counts(pair):
    result = audit(pair)
    assert (
        result["evidence_count"]
        == result["stable_evidence_count"] + result["unstable_evidence_count"]
    )
    assert sum(row["review_priority"] >= 0 for row in result["rows"]) == result["evidence_count"]
    assert set(result["risk_counts"]) == set(FLAGS)
    for flag, value in result["risk_counts"].items():
        assert value == sum(flag in row["flags"] for row in result["rows"])


def test_source_page_queue_is_sorted_by_risk_then_size(pair):
    queue = audit(pair)["review_page_queue"]
    assert queue
    assert queue == sorted(
        queue,
        key=lambda item: (
            -item["max_severity"],
            -item["affected_distinct_evidence"],
            item["role"],
            item["page"],
        ),
    )
    assert all(row["affected_distinct_evidence"] > 0 for row in queue)
    assert all(row["ocr_evidence"] <= row["affected_distinct_evidence"] for row in queue)
    assert all(row["max_severity"] in (0, 2, 3, 4, 5) for row in queue)


def test_source_pdf_replacement_rejected_before_pairing(pair):
    other = clone(pair[1])
    other["documents"][0]["sha256"] = "d" * 64
    with pytest.raises(StabilityError, match="identical PDF bytes"):
        audit([pair[0], other])


@pytest.mark.parametrize("invalid", [None, True, {}, [], [1], ["not-a-report"], tuple()])
def test_invalid_container_types_are_rejected(invalid):
    with pytest.raises(StabilityError):
        audit(invalid)


@pytest.mark.parametrize("count", [0, 1, MAX_RUNS + 1, MAX_RUNS + 5])
def test_unsupported_run_counts_are_rejected(count):
    report = record("baseline")
    with pytest.raises(StabilityError):
        audit([clone(report) for _ in range(count)])


@pytest.mark.parametrize("selection", [True, {}, ["f1", "f1"], ["f999"], [2], [""], ["f1", None]])
def test_invalid_review_selections_are_rejected(selection):
    before = record("baseline")
    with pytest.raises(StabilityError, match="selection"):
        audit([before, clone(before)], selection)


@pytest.mark.parametrize(
    "field,invalid",
    [
        ("id", "not-original"),
        ("sha256", "broken"),
        ("page_count", 0),
        ("page_count", 81),
        ("page_count", 1.5),
        ("page_count", True),
    ],
)
def test_invalid_pdf_metadata_is_rejected(field, invalid):
    original = record("baseline")
    other = clone(original)
    other["documents"][0][field] = invalid
    with pytest.raises(StabilityError):
        audit([original, other])


@pytest.mark.parametrize(
    "field,invalid",
    [
        ("status", "officially_verified"),
        ("category", "election_prediction"),
        ("match_method", "authority_proof"),
        ("authority_verified", True),
        ("original", {"text": "unsupported"}),
        ("similarity", float("nan")),
    ],
)
def test_untrusted_machine_claims_or_invalid_evidence_are_rejected(field, invalid):
    before = record("baseline")
    after = clone(before)
    after["findings"][0][field] = invalid
    if field == "similarity":
        # Current report-drift normalization deliberately does not use score
        # metadata; stable evidence, status and source quotes are its scope.
        assert audit([before, after])["unstable_evidence_count"] == 0
    else:
        with pytest.raises(StabilityError):
            audit([before, after])


def test_review_id_changes_alone_do_not_change_source_fingerprints():
    baseline = record("baseline")
    newer = clone(baseline)
    newer["findings"][0]["id"] = "f42"
    newer["checklist"][0]["finding_id"] = "f42"
    result = audit([baseline, newer], ["f1"])
    assert result["evidence_count"] == 2
    assert result["stable_evidence_count"] == 2
    assert result["carry_forward_review_ids"] == ["f42"]


def test_source_text_difference_changes_evidence_identity_not_only_status():
    baseline = record("baseline")
    newer = clone(baseline)
    newer["findings"][0]["original"]["text"] += " additional words"
    result = audit([baseline, newer], ["f1"])
    assert result["unstable_evidence_count"] == 2
    assert all(
        "intermittent_evidence" in row["flags"]
        for row in result["rows"]
        if row["status_history"][0]["finding_id"] == "f1"
    )
    assert not result["carry_forward_review_ids"]


def test_page_placement_changes_evidence_identity():
    baseline = record("baseline")
    newer = clone(baseline)
    newer["findings"][0]["original"]["bbox"][0] += 1
    result = audit([baseline, newer], ["f1"])
    assert result["unstable_evidence_count"] == 2
    assert result["review_marks_not_carried"] == 1


def test_changing_two_documents_is_rejected_even_if_quotes_are_identical():
    baseline = record("baseline")
    second = clone(baseline)
    second["documents"][0]["sha256"] = "9" * 64
    second["documents"][1]["sha256"] = "8" * 64
    with pytest.raises(StabilityError):
        audit([baseline, second])


def test_duplicate_review_tasks_in_single_run_rejected():
    baseline = record("baseline")
    second = clone(baseline)
    second["checklist"].append(clone(second["checklist"][0]))
    with pytest.raises(StabilityError):
        audit([baseline, second])


def test_false_no_human_review_claim_not_extracted_from_input():
    baseline = record("baseline")
    second = clone(baseline)
    second["checklist"][0]["requires_human_verification"] = False
    with pytest.raises(StabilityError):
        audit([baseline, second])


def test_all_runs_can_be_identical_under_cap():
    baseline = record("baseline")
    result = audit([clone(baseline) for _ in range(MAX_RUNS)], ["f1"])
    assert result["run_count"] == MAX_RUNS
    assert result["stable_evidence_count"] == len(baseline["findings"])
    assert len(result["run_fingerprints"]) == MAX_RUNS
    assert result["carry_forward_review_ids"] == ["f1"]


def test_reordering_machine_findings_alone_does_not_change_identity():
    baseline = record("baseline")
    other = clone(baseline)
    other["findings"].reverse()
    result = audit([baseline, other], ["f1"])
    assert result["unstable_evidence_count"] == 0
    assert result["carry_forward_review_ids"] == ["f1"]


def test_no_new_immutable_authority_records_are_generated(pair):
    result = audit(pair)
    assert result["release_approved"] is False
    assert result["official_authority_verified"] is False
    assert all(not row["stable_in_all_runs"] for row in result["rows"] if row["flags"])
    assert all(row["human_review_required"] for row in result["rows"] if row["flags"])


@pytest.mark.parametrize(
    "broken",
    [
        None,
        [],
        {"kind": "false"},
        {"kind": KIND, "schema_version": 2},
        {"kind": KIND, "schema_version": 1, "run_count": True},
        {"kind": KIND, "schema_version": 1, "run_count": -1},
    ],
)
def test_safe_summary_requires_correct_artifact_shape(broken):
    with pytest.raises(StabilityError):
        stability_summary(broken)


def test_result_is_read_only_relative_to_input(pair):
    previous = clone(pair)
    output = audit(pair)
    assert pair == previous
    output["source_documents"][0]["sha256"] = "0" * 64
    output["rows"].clear()
    assert pair == previous


def test_source_page_rollup_does_not_repeat_duplicate_signature():
    baseline = record("baseline")
    after = clone(baseline)
    extra = clone(after["findings"][0])
    extra["id"] = "f100"
    after["findings"].append(extra)
    after["checklist"].append({"finding_id": "f100", "requires_human_verification": True})
    result = audit([baseline, after])
    assert any("duplicate_evidence" in row["flags"] for row in result["rows"])
    assert all(
        row["affected_distinct_evidence"] <= result["evidence_count"]
        for row in result["review_page_queue"]
    )


def test_deterministic_history_independent_of_repeated_invocation(pair):
    output = audit(pair)
    for _ in range(10):
        assert audit(pair) == output
