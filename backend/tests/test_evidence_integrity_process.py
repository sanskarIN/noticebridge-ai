"""Independent native quote worker: child response is never trusted by the parent."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pymupdf
import pytest

from noticebridge.evidence_integrity import (
    EvidenceIntegrityError,
    make_reference,
)
from noticebridge.evidence_integrity_process import (
    QuoteWorkerError,
    _json_worker,
    _same_exact,
    _source_inputs,
    _verify_worker_report,
    run_quote_integrity_audit,
)
from noticebridge.evidence_integrity_worker import _decode, _run


def pdf_case(text="Application deadline 25 December 2026"):
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((50, 90), text)
    bbox = page.get_text("blocks")[0][:4]
    data = document.tobytes()
    document.close()
    ref = make_reference(
        role="original",
        page=1,
        text=text,
        bbox=bbox,
        page_width=595,
        page_height=842,
        page_rotation=0,
        extraction="native",
    )
    return data, ref


def request(data=None, item=None):
    if data is None:
        data, item = pdf_case()
    if item is None:
        _, item = pdf_case()
    digest = hashlib.sha256(data).hexdigest()
    sources = _source_inputs(
        data, data, {"original": digest, "revised": digest}, {"original": 1, "revised": 1}
    )
    return {"schema_version": 1, "sources": sources, "references": [item.to_wire()], "skipped": 0}


def audit_worker(data=None, item=None):
    payload = request(data, item)
    return _run(json.dumps(payload).encode()), payload


def verify_payload(result, payload):
    source_hash = payload["sources"]["original"]["sha256"]
    return _verify_worker_report(
        json.dumps(result).encode(),
        refs=[
            make_reference(
                **{
                    key: value
                    for key, value in payload["references"][0].items()
                    if key not in ("reference_id", "quote_sha256")
                }
            )
        ],
        sha256={"original": source_hash, "revised": source_hash},
        skipped=0,
    )


def report(data, item):
    evidence = SimpleNamespace(
        document_id="original",
        page=item.page,
        text=item.text,
        bbox=item.bbox,
        extraction_method=item.extraction,
        page_width=item.page_width,
        page_height=item.page_height,
        page_rotation=item.page_rotation,
    )
    def document(role):
        return SimpleNamespace(
        id=role, page_count=1, sha256=hashlib.sha256(data).hexdigest()
    )
    return SimpleNamespace(
        documents=[document("original"), document("revised")],
        findings=[SimpleNamespace(original=evidence, revised=None, supporting_evidence=[])],
    )


def test_worker_request_accepts_strict_valid_packet():
    packet = request()
    assert _decode(json.dumps(packet).encode())["schema_version"] == 1


def test_worker_and_parent_agree_on_native_box_in_real_pdf():
    data, item = pdf_case()
    result, payload = audit_worker(data, item)
    verified = verify_payload(result, payload)
    assert verified["assessments"][0]["status"] == "native_quote_at_bbox"
    assert verified["native_bbox_matches"] == 1
    assert not verified["authority_verified"]


def test_isolated_worker_end_to_end_preserves_source_quote_privacy():
    data, item = pdf_case("Confidential fictional deadline 25 December 2026")
    result = run_quote_integrity_audit(report(data, item), original=data, revised=data)
    output = json.dumps(result)
    assert result["assessed_count"] == 1
    assert result["status_counts"]["native_quote_at_bbox"] == 1
    assert "Confidential fictional deadline" not in output
    assert not result["confirmed_issuer_identity"]


def test_end_to_end_rejects_source_bytes_without_matching_hash():
    data, item = pdf_case()
    other, _ = pdf_case("Different source content 14 January 2026")
    with pytest.raises(QuoteWorkerError, match="fingerprint"):
        run_quote_integrity_audit(report(data, item), original=other, revised=data)


def test_full_worker_process_has_no_source_quote_in_stdout():
    data, item = pdf_case("Private source quote 27 December 2026")
    command = [sys.executable, "-m", "noticebridge.evidence_integrity_worker"]
    proc = subprocess.run(
        command,
        input=json.dumps(request(data, item)).encode(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=os.environ.copy(),
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0 and not proc.stderr
    output = proc.stdout.decode()
    assert "Private source quote" not in output
    assert json.loads(output)["assessments"][0]["bbox_match"]


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("schema_version", True),
        ("schema_version", 2),
        ("skipped", True),
        ("skipped", -1),
        ("skipped", 50001),
        ("references", "invalid"),
        ("references", ["invalid"]),
        ("sources", {"original": {}}),
    ],
)
def test_child_rejects_invalid_request_envelope(field, bad):
    data = request()
    data[field] = bad
    with pytest.raises((ValueError, EvidenceIntegrityError)):
        _run(json.dumps(data).encode())


@pytest.mark.parametrize(
    "raw",
    [
        b"not-json",
        b"[]",
        b"{}",
        b'{"schema_version":1,"schema_version":1}',
        b'{"schema_version":NaN}',
        b'{"schema_version":1e999}',
        b'{"schema_version":1,"sources":[],"references":[],"skipped":0}',
        b"[\xff]",
        b"",
    ],
)
def test_child_decoder_fails_closed_on_untrusted_wire_data(raw):
    with pytest.raises(ValueError):
        _decode(raw)


def test_child_rejects_oversized_source_and_reference_lists():
    packet = request()
    packet["sources"]["original"]["base64"] = "A" * (14 * 1024 * 1024 + 1)
    with pytest.raises(ValueError):
        _decode(json.dumps(packet).encode())
    packet = request()
    packet["references"] = packet["references"] * 1501
    with pytest.raises(ValueError):
        _decode(json.dumps(packet).encode())


def test_parent_rejects_duplicate_or_nonfinite_worker_response_fields():
    for raw in (b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":1e999}'):
        with pytest.raises(QuoteWorkerError):
            _json_worker(raw)


def test_parent_equality_disallows_boolean_to_integer_coercion():
    assert not _same_exact(True, 1)
    assert not _same_exact(1, True)
    assert not _same_exact([1], [True])
    assert not _same_exact({"a": 1}, {"b": 1})
    assert _same_exact({"a": [1, 2.0]}, {"a": [1, 2.0]})


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("kind", "issuer-verified"),
        ("schema_version", True),
        ("schema_version", 2),
        ("authority_verified", True),
        ("confirmed_issuer_identity", True),
        ("audit_is_an_official_verdict", True),
        ("reference_count", True),
        ("reference_count", 2),
        ("assessed_count", 2),
        ("native_bbox_matches", 2),
        ("manual_review_count", 7),
        ("skipped_count", 9),
        ("status_counts", {}),
        ("assessments", []),
        ("limitations", []),
        ("limitations", ["x"] * 3),
    ],
)
def test_parent_rejects_malformed_or_overstated_worker_report(field, bad):
    result, packet = audit_worker()
    mutated = copy.deepcopy(result)
    mutated[field] = bad
    with pytest.raises(QuoteWorkerError):
        verify_payload(mutated, packet)


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("reference_id", "quote-" + "a" * 24),
        ("role", "revised"),
        ("page", 2),
        ("quote_sha256", "0" * 64),
        ("status", "verified_by_issuer"),
        ("status", "native_quote_elsewhere_on_page"),
        ("native_match", False),
        ("native_match", 1),
        ("bbox_match", False),
        ("bbox_match", "true"),
        ("manual_review_required", True),
        ("manual_review_required", 0),
        ("authority_verified", True),
    ],
)
def test_parent_rejects_mismatched_quote_claims(field, bad):
    result, packet = audit_worker()
    changed = copy.deepcopy(result)
    changed["assessments"][0][field] = bad
    with pytest.raises(QuoteWorkerError):
        verify_payload(changed, packet)


def test_parent_rejects_unknown_result_keys():
    result, payload = audit_worker()
    result["publisher_verified"] = True
    with pytest.raises(QuoteWorkerError):
        verify_payload(result, payload)


def test_parent_rejects_incorrect_source_manifest():
    result, payload = audit_worker()
    result["source_fingerprints"]["original"] = "0" * 64
    with pytest.raises(QuoteWorkerError):
        verify_payload(result, payload)


def test_quote_list_dedup_budget_is_checked_before_launch():
    data, item = pdf_case()
    with pytest.raises(QuoteWorkerError):
        run_quote_integrity_audit(report(data, item), original=data, revised=data, limit=0)


def test_review_only_ocr_remains_unverified_through_worker():
    data, item = pdf_case()
    ocr = make_reference(
        role=item.role,
        page=item.page,
        text=item.text,
        bbox=item.bbox,
        page_width=item.page_width,
        page_height=item.page_height,
        page_rotation=item.page_rotation,
        extraction="ocr",
    )
    result = run_quote_integrity_audit(report(data, ocr), original=data, revised=data)
    assert result["assessments"][0]["status"] == "ocr_requires_manual_review"
    assert result["manual_review_count"] == 1
    assert result["native_bbox_matches"] == 0


def test_no_matches_is_not_the_same_as_validated_authority():
    data, item = pdf_case()
    record = report(data, item)
    record.findings = []
    result = run_quote_integrity_audit(record, original=data, revised=data)
    assert result["reference_count"] == 0
    assert not result["authority_verified"]
    assert not result["audit_is_an_official_verdict"]
