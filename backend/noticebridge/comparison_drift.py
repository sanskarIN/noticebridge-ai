"""Source-bound drift analysis between two saved PDF-comparison engine reports.

The same bytes can yield different findings as OCR options, software revisions,
model proposals, and matcher heuristics change.  A stable *finding ID* is not a
stable evidence identity: this module keys findings by their complete, quoted
PDF evidence instead.  It never interprets a new machine finding as an official
notice amendment or marks review complete without prior human review.

No source quotation, filename, or raw checklist task is present in its output.
This is not a replay from source PDF bytes; callers separately authenticate the
saved reports and verify the uploaded PDF SHA-256 fingerprints if required.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter, defaultdict
from copy import deepcopy

from .review_wire import canonical_digest

KIND = "noticebridge-private-comparison-drift"
VERSION = 1
ROLES = ("original", "revised")
STATUSES = ("confirmed_change", "possible_change", "contradiction", "missing_information")
CATEGORIES = (
    "deadline",
    "exam_date",
    "correction_window",
    "eligibility",
    "fee",
    "vacancy",
    "time",
    "instruction",
    "general",
)
MATCHES = ("deterministic", "semantic_proposal", "explicit_amendment")
COVERAGES = ("all_pages_have_text", "partial", "inconclusive")
ASSISTANCES = (
    "not_requested",
    "no_candidates",
    "unavailable",
    "no_verified_pairs",
    "proposals_added",
)
MAX_FINDINGS = 5000
MAX_EVIDENCE = 12
MAX_TEXT_LENGTH = 8000
MAX_WARNINGS = 2048
MAX_REVIEW_IDS = 5000
MAX_ROWS = 10000
HEX64 = re.compile(r"^[a-f0-9]{64}$", re.ASCII)
ID = re.compile(r"^(?:f|ai)[1-9][0-9]{0,6}$", re.ASCII)
MAX_PAGE = 80
MAX_PAGE_DIMENSION = 100000


class DriftError(ValueError):
    """Drift cannot safely be evaluated; errors do not echo private sources."""


def _require(condition: object, reason: str) -> None:
    if not condition:
        raise DriftError(reason)


def _record(value: object, label: str) -> dict:
    _require(type(value) is dict, f"{label} must be an object")
    return value


def _number(value: object, label: str, *, minimum: float = -100000) -> float:
    _require(
        type(value) in (int, float)
        and math.isfinite(value)
        and minimum <= value <= MAX_PAGE_DIMENSION,
        f"Invalid {label} number",
    )
    return float(value)


def _valid_text(value: object, label: str, limit: int = MAX_TEXT_LENGTH) -> str:
    _require(
        type(value) is str
        and 0 < len(value) <= limit
        and not any(ord(ch) < 32 and ch not in "\t\r\n" for ch in value),
        f"Invalid {label} text",
    )
    return value


def _documents(report: dict) -> tuple[dict, dict]:
    documents = report.get("documents")
    _require(
        type(documents) is list and len(documents) == 2, "Expected exactly two document summaries"
    )
    for role, raw in zip(ROLES, documents, strict=True):
        doc = _record(raw, "Document summary")
        _require(doc.get("id") == role, "Document source roles differ")
        fingerprint = doc.get("sha256")
        _require(
            type(fingerprint) is str and HEX64.fullmatch(fingerprint),
            "Document fingerprint must be SHA-256",
        )
        _valid_text(doc.get("filename"), "document filename", 200)
        pages = doc.get("page_count")
        _require(
            type(pages) is int and 1 <= pages <= MAX_PAGE, "Document page count outside PDF budget"
        )
    return documents[0], documents[1]


def _citation(value: object, documents: tuple[dict, dict]) -> dict:
    row = _record(value, "Finding citation")
    role = row.get("document_id")
    _require(role in ROLES and type(role) is str, "Evidence has unsupported role")
    source = documents[0] if role == "original" else documents[1]
    _require(row.get("filename") == source["filename"], "Evidence filename changed")
    page = row.get("page")
    _require(
        type(page) is int and 1 <= page <= source["page_count"],
        "Evidence references a nonexistent source page",
    )
    quote = _valid_text(row.get("text"), "PDF quotation")
    _require(
        row.get("extraction_method") in ("native", "ocr"), "Evidence has unknown extraction method"
    )
    rotation = row.get("page_rotation")
    _require(
        type(rotation) is int and rotation in (0, 90, 180, 270), "Evidence page rotation is invalid"
    )
    width = _number(row.get("page_width"), "page width", minimum=0.001)
    height = _number(row.get("page_height"), "page height", minimum=0.001)
    box = row.get("bbox")
    _require(
        type(box) in (tuple, list) and len(box) == 4,
        "Evidence bounding box must contain four numbers",
    )
    coords = [_number(item, "bounding box coordinate") for item in box]
    _require(coords[0] < coords[2] and coords[1] < coords[3], "Evidence bounding box is inverted")
    bound_x, bound_y = (width, height) if rotation % 180 == 0 else (height, width)
    _require(
        coords[0] >= -2
        and coords[1] >= -2
        and coords[2] <= bound_x + 2
        and coords[3] <= bound_y + 2,
        "Evidence geometry does not fit source page",
    )
    normalized = {
        "role": role,
        "page": page,
        "quote_sha256": hashlib.sha256(quote.encode("utf-8")).hexdigest(),
        "bbox": coords,
        "extraction": row["extraction_method"],
        "page_width": width,
        "page_height": height,
        "page_rotation": rotation,
    }
    return normalized


def _field_changes(value: object) -> list[dict]:
    _require(
        type(value) is list and len(value) <= 8,
        "Finding has unsupported number of parsed value changes",
    )
    result = []
    for change in value:
        delta = _record(change, "Parsed value change")
        kind = delta.get("kind")
        outcome = delta.get("outcome")
        _require(
            kind in (
                "date", "amount", "time", "percentage", "age", "count",
                "qualification", "experience", "modality",
            )
            and outcome in ("changed", "same_value", "uncertain"),
            "Finding contains an unknown parsed value comparison",
        )
        pairs = []
        for side in ("original", "revised"):
            part = _record(delta.get(side), "Parsed value")
            _require(
                part.get("kind") == kind,
                "Parsed token kind differs from its field comparison",
            )
            _valid_text(part.get("raw"), "Parsed token", 1000)
            canonical = part.get("canonical")
            _require(
                canonical is None or (type(canonical) is str and len(canonical) <= 1000),
                "Parsed token canonical form is malformed",
            )
            _require(
                part.get("confidence") in ("parsed", "ambiguous", "invalid"),
                "Parsed token confidence is malformed",
            )
            pairs.append(
                {
                    "raw_sha256": hashlib.sha256(part["raw"].encode("utf-8")).hexdigest(),
                    "canonical": canonical,
                    "confidence": part["confidence"],
                }
            )
        result.append({"kind": kind, "outcome": outcome, "original": pairs[0], "revised": pairs[1]})
    return result


def _finding(value: object, documents: tuple[dict, dict]) -> dict:
    row = _record(value, "Finding")
    identity = row.get("id")
    _require(type(identity) is str and ID.fullmatch(identity), "Finding ID is malformed")
    status = row.get("status")
    category = row.get("category")
    method = row.get("match_method", "deterministic")
    _require(
        status in STATUSES and category in CATEGORIES and method in MATCHES,
        "Finding has unsupported result status or category",
    )
    _require(
        row.get("authority_verified", False) is False,
        "Finding incorrectly claims to authenticate an issuer",
    )
    evidence = []
    for role in ROLES:
        source = row.get(role)
        if source is not None:
            ref = _citation(source, documents)
            _require(ref["role"] == role, "Paired evidence source role was swapped")
            evidence.append(ref)
    supporting = row.get("supporting_evidence", [])
    _require(
        type(supporting) is list and len(supporting) <= MAX_EVIDENCE,
        "Supporting evidence budget exceeded",
    )
    for source in supporting:
        evidence.append(_citation(source, documents))
    _require(bool(evidence), "Finding must contain source evidence")
    if status == "confirmed_change":
        _require(
            any(e["role"] == "original" for e in evidence)
            and any(e["role"] == "revised" for e in evidence),
            "Confirmed finding must reference both source documents",
        )
        _require(
            method != "semantic_proposal",
            "An unverified AI suggestion cannot become confirmed evidence",
        )
    if method == "semantic_proposal":
        _require(status == "possible_change", "AI proposals remain review-only possible changes")
    fields = _field_changes(row.get("field_changes", []))
    signature = canonical_digest({"category": category, "evidence": evidence})
    conclusion = canonical_digest({"status": status, "method": method, "field_changes": fields})
    safe_refs = [
        dict(role=ref["role"], page=ref["page"], extraction=ref["extraction"]) for ref in evidence
    ]
    return {
        "id": identity,
        "category": category,
        "status": status,
        "method": method,
        "evidence_sha256": signature,
        "conclusion_sha256": conclusion,
        "field_count": len(fields),
        "source_pages": safe_refs,
        "ocr_citation_count": sum(ref["extraction"] == "ocr" for ref in evidence),
    }


def _validate_report(value: object) -> dict:
    report = _record(value, "Comparison report")
    docs = _documents(report)
    rows = report.get("findings")
    _require(
        type(rows) is list and len(rows) <= MAX_FINDINGS, "Comparison findings exceed review budget"
    )
    findings = [_finding(finding, docs) for finding in rows]
    keys = [row["id"] for row in findings]
    _require(len(keys) == len(set(keys)), "Duplicate finding identifier")
    coverage = report.get("text_coverage", "inconclusive")
    _require(type(coverage) is str and coverage in COVERAGES, "Unsupported extraction coverage")
    assistance = report.get("semantic_assistance", "not_requested")
    _require(
        type(assistance) is str and assistance in ASSISTANCES, "Unknown semantic assistance mode"
    )
    warnings = report.get("warnings", [])
    _require(
        type(warnings) is list
        and len(warnings) <= MAX_WARNINGS
        and all(type(x) is str and len(x) <= 700 for x in warnings),
        "Warnings exceed the source-report budget",
    )
    checklist = report.get("checklist", [])
    _require(
        type(checklist) is list and len(checklist) <= MAX_FINDINGS,
        "Review checklist exceeds the source-report budget",
    )
    targets = set(keys)
    checklist_ids = []
    for item in checklist:
        entry = _record(item, "Review task")
        reference = entry.get("finding_id")
        _require(
            type(reference) is str and reference in targets,
            "Review task refers to nonexistent finding",
        )
        _require(
            entry.get("requires_human_verification", True) is True,
            "Review checklist must not self-certify a machine result",
        )
        checklist_ids.append(reference)
    _require(len(checklist_ids) == len(set(checklist_ids)), "Duplicate review checklist task")
    return {
        "documents": [
            {"role": d["id"], "sha256": d["sha256"], "page_count": d["page_count"]} for d in docs
        ],
        "findings": findings,
        "checklist_ids": checklist_ids,
        "coverage": coverage,
        "semantic_assistance": assistance,
        "warning_digests": sorted(hashlib.sha256(x.encode("utf-8")).hexdigest() for x in warnings),
    }


def _reviewed_ids(value: object, valid: set[str]) -> set[str]:
    if value is None:
        return set()
    _require(
        type(value) is list and len(value) <= MAX_REVIEW_IDS, "Review IDs exceed the allowed budget"
    )
    _require(
        all(type(item) is str and ID.fullmatch(item) for item in value),
        "Review identifiers are malformed",
    )
    _require(
        len(set(value)) == len(value) and set(value).issubset(valid),
        "Review set contains duplicate or unknown finding identifiers",
    )
    return set(value)


def analyze_drift(
    baseline: object,
    candidate: object,
    *,
    reviewed_baseline: object = None,
) -> dict:
    """Compare two already-saved engine reports for the EXACT same source bytes.

    Changed evidence quotations, locations, OCR provenance, or categories are
    review-only additions/removals.  Only unique identical evidence and identical
    machine conclusion allow a prior checklist mark to be carried forward.
    """
    old = _validate_report(baseline)
    new = _validate_report(candidate)
    _require(
        old["documents"] == new["documents"],
        "Comparison snapshots refer to different source PDF bytes or page counts",
    )
    reviewed = _reviewed_ids(reviewed_baseline, {finding["id"] for finding in old["findings"]})
    old_by_signature: dict[str, list[dict]] = defaultdict(list)
    new_by_signature: dict[str, list[dict]] = defaultdict(list)
    for finding in old["findings"]:
        old_by_signature[finding["evidence_sha256"]].append(finding)
    for finding in new["findings"]:
        new_by_signature[finding["evidence_sha256"]].append(finding)
    all_signatures = sorted(set(old_by_signature) | set(new_by_signature))
    _require(len(all_signatures) <= MAX_ROWS, "Evidence identity budget exceeded")
    changes = []
    carry = []
    counters = Counter()
    for signature in all_signatures:
        earlier = old_by_signature.get(signature, [])
        later = new_by_signature.get(signature, [])
        # A repeated quote may come from distinct requirements. Even identical
        # coordinates are not a license to guess which duplicate a user reviewed.
        if len(earlier) > 1 or len(later) > 1:
            disposition = "ambiguous_duplicate_evidence"
            before = earlier[0] if len(earlier) == 1 else None
            after = later[0] if len(later) == 1 else None
        elif not earlier:
            disposition = "new_evidence"
            before = None
            after = later[0]
        elif not later:
            disposition = "removed_evidence"
            before = earlier[0]
            after = None
        else:
            before = earlier[0]
            after = later[0]
            if before["conclusion_sha256"] == after["conclusion_sha256"]:
                disposition = "unchanged_evidence_and_conclusion"
            else:
                disposition = "changed_machine_conclusion"
        counters[disposition] += 1
        if disposition == "unchanged_evidence_and_conclusion":
            if (
                before["id"] in reviewed
                and before["id"] in old["checklist_ids"]
                and after["id"] in new["checklist_ids"]
            ):
                carry.append(after["id"])
        else:
            changes.append(
                {
                    "evidence_sha256": signature,
                    "disposition": disposition,
                    "baseline_ids": [row["id"] for row in earlier],
                    "candidate_ids": [row["id"] for row in later],
                    "baseline_statuses": [row["status"] for row in earlier],
                    "candidate_statuses": [row["status"] for row in later],
                    "baseline_methods": [row["method"] for row in earlier],
                    "candidate_methods": [row["method"] for row in later],
                    "source_pages": deepcopy((later or earlier)[0]["source_pages"]),
                    "human_review_required": True,
                    "source_authority_verified": False,
                }
            )
    carry = sorted(set(carry))
    new_checklist = set(new["checklist_ids"])
    old_reviewed = len(reviewed)
    dropped_reviews = old_reviewed - len(carry)
    candidate_pending = len(new_checklist - set(carry))
    coverage_changed = old["coverage"] != new["coverage"]
    semantic_changed = old["semantic_assistance"] != new["semantic_assistance"]
    warnings_changed = old["warning_digests"] != new["warning_digests"]
    digest_source = {
        "source_documents": old["documents"],
        "baseline": old["findings"],
        "candidate": new["findings"],
        "old_coverage": old["coverage"],
        "new_coverage": new["coverage"],
        "old_warnings": old["warning_digests"],
        "new_warnings": new["warning_digests"],
    }
    return {
        "kind": KIND,
        "schema_version": VERSION,
        "source_documents": deepcopy(old["documents"]),
        "comparison_sha256": canonical_digest(digest_source),
        "baseline_findings": len(old["findings"]),
        "candidate_findings": len(new["findings"]),
        "counts": {
            name: counters[name]
            for name in (
                "new_evidence",
                "removed_evidence",
                "ambiguous_duplicate_evidence",
                "changed_machine_conclusion",
                "unchanged_evidence_and_conclusion",
            )
        },
        "coverage": {
            "baseline": old["coverage"],
            "candidate": new["coverage"],
            "changed": coverage_changed,
        },
        "semantic_assistance": {
            "baseline": old["semantic_assistance"],
            "candidate": new["semantic_assistance"],
            "changed": semantic_changed,
        },
        "warnings_changed": warnings_changed,
        "changes": changes,
        "carry_forward_review_ids": carry,
        "previously_reviewed_count": old_reviewed,
        "review_marks_not_carried": dropped_reviews,
        "candidate_review_tasks_pending": candidate_pending,
        "human_review_required": bool(
            changes or candidate_pending or coverage_changed or warnings_changed or semantic_changed
        ),
        "official_authority_verified": False,
        "release_approved": False,
        "limitations": [
            "A stable evidence digest does not authenticate issuer identity.",
            "Only identical source bytes, quotations, positions and machine conclusions "
            "can retain a human review mark.",
            "A changed or omitted finding may reflect extraction or matcher behavior; "
            "it does not prove a real notice change.",
            "The input reports were not re-extracted from source PDF bytes here.",
        ],
    }


def drift_summary(value: object) -> dict:
    """Minimal quote-free summary after independent analysis."""
    row = _record(value, "Drift audit")
    _require(
        row.get("kind") == KIND and row.get("schema_version") == VERSION,
        "Unsupported comparison drift artifact",
    )
    counts = row.get("counts")
    _require(
        type(counts) is dict and all(type(x) is int and x >= 0 for x in counts.values()),
        "Drift change counts are malformed",
    )
    return {
        "kind": KIND,
        "comparison_sha256": row["comparison_sha256"],
        "baseline_findings": row["baseline_findings"],
        "candidate_findings": row["candidate_findings"],
        "counts": deepcopy(counts),
        "review_marks_not_carried": row["review_marks_not_carried"],
        "candidate_review_tasks_pending": row["candidate_review_tasks_pending"],
        "human_review_required": row["human_review_required"],
        "official_authority_verified": False,
    }
