"""Page-level review atlas preserves ambiguity, evidence roles and extraction limits."""

from __future__ import annotations

import copy
import hashlib
from types import SimpleNamespace

import pytest

from noticebridge.page_coverage import CoverageAtlasError, build_page_atlas


def document(
    role: str,
    *,
    pages: int = 3,
    empty=None,
    ocr=None,
    selected=None,
    unchecked=None,
    lines: int = 4,
):
    empty = empty or []
    ocr = ocr or []
    selected = selected or []
    unchecked = unchecked or []
    return SimpleNamespace(
        id=role,
        sha256=hashlib.sha256(f"{role}-fictional".encode()).hexdigest(),
        page_count=pages,
        line_count=lines,
        has_extractable_text=lines > 0,
        pages_with_text=pages - len(empty),
        pages_without_text=empty,
        ocr_pages=ocr,
        ocr_page_count=len(ocr),
        ocr_override_pages=selected,
        pages_with_unchecked_images=unchecked,
    )


def evidence(role: str, page: int, *, method="native"):
    return SimpleNamespace(
        document_id=role,
        filename=f"{role}.pdf",
        page=page,
        text="Private fictional eligibility passage",
        extraction_method=method,
    )


def finding(
    id_="f1",
    status="possible_change",
    method="deterministic",
    a=None,
    b=None,
    support=None,
    authority=False,
):
    return SimpleNamespace(
        id=id_,
        status=status,
        match_method=method,
        original=a or evidence("original", 1),
        revised=b or evidence("revised", 1),
        supporting_evidence=support or [],
        authority_verified=authority,
    )


def task(id_="f1", *, required=True):
    return SimpleNamespace(finding_id=id_, requires_human_verification=required)


def report(*, old=None, new=None, findings=None, tasks=None):
    return SimpleNamespace(
        documents=[old or document("original"), new or document("revised")],
        findings=[finding()] if findings is None else findings,
        checklist=[task()] if tasks is None else tasks,
    )


def test_atlas_has_real_page_numbers_source_roles_and_hashes():
    data = report()
    atlas = build_page_atlas(data)
    assert atlas["kind"] == "noticebridge-private-page-extraction-atlas"
    assert atlas["summary"]["pages"] == 6
    assert atlas["documents"][0]["role"] == "original"
    assert atlas["documents"][1]["role"] == "revised"
    assert atlas["documents"][0]["sha256"] == data.documents[0].sha256
    assert atlas["queue"][0]["page"] == 1
    assert atlas["queue"][0]["document_role"] == "original"
    assert atlas["queue"][0]["finding_ids"] == ["f1"]


def test_native_text_is_not_labeled_complete():
    atlas = build_page_atlas(report())
    assert atlas["summary"]["page_states"]["native_text_present"] == 6
    assert atlas["all_source_pages_fully_captured"] is False
    assert atlas["source_text_completeness_proven"] is False
    assert atlas["issuer_identity_verified"] is False
    assert atlas["release_approved"] is False


def test_uncovered_pages_have_highest_urgent_review_priority():
    data = report(old=document("original", pages=3, empty=[2]))
    atlas = build_page_atlas(data)
    entry = atlas["queue"][0]
    assert entry["document_role"] == "original"
    assert entry["page"] == 2
    assert entry["text_state"] == "no_extractable_text"
    assert entry["attention_score"] >= 10
    assert entry["text_not_found_warning"] is True


def test_ocr_page_is_not_promoted_to_native_source_or_verified():
    data = report(
        old=document("original", pages=3, ocr=[1]),
        findings=[finding(a=evidence("original", 1, method="ocr"))],
    )
    atlas = build_page_atlas(data)
    record = next(x for x in atlas["queue"] if x["document_role"] == "original" and x["page"] == 1)
    assert record["text_state"] == "ocr_text"
    assert record["ocr_was_used"] is True
    assert record["verified_official_source"] is False
    assert any("OCR" in text for text in record["attention_reasons"])


def test_unchecked_image_page_is_visible_even_with_native_text():
    data = report(new=document("revised", unchecked=[3]))
    atlas = build_page_atlas(data)
    record = next(x for x in atlas["queue"] if x["document_role"] == "revised" and x["page"] == 3)
    assert record["unchecked_image"] is True
    assert record["text_state"] == "native_text_with_unchecked_images"
    assert record["attention_score"] >= 8


