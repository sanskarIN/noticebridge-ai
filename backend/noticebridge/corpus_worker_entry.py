"""Isolated PDF-text similarity worker. Emits only bounded hash coordinates.

The worker never emits extracted source quotations or arbitrary PDF parser
errors. Its output can indicate near-duplicate text but cannot authenticate an
issuer, a document, or a human source judgment.
"""

from __future__ import annotations

import base64
import binascii
import json
import sys
from typing import Any

from .corpus_similarity import (
    MAX_DOCUMENT_PAGES,
    MAX_SOURCE_BYTES,
    SignatureError,
    native_pdf_signature,
)

MAX_REQUEST_BYTES = 4 * MAX_SOURCE_BYTES // 3 + 8192
MAX_RESULT_BYTES = 32 * 1024


class InvalidCorpusRequest(ValueError):
    """Safe source-free error for malformed worker input."""


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise InvalidCorpusRequest("Duplicate worker request field")
        result[key] = value
    return result


def _constant(_: str) -> None:
    raise InvalidCorpusRequest("Nonfinite corpus worker input")


def _decode(raw: bytes) -> dict:
    if not 0 < len(raw) <= MAX_REQUEST_BYTES:
        raise InvalidCorpusRequest("Corpus worker input exceeds limit")
    try:
        value = json.loads(raw, object_pairs_hook=_unique_pairs, parse_constant=_constant)
    except InvalidCorpusRequest:
        raise
    except (ValueError, UnicodeError, MemoryError, RecursionError) as exc:
        raise InvalidCorpusRequest("Corpus worker input is not valid JSON") from exc
    if type(value) is not dict or value.keys() != {
        "schema_version",
        "base64",
        "sha256",
        "page_count",
    }:
        raise InvalidCorpusRequest("Invalid corpus worker envelope")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise InvalidCorpusRequest("Unsupported corpus worker protocol")
    if type(value["base64"]) is not str or len(value["base64"]) > MAX_REQUEST_BYTES:
        raise InvalidCorpusRequest("Invalid PDF worker encoding")
    if type(value["sha256"]) is not str or len(value["sha256"]) != 64:
        raise InvalidCorpusRequest("Invalid PDF worker fingerprint")
    if type(value["page_count"]) is not int or not 1 <= value["page_count"] <= MAX_DOCUMENT_PAGES:
        raise InvalidCorpusRequest("Invalid PDF worker page count")
    return value


def _run(raw: bytes) -> dict[str, Any]:
    request = _decode(raw)
    try:
        content = base64.b64decode(request["base64"], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise InvalidCorpusRequest("Invalid PDF worker base64") from exc
    if not 0 < len(content) <= MAX_SOURCE_BYTES:
        raise InvalidCorpusRequest("Invalid PDF worker source bytes")
    signature = native_pdf_signature(
        content,
        sha256=request["sha256"],
        expected_pages=request["page_count"],
    )
    return {"schema_version": 1, "text_signature": signature, "authority_verified": False}


def _apply_limits() -> None:
    if sys.platform == "win32":
        return
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_RESULT_BYTES, MAX_RESULT_BYTES))
        resource.setrlimit(resource.RLIMIT_CPU, (40, 40))
    except (ImportError, AttributeError, ValueError, OSError):
        # Parent still applies a wall-clock deadline and exact output budget.
        pass


def main() -> int:
    _apply_limits()
    try:
        raw = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        result = _run(raw)
    except (
        InvalidCorpusRequest,
        SignatureError,
        RuntimeError,
        OSError,
        ValueError,
        TypeError,
        MemoryError,
        OverflowError,
    ):
        result = {"error": "unavailable"}
    try:
        output = json.dumps(
            result, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")
        ).encode()
    except (TypeError, ValueError, MemoryError):
        output = b'{"error":"unavailable"}'
    if len(output) > MAX_RESULT_BYTES:
        output = b'{"error":"unavailable"}'
    sys.stdout.buffer.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
