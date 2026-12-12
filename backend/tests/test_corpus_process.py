"""Parent/worker boundaries for private PDF near-duplicate fingerprints."""

import base64
import copy
import hashlib
import json
import subprocess
import sys

import pymupdf
import pytest

from noticebridge.corpus_process import (
    CorpusWorkerError,
    _decode_worker,
    isolated_signature,
)
from noticebridge.corpus_similarity import SIGNATURE_COORDINATES
from noticebridge.corpus_worker_entry import (
    InvalidCorpusRequest,
    _decode,
    _run,
)


def pdf_bytes(text="Notice 2026 application period ends Friday 19 October 2026 at five oclock"):
    doc = pymupdf.open()
    p = doc.new_page()
    if text:
        p.insert_text((50, 75), text, fontsize=9)
    raw = doc.tobytes()
    doc.close()
    return raw


def request(data, *, pages=1):
    return dict(
        schema_version=1,
        base64=base64.b64encode(data).decode(),
        sha256=hashlib.sha256(data).hexdigest(),
        page_count=pages,
    )


def encode(item):
    return json.dumps(item, separators=(",", ":")).encode()


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"{}",
        b"null",
        b"[]",
        b"true",
        b"hello",
        b'{"schema_version":1,"schema_version":1}',
        b'{"schema_version":NaN}',
        b'{"schema_version":Infinity}',
        b'{"schema_version":-Infinity}',
        b'{"schema_version":"1"}',
        b'{"schema_version":true}',
        b'{"schema_version":0}',
        b'{"schema_version":1.0}',
        b'{"schema_version":1,"base64":null,"sha256":null,"page_count":null}',
        b"\xff\xfe",
    ],
)
def test_invalid_worker_protocol_rejected(raw):
    with pytest.raises(InvalidCorpusRequest):
        _decode(raw)


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema_version", 2),
        ("schema_version", True),
        ("base64", "----"),
        ("base64", 17),
        ("sha256", "bad"),
        ("sha256", 17),
        ("page_count", 0),
        ("page_count", 81),
        ("page_count", True),
        ("page_count", "1"),
    ],
)
def test_invalid_worker_fields_rejected_or_pdf_invalid(field, value):
    payload = request(pdf_bytes())
    payload[field] = value
    with pytest.raises((InvalidCorpusRequest, ValueError)):
        decoded = _decode(encode(payload))
        _run(encode(decoded))


def test_worker_cannot_accept_extra_protocol_fields():
    value = request(pdf_bytes())
    value["extra"] = "untrusted"
    with pytest.raises(InvalidCorpusRequest):
        _decode(encode(value))


def test_worker_cannot_accept_missing_fields():
    value = request(pdf_bytes())
    del value["sha256"]
    with pytest.raises(InvalidCorpusRequest):
        _decode(encode(value))


def test_worker_checks_exact_bytes_against_declared_sha():
    value = request(pdf_bytes())
    value["sha256"] = "a" * 64
    with pytest.raises(ValueError):
        _run(encode(value))


def test_worker_checks_expected_pdf_page_count():
    value = request(pdf_bytes())
    value["page_count"] = 2
    with pytest.raises(ValueError):
        _run(encode(value))


def test_worker_rejects_bad_base64_without_echoing_payload():
    value = request(pdf_bytes())
    value["base64"] = "??PRIVATE??"
    with pytest.raises(InvalidCorpusRequest):
        _run(encode(value))


def test_worker_native_pdf_produces_an_authority_free_signature():
    source = pdf_bytes()
    answer = _run(encode(request(source)))
    assert answer["schema_version"] == 1
    assert answer["authority_verified"] is False
    sig = answer["text_signature"]
    assert sig["sha256"] == hashlib.sha256(source).hexdigest()
    assert sig["page_count"] == 1
    assert sig["pages_with_text"] == [1]
    assert len(sig["coordinates"]) == SIGNATURE_COORDINATES
    assert "application period" not in repr(answer)


def test_worker_handles_pdf_without_native_text_as_unusable():
    source = pdf_bytes("")
    answer = _run(encode(request(source)))
    assert answer["text_signature"]["usable"] is False
    assert answer["text_signature"]["pages_with_text"] == []


def test_isolated_subprocess_creates_matching_source_fingerprint():
    source = pdf_bytes()
    signature = isolated_signature(source, page_count=1)
    assert signature["sha256"] == hashlib.sha256(source).hexdigest()
    assert signature["page_count"] == 1
    assert signature["issuer_authenticated"] is False


