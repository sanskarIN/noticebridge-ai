"""Source integrity across disposable native quote-locator worker boundaries."""

from __future__ import annotations

import copy
import hashlib
import json
from types import SimpleNamespace

import pymupdf
import pytest

from noticebridge.evidence_integrity import make_reference
from noticebridge.quote_candidates import QuoteLocationError, validate_proposals
from noticebridge.quote_candidates_process import (
    LocationWorkerError,
    _one_worker,
    run_location_review,
)


@pytest.fixture
def sources():
    doc = pymupdf.open()
    page = doc.new_page()
    passage = "Private synthetic registration deadline 24 February 2027"
    page.insert_text((47, 90), passage)
    raw = doc.tobytes()
    doc.close()
    digest = hashlib.sha256(raw).hexdigest()
    evidence = SimpleNamespace(
        document_id="original",
        page=1,
        text=passage,
        bbox=(47.0, 300.0, 340.0, 318.0),
        page_width=595.0,
        page_height=842.0,
        page_rotation=0,
        extraction_method="native",
    )
    docs = [
        SimpleNamespace(id=role, sha256=digest, page_count=1) for role in ("original", "revised")
    ]
    report = SimpleNamespace(
        documents=docs,
        findings=[SimpleNamespace(original=evidence, revised=None, supporting_evidence=[])],
    )
    reference = make_reference(
        role="original",
        page=1,
        text=passage,
        bbox=evidence.bbox,
        page_width=595,
        page_height=842,
        page_rotation=0,
        extraction="native",
    )
    return raw, report, reference, passage


def test_end_to_end_bound_source_proposal_is_digest_only(sources):
    raw, report, reference, passage = sources
    result = run_location_review(report, original=raw, revised=raw)
    assert result["reference_count"] == 1
    assert result["candidate_count"] >= 1
    assert result["proposal_status_counts"]["native_candidate_locations"] == 1
    assert result["proposals"][0]["reference_id"] == reference.reference_id
    assert result["source_fingerprints"]["original"] == hashlib.sha256(raw).hexdigest()
    assert passage not in json.dumps(result)
    assert not result["source_evidence_replaced"]
    assert not result["issuer_authenticated"]
    assert not result["release_approved"]


def test_no_references_is_a_valid_zero_result(sources):
    raw, report, _, _ = sources
    report.findings = []
    result = run_location_review(report, original=raw, revised=raw)
    assert result["candidate_count"] == 0
    assert result["reference_count"] == 0


def test_stale_source_hash_aborts_before_pdf_parser(sources):
    raw, report, _, _ = sources
    report.documents[0].sha256 = "f" * 64
    with pytest.raises(LocationWorkerError, match="fingerprint"):
        run_location_review(report, original=raw, revised=raw)


def test_stale_source_bytes_aborts_before_pdf_parser(sources):
    raw, report, _, _ = sources
    with pytest.raises(LocationWorkerError, match="fingerprint"):
        run_location_review(report, original=raw + b"noise", revised=raw)


@pytest.mark.parametrize(
    ("nearby", "maximum", "limit"),
    [
        (-1, 1, 1),
        (3, 1, 1),
        (True, 1, 1),
        (0, 0, 1),
        (0, 6, 1),
        (0, True, 1),
        (0, 1, 0),
        (0, 1, 901),
        (0, 1, True),
    ],
)
def test_invalid_caller_limits_never_start_worker(sources, nearby, maximum, limit):
    raw, report, _, _ = sources
    with pytest.raises(LocationWorkerError):
        run_location_review(
            report, original=raw, revised=raw, nearby=nearby, maximum=maximum, limit=limit
        )


def test_worker_response_rejects_altered_status(sources, monkeypatch):
    raw, report, reference, _ = sources
    genuine = _one_worker(
        {
            "role": "original",
            "sha256": hashlib.sha256(raw).hexdigest(),
            "page_count": 1,
            "base64": __import__("base64").b64encode(raw).decode(),
        },
        [reference],
        nearby=0,
        maximum=5,
    )
    copy_result = copy.deepcopy(genuine)
    copy_result["proposals"][0]["status"] = "no_native_candidate"
    with pytest.raises(QuoteLocationError):
        validate_proposals(
            copy_result,
            source_sha256=hashlib.sha256(raw).hexdigest(),
            source_role="original",
            expected_references=[reference],
        )


@pytest.mark.parametrize(
    "tamper",
    [
        lambda o: o["proposals"][0]["potential_locations"][0].update(page_distance=3),
        lambda o: o["proposals"][0]["potential_locations"][0].update(combined_score=0.2),
        lambda o: o["proposals"][0]["potential_locations"][0].update(suggested_bbox=["A", 2, 3, 4]),
        lambda o: o["proposals"][0]["potential_locations"][0].update(
            issuer_authority_verified=True
        ),
        lambda o: o["proposals"][0]["potential_locations"][0].update(suggested_page=2),
        lambda o: o["proposals"][0].update(status="manual_ocr_location_review"),
        lambda o: o.update(release_approved=True),
    ],
)
def test_parent_rejects_tampered_worker_metadata(sources, tamper):
    raw, _, reference, _ = sources
    source = {
        "role": "original",
        "sha256": hashlib.sha256(raw).hexdigest(),
        "page_count": 1,
        "base64": __import__("base64").b64encode(raw).decode(),
    }
    payload = _one_worker(source, [reference], nearby=0, maximum=5)
    tamper(payload)
    with pytest.raises(QuoteLocationError):
        validate_proposals(
            payload,
            source_sha256=source["sha256"],
            source_role="original",
            expected_references=[reference],
            nearby_pages=0,
            maximum_candidates=5,
            expected_page_count=1,
        )


def test_parent_rejects_claimed_page_count_that_differs_from_verified_source(sources):
    raw, _, reference, _ = sources
    source = {
        "role": "original",
        "sha256": hashlib.sha256(raw).hexdigest(),
        "page_count": 1,
        "base64": __import__("base64").b64encode(raw).decode(),
    }
    payload = _one_worker(source, [reference], nearby=0, maximum=5)
    with pytest.raises(QuoteLocationError):
        validate_proposals(
            payload,
            source_sha256=source["sha256"],
            source_role="original",
            expected_references=[reference],
            expected_page_count=3,
        )


def test_parent_rejects_candidate_outside_requested_per_quote_limit(sources):
    raw, _, reference, _ = sources
    source = {
        "role": "original",
        "sha256": hashlib.sha256(raw).hexdigest(),
        "page_count": 1,
        "base64": __import__("base64").b64encode(raw).decode(),
    }
    payload = _one_worker(source, [reference], nearby=0, maximum=5)
    with pytest.raises(QuoteLocationError):
        validate_proposals(
            payload,
            source_sha256=source["sha256"],
            source_role="original",
            expected_references=[reference],
            maximum_candidates=0,
        )
