"""Threat-driven tests for immutable, source-bound comparison reprocessing."""

from __future__ import annotations

import copy
import hashlib

import pytest

from noticebridge.comparison_drift import (
    DriftError,
    analyze_drift,
    drift_summary,
)


def citation(
    role: str,
    text: str,
    *,
    page: int = 1,
    extraction: str = "native",
    bbox: list[float] | None = None,
) -> dict:
    return {
        "document_id": role,
        "filename": f"{role}.pdf",
        "page": page,
        "text": text,
        "bbox": bbox or [40, 70, 500, 91],
        "extraction_method": extraction,
        "page_width": 595,
        "page_height": 842,
        "page_rotation": 0,
    }


def finding(
    key: str,
    *,
    old: str | None = "Deadline 13 January 2027",
    new: str | None = "Deadline 19 January 2027",
    status: str = "confirmed_change",
    category: str = "deadline",
    method: str = "deterministic",
    page: int = 1,
) -> dict:
    return {
        "id": key,
        "status": status,
        "category": category,
        "match_method": method,
        "original": citation("original", old, page=page) if old is not None else None,
        "revised": citation("revised", new, page=page) if new is not None else None,
        "supporting_evidence": [],
        "field_changes": [],
        "authority_verified": False,
    }


def report(
    *items: dict,
    coverage: str = "all_pages_have_text",
    warning: str | None = None,
    assistance: str = "not_requested",
) -> dict:
    return {
        "documents": [
            {
                "id": role,
                "filename": f"{role}.pdf",
                "page_count": 3,
                "sha256": hashlib.sha256(role.encode()).hexdigest(),
            }
            for role in ("original", "revised")
        ],
        "findings": list(items),
        "text_coverage": coverage,
        "semantic_assistance": assistance,
        "warnings": [warning] if warning else [],
        "checklist": [
            {"finding_id": item["id"], "requires_human_verification": True} for item in items
        ],
    }


def clone(value):
    return copy.deepcopy(value)


def baseline():
    return report(finding("f1"))


def expect_failure(before, after, match: str | None = None):
    # An empty regular expression would always match and produce 52 warnings.
    # Without a message expectation, assert only the DriftError type.
    with pytest.raises(DriftError, match=match):
        analyze_drift(before, after)


def test_exact_same_report_has_no_drift_and_one_unreviewed_checklist_task():
    actual = analyze_drift(baseline(), baseline())
    assert actual["baseline_findings"] == 1
    assert actual["candidate_findings"] == 1
    assert actual["changes"] == []
    assert actual["counts"]["unchanged_evidence_and_conclusion"] == 1
    assert actual["candidate_review_tasks_pending"] == 1
    assert actual["human_review_required"] is True
    assert actual["official_authority_verified"] is False
    assert actual["release_approved"] is False


def test_exact_source_and_result_carry_prior_completed_review():
    outcome = analyze_drift(baseline(), baseline(), reviewed_baseline=["f1"])
    assert outcome["carry_forward_review_ids"] == ["f1"]
    assert outcome["candidate_review_tasks_pending"] == 0
    assert outcome["review_marks_not_carried"] == 0
    assert outcome["human_review_required"] is False


def test_stable_source_signature_ignores_ephemeral_finding_identifier():
    old = baseline()
    new = report(finding("f19"))
    result = analyze_drift(old, new, reviewed_baseline=["f1"])
    assert result["changes"] == []
    assert result["carry_forward_review_ids"] == ["f19"]
    assert result["candidate_review_tasks_pending"] == 0


def test_reordered_findings_still_match_their_original_source_quotes():
    first = report(
        finding("f1"), finding("f2", old="Exam date is 1 May 2027", new="Exam date is 3 May 2027")
    )
    second = report(
        finding("f201", old="Exam date is 1 May 2027", new="Exam date is 3 May 2027"),
        finding("f202"),
    )
    outcome = analyze_drift(first, second, reviewed_baseline=["f1", "f2"])
    assert outcome["changes"] == []
    assert outcome["carry_forward_review_ids"] == ["f201", "f202"]


def test_exam_date_category_is_supported_by_drift_replay():
    source = report(
        finding(
            "f1",
            old="Exam date is 1 May 2027",
            new="Exam date is 3 May 2027",
            category="exam_date",
        )
    )
    outcome = analyze_drift(source, clone(source))
    assert outcome["counts"]["unchanged_evidence_and_conclusion"] == 1


