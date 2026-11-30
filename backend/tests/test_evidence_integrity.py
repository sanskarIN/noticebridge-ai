"""Source quotation geometry is a local, limited check, never issuer authentication."""

from __future__ import annotations

import copy
import hashlib
from types import SimpleNamespace

import pymupdf
import pytest

from noticebridge.evidence_integrity import (
    QUOTE_STATUSES,
    EvidenceIntegrityError,
    QuoteAssessment,
    audit_summary,
    collect_references,
    inspect_pdf_quotes,
    make_reference,
    normalize_quote,
    validate_reference,
)


def source_pdf(lines=("Application deadline is 25 December 2026",), *, rotation=0):
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    for index, line in enumerate(lines):
        page.insert_text((52, 75 + 35 * index), line, fontsize=11)
    if rotation:
        page.set_rotation(rotation)
    content = document.tobytes()
    bbox = document[0].get_text("blocks")[0][:4]
    dimensions = document[0].rect
    document.close()
    return content, bbox, dimensions


def reference(
    contents=None,
    bbox=None,
    *,
    text="Application deadline is 25 December 2026",
    role="original",
    extraction="native",
    rotation=0,
):
    data, real_bbox, rect = source_pdf(rotation=rotation) if contents is None else contents
    box = bbox or real_bbox
    item = make_reference(
        role=role,
        page=1,
        text=text,
        bbox=box,
        page_width=rect.width,
        page_height=rect.height,
        page_rotation=rotation,
        extraction=extraction,
    )
    return data, item


def synthetic_report(old: bytes, revised: bytes, quote):
    def doc(role, contents):
        return SimpleNamespace(id=role, sha256=hashlib.sha256(contents).hexdigest(), page_count=1)

    return SimpleNamespace(
        documents=[doc("original", old), doc("revised", revised)],
        findings=[SimpleNamespace(original=quote, revised=None, supporting_evidence=[])],
    )


def mock_evidence(item):
    return SimpleNamespace(
        document_id=item.role,
        page=item.page,
        text=item.text,
        bbox=item.bbox,
        page_width=item.page_width,
        page_height=item.page_height,
        page_rotation=item.page_rotation,
        extraction_method=item.extraction,
    )


def inspect(contents, item):
    return inspect_pdf_quotes(
        contents,
        role=item.role,
        expected_sha256=hashlib.sha256(contents).hexdigest(),
        page_count=1,
        references=[item],
    )[0]


def test_native_quote_can_be_independently_located_at_its_box():
    data, item = reference()
    status = inspect(data, item)
    assert status.status == "native_quote_at_bbox"
    assert status.native_match and status.bbox_match
    assert not status.manual_review_required
    assert not status.authority_verified


def test_quote_appears_on_page_but_not_at_its_claimed_location():
    data, item = reference()
    misplaced = make_reference(
        role=item.role,
        page=item.page,
        text=item.text,
        bbox=(300, 400, 490, 425),
        page_width=item.page_width,
        page_height=item.page_height,
        page_rotation=0,
        extraction="native",
    )
    outcome = inspect(data, misplaced)
    assert outcome.status == "native_quote_elsewhere_on_page"
    assert outcome.native_match and not outcome.bbox_match
    assert outcome.manual_review_required


def test_missing_native_quote_never_matches_by_similarity():
    data, item = reference(text="The amount payable is 999999 USD")
    outcome = inspect(data, item)
    assert outcome.status == "native_quote_not_found"
    assert not outcome.native_match


def test_machine_ocr_cannot_be_independently_confirmed_as_native():
    data, item = reference(extraction="ocr")
    outcome = inspect(data, item)
    assert outcome.status == "ocr_requires_manual_review"
    assert not outcome.native_match and not outcome.bbox_match
    assert outcome.manual_review_required


def test_contradictory_geometry_does_not_turn_page_text_into_a_verified_box():
    data, item = reference()
    wrong = make_reference(
        role="original",
        page=1,
        text=item.text,
        bbox=item.bbox,
        page_width=400,
        page_height=item.page_height,
        page_rotation=0,
        extraction="native",
    )
    assert inspect(data, wrong).status == "invalid_source_geometry"


def test_native_no_text_is_a_manual_review_outcome():
    document = pymupdf.open()
    document.new_page()
    data = document.tobytes()
    document.close()
    _, item = reference()
    assert inspect(data, item).status == "native_text_unavailable"


def test_pdf_fingerprint_is_checked_before_opening_page():
    data, item = reference()
    with pytest.raises(EvidenceIntegrityError, match="fingerprint"):
        inspect_pdf_quotes(
            data, role="original", expected_sha256="0" * 64, page_count=1, references=[item]
        )


def test_encrypted_pdf_is_not_silently_decrypted_for_source_review():
    document = pymupdf.open()
    document.new_page()
    sealed = document.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="reader"
    )
    document.close()
    _, item = reference()
    with pytest.raises(EvidenceIntegrityError, match="Encrypted"):
        inspect_pdf_quotes(
            sealed,
            role="original",
            expected_sha256=hashlib.sha256(sealed).hexdigest(),
            page_count=1,
            references=[item],
        )


def test_quote_normalization_is_conservative_not_semantic():
    assert normalize_quote("\u200fＤeadline\tDECEMBER") == "deadline december"
    assert normalize_quote("December 20") != normalize_quote("December 21")
    assert normalize_quote("revised") != normalize_quote("original")


