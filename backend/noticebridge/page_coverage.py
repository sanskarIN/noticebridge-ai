"""Conservative per-page extraction and evidence review atlas.

This projects an existing report into a deterministic, quote-free page queue.
A page with extracted text is NOT necessarily complete; native text may omit
embedded images, hidden elements or columns. OCR and partial extraction are
never promoted to source authenticity or confirmed factual meaning.

It does not open files, run OCR, repair invalid evidence or compare PDF pages by
position. It treats original/revised as upload roles only, not source rank.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from typing import Any

HEX64 = re.compile(r"^[a-f0-9]{64}$", re.ASCII)
FINDING_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,79}$", re.ASCII)
ROLES = ("original", "revised")
STATUSES = ("confirmed_change", "possible_change", "contradiction", "missing_information")
METHODS = ("deterministic", "semantic_proposal", "explicit_amendment")
MAX_PAGES = 80
MAX_FINDINGS = 24000
MAX_ASSOCIATIONS = 96000
MAX_WARNINGS = 100


class CoverageAtlasError(ValueError):
    """A source report violates coverage bounds, without leaking private text."""


@dataclass(frozen=True)
class PageSnapshot:
    document_role: str
    source_sha256: str
    page: int
    text_state: str
    ocr_recovery_selected: bool
    ocr_was_used: bool
    unchecked_image: bool
    finding_ids: tuple[str, ...]
    finding_status_counts: dict[str, int]
    human_review_tasks: int
    text_not_found_warning: bool
    attention_score: int
    attention_reasons: tuple[str, ...]
    verified_official_source: bool = False

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["finding_ids"] = list(self.finding_ids)
        value["attention_reasons"] = list(self.attention_reasons)
        return value


def _require(condition: bool, label: str) -> None:
    if not condition:
        raise CoverageAtlasError(label)


def _integer(value: object, label: str, low: int, high: int) -> int:
    _require(type(value) is int and low <= value <= high, f"Invalid {label}")
    return value


def _indices(raw: object, count: int, name: str) -> set[int]:
    _require(type(raw) is list and len(raw) <= count, f"Invalid {name} page indices")
    values = [_integer(value, name, 1, count) for value in raw]
    _require(values == sorted(set(values)), f"Duplicated or unordered {name} page indices")
    return set(values)


def _summary(document: Any, role: str) -> dict[str, Any]:
    _require(getattr(document, "id", None) == role, "Document roles are missing or reversed")
    hash_ = getattr(document, "sha256", None)
    _require(
        type(hash_) is str and HEX64.fullmatch(hash_) is not None,
        "Source document SHA-256 is malformed",
    )
    count = _integer(getattr(document, "page_count", None), "source page count", 1, MAX_PAGES)
    pages_with_text = _integer(
        getattr(document, "pages_with_text", None), "text-covered page count", 0, count
    )
    empty = _indices(getattr(document, "pages_without_text", None), count, "uncovered")
    _require(
        pages_with_text == count - len(empty),
        "Text coverage summary is inconsistent with uncovered page indices",
    )
    ocr = _indices(getattr(document, "ocr_pages", None), count, "OCR")
    selected = _indices(getattr(document, "ocr_override_pages", None), count, "selected OCR")
    unchecked = _indices(
        getattr(document, "pages_with_unchecked_images", None), count, "unchecked image"
    )
    _require(
        not ocr.intersection(empty) and not unchecked.intersection(ocr | empty),
        "OCR or image coverage overlaps uncovered pages",
    )
    _require(
        selected.issubset(ocr | empty), "Selected OCR recovery is inconsistent with source coverage"
    )
    _require(
        _integer(getattr(document, "ocr_page_count", None), "OCR count", 0, 12) == len(ocr),
        "Recorded OCR page count is inconsistent with OCR indices",
    )
    _integer(getattr(document, "line_count", None), "source line count", 0, 12000)
    _require(
        type(getattr(document, "has_extractable_text", None)) is bool
        and document.has_extractable_text == (document.line_count > 0),
        "Source text flag conflicts with extracted line count",
    )
    return {
        "role": role,
        "sha": hash_,
        "count": count,
        "empty": empty,
        "ocr": ocr,
        "selected": selected,
        "unchecked": unchecked,
        "line_count": document.line_count,
    }


def _source_reference(raw: Any, *, expected: dict[str, dict], finding_id: str) -> tuple[str, int]:
    role = getattr(raw, "document_id", None)
    _require(role in ROLES, "Finding contains a source with an unknown document role")
    page = _integer(getattr(raw, "page", None), "source evidence page", 1, expected[role]["count"])
    _require(
        type(getattr(raw, "text", None)) is str and 0 < len(raw.text) <= 5000,
        "Finding contains missing or oversized quoted evidence",
    )
    method = getattr(raw, "extraction_method", None)
    _require(method in ("ocr", "native"), "Unrecognized source extraction method")
    _require(
        (page in expected[role]["ocr"]) == (method == "ocr"),
        "Finding extraction method conflicts with per-page summary",
    )
    _require(
        page not in expected[role]["empty"], "Finding references a page reported as having no text"
    )
    return role, page


def _finding_status(finding: Any) -> tuple[str, str, str]:
    id_ = getattr(finding, "id", None)
    _require(
        type(id_) is str and FINDING_ID.fullmatch(id_) is not None,
        "Invalid source finding identifier",
    )
    status = getattr(finding, "status", None)
    method = getattr(finding, "match_method", None)
    _require(status in STATUSES, "Invalid comparison finding status")
    _require(method in METHODS, "Invalid comparison finding pairing method")
    _require(
        getattr(finding, "authority_verified", None) is False,
        "A source finding cannot self-certify an issuing authority",
    )
    return id_, status, method


def _finding_associations(report: Any, documents: dict[str, dict]):
    findings = getattr(report, "findings", None)
    _require(
        type(findings) is list and len(findings) <= MAX_FINDINGS,
        "The source finding count exceeds the page atlas budget",
    )
    grouped: dict[tuple[str, int], dict[str, tuple[str, str]]] = defaultdict(dict)
    seen = set()
    associations = 0
    for finding in findings:
        finding_id, status, method = _finding_status(finding)
        _require(finding_id not in seen, "Duplicate finding IDs make page links ambiguous")
        seen.add(finding_id)
        evidence = [getattr(finding, "original", None), getattr(finding, "revised", None)]
        evidence.extend(getattr(finding, "supporting_evidence", []) or [])
        _require(len(evidence) <= 40, "Too many supporting source references in finding")
        references = set()
        for item in evidence:
            if item is None:
                continue
            references.add(_source_reference(item, expected=documents, finding_id=finding_id))
        for key in references:
            grouped[key][finding_id] = (status, method)
            associations += 1
            _require(
                associations <= MAX_ASSOCIATIONS, "Page atlas evidence association budget exceeded"
            )
    return grouped, seen


def _review_set(report: Any, finding_ids: set[str]) -> set[str]:
    tasks = getattr(report, "checklist", None)
    _require(
        type(tasks) is list and len(tasks) <= MAX_FINDINGS,
        "Review checklist is malformed or oversized",
    )
    result = set()
    for task in tasks:
        id_ = getattr(task, "finding_id", None)
        _require(
            id_ in finding_ids and id_ not in result,
            "Review task is missing a unique source finding reference",
        )
        _require(
            type(getattr(task, "requires_human_verification", None)) is bool,
            "Invalid review-task verification flag",
        )
        if task.requires_human_verification:
            result.add(id_)
    return result


def _page(
    row: dict[str, Any], page: int, findings: dict[str, tuple[str, str]], review_set: set[str]
) -> PageSnapshot:
    empty = page in row["empty"]
    ocr = page in row["ocr"]
    images = page in row["unchecked"]
    state = (
        "no_extractable_text"
        if empty
        else "ocr_text"
        if ocr
        else ("native_text_with_unchecked_images" if images else "native_text_present")
    )
    reasons = []
    score = 0
    if empty:
        score += 10
        reasons.append("No source text was extracted; direct PDF inspection required")
    if images:
        score += 8
        reasons.append("Embedded image content was not independently read")
    if ocr:
        score += 6
        reasons.append("OCR transcription requires visual verification")
    if page in row["selected"] and empty:
        score += 3
        reasons.append("Selected OCR recovery did not yield source text")
    status = Counter(pair[0] for pair in findings.values())
    score += min(8, 2 * status["possible_change"])
    if status["possible_change"]:
        reasons.append("Possible changes require source evidence review")
    score += min(8, 2 * status["contradiction"])
    if status["contradiction"]:
        reasons.append("Contradictory passages were reported")
    score += min(5, status["missing_information"])
    if status["missing_information"]:
        reasons.append("Unmatched statements may reflect incomplete text or scope")
    semantic = sum(method == "semantic_proposal" for _, method in findings.values())
    if semantic:
        score += min(6, 2 * semantic)
        reasons.append("Local model suggestions are not authoritative evidence")
    task_count = len(review_set.intersection(findings))
    if task_count:
        score += min(5, task_count)
        reasons.append("Human source-review tasks remain necessary")
    return PageSnapshot(
        document_role=row["role"],
        source_sha256=row["sha"],
        page=page,
        text_state=state,
        ocr_recovery_selected=page in row["selected"],
        ocr_was_used=ocr,
        unchecked_image=images,
        finding_ids=tuple(sorted(findings)),
        finding_status_counts={key: status[key] for key in STATUSES},
        human_review_tasks=task_count,
        text_not_found_warning=empty,
        attention_score=score,
        attention_reasons=tuple(reasons),
    )


def build_page_atlas(report: Any, *, max_queue: int = 160) -> dict[str, Any]:
    """Create a review-first page atlas without representing completeness as proven."""
    _integer(max_queue, "review queue budget", 1, 160)
    docs = getattr(report, "documents", None)
    _require(
        type(docs) is list and len(docs) == 2,
        "Page atlas requires exactly two source document summaries",
    )
    documents = {role: _summary(doc, role) for role, doc in zip(ROLES, docs, strict=True)}
    evidence, seen = _finding_associations(report, documents)
    tasks = _review_set(report, seen)
    all_pages = [
        _page(documents[role], number, evidence.get((role, number), {}), tasks)
        for role in ROLES
        for number in range(1, documents[role]["count"] + 1)
    ]
    order = sorted(
        all_pages,
        key=lambda item: (-item.attention_score, ROLES.index(item.document_role), item.page),
    )
    selected = order[:max_queue]
    state_counts: Counter[str] = Counter(item.text_state for item in all_pages)
    total_unreviewed = sum(item.human_review_tasks for item in all_pages)
    all_attention = sum(item.attention_score > 0 for item in all_pages)
    return {
        "kind": "noticebridge-private-page-extraction-atlas",
        "schema_version": 1,
        "documents": [
            {
                "role": role,
                "sha256": documents[role]["sha"],
                "page_count": documents[role]["count"],
                "extracted_line_count": documents[role]["line_count"],
            }
            for role in ROLES
        ],
        "summary": {
            "pages": len(all_pages),
            "pages_with_attention_signals": all_attention,
            "page_states": {
                name: state_counts[name]
                for name in (
                    "no_extractable_text",
                    "ocr_text",
                    "native_text_with_unchecked_images",
                    "native_text_present",
                )
            },
            "pages_with_source_linked_findings": sum(bool(item.finding_ids) for item in all_pages),
            "source_review_task_page_associations": total_unreviewed,
            "page_queue_limit": max_queue,
            "omitted_pages": len(all_pages) - len(selected),
        },
        "queue": [item.to_dict() for item in selected],
        "all_source_pages_fully_captured": False,
        "all_source_pages_independently_reviewed": False,
        "issuer_identity_verified": False,
        "source_text_completeness_proven": False,
        "release_approved": False,
        "limitations": [
            "An extracted text layer does not guarantee all words or tables were recovered.",
            "Original and revised PDF page numbers are not semantically aligned automatically.",
            "Scores prioritize human inspection; they are not model confidence probabilities.",
            "No SHA-256 fingerprint establishes authenticity of a document or its issuer.",
        ],
    }
