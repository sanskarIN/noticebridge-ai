"""Independent source-location suggestions never rewrite or authenticate evidence."""

from __future__ import annotations

import hashlib
from copy import deepcopy

import pymupdf
import pytest

from noticebridge.evidence_integrity import make_reference
from noticebridge.quote_candidates import (
    QuoteLocationError,
    _fraction_overlap,
    _quote_score,
    _tokens,
    _valid_box,
    generate_quote_proposals,
    validate_proposals,
)


@pytest.fixture
def pdf():
    doc = pymupdf.open()
    for page in range(3):
        sheet = doc.new_page()
        sheet.insert_text((52, 85), f"Application deadline for group {page}: 15 December 2026.")
        sheet.insert_text((52, 145), "Examination entry requires a valid hall ticket.")
        sheet.insert_text((52, 205), "Candidate fee is Rs 350 for this registration.")
    content = doc.tobytes()
    doc.close()
    return content


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ref(
    *,
    page=1,
    text="Application deadline for group 0: 15 December 2026.",
    role="original",
    extraction="native",
    bbox=(52.0, 300.0, 300.0, 320.0),
):
    return make_reference(
        role=role,
        page=page,
        text=text,
        bbox=bbox,
        page_width=595.0,
        page_height=842.0,
        page_rotation=0,
        extraction=extraction,
    )


def scan(pdf: bytes, references=None, *, nearby=0, maximum=5):
    references = [ref()] if references is None else references
    return generate_quote_proposals(
        pdf,
        role="original",
        expected_sha256=digest(pdf),
        page_count=3,
        references=references,
        nearby_pages=nearby,
        maximum=maximum,
    )


def first(result):
    return result["proposals"][0]


def suggestion(result):
    return first(result)["potential_locations"][0]


def test_independent_pdf_extraction_suggests_moved_source_location(pdf):
    result = scan(pdf)
    assert result["kind"] == "noticebridge-native-quotation-location-proposals"
    assert result["source_sha256"] == digest(pdf)
    assert result["source_page_count"] == 3
    assert first(result)["status"] == "native_candidate_locations"
    assert first(result)["reported_bbox"] == [52, 300, 300, 320]
    assert suggestion(result)["suggested_page"] == 1
    assert suggestion(result)["combined_score"] == 1
    assert 52 - 1 <= suggestion(result)["suggested_bbox"][0] <= 52 + 1
    assert suggestion(result)["human_visual_verification_required"] is True
    assert suggestion(result)["evidence_auto_corrected"] is False
    assert suggestion(result)["issuer_authority_verified"] is False
    assert first(result)["authority_verified"] is False
    assert result["original_evidence_modified"] is False
    assert result["release_approved"] is False


def test_source_does_not_copy_private_quotation_into_result(pdf):
    selected = ref()
    result = scan(pdf, [selected])
    text = str(result)
    assert selected.text not in text
    assert "hall ticket" not in text
    assert "Application deadline" not in text
    assert selected.quote_sha256 in text
    assert result["source_sha256"] == digest(pdf)


def test_exact_bbox_is_not_recommended_as_repair(pdf):
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        actual_bbox = document[0].get_text("dict")["blocks"][0]["lines"][0]["bbox"]
    source = ref(bbox=actual_bbox)
    result = scan(pdf, [source])
    assert first(result)["status"] == "no_native_candidate"
    assert first(result)["potential_locations"] == []


def test_lookahead_does_not_silently_search_other_pages(pdf):
    source = ref(page=2, text="Application deadline for group 0: 15 December 2026.")
    local = scan(pdf, [source], nearby=0)
    assert first(local)["status"] in {"no_native_candidate", "native_candidate_locations"}
    nearby = scan(pdf, [source], nearby=1)
    assert any(item["suggested_page"] == 1 for item in first(nearby)["potential_locations"])


def test_cannot_exceed_declared_nearby_page_window(pdf):
    with pytest.raises(QuoteLocationError):
        scan(pdf, nearby=3)
    with pytest.raises(QuoteLocationError):
        scan(pdf, nearby=-1)
    with pytest.raises(QuoteLocationError):
        scan(pdf, nearby=True)


