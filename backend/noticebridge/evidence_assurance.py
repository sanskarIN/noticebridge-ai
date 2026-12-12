"""Joint independent-source review of comparison extraction and native quotes.

The page atlas is a deterministic projection of the comparison report. The
quote audit re-extracts source words in a disposable worker. Neither is a
signature, OCR ground truth, official notice authentication or policy advice.

A passing native quote check proves only that comparable words were found at
an independently inspected coordinate in the same local PDF bytes. The
collection may still omit pages, embedded images and later notices.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .evidence_integrity_process import (
    QuoteWorkerError,
    QuoteWorkerTimedOut,
    run_quote_integrity_audit,
)
from .page_coverage import CoverageAtlasError, build_page_atlas
from .review_wire import ReviewWireError, private_write

REVIEW_PRIORITY = {
    "native_quote_at_bbox": 0,
    "native_quote_elsewhere_on_page": 5,
    "native_quote_not_found": 9,
    "native_text_unavailable": 10,
    "ocr_requires_manual_review": 6,
    "invalid_source_geometry": 9,
    "native_text_budget_exceeded": 9,
    "page_failed_to_render": 10,
}


class AssuranceError(ValueError):
    """A safe integration error without PDF source text or reviewer notes."""


def _require(condition: bool, description: str) -> None:
    if not condition:
        raise AssuranceError(description)


def build_assurance(
    report: Any, *, original: bytes, revised: bytes, max_queue: int = 160, max_quotes: int = 1500
) -> dict[str, Any]:
    """Run independent native quote verification and merge page attention cues."""
    try:
        atlas = build_page_atlas(report, max_queue=max_queue)
        verified = run_quote_integrity_audit(
            report,
            original=original,
            revised=revised,
            limit=max_quotes,
        )
    except (CoverageAtlasError, QuoteWorkerError, QuoteWorkerTimedOut) as exc:
        raise AssuranceError("PDF evidence source validation could not be completed") from exc
    source_hashes = {doc["role"]: doc["sha256"] for doc in atlas["documents"]}
    _require(
        verified["source_fingerprints"] == source_hashes,
        "Independent quote source fingerprints differ from the page atlas",
    )
    _require(
        verified["authority_verified"] is False
        and verified["confirmed_issuer_identity"] is False
        and verified["audit_is_an_official_verdict"] is False,
        "A lower-trust source audit attempted an official authority claim",
    )
    count = verified["reference_count"]
    assessments = verified["assessments"]
    _require(
        type(count) is int
        and type(assessments) is list
        and count == len(assessments) + verified["skipped_count"],
        "Independent quote assessment counts are inconsistent",
    )
    quote_pages: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for assessment in assessments:
        role, page = assessment.get("role"), assessment.get("page")
        _require(
            role in source_hashes
            and type(page) is int
            and 1
            <= page
            <= next(doc["page_count"] for doc in atlas["documents"] if doc["role"] == role),
            "Independent quote audit cited an invalid PDF page",
        )
        _require(
            assessment.get("status") in REVIEW_PRIORITY
            and assessment.get("authority_verified") is False,
            "Independent quote audit asserted an unsupported status",
        )
        quote_pages[(role, page)].append(assessment)
    queue = []
    for page in atlas["queue"]:
        key = page["document_role"], page["page"]
        audits = quote_pages.get(key, [])
        classifications = Counter(item["status"] for item in audits)
        quote_score = max((REVIEW_PRIORITY[item["status"]] for item in audits), default=0)
        quote_attention = sum(bool(item["manual_review_required"]) for item in audits)
        reasons = list(page["attention_reasons"])
        if classifications["native_quote_not_found"]:
            reasons.append("Independently extracted words did not match the recorded PDF quote")
        if classifications["native_quote_elsewhere_on_page"]:
            reasons.append("Words appeared on a different part of the source page")
        if classifications["invalid_source_geometry"]:
            reasons.append("Quoted source location could not be independently aligned")
        if classifications["native_text_unavailable"]:
            reasons.append("PDF source has no independently recoverable native text")
        if quote_attention and not any("Independent" in reason for reason in reasons):
            reasons.append("An independent native quote audit requires manual review")
        queue.append(
            {
                "role": key[0],
                "page": key[1],
                "source_sha256": page["source_sha256"],
                "text_state": page["text_state"],
                "comparison_findings": page["finding_ids"],
                "source_review_task_associations": page["human_review_tasks"],
                "quote_audit_counts": {label: classifications[label] for label in REVIEW_PRIORITY},
                "quote_audit_manual_review_count": quote_attention,
                "attention_score": page["attention_score"] + quote_score,
                "attention_reasons": list(dict.fromkeys(reasons)),
                "official_authority_verified": False,
                "source_extraction_complete": False,
            }
        )
    queue.sort(key=lambda row: (-row["attention_score"], row["role"] != "original", row["page"]))
    page_refs = {(item["role"], item["page"]) for item in queue}
    unshown_quote_pages = sum(key not in page_refs for key in quote_pages)
    return {
        "kind": "noticebridge-independent-evidence-assurance",
        "schema_version": 1,
        "source_fingerprints": source_hashes,
        "coverage_summary": atlas["summary"],
        "independent_quote_audit": {
            "checked": verified["assessed_count"],
            "uninspected_by_budget": verified["skipped_count"],
            "native_bbox_matches": verified["native_bbox_matches"],
            "manual_review_count": verified["manual_review_count"],
            "status_counts": verified["status_counts"],
            "source_pages_outside_exported_queue": unshown_quote_pages,
        },
        "page_queue": queue,
        "no_source_quotes_exported": True,
        "issuer_identity_verified": False,
        "official_changes_verified": False,
        "pdf_text_layer_complete": False,
        "release_approved": False,
        "limitations": [
            "Page scores prioritize inspection; they are not factual-confidence estimates.",
            "Native-word matching does not authenticate the source or confirm legal effect.",
            "A PDF with a readable text layer can still contain missed image content.",
            "The report requires direct original-PDF review and issuer verification.",
        ],
    }


def export_assurance(
    report: Any,
    *,
    original: bytes,
    revised: bytes,
    output: Path,
    max_queue: int = 160,
    max_quotes: int = 1500,
) -> dict[str, Any]:
    """Atomic no-clobber export. Return only counts and hashes to the caller."""
    result = build_assurance(
        report, original=original, revised=revised, max_queue=max_queue, max_quotes=max_quotes
    )
    try:
        private_write(output, result, limit=32 * 1024 * 1024)
    except (ReviewWireError, OSError) as exc:
        raise AssuranceError("Unable to atomically publish a private assurance report") from exc
    return {
        "pages": result["coverage_summary"]["pages"],
        "source_fingerprints": result["source_fingerprints"],
        "independent_quote_checks": result["independent_quote_audit"]["checked"],
        "native_bbox_matches": result["independent_quote_audit"]["native_bbox_matches"],
        "manual_quote_reviews": result["independent_quote_audit"]["manual_review_count"],
        "uninspected_by_budget": result["independent_quote_audit"]["uninspected_by_budget"],
        "no_source_quotes_exported": True,
        "issuer_identity_verified": False,
        "release_approved": False,
    }
