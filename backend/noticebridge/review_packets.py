"""Blinded, fingerprint-bound human review packets for NoticeBridge findings.

The reviewer-facing packet deliberately omits the engine's status, numerical
similarity, AI method and claimed authority.  A separately stored coordinator
key binds neutral case IDs back to finding IDs.  Two reviewers agreeing does
not authenticate an issuer or prove that any proposition is legally correct.
"""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .review_wire import (
    MAX_REVIEW_CASES,
    canonical_bytes,
    canonical_digest,
    case_id_field,
    clean_note,
    manifest_header,
    require,
    reviewer_id_field,
    sha256_field,
    shape,
    source_filename,
    text_field,
)

if TYPE_CHECKING:
    from .models import ComparisonReport, Evidence, Finding

MAX_PACKET_QUOTES = 20000
MAX_CASE_SOURCES = 16
MAX_CASE_PROMPT = 800
MAX_LABELS = 12
SOURCE_ROLES = ("original", "revised")
RELATION_LABELS = (
    "material_change",
    "same_requirement",
    "unrelated_passages",
    "insufficient_context",
    "unreadable_source",
)
CHANGE_LABELS = (
    "deadline",
    "exam_date",
    "correction_window",
    "fee",
    "eligibility",
    "vacancy",
    "time",
    "instruction",
    "other",
    "none",
    "unknown",
)
DECISION_LABELS = (
    "both_pages_checked",
    "partially_checked",
    "not_checked",
)
REVIEW_SCHEMA = "noticebridge-independent-review-packet"
KEY_SCHEMA = "noticebridge-review-coordinator-key"
FORM_SCHEMA = "noticebridge-review-submission"


@dataclass(frozen=True)
class PacketSummary:
    case_count: int
    with_both_roles: int
    single_role: int
    ocr_sources: int
    truncated: bool
    excluded: int
    packet_sha256: str


def _source(source: "Evidence", summary: object) -> dict[str, Any]:
    """Preserve PDF words exactly, but never trust a worker-controlled page role."""
    require(
        source.document_id == getattr(summary, "id", None),
        "Review source role is inconsistent with document",
    )
    require(
        source.filename == getattr(summary, "filename", None),
        "Review source filename is inconsistent with document",
    )
    require(
        1 <= source.page <= getattr(summary, "page_count", 0),
        "Review source page is outside source PDF",
    )
    require(
        type(source.text) is str and 0 < len(source.text) <= 5000, "Review source quote is invalid"
    )
    require(
        source.extraction_method in ("native", "ocr"), "Review source extraction method is invalid"
    )
    require(type(source.page) is int, "Review source page is invalid")
    bounds = list(source.bbox)
    require(
        len(bounds) == 4 and all(type(v) in (float, int) for v in bounds),
        "Review source has an invalid bounding box",
    )
    return {
        "role": source.document_id,
        "filename": source.filename,
        "page": source.page,
        "quote": source.text,
        "quote_sha256": hashlib.sha256(source.text.encode("utf-8")).hexdigest(),
        "bbox": bounds,
        "extraction": source.extraction_method,
    }


def _sources(finding: "Finding", documents: dict[str, object]) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    seen = set()
    values = [finding.original, finding.revised, *finding.supporting_evidence]
    require(len(values) <= MAX_CASE_SOURCES, "Review case has too many source references")
    for item in values:
        if item is None:
            continue
        require(item.document_id in documents, "Unknown review source document")
        record = _source(item, documents[item.document_id])
        key = (record["role"], record["page"], record["quote"], tuple(record["bbox"]))
        if key not in seen:
            sources.append(record)
            seen.add(key)
    require(bool(sources), "Review finding has no source evidence")
    require(
        sum(len(item["quote"]) for item in sources) <= MAX_PACKET_QUOTES,
        "Review case source quotation budget exceeded",
    )
    return sources