def test_ocr_stays_manual_and_is_not_automatically_retyped(pdf):
    source = ref(extraction="ocr")
    result = scan(pdf, [source])
    assert first(result)["status"] == "manual_ocr_location_review"
    assert suggestion(result)["candidate_extraction"] == "native"
    assert suggestion(result)["evidence_auto_corrected"] is False
    assert first(result)["original_extraction"] == "ocr"


def test_matching_numbers_alone_do_not_create_a_compelling_quotation():
    overlap, ordered, combined = _quote_score(
        "The application deadline was moved to 15 December 2026",
        "The examination date is 15 December 2026",
    )
    assert overlap < 1
    assert ordered < 1
    assert combined < 1


def test_normalization_retains_dates_and_amounts_for_human_review():
    assert _tokens("Rs. 450") != _tokens("Rs. 550")
    assert _tokens("Fee ₹250") != _tokens("Fee ₹350")
    assert _tokens("15 December 2026") != _tokens("16 December 2026")


def test_normalization_handles_unicode_bidi_and_spacing():
    a = _tokens("Exam   Deadline\u202e : 15  December 2026")
    b = _tokens("exam deadline: 15 december 2026")
    assert a == b


def test_multiset_overlap_preserves_repeated_words():
    words = ("date", "date", "date", "changed")
    other = ("date", "changed")
    score = _fraction_overlap(words, other)
    assert 0 < score < 1


def test_unrelated_text_does_not_create_a_candidate(pdf):
    source = ref(text="Absolutely unrelated text that is not printed anywhere.")
    result = scan(pdf, [source])
    assert first(result)["status"] == "no_native_candidate"
    assert first(result)["potential_locations"] == []


def test_document_without_text_is_inconclusive_not_exact(pdf):
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page()
    raw = doc.tobytes()
    doc.close()
    result = scan(raw)
    assert first(result)["status"] == "no_native_candidate"
    assert first(result)["potential_locations"] == []
    assert first(result)["human_visual_verification_required"] is True


def test_unsupported_document_type_is_rejected(pdf):
    with pytest.raises(QuoteLocationError):
        generate_quote_proposals(
            b"not a pdf",
            role="original",
            expected_sha256=digest(b"not a pdf"),
            page_count=1,
            references=[],
        )


def test_modified_source_bytes_rejected_before_extraction(pdf):
    with pytest.raises(QuoteLocationError, match="fingerprint"):
        generate_quote_proposals(
            pdf, role="original", expected_sha256="a" * 64, page_count=3, references=[ref()]
        )


def test_unknown_source_role_rejected(pdf):
    with pytest.raises(QuoteLocationError, match="role"):
        generate_quote_proposals(
            pdf, role="other", expected_sha256=digest(pdf), page_count=3, references=[]
        )


def test_invalid_page_count_rejected(pdf):
    with pytest.raises(QuoteLocationError):
        generate_quote_proposals(
            pdf, role="original", expected_sha256=digest(pdf), page_count=0, references=[]
        )
    with pytest.raises(QuoteLocationError, match="page count"):
        generate_quote_proposals(
            pdf, role="original", expected_sha256=digest(pdf), page_count=2, references=[ref()]
        )


def test_source_quote_role_cannot_be_changed(pdf):
    with pytest.raises(QuoteLocationError):
        scan(pdf, [ref(role="revised")])


def test_source_quote_page_exceeds_pdf_page_budget(pdf):
    with pytest.raises(QuoteLocationError):
        scan(pdf, [ref(page=4)])


def test_duplicate_source_quote_reference_rejected(pdf):
    source = ref()
    with pytest.raises(QuoteLocationError):
        scan(pdf, [source, source])


def test_boolean_candidate_budget_is_not_valid_number(pdf):
    with pytest.raises(QuoteLocationError):
        scan(pdf, maximum=True)


def test_per_source_candidate_budget_is_enforced(pdf):
    result = scan(pdf, nearby=2, maximum=2)
    assert len(first(result)["potential_locations"]) <= 2
    assert result["inspected_reference_count"] == 1


