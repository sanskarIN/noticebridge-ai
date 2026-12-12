"""Parent-side validation and worker isolation for quote-to-PDF reinspection.

This is intended for private offline evidence QA, not public uploads. The
worker receives only required PDF bytes, page metadata and source quotations,
with no ambient cloud secrets. Every result is checked against the parent's
reference IDs and original bytes. Child process boundaries do not constitute
a guaranteed sandbox against malicious PDFs.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
from typing import Any

from .document_search_process import _kill, _windows_job, _worker_environment
from .evidence_integrity import (
    MAX_PDF_BYTES,
    MAX_QUOTE_REFERENCES,
    QUOTE_STATUSES,
    EvidenceIntegrityError,
    QuoteAssessment,
    QuoteReference,
    audit_summary,
    collect_references,
)
from .evidence_integrity_worker import MAX_RESULT_BYTES

MAX_PROCESS_SECONDS = 75
MAX_AUDIT_RESULTS = MAX_QUOTE_REFERENCES
MAX_ERRORS = 100


class QuoteWorkerError(RuntimeError):
    """Safe, quote-free parse/protocol failure."""


class QuoteWorkerTimedOut(QuoteWorkerError):
    """Audit worker exceeded a configured wall-clock processing budget."""


def _same_exact(raw: Any, expected: Any) -> bool:
    """Nested exact type checks: bool cannot stand in for an integer."""
    if type(expected) is dict:
        return (
            type(raw) is dict
            and raw.keys() == expected.keys()
            and all(_same_exact(raw[key], expected[key]) for key in raw)
        )
    if type(expected) is list:
        return (
            type(raw) is list
            and len(raw) == len(expected)
            and all(_same_exact(a, b) for a, b in zip(raw, expected, strict=True))
        )
    if type(expected) is float:
        return type(raw) in (float, int) and math.isfinite(raw) and raw == expected
    return type(raw) is type(expected) and raw == expected


def _json_worker(raw: bytes) -> dict:
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_RESULT_BYTES:
        raise QuoteWorkerError("PDF quote worker output exceeded the result budget")

    def unique(pairs: list[tuple[str, object]]) -> dict:
        value: dict[str, object] = {}
        for key, entry in pairs:
            if key in value:
                raise QuoteWorkerError("PDF quote worker returned ambiguous JSON members")
            value[key] = entry
        return value

    def reject(_: str) -> None:
        raise QuoteWorkerError("PDF quote worker returned a nonfinite JSON number")

    def finite(raw: str) -> float:
        number = float(raw)
        if not math.isfinite(number):
            raise QuoteWorkerError("PDF quote worker returned a nonfinite JSON number")
        return number

    try:
        decoded = json.loads(
            raw, object_pairs_hook=unique, parse_constant=reject, parse_float=finite
        )
    except QuoteWorkerError:
        raise
    except (UnicodeError, ValueError, TypeError, RecursionError, MemoryError) as exc:
        raise QuoteWorkerError("PDF quote worker did not return strict JSON") from exc
    if decoded == {"error": "unavailable"}:
        raise QuoteWorkerError("PDF quote worker could not independently inspect the source")
    if type(decoded) is not dict:
        raise QuoteWorkerError("PDF quote worker returned an invalid response envelope")
    return decoded


def _expected_assessment(entry: QuoteReference, raw: dict) -> QuoteAssessment:
    fields = set(QuoteAssessment.__dataclass_fields__)
    if type(raw) is not dict or raw.keys() != fields:
        raise QuoteWorkerError("PDF quote worker returned an invalid assessment shape")
    if (
        raw["reference_id"] != entry.reference_id
        or raw["role"] != entry.role
        or raw["page"] != entry.page
        or raw["quote_sha256"] != entry.quote_sha256
    ):
        raise QuoteWorkerError("PDF quote worker changed the source reference")
    status = raw["status"]
    if type(status) is not str or status not in QUOTE_STATUSES:
        raise QuoteWorkerError("PDF quote worker returned an unrecognized status")
    if (
        type(raw["native_match"]) is not bool
        or type(raw["bbox_match"]) is not bool
        or type(raw["manual_review_required"]) is not bool
    ):
        raise QuoteWorkerError("PDF quote worker returned invalid review flags")
    if raw["authority_verified"] is not False:
        raise QuoteWorkerError("PDF quote worker claimed unsupported issuer authority")
    if raw["bbox_match"] and not raw["native_match"]:
        raise QuoteWorkerError("PDF quote worker contradicted its native-text source match")
    if status == "native_quote_at_bbox" and not (
        raw["native_match"] and raw["bbox_match"] and not raw["manual_review_required"]
    ):
        raise QuoteWorkerError("PDF quote worker contradicted the bbox verification status")
    if status != "native_quote_at_bbox" and (
        raw["bbox_match"] or not raw["manual_review_required"]
    ):
        raise QuoteWorkerError("PDF quote worker overstated the source quotation match")
    if status == "native_quote_elsewhere_on_page" and not raw["native_match"]:
        raise QuoteWorkerError("PDF quote worker did not locate its claimed page match")
    if (
        status not in ("native_quote_at_bbox", "native_quote_elsewhere_on_page")
        and raw["native_match"]
    ):
        raise QuoteWorkerError("PDF quote worker overstated a native source text match")
    if entry.extraction == "ocr" and status != "ocr_requires_manual_review":
        raise QuoteWorkerError("Machine OCR cannot be silently promoted to native verification")
    if entry.extraction == "native" and status == "ocr_requires_manual_review":
        raise QuoteWorkerError("Native evidence cannot be silently retyped as machine OCR")
    return QuoteAssessment(
        reference_id=entry.reference_id,
        role=entry.role,
        page=entry.page,
        quote_sha256=entry.quote_sha256,
        status=status,
        native_match=raw["native_match"],
        bbox_match=raw["bbox_match"],
        manual_review_required=raw["manual_review_required"],
        authority_verified=False,
    )


def _verify_worker_report(
    raw: bytes, *, refs: list[QuoteReference], sha256: dict[str, str], skipped: int
) -> dict[str, Any]:
    report = _json_worker(raw)
    expected = {
        "schema_version",
        "kind",
        "source_fingerprints",
        "reference_count",
        "assessed_count",
        "skipped_count",
        "status_counts",
        "native_bbox_matches",
        "manual_review_count",
        "authority_verified",
        "confirmed_issuer_identity",
        "audit_is_an_official_verdict",
        "assessments",
        "limitations",
    }
    if (
        report.keys() != expected
        or type(report["schema_version"]) is not int
        or report["schema_version"] != 1
        or report["kind"] != "noticebridge-independent-native-quote-audit"
    ):
        raise QuoteWorkerError("PDF quote worker returned an unexpected report schema")
    for authority in (
        "authority_verified",
        "confirmed_issuer_identity",
        "audit_is_an_official_verdict",
    ):
        if report[authority] is not False:
            raise QuoteWorkerError("PDF quote worker claimed unsupported official authority")
    if type(report["source_fingerprints"]) is not dict or report["source_fingerprints"] != sha256:
        raise QuoteWorkerError("PDF quote worker changed its registered PDF hashes")
    if type(report["assessments"]) is not list or len(report["assessments"]) != len(refs):
        raise QuoteWorkerError("PDF quote worker omitted source assessments")
    assessments = [
        _expected_assessment(item, result)
        for item, result in zip(refs, report["assessments"], strict=True)
    ]
    computed = audit_summary(
        assessments,
        original_sha256=sha256["original"],
        revised_sha256=sha256["revised"],
        skipped=skipped,
    )
    for field in (
        "reference_count",
        "assessed_count",
        "skipped_count",
        "status_counts",
        "native_bbox_matches",
        "manual_review_count",
    ):
        if not _same_exact(report[field], computed.to_dict()[field]):
            raise QuoteWorkerError("PDF quote worker summary contradicts its source assessments")
    restrictions = report["limitations"]
    if (
        type(restrictions) is not list
        or len(restrictions) != 3
        or any(type(item) is not str or not 15 <= len(item) <= 300 for item in restrictions)
    ):
        raise QuoteWorkerError("PDF quote worker omitted mandatory source limitations")
    return report


def _source_inputs(
    original: bytes, revised: bytes, fingerprints: dict[str, str], pages: dict[str, int]
) -> dict[str, Any]:
    result = {}
    for role, content in (("original", original), ("revised", revised)):
        if type(content) is not bytes or not 0 < len(content) <= MAX_PDF_BYTES:
            raise QuoteWorkerError("PDF quote source exceeds the allowed byte budget")
        sha256 = hashlib.sha256(content).hexdigest()
        if sha256 != fingerprints[role]:
            raise QuoteWorkerError("PDF quote source fingerprint differs from comparison")
        if type(pages[role]) is not int or not 1 <= pages[role] <= 80:
            raise QuoteWorkerError("Invalid PDF source page count")
        result[role] = {
            "sha256": sha256,
            "page_count": pages[role],
            "base64": base64.b64encode(content).decode("ascii"),
        }
    return result


def run_quote_integrity_audit(
    report: Any, *, original: bytes, revised: bytes, limit: int = MAX_QUOTE_REFERENCES
) -> dict[str, Any]:
    """Audit a loaded comparison with verified bytes, isolated native extraction."""
    docs = getattr(report, "documents", None)
    if (
        type(docs) is not list
        or len(docs) != 2
        or [getattr(doc, "id", None) for doc in docs] != ["original", "revised"]
    ):
        raise QuoteWorkerError("Quote audit requires an original/revised PDF comparison")
    fingerprints = {doc.id: doc.sha256 for doc in docs}
    page_counts = {doc.id: doc.page_count for doc in docs}
    inputs = _source_inputs(original, revised, fingerprints, page_counts)
    try:
        references, skipped = collect_references(report, limit=limit)
    except EvidenceIntegrityError as exc:
        raise QuoteWorkerError("Report contains invalid source quotation metadata") from exc
    payload = json.dumps(
        {
            "schema_version": 1,
            "sources": inputs,
            "references": [item.to_wire() for item in references],
            "skipped": skipped,
        },
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    try:
        with tempfile.TemporaryFile(mode="w+b") as output:
            process = subprocess.Popen(
                [sys.executable, "-m", "noticebridge.evidence_integrity_worker"],
                stdin=subprocess.PIPE,
                stdout=output,
                stderr=subprocess.DEVNULL,
                env=_worker_environment(),
                start_new_session=os.name == "posix",
            )
            job = _windows_job(process)
            try:
                try:
                    process.communicate(input=payload, timeout=MAX_PROCESS_SECONDS)
                except subprocess.TimeoutExpired as exc:
                    if job is None or not job.terminate():
                        _kill(process)
                    try:
                        process.communicate(timeout=2)
                    except (subprocess.TimeoutExpired, OSError):
                        pass
                    raise QuoteWorkerTimedOut(
                        "PDF quote verification exceeded its processing deadline"
                    ) from exc
                except BaseException:
                    if job is None or not job.terminate():
                        _kill(process)
                    try:
                        process.communicate(timeout=2)
                    except (subprocess.TimeoutExpired, OSError):
                        pass
                    raise
                if process.returncode != 0:
                    raise QuoteWorkerError("Isolated PDF quote worker exited unsuccessfully")
                output.seek(0)
                raw = output.read(MAX_RESULT_BYTES + 1)
            finally:
                if job is not None:
                    job.close()
    except OSError as exc:
        raise QuoteWorkerError("PDF quote worker process could not start") from exc
    return _verify_worker_report(raw, refs=references, sha256=fingerprints, skipped=skipped)