def _case_id(finding_id: str, sources: list[dict[str, Any]], fingerprints: tuple[str, str]) -> str:
    raw = canonical_bytes(
        {
            "finding_id": finding_id,
            "source_fingerprints": list(fingerprints),
            "sources": sources,
        }
    )
    return f"case-{hashlib.sha256(raw).hexdigest()[:24]}"


def _ordered_cases(cases: list[dict[str, Any]], *, batch_key: str) -> list[dict[str, Any]]:
    """Hash-derived order reduces presentation bias and is reproducible.

    This is NOT cryptographically unpredictable or reviewer secrecy; the packet
    and key hashes are public inputs to the deterministic order.
    """
    return sorted(
        cases,
        key=lambda case: hashlib.sha256((batch_key + case["case_id"]).encode("ascii")).digest(),
    )


def build_packet(
    report: "ComparisonReport",
    *,
    batch_key: str = "v1",
    max_cases: int = MAX_REVIEW_CASES,
    scope: str = "all_findings",
) -> tuple[dict[str, Any], dict[str, Any], PacketSummary]:
    """Create a reviewer packet and a separate private coordinator key.

    The key must never be given to independent reviewers before they submit
    labels; exposing machine status may contaminate the held-out evaluation.
    """
    text_field(batch_key, label="batch key", limit=64)
    require(scope in ("all_findings", "requires_review"), "Invalid review packet scope")
    require(
        type(max_cases) is int and 1 <= max_cases <= MAX_REVIEW_CASES, "Invalid review case limit"
    )
    require(
        len(report.documents) == 2
        and [doc.id for doc in report.documents] == ["original", "revised"],
        "Review packet requires exactly two documents",
    )
    documents = {doc.id: doc for doc in report.documents}
    fingerprints = tuple(
        sha256_field(doc.sha256, label="PDF source fingerprint") for doc in report.documents
    )
    allowed = {item.finding_id for item in report.checklist}
    eligible = [f for f in report.findings if scope == "all_findings" or f.id in allowed]
    require(len(eligible) <= 20000, "Report has too many findings for review packet")
    selected = eligible[:max_cases]
    cases: list[dict[str, Any]] = []
    mappings: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    ocr_sources = 0
    with_both = 0
    for finding in selected:
        text_field(finding.id, label="finding identifier", limit=64)
        sources = _sources(finding, documents)
        identifier = _case_id(finding.id, sources, fingerprints)
        require(identifier not in seen_ids, "Review packet contains duplicate cases")
        seen_ids.add(identifier)
        roles = set(item["role"] for item in sources)
        with_both += len(roles) == 2
        ocr_sources += sum(item["extraction"] == "ocr" for item in sources)
        cases.append(
            {
                "case_id": identifier,
                "source_references": sources,
                "review_instruction": (
                    "Inspect both PDFs at the cited pages, including nearby headings, "
                    "tables and later context. Assess whether the supplied passages "
                    "describe the same requirement and whether a substantive change "
                    "is visible. Select uncertainty rather than guessing."
                ),
            }
        )
        mappings.append(
            {
                "case_id": identifier,
                "finding_id": finding.id,
                "machine_status": finding.status,
                "machine_category": finding.category,
                "machine_match_method": finding.match_method,
            }
        )
    cases = _ordered_cases(cases, batch_key=batch_key)
    positions = {case["case_id"]: i for i, case in enumerate(cases)}
    mappings.sort(key=lambda item: positions[item["case_id"]])
    base = manifest_header(REVIEW_SCHEMA, fingerprints)
    packet = {
        **base,
        "batch_key": batch_key,
        "scope": scope,
        "cases": cases,
        "excluded_findings": len(eligible) - len(selected),
        "source_roles": {
            doc.id: {"filename": source_filename(doc.filename), "page_count": doc.page_count}
            for doc in report.documents
        },
        "human_review_only": True,
        "limitations": [
            "This packet contains extracted PDF passages, not verified publication authority.",
            "No machine claim, status, similarity or model proposal is included.",
            "Human answers must come from independently inspecting the actual PDFs.",
        ],
    }
    packet_sha = canonical_digest(packet)
    key = {
        **manifest_header(KEY_SCHEMA, fingerprints),
        "packet_sha256": packet_sha,
        "mapping": mappings,
        "batch_key": batch_key,
        "scope": scope,
        "private_coordinator_key": True,
    }
    return (
        packet,
        key,
        PacketSummary(
            case_count=len(cases),
            with_both_roles=with_both,
            single_role=len(cases) - with_both,
            ocr_sources=ocr_sources,
            truncated=len(eligible) > len(selected),
            excluded=len(eligible) - len(selected),
            packet_sha256=packet_sha,
        ),
    )