def test_empty_selected_ocr_page_increases_attention():
    data = report(old=document("original", empty=[3], selected=[3]))
    entry = next(
        x
        for x in build_page_atlas(data)["queue"]
        if x["document_role"] == "original" and x["page"] == 3
    )
    assert entry["ocr_recovery_selected"] is True
    assert entry["ocr_was_used"] is False
    assert entry["attention_score"] >= 13


def test_semantic_model_proposal_is_unverified_and_reviewable():
    data = report(findings=[finding(method="semantic_proposal")])
    entry = build_page_atlas(data)["queue"][0]
    assert any("model" in text for text in entry["attention_reasons"])
    assert entry["verified_official_source"] is False


def test_contradictions_are_prioritized_without_resolving_them():
    data = report(findings=[finding(status="contradiction")])
    entry = build_page_atlas(data)["queue"][0]
    assert entry["finding_status_counts"]["contradiction"] == 1
    assert any("Contradictory" in text for text in entry["attention_reasons"])


def test_missing_information_is_reviewed_not_assumed_canceled():
    data = report(findings=[finding(status="missing_information")])
    entry = build_page_atlas(data)["queue"][0]
    assert entry["finding_status_counts"]["missing_information"] == 1
    assert any("Unmatched" in text for text in entry["attention_reasons"])


def test_checklist_counts_source_linked_tasks_not_unverified_completion():
    data = report()
    atlas = build_page_atlas(data)
    assert atlas["summary"]["source_review_task_page_associations"] == 2
    assert atlas["queue"][0]["human_review_tasks"] == 1
    assert atlas["all_source_pages_independently_reviewed"] is False


def test_optional_nonmandatory_task_does_not_add_priority():
    atlas = build_page_atlas(report(tasks=[task(required=False)]))
    assert atlas["summary"]["source_review_task_page_associations"] == 0


def test_multiple_evidence_quotes_on_one_page_count_one_finding_per_page():
    data = report(findings=[finding(support=[evidence("original", 1)])])
    atlas = build_page_atlas(data)
    row = next(x for x in atlas["queue"] if x["document_role"] == "original" and x["page"] == 1)
    assert row["finding_ids"] == ["f1"]
    assert row["finding_status_counts"]["possible_change"] == 1


def test_multiple_findings_on_page_are_counted_separately():
    data = report(findings=[finding(id_="f1"), finding(id_="f2")], tasks=[task("f1"), task("f2")])
    atlas = build_page_atlas(data)
    row = atlas["queue"][0]
    assert row["finding_ids"] == ["f1", "f2"]
    assert row["human_review_tasks"] == 2


def test_pages_without_finding_still_appear_in_the_source_inventory():
    atlas = build_page_atlas(report(findings=[], tasks=[]))
    assert atlas["summary"]["pages"] == 6
    assert atlas["summary"]["pages_with_source_linked_findings"] == 0
    assert len(atlas["queue"]) == 6


def test_queue_budget_truncates_without_lying_about_uninspected_pages():
    atlas = build_page_atlas(report(), max_queue=2)
    assert len(atlas["queue"]) == 2
    assert atlas["summary"]["omitted_pages"] == 4
    assert atlas["summary"]["page_queue_limit"] == 2


def test_priority_order_breaks_ties_by_source_role_and_page_number():
    atlas = build_page_atlas(report(findings=[], tasks=[]))
    assert [(p["document_role"], p["page"]) for p in atlas["queue"]] == [
        ("original", 1),
        ("original", 2),
        ("original", 3),
        ("revised", 1),
        ("revised", 2),
        ("revised", 3),
    ]


def test_report_text_never_copied_into_page_atlas_json():
    import json

    sensitive = "Private applicant ABC document deadline"
    data = report()
    data.findings[0].original.text = sensitive
    encoded = json.dumps(build_page_atlas(data))
    assert sensitive not in encoded
    assert "original.pdf" not in encoded
    assert "revised.pdf" not in encoded


def test_report_not_mutated_by_page_atlas():
    data = report()
    before = copy.deepcopy(data)
    build_page_atlas(data)
    assert data == before


@pytest.mark.parametrize("invalid", [0, -1, True, 161, 1.5, "2", None])
def test_invalid_queue_budget_rejected(invalid):
    with pytest.raises(CoverageAtlasError):
        build_page_atlas(report(), max_queue=invalid)