@pytest.mark.parametrize(
    ("updates", "reason"),
    [
        ({"role": "third"}, "role"),
        ({"page": 0}, "page"),
        ({"page": True}, "page"),
        ({"text": ""}, "quote"),
        ({"bbox": [1, 2, 1, 4]}, "bbox"),
        ({"bbox": [1, 2, float("nan"), 4]}, "bbox"),
        ({"bbox": [1, False, 2, 4]}, "coordinate"),
        ({"page_rotation": 30}, "rotation"),
        ({"page_width": -1}, "geometry"),
        ({"page_height": float("inf")}, "geometry"),
        ({"extraction": "semantic"}, "method"),
    ],
)
def test_make_reference_fails_closed(updates, reason):
    base = dict(
        role="original",
        page=1,
        text="Valid source quote",
        bbox=[2, 2, 72, 19],
        page_width=595,
        page_height=842,
        page_rotation=0,
        extraction="native",
    )
    base.update(updates)
    with pytest.raises(EvidenceIntegrityError, match=reason):
        make_reference(**base)


@pytest.mark.parametrize(
    "field",
    [
        "reference_id",
        "quote_sha256",
        "role",
        "page",
        "bbox",
        "page_width",
        "page_height",
        "extraction",
    ],
)
def test_reference_tamper_is_rejected(field):
    _, item = reference()
    source = item.to_wire()
    value = {
        "reference_id": "quote-" + "0" * 24,
        "quote_sha256": "1" * 64,
        "role": "revised",
        "page": 2,
        "bbox": [2.0, 2.0, 90.0, 18.0],
        "page_width": 600.0,
        "page_height": 830.0,
        "extraction": "ocr",
    }[field]
    source[field] = value
    with pytest.raises(EvidenceIntegrityError):
        validate_reference(source)


def test_reference_metadata_fields_participate_in_identity():
    _, item = reference()
    variants = [
        make_reference(
            role=item.role,
            page=item.page,
            text=item.text,
            bbox=item.bbox,
            page_width=item.page_width + 1,
            page_height=item.page_height,
            page_rotation=0,
            extraction="native",
        ),
        make_reference(
            role=item.role,
            page=item.page,
            text=item.text,
            bbox=item.bbox,
            page_width=item.page_width,
            page_height=item.page_height,
            page_rotation=0,
            extraction="ocr",
        ),
    ]
    assert len({item.reference_id, *[v.reference_id for v in variants]}) == 3


def test_report_collection_deduplicates_but_never_changes_source_roles():
    old, item = reference()
    new, _ = reference()
    evidence = mock_evidence(item)
    report = synthetic_report(old, new, evidence)
    report.findings.append(
        SimpleNamespace(original=evidence, revised=None, supporting_evidence=[evidence])
    )
    refs, skipped = collect_references(report)
    assert refs == [item] and skipped == 0
    refs, skipped = collect_references(report, limit=1)
    assert len(refs) == 1 and skipped == 0


def test_report_collection_detects_cross_document_source_page_forgery():
    old, item = reference()
    report = synthetic_report(old, old, mock_evidence(item))
    report.findings[0].original.page = 2
    with pytest.raises(EvidenceIntegrityError, match="page"):
        collect_references(report)


def test_report_collection_tracks_budget_exclusions_exactly():
    old, item = reference()
    evidence = mock_evidence(item)
    report = synthetic_report(old, old, evidence)
    for index in range(5):
        other = copy.copy(evidence)
        other.text = f"Case line {index}"
        report.findings.append(
            SimpleNamespace(original=other, revised=None, supporting_evidence=[])
        )
    refs, skipped = collect_references(report, limit=2)
    assert len(refs) == 2 and skipped == 4


def test_audit_summary_status_counts_and_authority_claims():
    old, item = reference()
    a = QuoteAssessment(
        item.reference_id,
        item.role,
        item.page,
        item.quote_sha256,
        "native_quote_at_bbox",
        True,
        True,
        False,
    )
    b = QuoteAssessment(
        "quote-" + "f" * 24,
        item.role,
        item.page,
        item.quote_sha256,
        "ocr_requires_manual_review",
        False,
        False,
        True,
    )
    result = audit_summary(
        [a, b],
        original_sha256=hashlib.sha256(old).hexdigest(),
        revised_sha256=hashlib.sha256(old).hexdigest(),
        skipped=3,
    )
    assert result.reference_count == 5
    assert result.native_bbox_matches == 1
    assert result.manual_review_count == 1
    assert result.status_counts["ocr_requires_manual_review"] == 1
    assert set(result.status_counts) == QUOTE_STATUSES
    assert not result.authority_verified and not result.findings_are_official


def test_audit_summary_refuses_invalid_status_and_skipped_value():
    old, item = reference()
    assessment = QuoteAssessment(
        item.reference_id, item.role, 1, item.quote_sha256, "official_verdict", True, True, False
    )
    sha = hashlib.sha256(old).hexdigest()
    with pytest.raises(EvidenceIntegrityError):
        audit_summary([assessment], original_sha256=sha, revised_sha256=sha)
    with pytest.raises(EvidenceIntegrityError):
        audit_summary([], original_sha256=sha, revised_sha256=sha, skipped="2")


def test_empty_quote_list_does_not_make_a_false_source_claim():
    data, _ = reference()
    assert (
        inspect_pdf_quotes(
            data,
            role="original",
            expected_sha256=hashlib.sha256(data).hexdigest(),
            page_count=1,
            references=[],
        )
        == ()
    )