def validate_packet(packet: object) -> dict[str, Any]:
    record = shape(
        packet,
        (
            "schema_version",
            "kind",
            "source_fingerprints",
            "authority_verified",
            "batch_key",
            "scope",
            "cases",
            "excluded_findings",
            "source_roles",
            "human_review_only",
            "limitations",
        ),
        label="review packet",
    )
    require(
        record["schema_version"] == 1 and type(record["schema_version"]) is int,
        "Unsupported review packet version",
    )
    require(
        record["kind"] == REVIEW_SCHEMA and record["authority_verified"] is False,
        "Invalid review packet type or authority",
    )
    text_field(record["batch_key"], label="batch key", limit=64)
    require(record["scope"] in ("all_findings", "requires_review"), "Invalid review scope")
    require(record["human_review_only"] is True, "Review packet must be human-labeled")
    require(
        type(record["excluded_findings"]) is int and 0 <= record["excluded_findings"] <= 20000,
        "Invalid excluded count",
    )
    docroles = shape(record["source_roles"], SOURCE_ROLES, label="source roles")
    fingerprints = shape(record["source_fingerprints"], SOURCE_ROLES, label="source fingerprints")
    for role in SOURCE_ROLES:
        sha256_field(fingerprints[role], label="source fingerprint")
        document = shape(docroles[role], ("filename", "page_count"), label="source document")
        source_filename(document["filename"])
        require(
            type(document["page_count"]) is int and 1 <= document["page_count"] <= 80,
            "Invalid review source page count",
        )
    require(
        type(record["cases"]) is list and len(record["cases"]) <= MAX_REVIEW_CASES,
        "Invalid review case collection",
    )
    require(
        type(record["limitations"]) is list
        and 1 <= len(record["limitations"]) <= 8
        and all(type(item) is str and 1 <= len(item) <= 300 for item in record["limitations"]),
        "Invalid review limitations",
    )
    seen_ids: set[str] = set()
    for item in record["cases"]:
        case = shape(
            item, ("case_id", "source_references", "review_instruction"), label="review case"
        )
        identifier = case_id_field(case["case_id"])
        require(identifier not in seen_ids, "Duplicate review case")
        seen_ids.add(identifier)
        text_field(case["review_instruction"], label="review instruction", limit=MAX_CASE_PROMPT)
        refs = case["source_references"]
        require(
            type(refs) is list and 1 <= len(refs) <= MAX_CASE_SOURCES,
            "Invalid review source collection",
        )
        require(
            sum(
                len(ref["quote"])
                for ref in refs
                if type(ref) is dict and type(ref.get("quote")) is str
            )
            <= MAX_PACKET_QUOTES,
            "Review case exceeds quote budget",
        )
        for ref in refs:
            source = shape(
                ref,
                ("role", "filename", "page", "quote", "quote_sha256", "bbox", "extraction"),
                label="review source reference",
            )
            require(source["role"] in SOURCE_ROLES, "Invalid review source role")
            document = docroles[source["role"]]
            require(source["filename"] == document["filename"], "Review source filename mismatch")
            require(
                type(source["page"]) is int and 1 <= source["page"] <= document["page_count"],
                "Review source page outside document",
            )
            quote = text_field(source["quote"], label="source quote", limit=5000)
            require(
                sha256_field(source["quote_sha256"], label="source quote hash")
                == hashlib.sha256(quote.encode("utf-8")).hexdigest(),
                "Review source quotation fingerprint differs",
            )
            require(source["extraction"] in ("native", "ocr"), "Invalid source extraction mode")
            bbox = source["bbox"]
            require(
                type(bbox) is list
                and len(bbox) == 4
                and all(type(number) in (int, float) and math.isfinite(number) for number in bbox),
                "Invalid review bounding box",
            )
    return record