@pytest.mark.parametrize("invalid", [0, -1, True, 81, 1.5, "3", None])
def test_invalid_source_page_count_rejected(invalid):
    data = report()
    data.documents[0].page_count = invalid
    with pytest.raises(CoverageAtlasError):
        build_page_atlas(data)


@pytest.mark.parametrize("invalid", ["abc", "A" * 64, None, 123, False])
def test_invalid_source_hash_rejected(invalid):
    data = report()
    data.documents[0].sha256 = invalid
    with pytest.raises(CoverageAtlasError):
        build_page_atlas(data)


@pytest.mark.parametrize("invalid", [[3, 2], [1, 1], [0], [99], "1", None, [True]])
def test_invalid_uncovered_pages_rejected(invalid):
    data = report()
    data.documents[0].pages_without_text = invalid
    with pytest.raises(CoverageAtlasError):
        build_page_atlas(data)


def test_ocr_page_must_not_overlap_empty_page():
    data = report(old=document("original", empty=[2], ocr=[2]))
    with pytest.raises(CoverageAtlasError, match="overlaps"):
        build_page_atlas(data)


def test_ocr_selection_cannot_claim_silent_natively_extracted_page():
    data = report(old=document("original", selected=[3]))
    with pytest.raises(CoverageAtlasError, match="Selected OCR"):
        build_page_atlas(data)


def test_native_image_warning_cannot_overlap_ocr():
    data = report(old=document("original", ocr=[2], unchecked=[2]))
    with pytest.raises(CoverageAtlasError, match="overlaps"):
        build_page_atlas(data)


def test_evidence_cannot_reference_empty_page():
    data = report(old=document("original", empty=[1]))
    with pytest.raises(CoverageAtlasError, match="no text"):
        build_page_atlas(data)


def test_evidence_cannot_claim_ocr_on_unlisted_page():
    data = report(findings=[finding(a=evidence("original", 1, method="ocr"))])
    with pytest.raises(CoverageAtlasError, match="method conflicts"):
        build_page_atlas(data)


def test_evidence_page_outside_document_bounds_rejected():
    data = report(findings=[finding(a=evidence("original", 79))])
    with pytest.raises(CoverageAtlasError, match="page"):
        build_page_atlas(data)


def test_finding_with_unknown_role_rejected():
    data = report(findings=[finding(a=evidence("other", 1))])
    with pytest.raises(CoverageAtlasError, match="role"):
        build_page_atlas(data)


def test_finding_authority_self_certification_rejected():
    data = report(findings=[finding(authority=True)])
    with pytest.raises(CoverageAtlasError, match="authority"):
        build_page_atlas(data)


def test_duplicate_finding_ids_rejected():
    data = report(findings=[finding(id_="f1"), finding(id_="f1")])
    with pytest.raises(CoverageAtlasError, match="Duplicate finding"):
        build_page_atlas(data)


def test_orphaned_checklist_item_rejected():
    data = report(tasks=[task("missing")])
    with pytest.raises(CoverageAtlasError, match="source finding"):
        build_page_atlas(data)


def test_checklist_does_not_count_duplicate_task_ids():
    data = report(tasks=[task("f1"), task("f1")])
    with pytest.raises(CoverageAtlasError, match="unique"):
        build_page_atlas(data)


def test_partial_coverage_is_not_considered_evidence_of_deleted_requirements():
    data = report(old=document("original", empty=[3]))
    output = build_page_atlas(data)
    assert output["source_text_completeness_proven"] is False
    assert output["queue"][0]["text_not_found_warning"] is True


def test_zero_text_pages_cannot_include_an_evidence_quote():
    data = report(
        old=document("original", pages=1, empty=[1], lines=0), new=document("revised", pages=1)
    )
    with pytest.raises(CoverageAtlasError, match="no text"):
        build_page_atlas(data)


def test_large_page_count_can_be_indexed_without_materializing_quote_bytes():
    data = report(
        old=document("original", pages=80), new=document("revised", pages=80), findings=[], tasks=[]
    )
    atlas = build_page_atlas(data)
    assert atlas["summary"]["pages"] == 160
    assert atlas["summary"]["omitted_pages"] == 0
    assert atlas["summary"]["pages_with_source_linked_findings"] == 0
