"""Bounded, non-authoritative source-quotation location proposals.

The existing independent audit checks whether a recorded quote appears at its
bbox. This module is the companion *review-only* locator for a mismatched
quote: inspect nearby native text lines and recommend where a human should
look. It never changes the source report or turns an OCR passage into a
confirmed native quote. Source text is processed in an isolated PDF worker,
and the parent receives only digest-bound geometry and numeric similarity.

A close lexical match might refer to another requirement, a superseded date,
a footnote, or even the wrong PDF page. The source reviewer must inspect
visual context before accepting a correction. These methods do not prove an
issuer's identity, publication date, or official authority.
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from typing import Any, Iterable, Literal

import pymupdf

from .evidence_integrity import (
    GEOMETRY_TOLERANCE,
    MAX_DOCUMENT_PAGES,
    MAX_PDF_BYTES,
    QuoteReference,
)
from .review_wire import ReviewWireError, sha256_field

SCHEMA_KIND = "noticebridge-native-quotation-location-proposals"
MAX_REFERENCES = 900
MAX_CANDIDATES_PER_REFERENCE = 5
MAX_SOURCE_LINE_CHARS = 4000
MAX_PAGE_NATIVE_CHARACTERS = 80000
MAX_TOTAL_NATIVE_CHARACTERS = 1000000
MAX_PAGE_LINES = 4500
MAX_DISTANCE_PAGES = 2
MIN_CANDIDATE_SCORE = 0.57
MAX_CANDIDATE_TEXT_CHARS = 5000
BIDI = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")
TOKEN = re.compile(r"[^\W_]+", re.UNICODE)
SPACES = re.compile(r"\s+")


class QuoteLocationError(ValueError):
    """Private source geometry could not be processed. No source quotes in errors."""


@dataclass(frozen=True)
class Candidate:
    reference_id: str
    original_source_role: str
    claimed_page: int
    suggested_page: int
    suggested_bbox: tuple[float, float, float, float]
    candidate_quote_sha256: str
    token_overlap: float
    token_order_score: float
    combined_score: float
    page_distance: int
    candidate_extraction: Literal["native"] = "native"
    human_visual_verification_required: bool = True
    issuer_authority_verified: bool = False
    evidence_auto_corrected: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "suggested_bbox": list(self.suggested_bbox)}


@dataclass(frozen=True)
class Proposal:
    reference_id: str
    quote_sha256: str
    document_role: str
    reported_page: int
    reported_bbox: tuple[float, float, float, float]
    original_extraction: str
    status: str
    potential_locations: tuple[Candidate, ...]
    native_page_limit_reached: bool
    human_visual_verification_required: bool = True
    authority_verified: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "reported_bbox": list(self.reported_bbox),
            "potential_locations": [item.to_dict() for item in self.potential_locations],
        }


class PageText:
    """One bounded page snapshot with native-line coordinates, never OCR."""

    def __init__(self, page: Any, *, page_number: int):
        self.number = page_number
        self.width = float(page.rect.width)
        self.height = float(page.rect.height)
        self.rotation = int(page.rotation)
        self.truncated = False
        self.lines: list[tuple[str, tuple[float, float, float, float]]] = []
        total_chars = 0
        try:
            blocks = page.get_text(
                "dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES, sort=True
            )
        except (RuntimeError, ValueError, MemoryError) as exc:
            raise QuoteLocationError("Native PDF text is unavailable for location review") from exc
        for block in blocks.get("blocks", []):
            if block.get("type") != 0:
                continue
            last = None
            for line in block.get("lines", []):
                spans = line.get("spans", [])
                text = " ".join(span.get("text", "").strip() for span in spans).strip()
                if not text:
                    continue
                if len(text) > MAX_SOURCE_LINE_CHARS:
                    self.truncated = True
                    continue
                raw_bbox = line.get("bbox")
                if type(raw_bbox) not in (list, tuple) or len(raw_bbox) != 4:
                    continue
                bbox = tuple(float(v) for v in raw_bbox)
                if not _valid_box(bbox, self.width, self.height, self.rotation):
                    continue
                total_chars += len(text)
                if total_chars > MAX_PAGE_NATIVE_CHARACTERS or len(self.lines) >= MAX_PAGE_LINES:
                    self.truncated = True
                    break
                self.lines.append((text, bbox))
                # Join adjacent native lines only inside the same PDF text block.
                # A whole-page union could spuriously match unrelated columns.
                if last is not None:
                    prev_text, prev_box = last
                    if len(prev_text) + len(text) + 1 <= MAX_CANDIDATE_TEXT_CHARS:
                        union = (
                            min(prev_box[0], bbox[0]),
                            min(prev_box[1], bbox[1]),
                            max(prev_box[2], bbox[2]),
                            max(prev_box[3], bbox[3]),
                        )
                        if _valid_box(union, self.width, self.height, self.rotation):
                            self.lines.append((f"{prev_text} {text}", union))
                last = (text, bbox)
            if self.truncated:
                break


def _valid_box(bbox: tuple[float, ...], width: float, height: float, rotation: int) -> bool:
    if len(bbox) != 4 or not all(type(v) in (int, float) and math.isfinite(v) for v in bbox):
        return False
    x0, y0, x1, y1 = bbox
    bound_x = width if rotation % 180 == 0 else height
    bound_y = height if rotation % 180 == 0 else width
    return -2 <= x0 < x1 <= bound_x + 2 and -2 <= y0 < y1 <= bound_y + 2


def _normal(value: str) -> str:
    return SPACES.sub(" ", BIDI.sub("", unicodedata.normalize("NFKC", value)).casefold()).strip()


def _tokens(value: str) -> tuple[str, ...]:
    return tuple(TOKEN.findall(_normal(value)))


def _fraction_overlap(first: tuple[str, ...], second: tuple[str, ...]) -> float:
    if not first or not second:
        return 0.0
    common = Counter(first) & Counter(second)
    numerator = sum(common.values())
    # Recall weighted so a long paragraph containing one nearby date isn't
    # presented as a compelling match to a short one-line requirement.
    precision = numerator / len(second)
    recall = numerator / len(first)
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0


def _token_order(first: tuple[str, ...], second: tuple[str, ...]) -> float:
    if not first or not second:
        return 0.0
    # SequenceMatcher is quadratic in pathological token runs; the capped
    # input spans and a bounded prefix protect worker CPU.
    return SequenceMatcher(a=first[:80], b=second[:80], autojunk=True).ratio()


def _quote_score(target: str, candidate: str) -> tuple[float, float, float]:
    a, b = _tokens(target), _tokens(candidate)
    overlap = _fraction_overlap(a, b)
    ordered = _token_order(a, b)
    combined = 0.64 * overlap + 0.36 * ordered
    return round(overlap, 6), round(ordered, 6), round(combined, 6)


def _geometry_matches(box: tuple[float, float, float, float], claimed: QuoteReference) -> bool:
    return all(abs(a - b) <= GEOMETRY_TOLERANCE for a, b in zip(box, claimed.bbox, strict=True))


def _ranked_candidates(
    source: QuoteReference, pages: dict[int, PageText], *, nearby_pages: int, maximum: int
) -> tuple[list[Candidate], bool]:
    target = _normal(source.text)
    records: list[Candidate] = []
    truncated = False
    dedupe: set[tuple[int, str]] = set()
    for page_index in range(
        max(1, source.page - nearby_pages), min(max(pages), source.page + nearby_pages) + 1
    ):
        page = pages.get(page_index)
        if page is None:
            truncated = True
            continue
        if page.truncated:
            truncated = True
        for text, bbox in page.lines:
            normalized = _normal(text)
            if not normalized:
                continue
            quote_digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            key = (page_index, quote_digest)
            if key in dedupe:
                continue
            dedupe.add(key)
            overlap, order, score = _quote_score(target, normalized)
            if score < MIN_CANDIDATE_SCORE:
                continue
            if page.number == source.page and _geometry_matches(bbox, source):
                # A matching source at recorded geometry is not a repair proposal.
                continue
            records.append(
                Candidate(
                    reference_id=source.reference_id,
                    original_source_role=source.role,
                    claimed_page=source.page,
                    suggested_page=page.number,
                    suggested_bbox=tuple(round(v, 2) for v in bbox),
                    candidate_quote_sha256=quote_digest,
                    token_overlap=overlap,
                    token_order_score=order,
                    combined_score=score,
                    page_distance=abs(page.number - source.page),
                )
            )
    records.sort(
        key=lambda item: (
            -item.combined_score,
            item.page_distance,
            item.suggested_page,
            item.suggested_bbox,
            item.candidate_quote_sha256,
        )
    )
    return records[:maximum], truncated


def generate_quote_proposals(
    pdf_bytes: bytes,
    *,
    role: str,
    expected_sha256: str,
    page_count: int,
    references: Iterable[QuoteReference],
    nearby_pages: int = 0,
    maximum: int = MAX_CANDIDATES_PER_REFERENCE,
) -> dict[str, Any]:
    """Run in a disposable parser process; never expose candidate text in output."""
    if role not in ("original", "revised"):
        raise QuoteLocationError("Invalid PDF source role")
    if type(pdf_bytes) is not bytes or not 0 < len(pdf_bytes) <= MAX_PDF_BYTES:
        raise QuoteLocationError("PDF source exceeds the byte budget")
    if type(page_count) is not int or not 1 <= page_count <= MAX_DOCUMENT_PAGES:
        raise QuoteLocationError("Invalid PDF source page count")
    if type(nearby_pages) is not int or not 0 <= nearby_pages <= MAX_DISTANCE_PAGES:
        raise QuoteLocationError("Invalid nearby-page search budget")
    if type(maximum) is not int or not 1 <= maximum <= MAX_CANDIDATES_PER_REFERENCE:
        raise QuoteLocationError("Invalid per-quote candidate budget")
    try:
        sha256_field(expected_sha256, label="source PDF bytes")
    except ReviewWireError as exc:
        raise QuoteLocationError("Invalid PDF source fingerprint") from exc
    if hashlib.sha256(pdf_bytes).hexdigest() != expected_sha256:
        raise QuoteLocationError("Source PDF fingerprint does not match bytes")
    if not pdf_bytes.lstrip().startswith(b"%PDF-"):
        raise QuoteLocationError("Source cannot be recognized as a PDF")
    selected = list(references)
    if len(selected) > MAX_REFERENCES:
        raise QuoteLocationError("Too many quote references requested")
    references_checked = []
    known: set[str] = set()
    for item in selected:
        if type(item) is not QuoteReference:
            raise QuoteLocationError("Source quote must be validated before parsing")
        if item.role != role or item.page > page_count or item.reference_id in known:
            raise QuoteLocationError("Quoted evidence role, page or identifier is invalid")
        known.add(item.reference_id)
        references_checked.append(item)
    if not selected:
        return dict(
            kind=SCHEMA_KIND,
            schema_version=1,
            source_role=role,
            source_sha256=expected_sha256,
            source_page_count=page_count,
            inspected_reference_count=0,
            truncated_page_count=0,
            proposals=[],
            native_source_authority_verified=False,
            original_evidence_modified=False,
            release_approved=False,
        )
    try:
        document = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except (RuntimeError, ValueError, MemoryError) as exc:
        raise QuoteLocationError("Source PDF could not be parsed locally") from exc
    try:
        if document.needs_pass:
            raise QuoteLocationError("Encrypted PDFs cannot be inspected automatically")
        if len(document) != page_count:
            raise QuoteLocationError("Actual PDF page count differs from recorded source")
        need = {
            index
            for item in selected
            for index in range(
                max(1, item.page - nearby_pages), min(page_count, item.page + nearby_pages) + 1
            )
        }
        pages = {index: PageText(document[index - 1], page_number=index) for index in sorted(need)}
        if (
            sum(sum(len(text) for text, _ in page.lines) for page in pages.values())
            > MAX_TOTAL_NATIVE_CHARACTERS
        ):
            raise QuoteLocationError("Native source text exceeds total review budget")
        results = []
        for item in selected:
            candidates, limited = _ranked_candidates(
                item, pages, nearby_pages=nearby_pages, maximum=maximum
            )
            status = (
                "manual_ocr_location_review"
                if item.extraction == "ocr"
                else "native_candidate_locations"
                if candidates
                else "no_native_candidate"
            )
            results.append(
                Proposal(
                    reference_id=item.reference_id,
                    quote_sha256=item.quote_sha256,
                    document_role=role,
                    reported_page=item.page,
                    reported_bbox=item.bbox,
                    original_extraction=item.extraction,
                    status=status,
                    potential_locations=tuple(candidates),
                    native_page_limit_reached=limited,
                ).to_dict()
            )
        return {
            "kind": SCHEMA_KIND,
            "schema_version": 1,
            "source_role": role,
            "source_sha256": expected_sha256,
            "source_page_count": page_count,
            "inspected_reference_count": len(selected),
            "truncated_page_count": sum(page.truncated for page in pages.values()),
            "proposals": results,
            "native_source_authority_verified": False,
            "original_evidence_modified": False,
            "release_approved": False,
        }
    finally:
        document.close()


def validate_proposals(
    raw: object,
    *,
    source_sha256: str,
    source_role: str,
    expected_references: list[QuoteReference],
    nearby_pages: int = MAX_DISTANCE_PAGES,
    maximum_candidates: int = MAX_CANDIDATES_PER_REFERENCE,
    expected_page_count: int | None = None,
) -> dict:
    """Parent-side wire validation. Does not claim reparse or authentication."""
    root_fields = {
        "kind",
        "schema_version",
        "source_role",
        "source_sha256",
        "source_page_count",
        "inspected_reference_count",
        "truncated_page_count",
        "proposals",
        "native_source_authority_verified",
        "original_evidence_modified",
        "release_approved",
    }
    if type(raw) is not dict or raw.keys() != root_fields:
        raise QuoteLocationError("Invalid quote candidate response fields")
    if (
        raw["kind"] != SCHEMA_KIND
        or raw["schema_version"] != 1
        or type(raw["schema_version"]) is not int
    ):
        raise QuoteLocationError("Unsupported quote candidate protocol")
    if (
        type(nearby_pages) is not int
        or not 0 <= nearby_pages <= MAX_DISTANCE_PAGES
        or type(maximum_candidates) is not int
        or not 1 <= maximum_candidates <= MAX_CANDIDATES_PER_REFERENCE
    ):
        raise QuoteLocationError("Invalid requested candidate limits")
    if raw["source_role"] != source_role or raw["source_sha256"] != source_sha256:
        raise QuoteLocationError("Quote candidates refer to the wrong PDF source")
    if any(
        raw[field] is not False
        for field in (
            "native_source_authority_verified",
            "original_evidence_modified",
            "release_approved",
        )
    ):
        raise QuoteLocationError("Worker attempted to assert unsupported authority")
    if type(raw["inspected_reference_count"]) is not int or raw["inspected_reference_count"] != len(
        expected_references
    ):
        raise QuoteLocationError("Quote candidate response count is inconsistent")
    if (
        type(raw["source_page_count"]) is not int
        or not 1 <= raw["source_page_count"] <= MAX_DOCUMENT_PAGES
    ):
        raise QuoteLocationError("Invalid quote candidate source page count")
    if expected_page_count is not None and raw["source_page_count"] != expected_page_count:
        raise QuoteLocationError("Source page count differs from verified metadata")
    if (
        type(raw["truncated_page_count"]) is not int
        or not 0 <= raw["truncated_page_count"] <= raw["source_page_count"]
    ):
        raise QuoteLocationError("Invalid native page truncation count")
    proposals = raw["proposals"]
    if type(proposals) is not list or len(proposals) != len(expected_references):
        raise QuoteLocationError("Unexpected quote candidate list")
    for source, record in zip(expected_references, proposals, strict=True):
        if type(record) is not dict or record.keys() != set(Proposal.__dataclass_fields__):
            raise QuoteLocationError("Invalid quote candidate record fields")
        if (
            record["reference_id"] != source.reference_id
            or record["quote_sha256"] != source.quote_sha256
            or record["document_role"] != source.role
            or record["reported_page"] != source.page
            or record["reported_bbox"] != list(source.bbox)
            or record["original_extraction"] != source.extraction
        ):
            raise QuoteLocationError("Candidate references do not match original evidence")
        if (source.extraction == "ocr") != (record["status"] == "manual_ocr_location_review"):
            raise QuoteLocationError("OCR source is not reported as manual review")
        if (
            record["status"]
            not in (
                "manual_ocr_location_review",
                "native_candidate_locations",
                "no_native_candidate",
            )
            or type(record["native_page_limit_reached"]) is not bool
        ):
            raise QuoteLocationError("Candidate has unsupported status")
        if (
            record["human_visual_verification_required"] is not True
            or record["authority_verified"] is not False
        ):
            raise QuoteLocationError("Candidate cannot claim verified source authority")
        entries = record["potential_locations"]
        if type(entries) is not list or len(entries) > maximum_candidates:
            raise QuoteLocationError("Invalid candidate list size")
        if not entries and record["status"] == "native_candidate_locations":
            raise QuoteLocationError("Worker reported candidates but returned none")
        if entries and record["status"] == "no_native_candidate":
            raise QuoteLocationError("Native candidates omitted by status")
        seen_locations = set()
        previous_score = float("inf")
        for item in entries:
            if type(item) is not dict or item.keys() != set(Candidate.__dataclass_fields__):
                raise QuoteLocationError("Invalid candidate location fields")
            if (
                any(
                    item[field] is not False
                    for field in (
                        "issuer_authority_verified",
                        "evidence_auto_corrected",
                    )
                )
                or item["human_visual_verification_required"] is not True
            ):
                raise QuoteLocationError("Candidate purported to be a verified correction")
            if (
                item["reference_id"] != source.reference_id
                or item["original_source_role"] != source.role
                or item["claimed_page"] != source.page
                or item["candidate_extraction"] != "native"
            ):
                raise QuoteLocationError("Candidate changed its source role or method")
            if (
                type(item["suggested_page"]) is not int
                or not 1 <= item["suggested_page"] <= raw["source_page_count"]
                or type(item["page_distance"]) is not int
                or abs(item["suggested_page"] - source.page) != item["page_distance"]
                or item["page_distance"] > nearby_pages
                or not isinstance(item["suggested_bbox"], list)
                or len(item["suggested_bbox"]) != 4
                or not _valid_box(tuple(item["suggested_bbox"]), 100000, 100000, 0)
            ):
                raise QuoteLocationError("Invalid candidate PDF page geometry")
            try:
                sha256_field(item["candidate_quote_sha256"], label="candidate quote digest")
            except ReviewWireError as exc:
                raise QuoteLocationError("Invalid candidate quotation digest") from exc
            location = (
                item["suggested_page"],
                tuple(item["suggested_bbox"]),
                item["candidate_quote_sha256"],
            )
            if location in seen_locations:
                raise QuoteLocationError("Duplicate source-location proposal")
            seen_locations.add(location)
            if any(
                type(item[key]) not in (int, float)
                or not math.isfinite(item[key])
                or not 0 <= item[key] <= 1
                for key in (
                    "token_overlap",
                    "token_order_score",
                    "combined_score",
                )
            ):
                raise QuoteLocationError("Invalid candidate similarity score")
            if (
                item["combined_score"] < MIN_CANDIDATE_SCORE
                or item["combined_score"] > previous_score
            ):
                raise QuoteLocationError("Candidate similarity is below threshold or unsorted")
            previous_score = item["combined_score"]
    return raw