@pytest.mark.parametrize(
    ("kind", "category", "original", "revised"),
    [
        ("percentage", "eligibility", "60", "65"),
        ("age", "eligibility", "18", "21"),
        ("qualification", "eligibility", "btech", "mtech"),
        ("experience", "eligibility", "24", "36"),
        ("count", "vacancy", "120", "150"),
        ("date", "correction_window", "2027-05-01", "2027-05-03"),
        ("modality", "instruction", "required", "permitted"),
    ],
)
def test_policy_value_kinds_are_supported_by_drift_replay(
    kind, category, original, revised
):
    source = report(finding("f1", category=category))
    source["findings"][0]["field_changes"] = [
        {
            "kind": kind,
            "outcome": "changed",
            "original": {
                "kind": kind,
                "raw": original,
                "canonical": original,
                "confidence": "parsed",
            },
            "revised": {
                "kind": kind,
                "raw": revised,
                "canonical": revised,
                "confidence": "parsed",
            },
        }
    ]
    outcome = analyze_drift(source, clone(source))
    assert outcome["counts"]["unchanged_evidence_and_conclusion"] == 1


def test_changed_machine_status_cannot_inherit_review_even_if_quote_unchanged():
    first = baseline()
    second = report(finding("f2", status="possible_change"))
    result = analyze_drift(first, second, reviewed_baseline=["f1"])
    assert result["counts"]["changed_machine_conclusion"] == 1
    assert result["changes"][0]["disposition"] == "changed_machine_conclusion"
    assert result["carry_forward_review_ids"] == []
    assert result["review_marks_not_carried"] == 1
    assert result["candidate_review_tasks_pending"] == 1


def test_changed_value_outcome_blocks_review_carry():
    first = baseline()
    second = baseline()
    second["findings"][0]["field_changes"] = [
        {
            "kind": "date",
            "outcome": "uncertain",
            "original": {
                "kind": "date",
                "raw": "13 Jan 2027",
                "canonical": "2027-01-13",
                "confidence": "parsed",
            },
            "revised": {
                "kind": "date",
                "raw": "19 Jan 2027",
                "canonical": "2027-01-19",
                "confidence": "parsed",
            },
        }
    ]
    outcome = analyze_drift(first, second, reviewed_baseline=["f1"])
    assert outcome["counts"]["changed_machine_conclusion"] == 1
    assert outcome["candidate_review_tasks_pending"] == 1


def test_changed_match_method_blocks_review_carry():
    new = baseline()
    new["findings"][0]["match_method"] = "explicit_amendment"
    new["findings"][0]["status"] = "possible_change"
    result = analyze_drift(baseline(), new, reviewed_baseline=["f1"])
    assert result["counts"]["changed_machine_conclusion"] == 1


@pytest.mark.parametrize(
    "change",
    [
        lambda f: f["original"].update(text="Deadline 12 January 2027"),
        lambda f: f["revised"].update(text="Deadline 20 January 2027"),
        lambda f: f["original"].update(bbox=[40, 71, 500, 91]),
        lambda f: f["revised"].update(bbox=[41, 70, 500, 91]),
        lambda f: f["original"].update(extraction_method="ocr"),
        lambda f: f.update(category="instruction"),
        lambda f: f["original"].update(page=2),
        lambda f: f["revised"].update(page=2),
        lambda f: f["original"].update(page_height=843),
        lambda f: f["revised"].update(page_width=594),
        lambda f: f["original"].update(page_rotation=180),
        lambda f: f["revised"].update(page_rotation=180),
    ],
)
def test_any_quote_or_source_location_edit_creates_review_only_drift(change):
    new = baseline()
    change(new["findings"][0])
    result = analyze_drift(baseline(), new, reviewed_baseline=["f1"])
    assert result["carry_forward_review_ids"] == []
    assert result["counts"]["new_evidence"] == 1
    assert result["counts"]["removed_evidence"] == 1
    assert result["candidate_review_tasks_pending"] == 1
    assert all(x["source_authority_verified"] is False for x in result["changes"])
    assert all(x["human_review_required"] is True for x in result["changes"])


