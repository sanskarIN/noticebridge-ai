"""Disposable native-PDF quotation inspection worker.

PDF bytes and quoted evidence stay in the worker input stream. Worker stdout
contains only a bounded schema of reference digests, page IDs and assessment
statuses. This worker is process-isolated, not a trusted sandbox: use only on
local files in a controlled environment until an OS sandbox is configured.
"""

from __future__ import annotations

import base64
import binascii
import json
import math
import os
import sys
from typing import Any

from .evidence_integrity import (
    MAX_DOCUMENT_PAGES,
    MAX_PDF_BYTES,
    MAX_QUOTE_BYTES,
    MAX_QUOTE_REFERENCES,
    EvidenceIntegrityError,
    audit_summary,
    inspect_pdf_quotes,
    validate_reference,
)
from .review_wire import ReviewWireError, _check_depth

MAX_REQUEST_BYTES = (
    2 * (4 * MAX_PDF_BYTES // 3 + 4096) + MAX_QUOTE_BYTES + 200 * MAX_QUOTE_REFERENCES
)
MAX_RESULT_BYTES = 1024 * 1024


class InvalidEvidenceRequest(ValueError):
    """Worker protocol failure, stripped of private quotes and source paths."""


def _object_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise InvalidEvidenceRequest("Duplicate quote-audit request field")
        result[key] = value
    return result


def _nonfinite(_: str) -> None:
    raise InvalidEvidenceRequest("Nonfinite evidence-audit number")


def _finite_float(raw: str) -> float:
    value = float(raw)
    if not math.isfinite(value):
        raise InvalidEvidenceRequest("Nonfinite evidence-audit number")
    return value


def _decode(raw: bytes) -> dict:
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_REQUEST_BYTES:
        raise InvalidEvidenceRequest("Evidence-audit input exceeds request budget")
    try:
        _check_depth(raw)
        result = json.loads(
            raw,
            object_pairs_hook=_object_pairs,
            parse_constant=_nonfinite,
            parse_float=_finite_float,
        )
    except InvalidEvidenceRequest:
        raise
    except (ReviewWireError, UnicodeError, ValueError, RecursionError, MemoryError) as exc:
        raise InvalidEvidenceRequest("Evidence-audit input is not strict JSON") from exc
    if type(result) is not dict or result.keys() != {
        "schema_version",
        "sources",
        "references",
        "skipped",
    }:
        raise InvalidEvidenceRequest("Invalid evidence-audit input envelope")
    if type(result["schema_version"]) is not int or result["schema_version"] != 1:
        raise InvalidEvidenceRequest("Unsupported evidence-audit protocol version")
    sources = result["sources"]
    if type(sources) is not dict or sources.keys() != {"original", "revised"}:
        raise InvalidEvidenceRequest("Evidence-audit source roles are missing")
    for source in sources.values():
        if type(source) is not dict or source.keys() != {"sha256", "page_count", "base64"}:
            raise InvalidEvidenceRequest("Invalid evidence-audit source fields")
        if (
            type(source["sha256"]) is not str
            or len(source["sha256"]) != 64
            or any(char not in "0123456789abcdef" for char in source["sha256"])
        ):
            raise InvalidEvidenceRequest("Invalid source fingerprint")
        if (
            type(source["page_count"]) is not int
            or not 1 <= source["page_count"] <= MAX_DOCUMENT_PAGES
        ):
            raise InvalidEvidenceRequest("Invalid source PDF page count")
        if (
            type(source["base64"]) is not str
            or len(source["base64"]) > 4 * MAX_PDF_BYTES // 3 + 4096
        ):
            raise InvalidEvidenceRequest("Invalid source PDF base64 size")
    references = result["references"]
    if type(references) is not list or len(references) > MAX_QUOTE_REFERENCES:
        raise InvalidEvidenceRequest("Too many evidence-audit references")
    if type(result["skipped"]) is not int or not 0 <= result["skipped"] <= 50000:
        raise InvalidEvidenceRequest("Invalid skipped quote count")
    return result


def _run(raw: bytes) -> dict[str, Any]:
    source = _decode(raw)
    references = []
    seen: set[str] = set()
    quote_bytes = 0
    for ref in source["references"]:
        try:
            item = validate_reference(ref)
        except (EvidenceIntegrityError, ReviewWireError, ValueError) as exc:
            raise InvalidEvidenceRequest("Invalid source quotation reference") from exc
        if item.reference_id in seen:
            raise InvalidEvidenceRequest("Duplicate source quote reference")
        seen.add(item.reference_id)
        quote_bytes += len(item.text.encode("utf-8"))
        if quote_bytes > MAX_QUOTE_BYTES:
            raise InvalidEvidenceRequest("Source quotation budget exceeded")
        references.append(item)
    content: dict[str, bytes] = {}
    for role in ("original", "revised"):
        spec = source["sources"][role]
        try:
            pdf = base64.b64decode(spec["base64"], validate=True)
        except (binascii.Error, ValueError, MemoryError) as exc:
            raise InvalidEvidenceRequest("Source document is not valid base64") from exc
        if not 0 < len(pdf) <= MAX_PDF_BYTES:
            raise InvalidEvidenceRequest("Invalid source PDF length")
        content[role] = pdf
    result = []
    for role in ("original", "revised"):
        spec = source["sources"][role]
        items = [item for item in references if item.role == role]
        result.extend(
            inspect_pdf_quotes(
                content[role],
                role=role,
                expected_sha256=spec["sha256"],
                page_count=spec["page_count"],
                references=items,
            )
        )
    positions = {item.reference_id: index for index, item in enumerate(references)}
    result.sort(key=lambda item: positions[item.reference_id])
    summary = audit_summary(
        result,
        original_sha256=source["sources"]["original"]["sha256"],
        revised_sha256=source["sources"]["revised"]["sha256"],
        skipped=source["skipped"],
    )
    return {
        "schema_version": 1,
        "kind": "noticebridge-independent-native-quote-audit",
        "source_fingerprints": summary.source_fingerprints,
        "reference_count": summary.reference_count,
        "assessed_count": summary.assessed_count,
        "skipped_count": summary.skipped_count,
        "status_counts": summary.status_counts,
        "native_bbox_matches": summary.native_bbox_matches,
        "manual_review_count": summary.manual_review_count,
        "authority_verified": False,
        "confirmed_issuer_identity": False,
        "audit_is_an_official_verdict": False,
        "assessments": [item.to_dict() for item in result],
        "limitations": [
            "These checks use independently extracted native PDF "
            "text, not verified publishing authority.",
            "Machine OCR and scanned text cannot be independently "
            "confirmed by native-text extraction.",
            "A quote at a PDF bbox is not proof of legal meaning, completeness, or current effect.",
        ],
    }


def _apply_limits() -> None:
    if os.name == "nt":
        return
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_RESULT_BYTES, MAX_RESULT_BYTES))
        resource.setrlimit(resource.RLIMIT_CPU, (70, 70))
    except (ImportError, AttributeError, OSError, ValueError):
        # The parent process independently enforces time and output budgets.
        pass


def main() -> int:
    _apply_limits()
    try:
        raw = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        result = _run(raw)
    except (
        InvalidEvidenceRequest,
        EvidenceIntegrityError,
        ReviewWireError,
        ValueError,
        RuntimeError,
        OSError,
        TypeError,
        MemoryError,
    ):
        result = {"error": "unavailable"}
    try:
        content = json.dumps(
            result, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
        ).encode("ascii")
    except (UnicodeError, ValueError, TypeError, MemoryError):
        content = b'{"error":"unavailable"}'
    if len(content) > MAX_RESULT_BYTES:
        content = b'{"error":"unavailable"}'
    sys.stdout.buffer.write(content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