def test_isolated_worker_rejects_wrong_expected_page_count():
    source = pdf_bytes()
    with pytest.raises(CorpusWorkerError):
        isolated_signature(source, page_count=2)


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "text",
        b"",
        b"not pdf",
        b"%PDF-",
        True,
        b"A" * (10 * 1024 * 1024 + 1),
    ],
)
def test_isolated_parent_rejects_wrong_byte_type_or_size(raw):
    if raw == b"not pdf" or raw == b"%PDF-":
        with pytest.raises(CorpusWorkerError):
            isolated_signature(raw, page_count=1)
    else:
        with pytest.raises(CorpusWorkerError):
            isolated_signature(raw, page_count=1)


@pytest.mark.parametrize("count", [0, -1, 81, True, "1", 1.2])
def test_isolated_parent_rejects_invalid_page_count(count):
    with pytest.raises(CorpusWorkerError):
        isolated_signature(pdf_bytes(), page_count=count)


def test_decode_worker_rejects_untrusted_error_envelopes():
    with pytest.raises(CorpusWorkerError):
        _decode_worker(b'{"error":"unavailable"}', sha256="a" * 64, page_count=1)
    with pytest.raises(CorpusWorkerError):
        _decode_worker(
            b'{"error":"unavailable","detail":"PDF secret"}', sha256="a" * 64, page_count=1
        )


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"null",
        b"[]",
        b"true",
        b"123",
        b"NaN",
        b"Infinity",
        b'{"schema_version":1,"schema_version":1}',
        b'{"schema_version":true}',
        b'{"schema_version":1,"authority_verified":true}',
    ],
)
def test_decode_worker_refuses_ambiguous_or_authoritative_output(payload):
    with pytest.raises(CorpusWorkerError):
        _decode_worker(payload, sha256="a" * 64, page_count=1)


def test_decode_worker_rejects_corrupt_signatures():
    source = pdf_bytes()
    signature = _run(encode(request(source)))
    invalid = copy.deepcopy(signature)
    invalid["text_signature"]["coordinates"][0] = "invalid"
    with pytest.raises(CorpusWorkerError):
        _decode_worker(encode(invalid), sha256=hashlib.sha256(source).hexdigest(), page_count=1)


def test_decode_worker_refuses_missing_authentication_disclaimer():
    source = pdf_bytes()
    signature = _run(encode(request(source)))
    signature["authority_verified"] = True
    with pytest.raises(CorpusWorkerError):
        _decode_worker(encode(signature), sha256=hashlib.sha256(source).hexdigest(), page_count=1)


def test_decode_worker_refuses_extra_report_field():
    source = pdf_bytes()
    payload = _run(encode(request(source)))
    payload["guess"] = "authentic"
    with pytest.raises(CorpusWorkerError):
        _decode_worker(encode(payload), sha256=hashlib.sha256(source).hexdigest(), page_count=1)


def test_real_subprocess_outputs_private_quote_free_json():
    source = pdf_bytes("PRIVATE UNIVERSITY DEADLINE is 5 February 2026, please apply early")
    child = subprocess.run(
        [sys.executable, "-m", "noticebridge.corpus_worker_entry"],
        input=encode(request(source)),
        capture_output=True,
        timeout=20,
    )
    assert child.returncode == 0
    assert child.stderr == b""
    assert b"PRIVATE UNIVERSITY DEADLINE" not in child.stdout
    result = json.loads(child.stdout)
    assert result["authority_verified"] is False
    assert result["schema_version"] == 1


def test_real_subprocess_never_echoes_bad_private_source():
    child = subprocess.run(
        [sys.executable, "-m", "noticebridge.corpus_worker_entry"],
        input=b'{"base64":"PRIVATE SOURCE TEXT"}',
        capture_output=True,
        timeout=20,
    )
    assert child.returncode == 0
    assert child.stderr == b""
    assert child.stdout == b'{"error":"unavailable"}'


def test_worker_protocol_rejects_multi_megabyte_nonpdf_input():
    oversized = {
        "schema_version": 1,
        "base64": "x" * (14 * 1024 * 1024),
        "sha256": "a" * 64,
        "page_count": 1,
    }
    with pytest.raises(InvalidCorpusRequest):
        _decode(encode(oversized))