def test_added_finding_does_not_rewrite_older_review_progress():
    before = baseline()
    after = report(
        finding("f1"), finding("f2", old="Fee INR 900", new="Fee INR 1200", category="fee")
    )
    output = analyze_drift(before, after, reviewed_baseline=["f1"])
    assert output["counts"]["new_evidence"] == 1
    assert output["carry_forward_review_ids"] == ["f1"]
    assert output["candidate_review_tasks_pending"] == 1
    assert output["review_marks_not_carried"] == 0


def test_removed_finding_drops_review_mark_without_assuming_cancellation():
    result = analyze_drift(baseline(), report(), reviewed_baseline=["f1"])
    assert result["counts"]["removed_evidence"] == 1
    assert result["review_marks_not_carried"] == 1
    assert result["candidate_review_tasks_pending"] == 0
    assert result["human_review_required"] is True


def test_duplicate_quote_signatures_cannot_be_greedily_matched_by_row_order():
    old = report(finding("f1"), finding("f2"))
    after = report(finding("f3"))
    result = analyze_drift(old, after, reviewed_baseline=["f1"])
    assert result["counts"]["ambiguous_duplicate_evidence"] == 1
    assert result["carry_forward_review_ids"] == []
    assert result["candidate_review_tasks_pending"] == 1
    assert result["changes"][0]["baseline_ids"] == ["f1", "f2"]


def test_candidate_duplicates_are_always_review_only():
    result = analyze_drift(
        baseline(), report(finding("f2"), finding("f3")), reviewed_baseline=["f1"]
    )
    assert result["counts"]["ambiguous_duplicate_evidence"] == 1
    assert result["candidate_review_tasks_pending"] == 2
    assert result["carry_forward_review_ids"] == []


def test_independent_duplicate_keys_do_not_prevent_unrelated_safe_carry():
    old = report(
        finding("f1"),
        finding("f2"),
        finding("f3", old="Different requirement", new="Different revision"),
    )
    new = report(
        finding("f11"),
        finding("f12"),
        finding("f13", old="Different requirement", new="Different revision"),
    )
    result = analyze_drift(old, new, reviewed_baseline=["f1", "f3"])
    assert result["counts"]["ambiguous_duplicate_evidence"] == 1
    assert result["counts"]["unchanged_evidence_and_conclusion"] == 1
    assert result["carry_forward_review_ids"] == ["f13"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("sha256", "0" * 64),
        ("page_count", 2),
    ],
)
def test_changed_source_document_fingerprint_or_page_count_rejected(field, value):
    second = baseline()
    second["documents"][0][field] = value
    expect_failure(baseline(), second, "different source PDF bytes")


def test_changed_document_filename_is_allowed_with_identical_source_bytes():
    after = baseline()
    after["documents"][0]["filename"] = "original-renamed.pdf"
    after["findings"][0]["original"]["filename"] = "original-renamed.pdf"
    output = analyze_drift(baseline(), after, reviewed_baseline=["f1"])
    assert output["carry_forward_review_ids"] == ["f1"]
    assert "original-renamed.pdf" not in str(output)


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "incorrect"),
        ("id", "revised"),
        ("sha256", "xyz"),
        ("sha256", "A" * 64),
        ("page_count", 0),
        ("page_count", -1),
        ("page_count", 81),
        ("page_count", True),
        ("filename", ""),
        ("filename", "a" * 201),
        ("filename", 1),
    ],
)
def test_invalid_document_summary_rejected_before_matching(field, value):
    broken = baseline()
    broken["documents"][0][field] = value
    expect_failure(broken, baseline())


