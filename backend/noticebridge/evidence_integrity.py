"""Independent, conservative PDF quote/coordinate reinspection primitives.

A comparison finding's geometry and quoted words are claims from a PDF parser,
not proof of authenticity. This module can re-extract native source text in a
separate process to flag mismatched quotes, misplaced boxes, incomplete native
text and OCR uncertainty. It deliberately makes no issuing-authority claim.

The source quote and uploaded PDF bytes stay local. Public summaries contain
only reference IDs, page numbers, statuses and SHA-256 digests, not text.
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Any, Iterable

import pymupdf

from .review_wire import canonical_digest, sha256_field

MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_DOCUMENT_PAGES = 80
MAX_QUOTE_REFERENCES = 1500
MAX_QUOTE_CHARS = 5000
MAX_QUOTE_BYTES = 8 * 1024 * 1024
MAX_TEXT_PAGE_CHARS = 80000
MAX_PAGE_WORDS = 20000
MAX_TOTAL_SOURCE_CHARACTERS = 1_000_000
MAX_BBOX_OVERSHOOT = 2.0
GEOMETRY_TOLERANCE = 2.0
BBOX_EXPANSION = 3.0
MAX_OUTPUT_WARNINGS = 100
SOURCE_ROLES = ("original", "revised")
QUOTE_STATUSES = frozenset(
    {
        "native_quote_at_bbox",
        "native_quote_elsewhere_on_page",
        "native_quote_not_found",
        "native_text_unavailable",
        "ocr_requires_manual_review",
        "invalid_source_geometry",
        "native_text_budget_exceeded",
        "page_failed_to_render",
    }
)
STATUS_INTERPRETATION = {
    "native_quote_at_bbox": (
        "Independent native text at the recorded "
        "source box supports this quotation."
    ),
    "native_quote_elsewhere_on_page": (
        "Words appear on the page, but not "
        "in the recorded bounding box."
    ),
    "native_quote_not_found": "The quote was not located in independently extracted native text.",
    "native_text_unavailable": (
        "This PDF page has no usable native "
        "text; visually inspect the page."
    ),
    "ocr_requires_manual_review": "Machine OCR must be reviewed against the visible original page.",
    "invalid_source_geometry": "Recorded source coordinates could not be independently aligned.",
    "native_text_budget_exceeded": "Native extraction exceeded the bounded text review budget.",
    "page_failed_to_render": "The source page could not be independently inspected.",
}
BIDI = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")
SPACES = re.compile(r"\s+")


class EvidenceIntegrityError(ValueError):
    """Evidence could not be validated without admitting an unsupported claim."""


@dataclass(frozen=True)
class QuoteReference:
    reference_id: str
    role: str
    page: int
    text: str
    quote_sha256: str
    bbox: tuple[float, float, float, float]
    page_width: float
    page_height: float
    page_rotation: int
    extraction: str

    def to_wire(self) -> dict[str, Any]:
        result = asdict(self)
        result["bbox"] = list(self.bbox)
        return result


@dataclass(frozen=True)
class QuoteAssessment:
    reference_id: str
    role: str
    page: int
    quote_sha256: str
    status: str
    native_match: bool
    bbox_match: bool
    manual_review_required: bool
    authority_verified: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AuditSummary:
    reference_count: int
    assessed_count: int
    skipped_count: int
    status_counts: dict[str, int]
    native_bbox_matches: int
    manual_review_count: int
    authority_verified: bool
    source_fingerprints: dict[str, str]
    findings_are_official: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_quote(value: str) -> str:
    """Conservative Unicode/whitespace normalization, never semantic cleanup."""
    if type(value) is not str:
        raise EvidenceIntegrityError("Quote text must be a string")
    return SPACES.sub(" ", BIDI.sub("", unicodedata.normalize("NFKC", value)).casefold()).strip()


def _reference_id(entry: dict[str, Any]) -> str:
    source = {
        "role": entry["role"],
        "page": entry["page"],
        "quote_sha256": entry["quote_sha256"],
        "bbox": entry["bbox"],
        "page_rotation": entry["page_rotation"],
        "page_width": entry["page_width"],
        "page_height": entry["page_height"],
        "extraction": entry["extraction"],
    }
    return "quote-" + canonical_digest(source)[:24]


def make_reference(
    *,
    role: str,
    page: int,
    text: str,
    bbox: tuple[float, float, float, float] | list[float],
    page_width: float,
    page_height: float,
    page_rotation: int,
    extraction: str,
) -> QuoteReference:
    """Validate provenance metadata without parsing or trusting a source PDF."""
    if type(role) is not str or role not in SOURCE_ROLES:
        raise EvidenceIntegrityError("Unknown source document role")
    if type(page) is not int or not 1 <= page <= MAX_DOCUMENT_PAGES:
        raise EvidenceIntegrityError("Invalid source PDF page number")
    if type(text) is not str or not 0 < len(text) <= MAX_QUOTE_CHARS:
        raise EvidenceIntegrityError("Source evidence quote is missing or oversized")
    if type(extraction) is not str or extraction not in ("native", "ocr"):
        raise EvidenceIntegrityError("Unknown PDF extraction method")
    if type(page_rotation) is not int or page_rotation not in (0, 90, 180, 270):
        raise EvidenceIntegrityError("Unsupported source page rotation")
    if type(bbox) not in (list, tuple) or len(bbox) != 4:
        raise EvidenceIntegrityError("Source box must contain four PDF coordinates")
    if not all(
        type(coordinate) in (float, int) and math.isfinite(coordinate) for coordinate in bbox
    ):
        raise EvidenceIntegrityError("Source bbox contains an invalid coordinate")
    if not all(
        type(side) in (float, int) and math.isfinite(side) and 0 < side <= 100000
        for side in (page_width, page_height)
    ):
        raise EvidenceIntegrityError("Source page geometry is invalid")
    x0, y0, x1, y1 = bbox
    if x1 <= x0 or y1 <= y0:
        raise EvidenceIntegrityError("Source bbox has zero or reversed area")
    max_x = page_width if page_rotation % 180 == 0 else page_height
    max_y = page_height if page_rotation % 180 == 0 else page_width
    if (
        x0 < -MAX_BBOX_OVERSHOOT
        or y0 < -MAX_BBOX_OVERSHOOT
        or x1 > max_x + MAX_BBOX_OVERSHOOT
        or y1 > max_y + MAX_BBOX_OVERSHOOT
    ):
        raise EvidenceIntegrityError("Source bbox falls outside the reported PDF page")
    quotation_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    base = {
        "role": role,
        "page": page,
        "quote_sha256": quotation_hash,
        "bbox": [float(x) for x in bbox],
        "page_rotation": page_rotation,
        "page_width": float(page_width),
        "page_height": float(page_height),
        "extraction": extraction,
    }
    return QuoteReference(
        reference_id=_reference_id(base),
        role=role,
        page=page,
        text=text,
        quote_sha256=quotation_hash,
        bbox=tuple(float(x) for x in bbox),
        page_width=float(page_width),
        page_height=float(page_height),
        page_rotation=page_rotation,
        extraction=extraction,
    )


def validate_reference(raw: object) -> QuoteReference:
    expected = set(QuoteReference.__dataclass_fields__)
    if type(raw) is not dict or raw.keys() != expected:
        raise EvidenceIntegrityError("Invalid quote reference schema")
    result = make_reference(
        **{k: v for k, v in raw.items() if k not in ("reference_id", "quote_sha256")}
    )
    if result.reference_id != raw["reference_id"] or result.quote_sha256 != raw["quote_sha256"]:
        raise EvidenceIntegrityError("Source quotation reference digest was modified")
    # Ensure fixed canonical transport values, not secretly coerced input types.
    if list(result.bbox) != raw["bbox"] or type(raw["bbox"]) is not list:
        raise EvidenceIntegrityError("Invalid source bbox representation")
    return result


def collect_references(
    report: Any, *, limit: int = MAX_QUOTE_REFERENCES
) -> tuple[list[QuoteReference], int]:
    """Deduplicate source quotations from verified worker report objects."""
    if type(limit) is not int or not 1 <= limit <= MAX_QUOTE_REFERENCES:
        raise EvidenceIntegrityError("Invalid quote review budget")
    docs = getattr(report, "documents", None)
    findings = getattr(report, "findings", None)
    if type(docs) is not list or len(docs) != 2 or type(findings) is not list:
        raise EvidenceIntegrityError("Expected a two-source comparison report")
    if [getattr(doc, "id", None) for doc in docs] != list(SOURCE_ROLES):
        raise EvidenceIntegrityError("Source roles must be original then revised")
    pages = {doc.id: doc.page_count for doc in docs}
    results: list[QuoteReference] = []
    seen: set[str] = set()
    excluded = 0
    for finding in findings:
        evidence = [
            getattr(finding, "original", None),
            getattr(finding, "revised", None),
            *getattr(finding, "supporting_evidence", ()),
        ]
        if len(evidence) > 24:
            raise EvidenceIntegrityError("A finding exceeds its bounded source reference budget")
        for source in evidence:
            if source is None:
                continue
            item = make_reference(
                role=source.document_id,
                page=source.page,
                text=source.text,
                bbox=source.bbox,
                page_width=source.page_width,
                page_height=source.page_height,
                page_rotation=source.page_rotation,
                extraction=source.extraction_method,
            )
            if item.page > pages[item.role]:
                raise EvidenceIntegrityError("Quoted page exceeds its source PDF page count")
            if item.reference_id in seen:
                continue
            seen.add(item.reference_id)
            if len(results) < limit:
                results.append(item)
            else:
                excluded += 1
    return results, excluded


def _safe_pdf(contents: bytes, *, sha256: str, page_count: int):
    if (
        type(contents) is not bytes
        or not 0 < len(contents) <= MAX_PDF_BYTES
        or not contents.lstrip().startswith(b"%PDF-")
    ):
        raise EvidenceIntegrityError("Source must be nonempty bounded PDF bytes")
    if type(page_count) is not int or not 1 <= page_count <= MAX_DOCUMENT_PAGES:
        raise EvidenceIntegrityError("Source PDF page count is invalid")
    if hashlib.sha256(contents).hexdigest() != sha256:
        raise EvidenceIntegrityError("Source PDF fingerprint does not match expected bytes")
    try:
        doc = pymupdf.open(stream=contents, filetype="pdf")
        if doc.needs_pass:
            raise EvidenceIntegrityError("Encrypted PDF source cannot be quote-audited")
        if len(doc) != page_count:
            raise EvidenceIntegrityError("PDF page count differs from registered source")
        return doc
    except EvidenceIntegrityError:
        raise
    except (RuntimeError, ValueError, TypeError, MemoryError) as exc:
        raise EvidenceIntegrityError("PDF could not be independently opened") from exc


def _contains_quote(haystack: str, needle: str) -> bool:
    # Exact Unicode+space match only. Fuzzy matches are not source proof.
    if not haystack or not needle:
        return False
    return normalize_quote(needle) in normalize_quote(haystack)


def _box_is_consistent(page: Any, item: QuoteReference) -> bool:
    rect = page.rect
    return (
        page.rotation == item.page_rotation
        and abs(float(rect.width) - item.page_width) <= GEOMETRY_TOLERANCE
        and abs(float(rect.height) - item.page_height) <= GEOMETRY_TOLERANCE
    )


def _assess_single(
    page: Any, item: QuoteReference, *, cached_full_text: str, limited: bool
) -> QuoteAssessment:
    """Reinspect recorded geometry; OCR always remains manual-review only."""
    matches_at_box = False
    matches_on_page = False
    method = item.extraction
    if method == "ocr":
        status = "ocr_requires_manual_review"
    elif not _box_is_consistent(page, item):
        status = "invalid_source_geometry"
    elif limited:
        status = "native_text_budget_exceeded"
    elif not cached_full_text.strip():
        status = "native_text_unavailable"
    else:
        coordinates = pymupdf.Rect(*item.bbox)
        try:
            # Slight outward expansion tolerates extraction-coordinate
            # rounding but never turns a full-page hit into a bbox match.
            expanded = pymupdf.Rect(
                coordinates.x0 - BBOX_EXPANSION,
                coordinates.y0 - BBOX_EXPANSION,
                coordinates.x1 + BBOX_EXPANSION,
                coordinates.y1 + BBOX_EXPANSION,
            )
            quote_window = page.get_textbox(expanded)
            matches_at_box = _contains_quote(quote_window, item.text)
            matches_on_page = _contains_quote(cached_full_text, item.text)
            if matches_at_box:
                status = "native_quote_at_bbox"
            elif matches_on_page:
                status = "native_quote_elsewhere_on_page"
            else:
                status = "native_quote_not_found"
        except (RuntimeError, ValueError, OSError):
            status = "page_failed_to_render"
    return QuoteAssessment(
        reference_id=item.reference_id,
        role=item.role,
        page=item.page,
        quote_sha256=item.quote_sha256,
        status=status,
        native_match=matches_at_box or matches_on_page,
        bbox_match=matches_at_box,
        manual_review_required=status != "native_quote_at_bbox",
    )


def inspect_pdf_quotes(
    contents: bytes,
    *,
    role: str,
    expected_sha256: str,
    page_count: int,
    references: list[QuoteReference],
) -> tuple[QuoteAssessment, ...]:
    """Re-extract each referenced source page, caching bounded native text."""
    if role not in SOURCE_ROLES:
        raise EvidenceIntegrityError("Unknown source PDF role")
    sha256_field(expected_sha256, label="expected PDF fingerprint")
    if type(references) is not list or len(references) > MAX_QUOTE_REFERENCES:
        raise EvidenceIntegrityError("Source reference list exceeds review budget")
    if any(
        type(item) is not QuoteReference or item.role != role or item.page > page_count
        for item in references
    ):
        raise EvidenceIntegrityError("Quote list contains unrelated source references")
    doc = _safe_pdf(contents, sha256=expected_sha256, page_count=page_count)
    results = []
    full_text_budget = 0
    page_cache: dict[int, tuple[str, bool]] = {}
    try:
        for item in references:
            if item.page not in page_cache:
                try:
                    text = doc[item.page - 1].get_text("text", sort=True)
                    limited = len(text) > MAX_TEXT_PAGE_CHARS
                    full_text_budget += len(text)
                    if full_text_budget > MAX_TOTAL_SOURCE_CHARACTERS:
                        limited = True
                    page_cache[item.page] = (text[:MAX_TEXT_PAGE_CHARS], limited)
                except (RuntimeError, ValueError, OSError):
                    page_cache[item.page] = ("", True)
            text, limited = page_cache[item.page]
            try:
                result = _assess_single(
                    doc[item.page - 1], item, cached_full_text=text, limited=limited
                )
            except (RuntimeError, ValueError, OSError):
                result = QuoteAssessment(
                    item.reference_id,
                    item.role,
                    item.page,
                    item.quote_sha256,
                    "page_failed_to_render",
                    False,
                    False,
                    True,
                )
            results.append(result)
    finally:
        doc.close()
    return tuple(results)


def audit_summary(
    assessments: Iterable[QuoteAssessment],
    *,
    original_sha256: str,
    revised_sha256: str,
    skipped: int = 0,
) -> AuditSummary:
    values = list(assessments)
    if type(skipped) is not int or skipped < 0:
        raise EvidenceIntegrityError("Invalid skipped quote count")
    for item in values:
        if item.status not in QUOTE_STATUSES or item.authority_verified:
            raise EvidenceIntegrityError("Invalid source quote assessment status")
    counts = Counter(item.status for item in values)
    return AuditSummary(
        reference_count=len(values) + skipped,
        assessed_count=len(values),
        skipped_count=skipped,
        status_counts={status: counts[status] for status in sorted(QUOTE_STATUSES)},
        native_bbox_matches=counts["native_quote_at_bbox"],
        manual_review_count=sum(item.manual_review_required for item in values),
        authority_verified=False,
        source_fingerprints={
            "original": sha256_field(original_sha256, label="original"),
            "revised": sha256_field(revised_sha256, label="revised"),
        },
    )
