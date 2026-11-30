"""Bounded native-text near-duplicate indicators for split contamination review.

Similarity is estimated from 64 deterministic MinHash coordinates over text
shingles. High similarity is a warning, *not* evidence of official authority,
publication equivalence, verified semantics or an interchangeable notice.
Images, handwritten text, scans, annotations and PDF reading-order differences
can make this signal inconclusive. Never call this parser in an API process.
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable, Protocol

import pymupdf

from .review_wire import require, sha256_field

SIGNATURE_KIND = "noticebridge-native-minhash-v1"
SHINGLE_WIDTH = 5
SIGNATURE_COORDINATES = 64
SIGNATURE_BANDS = 16
COORDINATES_PER_BAND = SIGNATURE_COORDINATES // SIGNATURE_BANDS
MIN_USABLE_SHINGLES = 12
MAX_SHINGLES = 12000
MAX_SOURCE_CHARS = 1_000_000
MAX_PAGE_CHARS = 80_000
MAX_DOCUMENT_PAGES = 80
MAX_SOURCE_BYTES = 10 * 1024 * 1024
MAX_DUPLICATE_CANDIDATES = 50000
MAX_DUPLICATE_WARNINGS = 1000
MIN_NEAR_DUPLICATE_SIMILARITY = 0.78
MINHASH_PRIME = 2**61 - 1
WORDS = re.compile(r"[^\W_]+(?:[-'][^\W_]+)*", re.UNICODE)
BIDI = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")
HEX16 = re.compile(r"^[0-9a-f]{16}$", re.ASCII)


class SignatureError(ValueError):
    """Safe, quote-free PDF signature failure."""


@dataclass(frozen=True)
class NearDuplicate:
    first_source_id: str
    second_source_id: str
    estimated_jaccard: float
    crossed_cohorts: bool
    interpretation: str = "manual_review_only"


class HasSignature(Protocol):
    source_id: str
    issuer_id: str
    event_family: str
    cohort: str
    text_signature: dict | None


def normalize_words(value: str) -> tuple[str, ...]:
    text = BIDI.sub("", unicodedata.normalize("NFKC", value)).casefold()
    return tuple(token for match in WORDS.finditer(text) if 1 <= len(token := match.group()) <= 60)


def shingles(words: Iterable[str]) -> set[int]:
    vocabulary = []
    candidates: set[int] = set()
    for word in words:
        vocabulary.append(word)
        if len(vocabulary) < SHINGLE_WIDTH:
            continue
        if len(vocabulary) > SHINGLE_WIDTH:
            del vocabulary[0]
        token = "\x1f".join(vocabulary).encode("utf-8")
        fingerprint = int.from_bytes(hashlib.blake2b(token, digest_size=8).digest(), "big")
        candidates.add(fingerprint % MINHASH_PRIME)
        if len(candidates) >= MAX_SHINGLES:
            break
    return candidates


def _permutations() -> tuple[tuple[int, int], ...]:
    parameters = []
    for i in range(SIGNATURE_COORDINATES):
        data = hashlib.sha256(f"noticebridge/minhash-v1/coordinate/{i}".encode()).digest()
        a = int.from_bytes(data[:16], "big") % (MINHASH_PRIME - 1) + 1
        b = int.from_bytes(data[16:], "big") % MINHASH_PRIME
        parameters.append((a, b))
    return tuple(parameters)


PERMUTATIONS = _permutations()


def _minhash(values: set[int]) -> list[str]:
    if not values:
        return ["0" * 16 for _ in PERMUTATIONS]
    return [
        f"{min((a * number + b) % MINHASH_PRIME for number in values):016x}"
        for a, b in PERMUTATIONS
    ]


def signature_from_pages(pages: Iterable[str], *, sha256: str, expected_pages: int) -> dict:
    """Build bounded text fingerprints from supplied page text.

    This pure entry point is useful for synthetic tests. The production caller
    passes PDF-extracted pages from a disposable worker; do not classify
    externally supplied text as a verified original-PDF transcription.
    """
    sha256_field(sha256, label="source PDF fingerprint")
    if type(expected_pages) is not int or not 1 <= expected_pages <= MAX_DOCUMENT_PAGES:
        raise SignatureError("Invalid expected source page count")
    all_words: list[str] = []
    pages_with_text: list[int] = []
    text_characters = 0
    total_pages = 0
    limited = False
    for number, raw in enumerate(pages, start=1):
        total_pages += 1
        if number > expected_pages:
            raise SignatureError("Actual PDF page count exceeds registered source")
        if type(raw) is not str:
            raise SignatureError("Invalid extracted PDF text page")
        if len(raw) > MAX_PAGE_CHARS:
            limited = True
            raw = raw[:MAX_PAGE_CHARS]
        text_characters += len(raw)
        if text_characters > MAX_SOURCE_CHARS:
            limited = True
            break
        current = normalize_words(raw)
        if current:
            pages_with_text.append(number)
            word_budget = MAX_SHINGLES * SHINGLE_WIDTH - len(all_words)
            if len(current) >= word_budget:
                all_words.extend(current[:word_budget])
                limited = True
                break
            all_words.extend(current)
    if total_pages != expected_pages and not limited:
        raise SignatureError("PDF page count differs from the registered source")
    values = shingles(all_words)
    usable = len(values) >= MIN_USABLE_SHINGLES and not limited
    return {
        "kind": SIGNATURE_KIND,
        "sha256": sha256,
        "page_count": expected_pages,
        "pages_with_text": pages_with_text,
        "distinct_shingles": len(values),
        "indexed_words": len(all_words),
        "text_characters": min(text_characters, MAX_SOURCE_CHARS),
        "limited": limited,
        "usable": usable,
        "coordinates": _minhash(values),
        "issuer_authenticated": False,
        "semantic_equivalence_verified": False,
    }


def native_pdf_signature(pdf_bytes: bytes, *, sha256: str, expected_pages: int) -> dict:
    """Use only inside an isolated worker that cannot access network tokens."""
    if type(pdf_bytes) is not bytes or not 0 < len(pdf_bytes) <= MAX_SOURCE_BYTES:
        raise SignatureError("Source PDF size is invalid")
    if hashlib.sha256(pdf_bytes).hexdigest() != sha256:
        raise SignatureError("Source PDF fingerprint differs from the registered bytes")
    if not pdf_bytes.lstrip().startswith(b"%PDF-"):
        raise SignatureError("Source is not recognized as PDF bytes")
    document = None
    try:
        document = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        if document.needs_pass:
            raise SignatureError("Encrypted source PDF cannot be indexed")
        if len(document) != expected_pages:
            raise SignatureError("Source PDF page count differs")

        def pages():
            for page in document:
                # Native text only, not OCR. The raster/hidden-text discrepancy
                # must be investigated independently by the human evaluator.
                yield page.get_text("text", sort=True)

        return signature_from_pages(pages(), sha256=sha256, expected_pages=expected_pages)
    except SignatureError:
        raise
    except (RuntimeError, ValueError, TypeError, MemoryError) as exc:
        raise SignatureError("Could not extract bounded native PDF text") from exc
    finally:
        if document is not None:
            document.close()


def validate_signature(value: object, *, sha256: str, page_count: int) -> dict:
    expected = {
        "kind",
        "sha256",
        "page_count",
        "pages_with_text",
        "distinct_shingles",
        "indexed_words",
        "text_characters",
        "limited",
        "usable",
        "coordinates",
        "issuer_authenticated",
        "semantic_equivalence_verified",
    }
    require(
        type(value) is dict and value.keys() == expected, "Invalid source fingerprint signal schema"
    )
    require(
        value["kind"] == SIGNATURE_KIND and value["sha256"] == sha256,
        "Source text signature does not match PDF fingerprint",
    )
    require(
        type(value["page_count"]) is int and value["page_count"] == page_count,
        "Source text signature page count differs",
    )
    pages = value["pages_with_text"]
    require(
        type(pages) is list
        and pages == sorted(set(pages))
        and all(type(page) is int and 1 <= page <= page_count for page in pages),
        "Invalid text coverage pages in source signature",
    )
    for field, maximum in (
        ("distinct_shingles", MAX_SHINGLES),
        ("indexed_words", MAX_SHINGLES * SHINGLE_WIDTH),
        ("text_characters", MAX_SOURCE_CHARS),
    ):
        require(
            type(value[field]) is int and 0 <= value[field] <= maximum,
            "Invalid source text signature counter",
        )
    require(
        type(value["limited"]) is bool and type(value["usable"]) is bool,
        "Invalid text signature coverage flags",
    )
    require(
        value["issuer_authenticated"] is False and value["semantic_equivalence_verified"] is False,
        "Text signature must not claim issuer authentication",
    )
    coordinates = value["coordinates"]
    require(
        type(coordinates) is list
        and len(coordinates) == SIGNATURE_COORDINATES
        and all(type(token) is str and HEX16.fullmatch(token) is not None for token in coordinates),
        "Invalid minhash source coordinates",
    )
    require(
        not value["usable"]
        or (
            value["distinct_shingles"] >= MIN_USABLE_SHINGLES
            and not value["limited"]
            and bool(pages)
        ),
        "Unsupported usable text-signature claim",
    )
    return value


def estimated_similarity(first: dict, second: dict) -> float | None:
    """Estimate native-text Jaccard only when both signatures are usable."""
    if not first["usable"] or not second["usable"]:
        return None
    left, right = first["coordinates"], second["coordinates"]
    if len(left) != SIGNATURE_COORDINATES or len(right) != SIGNATURE_COORDINATES:
        raise SignatureError("Invalid signature coordinate lengths")
    return sum(a == b for a, b in zip(left, right, strict=True)) / SIGNATURE_COORDINATES


def _bands(signature: dict) -> tuple[tuple[str, ...], ...]:
    coordinates = signature["coordinates"]
    return tuple(
        tuple(coordinates[i : i + COORDINATES_PER_BAND])
        for i in range(0, SIGNATURE_COORDINATES, COORDINATES_PER_BAND)
    )


def near_duplicate_pairs(
    sources: Iterable[HasSignature],
    *,
    threshold: float = MIN_NEAR_DUPLICATE_SIMILARITY,
    limit: int = MAX_DUPLICATE_WARNINGS,
) -> tuple[NearDuplicate, ...]:
    """Band-index candidates; avoid an O(n²) full corpus comparison.

    False positives and false negatives are possible; an independent near-
    duplicate review is still required. Only *different declared families*
    are compared, because same-family revisions are expected to resemble one
    another and are already split-locked by the corpus registry.
    """
    if not 0 < threshold <= 1 or not math.isfinite(threshold):
        raise SignatureError("Invalid near-duplicate warning threshold")
    if type(limit) is not int or not 1 <= limit <= MAX_DUPLICATE_WARNINGS:
        raise SignatureError("Invalid near-duplicate warning limit")
    items = [
        item
        for item in sources
        if item.text_signature and item.text_signature.get("usable") is True
    ]
    if not items:
        return ()
    buckets: dict[tuple[int, tuple[str, ...]], list[int]] = defaultdict(list)
    candidates: set[tuple[int, int]] = set()
    for index, source in enumerate(items):
        for band_index, band in enumerate(_bands(source.text_signature)):
            key = (band_index, band)
            for earlier in buckets[key]:
                if (items[earlier].issuer_id, items[earlier].event_family) == (
                    source.issuer_id,
                    source.event_family,
                ):
                    continue
                candidates.add((earlier, index))
                if len(candidates) >= MAX_DUPLICATE_CANDIDATES:
                    raise SignatureError("Near-duplicate candidate budget reached")
            buckets[key].append(index)
    warnings: list[NearDuplicate] = []
    for old, new in sorted(candidates):
        a, b = items[old], items[new]
        estimate = estimated_similarity(a.text_signature, b.text_signature)
        if estimate is not None and estimate >= threshold:
            warnings.append(
                NearDuplicate(
                    first_source_id=a.source_id,
                    second_source_id=b.source_id,
                    estimated_jaccard=round(estimate, 4),
                    crossed_cohorts=a.cohort != b.cohort,
                )
            )
            if len(warnings) >= limit:
                break
    return tuple(warnings)
