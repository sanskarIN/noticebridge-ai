"""Disposable offline native PDF candidate locator; result has no quoted words.

The parser worker receives exact PDF bytes and a bounded set of source text
claims over stdin. It writes only safe digests, page boxes and review statuses
on stdout. This process boundary is not an operating-system security sandbox.
"""

from __future__ import annotations

import base64
import binascii
import json
import math
import os
import sys
from typing import Any

from .evidence_integrity import MAX_PDF_BYTES, EvidenceIntegrityError, validate_reference
from .quote_candidates import (
    MAX_REFERENCES,
    QuoteLocationError,
    generate_quote_proposals,
)
from .review_wire import ReviewWireError, _check_depth

MAX_WORKER_INPUT = 4 * MAX_PDF_BYTES // 3 + 8 * 1024 * 1024
MAX_WORKER_OUTPUT = 3 * 1024 * 1024


class CandidateRequestError(ValueError):
    """A source cannot be safely imported into the location worker."""


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    found: dict[str, object] = {}
    for key, value in pairs:
        if key in found:
            raise CandidateRequestError("Duplicate candidate input key")
        found[key] = value
    return found


def _nonfinite(_: str) -> None:
    raise CandidateRequestError("Nonfinite location metadata")


def _finite(raw: str) -> float:
    value = float(raw)
    if not math.isfinite(value):
        raise CandidateRequestError("Nonfinite candidate coordinate")
    return value


def decode_candidate_request(data: bytes) -> dict:
    if type(data) is not bytes or not 0 < len(data) <= MAX_WORKER_INPUT:
        raise CandidateRequestError("Candidate worker request exceeds byte budget")
    try:
        _check_depth(data)
        result = json.loads(
            data, object_pairs_hook=_unique, parse_constant=_nonfinite, parse_float=_finite
        )
    except CandidateRequestError:
        raise
    except (ReviewWireError, ValueError, UnicodeError, MemoryError, RecursionError) as exc:
        raise CandidateRequestError("Candidate worker request is not strict JSON") from exc
    if type(result) is not dict or result.keys() != {
        "schema_version",
        "source",
        "references",
        "nearby_pages",
        "maximum_candidates",
    }:
        raise CandidateRequestError("Invalid candidate request envelope")
    if type(result["schema_version"]) is not int or result["schema_version"] != 1:
        raise CandidateRequestError("Unsupported candidate request protocol")
    source = result["source"]
    if type(source) is not dict or source.keys() != {
        "role",
        "sha256",
        "page_count",
        "base64",
    }:
        raise CandidateRequestError("Candidate source roles are invalid")
    if type(source["base64"]) is not str or len(source["base64"]) > 4 * MAX_PDF_BYTES // 3 + 4096:
        raise CandidateRequestError("Candidate PDF base64 exceeds budget")
    if type(result["references"]) is not list or len(result["references"]) > MAX_REFERENCES:
        raise CandidateRequestError("Candidate source reference budget exceeded")
    return result


def run_request(data: bytes) -> dict[str, Any]:
    root = decode_candidate_request(data)
    sources = root["source"]
    references = []
    seen: set[str] = set()
    total_text = 0
    for raw in root["references"]:
        try:
            item = validate_reference(raw)
        except (EvidenceIntegrityError, ValueError, ReviewWireError) as exc:
            raise CandidateRequestError("Source reference cannot be validated") from exc
        if item.reference_id in seen:
            raise CandidateRequestError("Duplicate source quote reference")
        seen.add(item.reference_id)
        total_text += len(item.text.encode("utf-8"))
        if total_text > 6 * 1024 * 1024:
            raise CandidateRequestError("Source quotes exceed candidate budget")
        references.append(item)
    try:
        pdf = base64.b64decode(sources["base64"], validate=True)
    except (binascii.Error, ValueError, MemoryError) as exc:
        raise CandidateRequestError("PDF source bytes are not valid base64") from exc
    return generate_quote_proposals(
        pdf,
        role=sources["role"],
        expected_sha256=sources["sha256"],
        page_count=sources["page_count"],
        references=references,
        nearby_pages=root["nearby_pages"],
        maximum=root["maximum_candidates"],
    )


def _apply_resource_limits() -> None:
    if os.name == "nt":
        return
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_WORKER_OUTPUT, MAX_WORKER_OUTPUT))
        resource.setrlimit(resource.RLIMIT_CPU, (50, 50))
    except (ImportError, OSError, AttributeError, ValueError):
        pass


def main() -> int:
    _apply_resource_limits()
    try:
        content = sys.stdin.buffer.read(MAX_WORKER_INPUT + 1)
        answer = run_request(content)
    except (
        CandidateRequestError,
        QuoteLocationError,
        ReviewWireError,
        ValueError,
        RuntimeError,
        TypeError,
        OSError,
        MemoryError,
    ):
        answer = {"error": "unavailable"}
    try:
        raw = json.dumps(
            answer, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, MemoryError):
        raw = b'{"error":"unavailable"}'
    if len(raw) > MAX_WORKER_OUTPUT:
        raw = b'{"error":"unavailable"}'
    sys.stdout.buffer.write(raw)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