@pytest.mark.parametrize(
    "field,value",
    [
        ("document_id", "revised"),
        ("document_id", None),
        ("filename", "wrong.pdf"),
        ("page", 0),
        ("page", 4),
        ("page", True),
        ("page", 1.0),
        ("text", ""),
        ("text", False),
        ("text", "\x00"),
        ("text", "x" * 8001),
        ("extraction_method", "estimated"),
        ("bbox", None),
        ("bbox", [3, 4]),
        ("bbox", [3, 4, 5, 6, 7]),
        ("bbox", [50, 60, 48, 90]),
        ("bbox", [50, 90, 450, 89]),
        ("bbox", [0, 0, 2000, 2000]),
        ("bbox", [True, 0, 50, 80]),
        ("bbox", [float("nan"), 0, 50, 80]),
        ("bbox", [float("inf"), 0, 50, 80]),
        ("page_width", 0),
        ("page_width", float("nan")),
        ("page_height", 0),
        ("page_height", float("inf")),
        ("page_rotation", 45),
        ("page_rotation", True),
    ],
)
def test_malformed_source_quote_or_geometry_fails_closed(field, value):
    broken = baseline()
    broken["findings"][0]["original"][field] = value
    expect_failure(broken, baseline())


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "f0"),
        ("id", "f-1"),
        ("id", "f99999999"),
        ("id", "unused"),
        ("status", "approved"),
        ("status", None),
        ("category", "authority"),
        ("category", None),
        ("match_method", "llm_verified"),
        ("authority_verified", True),
        ("field_changes", "not-a-list"),
        ("field_changes", [{}]),
        ("supporting_evidence", "bad"),
        ("supporting_evidence", [{}] * 13),
    ],
)
def test_invalid_finding_claims_cannot_enter_drift_output(field, value):
    broken = baseline()
    broken["findings"][0][field] = value
    expect_failure(broken, baseline())


def test_nested_parsed_value_kind_cannot_disagree_with_outer_change():
    broken = baseline()
    broken["findings"][0]["field_changes"] = [
        {
            "kind": "date",
            "outcome": "changed",
            "original": {
                "kind": "amount",
                "raw": "13 January 2027",
                "canonical": "2027-01-13",
                "confidence": "parsed",
            },
            "revised": {
                "kind": "date",
                "raw": "19 January 2027",
                "canonical": "2027-01-19",
                "confidence": "parsed",
            },
        }
    ]
    expect_failure(broken, baseline(), "kind differs")


def test_confirmed_change_with_single_role_is_rejected():
    broken = baseline()
    broken["findings"][0]["original"] = None
    expect_failure(broken, baseline(), "both source documents")


def test_semantic_proposal_can_never_claim_confirmation():
    broken = baseline()
    broken["findings"][0]["match_method"] = "semantic_proposal"
    expect_failure(broken, baseline(), "AI suggestion")


def test_ocr_proposal_remains_review_only():
    first = report(finding("ai1", status="possible_change", method="semantic_proposal"))
    second = clone(first)
    output = analyze_drift(first, second)
    assert output["counts"]["unchanged_evidence_and_conclusion"] == 1
    assert output["official_authority_verified"] is False
    assert output["candidate_review_tasks_pending"] == 1


@pytest.mark.parametrize(
    "ids",
    [
        [],
        ["f1", "f1"],
        ["f2"],
        ["f0"],
        ["invalid"],
        "f1",
        {},
        [None],
        [True],
        ["f1"] * 5001,
    ],
)
def test_review_selections_cannot_contain_duplicate_or_unknown_ids(ids):
    if ids == []:
        assert analyze_drift(baseline(), baseline(), reviewed_baseline=ids)
    else:
        with pytest.raises(DriftError):
            analyze_drift(baseline(), baseline(), reviewed_baseline=ids)


def test_checklist_ownership_cannot_be_forged():
    invalid = baseline()
    invalid["checklist"][0]["finding_id"] = "f20"
    expect_failure(baseline(), invalid, "nonexistent finding")


def test_missing_checklist_disables_review_carry_even_for_exact_quote():
    later = baseline()
    later["checklist"] = []
    output = analyze_drift(baseline(), later, reviewed_baseline=["f1"])
    assert output["carry_forward_review_ids"] == []
    assert output["candidate_review_tasks_pending"] == 0


def test_old_checklist_missing_prevents_reinterpreting_ad_hoc_review_mark():
    earlier = baseline()
    earlier["checklist"] = []
    output = analyze_drift(earlier, baseline(), reviewed_baseline=["f1"])
    assert output["carry_forward_review_ids"] == []
    assert output["candidate_review_tasks_pending"] == 1


@pytest.mark.parametrize("coverage", ["partial", "inconclusive"])
def test_coverage_mode_alone_changes_review_requirement(coverage):
    after = report(finding("f1"), coverage=coverage)
    actual = analyze_drift(baseline(), after, reviewed_baseline=["f1"])
    assert actual["coverage"]["changed"] is True
    assert actual["human_review_required"] is True
    assert actual["carry_forward_review_ids"] == ["f1"]