def validate_coordinator_key(key: object, packet: dict[str, Any]) -> dict[str, Any]:
    record = shape(
        key,
        (
            "schema_version",
            "kind",
            "source_fingerprints",
            "authority_verified",
            "packet_sha256",
            "mapping",
            "batch_key",
            "scope",
            "private_coordinator_key",
        ),
        label="coordinator key",
    )
    require(
        record["schema_version"] == 1
        and type(record["schema_version"]) is int
        and record["kind"] == KEY_SCHEMA
        and record["authority_verified"] is False,
        "Invalid review coordinator key protocol",
    )
    require(record["private_coordinator_key"] is True, "Invalid coordinator key marker")
    require(
        record["batch_key"] == packet["batch_key"] and record["scope"] == packet["scope"],
        "Coordinator key batch mismatch",
    )
    require(
        record["source_fingerprints"] == packet["source_fingerprints"],
        "Coordinator key source fingerprint mismatch",
    )
    require(
        sha256_field(record["packet_sha256"], label="packet fingerprint")
        == canonical_digest(packet),
        "Coordinator key does not bind packet bytes",
    )
    require(
        type(record["mapping"]) is list and len(record["mapping"]) == len(packet["cases"]),
        "Coordinator key has incomplete mapping",
    )
    expected = [case["case_id"] for case in packet["cases"]]
    for index, item in enumerate(record["mapping"]):
        mapping = shape(
            item,
            ("case_id", "finding_id", "machine_status", "machine_category", "machine_match_method"),
            label="coordinator mapping",
        )
        require(
            case_id_field(mapping["case_id"]) == expected[index],
            "Coordinator key case order differs",
        )
        text_field(mapping["finding_id"], label="finding id", limit=64)
        require(
            mapping["machine_status"]
            in ("confirmed_change", "possible_change", "contradiction", "missing_information"),
            "Invalid coordinator engine status",
        )
        require(
            mapping["machine_category"]
            in (
                "deadline",
                "exam_date",
                "fee",
                "eligibility",
                "time",
                "instruction",
                "general",
            ),
            "Invalid coordinator engine category",
        )
        require(
            mapping["machine_match_method"]
            in ("deterministic", "semantic_proposal", "explicit_amendment"),
            "Invalid coordinator engine match method",
        )
    return record


def blank_submission(packet: dict[str, Any], reviewer_id: str) -> dict[str, Any]:
    """Produce an empty human form, never a machine-generated review decision."""
    validate_packet(packet)
    reviewer_id_field(reviewer_id)
    return {
        **manifest_header(
            FORM_SCHEMA,
            (
                packet["source_fingerprints"]["original"],
                packet["source_fingerprints"]["revised"],
            ),
        ),
        "packet_sha256": canonical_digest(packet),
        "reviewer_pseudonym": reviewer_id,
        "method": "independent_manual_pdf_inspection",
        "independence_attested": False,
        "decisions": [
            {
                "case_id": case["case_id"],
                "relation": "unanswered",
                "change_kind": "unknown",
                "inspection": "not_checked",
                "note": "",
            }
            for case in packet["cases"]
        ],
    }


