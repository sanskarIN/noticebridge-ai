"""Contract for untrusted PDF bytes and strict digest-only locator subprocess."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import subprocess
import sys

import pymupdf
import pytest

from noticebridge.evidence_integrity import make_reference
from noticebridge.quote_candidates_worker import (
    MAX_WORKER_INPUT,
    CandidateRequestError,
    decode_candidate_request,
    run_request,
)


@pytest.fixture
def packet():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 95), "Private fictional examination deadline 19 January 2027")
    pdf = doc.tobytes()
    doc.close()
    item = make_reference(
        role="original",
        page=1,
        text="Private fictional examination deadline 19 January 2027",
        bbox=(50, 280, 350, 305),
        page_width=595,
        page_height=842,
        page_rotation=0,
        extraction="native",
    )
    return {
        "schema_version": 1,
        "source": {
            "role": "original",
            "sha256": hashlib.sha256(pdf).hexdigest(),
            "page_count": 1,
            "base64": base64.b64encode(pdf).decode(),
        },
        "references": [item.to_wire()],
        "nearby_pages": 0,
        "maximum_candidates": 3,
    }


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def test_valid_pdf_worker_request_can_be_decoded(packet):
    assert decode_candidate_request(encode(packet)) == packet


def test_verified_worker_returns_no_quote_text(packet):
    result = run_request(encode(packet))
    assert result["kind"] == "noticebridge-native-quotation-location-proposals"
    assert result["inspected_reference_count"] == 1
    assert result["proposals"][0]["status"] == "native_candidate_locations"
    assert result["proposals"][0]["potential_locations"][0]["combined_score"] == 1
    assert "Private fictional" not in json.dumps(result)
    assert result["original_evidence_modified"] is False


def test_worker_runs_as_actual_subprocess(packet):
    proc = subprocess.run(
        [sys.executable, "-m", "noticebridge.quote_candidates_worker"],
        input=encode(packet),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0
    assert proc.stderr == b""
    result = json.loads(proc.stdout)
    assert result == run_request(encode(packet))
    assert b"Private fictional" not in proc.stdout


@pytest.mark.parametrize(
    "invalid", [b"", b"{", b"[]", b"null", b"true", b"42", b'{"x":1,"x":2}', b'{"x":NaN}', b"\xff"]
)
def test_invalid_json_is_rejected_without_logging_quotes(invalid):
    with pytest.raises(CandidateRequestError):
        decode_candidate_request(invalid)


@pytest.mark.parametrize(
    ("target", "bad"),
    [
        ("schema_version", True),
        ("schema_version", 2),
        ("nearby_pages", -1),
        ("nearby_pages", 3),
        ("nearby_pages", False),
        ("maximum_candidates", 6),
        ("maximum_candidates", 0),
        ("maximum_candidates", True),
    ],
)
def test_invalid_budget_and_protocol_rejected(packet, target, bad):
    sample = copy.deepcopy(packet)
    sample[target] = bad
    if target == "schema_version":
        with pytest.raises(CandidateRequestError):
            decode_candidate_request(encode(sample))
    else:
        with pytest.raises(ValueError):
            run_request(encode(sample))


@pytest.mark.parametrize(
    ("target", "bad"),
    [
        ("role", "other"),
        ("role", None),
        ("sha256", "0" * 64),
        ("page_count", 2),
        ("page_count", True),
        ("base64", "!!"),
        ("base64", 23),
    ],
)
def test_invalid_source_metadata_rejected(packet, target, bad):
    sample = copy.deepcopy(packet)
    sample["source"][target] = bad
    with pytest.raises((ValueError, TypeError)):
        run_request(encode(sample))


@pytest.mark.parametrize(
    ("target", "bad"),
    [
        ("role", "revised"),
        ("page", 99),
        ("text", ""),
        ("quote_sha256", "0" * 64),
        ("reference_id", "forged"),
        ("bbox", [0, 0, 0, 0]),
        ("extraction", "other"),
        ("page_width", -1),
        ("page_rotation", 10),
    ],
)
def test_invalid_quote_reference_rejected(packet, target, bad):
    sample = copy.deepcopy(packet)
    sample["references"][0][target] = bad
    with pytest.raises((ValueError, TypeError)):
        run_request(encode(sample))


def test_ref_duplicate_rejected(packet):
    sample = copy.deepcopy(packet)
    sample["references"].append(sample["references"][0])
    with pytest.raises(CandidateRequestError):
        run_request(encode(sample))


def test_empty_references_return_zero_without_source_quote(packet):
    sample = copy.deepcopy(packet)
    sample["references"] = []
    result = run_request(encode(sample))
    assert result["inspected_reference_count"] == 0
    assert result["proposals"] == []


def test_invalid_reference_collection_type_rejected(packet):
    sample = copy.deepcopy(packet)
    sample["references"] = {}
    with pytest.raises(CandidateRequestError):
        decode_candidate_request(encode(sample))


def test_unexpected_request_member_rejected(packet):
    sample = copy.deepcopy(packet)
    sample["trusted"] = True
    with pytest.raises(CandidateRequestError):
        decode_candidate_request(encode(sample))


def test_source_manifest_must_have_exact_fields(packet):
    sample = copy.deepcopy(packet)
    sample["source"]["authority_verified"] = True
    with pytest.raises(CandidateRequestError):
        decode_candidate_request(encode(sample))


def test_request_bytes_bound_enforced(packet):
    with pytest.raises(CandidateRequestError):
        decode_candidate_request(b" " * (MAX_WORKER_INPUT + 1))


def test_adversarial_subprocess_request_returns_constant_error(packet):
    sample = copy.deepcopy(packet)
    sample["references"][0]["text"] = "TOP SECRET SOURCE MATERIAL"
    proc = subprocess.run(
        [sys.executable, "-m", "noticebridge.quote_candidates_worker"],
        input=encode(sample),
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0
    assert json.loads(proc.stdout) == {"error": "unavailable"}
    assert not proc.stderr
    assert b"TOP SECRET" not in proc.stdout