@pytest.mark.parametrize(
    "assistance",
    [
        "no_candidates",
        "unavailable",
        "no_verified_pairs",
        "proposals_added",
    ],
)
def test_semantic_assistance_mode_is_visible_as_a_review_context_change(assistance):
    output = analyze_drift(
        baseline(), report(finding("f1"), assistance=assistance), reviewed_baseline=["f1"]
    )
    assert output["semantic_assistance"]["changed"] is True
    assert output["human_review_required"] is True


def test_warning_changed_even_with_equal_quotes_needs_human_explanation():
    new = report(finding("f1"), warning="PDF page skipped: OCR failed")
    result = analyze_drift(baseline(), new, reviewed_baseline=["f1"])
    assert result["warnings_changed"] is True
    assert result["human_review_required"] is True
    assert "OCR failed" not in str(result)


def test_warning_order_is_not_semantic_drift():
    first = baseline()
    first["warnings"] = ["review one", "review two"]
    second = clone(first)
    second["warnings"].reverse()
    actual = analyze_drift(first, second, reviewed_baseline=["f1"])
    assert actual["warnings_changed"] is False
    assert actual["human_review_required"] is False


def test_drift_artifact_does_not_include_quote_or_filename():
    before = baseline()
    result = analyze_drift(before, report(), reviewed_baseline=["f1"])
    raw = repr(result)
    assert "Deadline 13 January 2027" not in raw
    assert "Deadline 19 January 2027" not in raw
    assert "original.pdf" not in raw
    assert "revised.pdf" not in raw
    assert result["changes"][0]["source_pages"] == [
        {"role": "original", "page": 1, "extraction": "native"},
        {"role": "revised", "page": 1, "extraction": "native"},
    ]


def test_determinism_under_repeated_invocations_and_deepcopy():
    a, b = baseline(), baseline()
    b["findings"][0]["status"] = "possible_change"
    original_a = clone(a)
    original_b = clone(b)
    first = analyze_drift(a, b, reviewed_baseline=["f1"])
    second = analyze_drift(a, b, reviewed_baseline=["f1"])
    assert first == second
    assert a == original_a
    assert b == original_b
    assert first["comparison_sha256"] == second["comparison_sha256"]


def test_digest_changes_when_machine_result_changes():
    a = baseline()
    b = baseline()
    changed = baseline()
    changed["findings"][0]["status"] = "possible_change"
    assert (
        analyze_drift(a, b)["comparison_sha256"] != analyze_drift(a, changed)["comparison_sha256"]
    )


def test_review_marks_do_not_change_the_comparison_digest():
    a = baseline()
    unreviewed = analyze_drift(a, a)
    reviewed = analyze_drift(a, a, reviewed_baseline=["f1"])
    assert unreviewed["comparison_sha256"] == reviewed["comparison_sha256"]


def test_summary_contains_no_raw_findings():
    outcome = analyze_drift(baseline(), report())
    summary = drift_summary(outcome)
    assert "changes" not in summary
    assert "documents" not in summary
    assert "source_pages" not in repr(summary)
    assert summary["official_authority_verified"] is False


def test_invalid_summary_protocol_rejected():
    artifact = analyze_drift(baseline(), baseline())
    artifact["kind"] = "officially-approved"
    with pytest.raises(DriftError):
        drift_summary(artifact)


def test_many_findings_complete_with_reasonable_memory_budget():
    entries = [
        finding(f"f{i}", old=f"Rule {i} before", new=f"Rule {i} after") for i in range(1, 1401)
    ]
    first = report(*entries)
    second = report(*reversed(entries))
    result = analyze_drift(first, second)
    assert result["counts"]["unchanged_evidence_and_conclusion"] == 1400
    assert result["changes"] == []
    assert result["candidate_review_tasks_pending"] == 1400


def test_finding_count_budget_fails_closed():
    too_many = report()
    too_many["findings"] = [finding("f1")] * 5001
    expect_failure(too_many, baseline(), "review budget")


def test_malformed_field_change_raw_text_is_rejected():
    broken = baseline()
    broken["findings"][0]["field_changes"] = [
        {
            "kind": "date",
            "outcome": "changed",
            "original": {"raw": "", "confidence": "parsed", "canonical": "2027-01-13"},
            "revised": {"raw": "2027-01-19", "confidence": "parsed", "canonical": "2027-01-19"},
        }
    ]
    expect_failure(broken, baseline(), "Parsed token")