def validate_submission(
    submission: object, packet: dict[str, Any], *, complete: bool = True
) -> dict[str, Any]:
    validate_packet(packet)
    record = shape(
        submission,
        (
            "schema_version",
            "kind",
            "source_fingerprints",
            "authority_verified",
            "packet_sha256",
            "reviewer_pseudonym",
            "method",
            "independence_attested",
            "decisions",
        ),
        label="human review submission",
    )
    require(
        record["schema_version"] == 1
        and type(record["schema_version"]) is int
        and record["kind"] == FORM_SCHEMA
        and record["authority_verified"] is False,
        "Invalid human review submission protocol",
    )
    require(
        record["source_fingerprints"] == packet["source_fingerprints"],
        "Human review source pair differs",
    )
    require(
        sha256_field(record["packet_sha256"], label="packet fingerprint")
        == canonical_digest(packet),
        "Human review packet does not match",
    )
    reviewer_id_field(record["reviewer_pseudonym"])
    require(
        record["method"] == "independent_manual_pdf_inspection",
        "Human source-inspection method is required",
    )
    require(type(record["independence_attested"]) is bool, "Invalid independence attestation")
    if complete:
        require(
            record["independence_attested"] is True,
            "Reviewer must explicitly attest independent manual inspection",
        )
    decisions = record["decisions"]
    require(
        type(decisions) is list and len(decisions) <= MAX_REVIEW_CASES,
        "Invalid human review decision collection",
    )
    expected = {case["case_id"] for case in packet["cases"]}
    case_by_id = {case["case_id"]: case for case in packet["cases"]}
    seen: set[str] = set()
    for item in decisions:
        decision = shape(
            item,
            ("case_id", "relation", "change_kind", "inspection", "note"),
            label="human review decision",
        )
        identifier = case_id_field(decision["case_id"])
        require(
            identifier in expected and identifier not in seen,
            "Unknown or repeated human review case ID",
        )
        seen.add(identifier)
        relation = decision["relation"]
        roles = {source["role"] for source in case_by_id[identifier]["source_references"]}
        if len(roles) < 2:
            require(
                relation in ("unanswered", "insufficient_context", "unreadable_source"),
                "Single-sided evidence cannot establish a paired change or agreement",
            )
            require(
                decision["inspection"] != "both_pages_checked",
                "Cannot claim both PDF source pages checked from a one-sided case",
            )
        require(relation in (*RELATION_LABELS, "unanswered"), "Unknown review relation label")
        require(decision["change_kind"] in CHANGE_LABELS, "Unknown review change category")
        require(decision["inspection"] in DECISION_LABELS, "Unknown PDF inspection label")
        clean_note(decision["note"])
        if relation == "unanswered":
            require(
                decision["inspection"] == "not_checked" and decision["change_kind"] == "unknown",
                "Unanswered decisions must not claim inspection",
            )
        if relation == "material_change":
            require(
                decision["change_kind"] not in ("none", "unknown")
                and decision["inspection"] == "both_pages_checked",
                "A material-change label requires both source pages inspected",
            )
        if relation in ("same_requirement", "unrelated_passages"):
            require(
                decision["change_kind"] in ("none", "unknown")
                and decision["inspection"] == "both_pages_checked",
                "A no-change label requires both source pages inspected",
            )
        if relation in ("insufficient_context", "unreadable_source"):
            require(
                decision["change_kind"] == "unknown",
                "Uncertain review cannot label a change category",
            )
    if complete:
        require(seen == expected, "Human review submission does not cover every case")
        require(
            all(item["relation"] != "unanswered" for item in decisions),
            "Human review contains unanswered cases",
        )
    return record


def submission_summary(submission: dict[str, Any], packet: dict[str, Any]) -> dict[str, Any]:
    validate_submission(submission, packet, complete=False)
    outcomes = Counter(item["relation"] for item in submission["decisions"])
    total = len(packet["cases"])
    return {
        "reviewer_pseudonym": submission["reviewer_pseudonym"],
        "case_count": total,
        "answered": sum(n for key, n in outcomes.items() if key != "unanswered"),
        "unanswered": total - sum(n for key, n in outcomes.items() if key != "unanswered"),
        "labels": dict(sorted(outcomes.items())),
        "independence_attested": submission["independence_attested"],
        "authority_verified": False,
    }