def test_empty_source_reference_batch_is_explicit_and_safe(pdf):
    result = generate_quote_proposals(
        pdf,
        role="original",
        expected_sha256=digest(pdf),
        page_count=3,
        references=[],
    )
    assert result["inspected_reference_count"] == 0
    assert result["proposals"] == []
    assert result["release_approved"] is False


def test_original_quote_source_is_not_mutated_by_location_review(pdf):
    source = ref()
    before = source.to_wire()
    scan(pdf, [source])
    assert source.to_wire() == before


def test_candidate_order_is_deterministic_and_replayable(pdf):
    references = [ref(), ref(text="Candidate fee is Rs 350 for this registration.")]
    one = scan(pdf, references, nearby=2)
    two = scan(pdf, references, nearby=2)
    assert one == two
    for row in one["proposals"]:
        scores = [item["combined_score"] for item in row["potential_locations"]]
        assert scores == sorted(scores, reverse=True)


def test_parent_validates_worker_response_and_cannot_change_authority(pdf):
    source = ref()
    result = scan(pdf, [source])
    assert (
        validate_proposals(
            result, source_sha256=digest(pdf), source_role="original", expected_references=[source]
        )
        == result
    )
    copy = deepcopy(result)
    copy["release_approved"] = True
    with pytest.raises(QuoteLocationError):
        validate_proposals(
            copy, source_sha256=digest(pdf), source_role="original", expected_references=[source]
        )


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("source_sha256", "bad"),
        ("source_role", "revised"),
        ("inspected_reference_count", 0),
        ("truncated_page_count", -1),
        ("release_approved", True),
        ("native_source_authority_verified", True),
        ("original_evidence_modified", True),
        ("kind", "trusted-correction"),
        ("schema_version", True),
    ],
)
def test_parent_rejects_tampered_worker_envelope(pdf, path, value):
    source = ref()
    raw = scan(pdf, [source])
    raw[path] = value
    with pytest.raises(QuoteLocationError):
        validate_proposals(
            raw, source_sha256=digest(pdf), source_role="original", expected_references=[source]
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("reference_id", "wrong"),
        ("quote_sha256", "wrong"),
        ("document_role", "revised"),
        ("reported_page", 9),
        ("reported_bbox", [0, 1, 2, 3]),
        ("original_extraction", "ocr"),
        ("status", "automatically_verified"),
        ("native_page_limit_reached", 9),
        ("human_visual_verification_required", False),
        ("authority_verified", True),
    ],
)
def test_parent_rejects_tampered_quote_record(pdf, field, value):
    source = ref()
    raw = scan(pdf, [source])
    raw["proposals"][0][field] = value
    with pytest.raises(QuoteLocationError):
        validate_proposals(
            raw, source_sha256=digest(pdf), source_role="original", expected_references=[source]
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("reference_id", "wrong"),
        ("original_source_role", "revised"),
        ("claimed_page", 2),
        ("suggested_page", 99),
        ("suggested_bbox", [-100, 0, 2, 4]),
        ("candidate_quote_sha256", "z" * 64),
        ("token_overlap", True),
        ("token_order_score", 2.0),
        ("combined_score", float("nan")),
        ("page_distance", -1),
        ("candidate_extraction", "ocr"),
        ("human_visual_verification_required", False),
        ("issuer_authority_verified", True),
        ("evidence_auto_corrected", True),
    ],
)
def test_parent_rejects_tampered_candidate_record(pdf, field, value):
    source = ref()
    raw = scan(pdf, [source])
    raw["proposals"][0]["potential_locations"][0][field] = value
    with pytest.raises((QuoteLocationError, TypeError, ValueError)):
        validate_proposals(
            raw, source_sha256=digest(pdf), source_role="original", expected_references=[source]
        )


def test_box_validator_rejects_nonfinite_and_reversed_geometry():
    assert not _valid_box((2.0, 2.0, 1.0, 3.0), 595, 842, 0)
    assert not _valid_box((2.0, 2.0, float("nan"), 4.0), 595, 842, 0)
    assert _valid_box((2.0, 2.0, 4.0, 4.0), 595, 842, 0)
