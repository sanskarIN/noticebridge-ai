"""Conservative exact-match recovery for PDF line-wrap differences.

The comparison engine ordinarily works at extracted-line granularity. PDF layout
engines may wrap the same sentence differently between otherwise equivalent
documents, producing false unmatched findings. This module consumes only exact
native-text equivalence where one source line equals two adjacent lines on the
other PDF page after whitespace normalization (or a printed line-end hyphen is
removed). It never declares changed wording equivalent.
"""

from collections import defaultdict

from .classification import normalize
from .extract import ExtractedDocument
from .models import ExtractedLine

HYPHENS = ("-", "‐", "‑")


def _adjacent(first: ExtractedLine, second: ExtractedLine) -> bool:
    a, b = first.evidence, second.evidence
    if (
        a.document_id != b.document_id
        or a.page != b.page
        or a.extraction_method != "native"
        or b.extraction_method != "native"
        or first.review_only
        or second.review_only
    ):
        return False
    ax0, ay0, ax1, ay1 = a.bbox
    bx0, by0, bx1, by1 = b.bbox
    if by0 < ay0:
        return False
    height = max(1.0, ay1 - ay0, by1 - by0)
    vertical_gap = by0 - ay1
    # Same paragraph lines normally overlap slightly or have a modest leading
    # gap. A large gap is more likely a separate paragraph or list item.
    if vertical_gap < -0.45 * height or vertical_gap > 1.6 * height:
        return False
    # Require broadly aligned starts. This still allows ordinary hanging
    # indentation without combining unrelated columns.
    horizontal_tolerance = max(24.0, min(a.page_width, b.page_width) * 0.06)
    if abs(ax0 - bx0) > horizontal_tolerance:
        return False
    # Reject side-by-side text that merely happens to have nearby y positions.
    return min(ax1, bx1) > max(ax0, bx0)


def _joined_variants(first: str, second: str) -> set[str]:
    left, right = first.strip(), second.strip()
    if not left or not right:
        return set()
    variants = {normalize(f"{left} {right}")}
    if left.endswith(HYPHENS) and right[0].isalpha():
        variants.add(normalize(left[:-1] + right))
    return variants


def _pair_index(
    document: ExtractedDocument,
    unmatched: set[int],
) -> dict[str, list[tuple[int, int]]]:
    result: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for first in sorted(unmatched):
        second = first + 1
        if second not in unmatched or second >= len(document.lines):
            continue
        a, b = document.lines[first], document.lines[second]
        if not _adjacent(a, b):
            continue
        for text in _joined_variants(a.text, b.text):
            result[text].append((first, second))
    return result


def consume_exact_reflow_matches(
    old: ExtractedDocument,
    new: ExtractedDocument,
    unmatched_old: set[int],
    unmatched_new: set[int],
) -> int:
    """Consume unique 1↔2 exact reflow matches and return the match count.

    Matching is intentionally limited to two adjacent native lines. Three-line
    reconstruction, fuzzy reflow and cross-page joining remain reviewable rather
    than being silently suppressed.
    """
    consumed = 0

    new_pairs = _pair_index(new, unmatched_new)
    old_singles: dict[str, list[int]] = defaultdict(list)
    for index in sorted(unmatched_old):
        line = old.lines[index]
        if line.evidence.extraction_method == "native" and not line.review_only:
            old_singles[normalize(line.text)].append(index)
    for text, old_indices in old_singles.items():
        pairs = new_pairs.get(text, [])
        if len(old_indices) != 1 or len(pairs) != 1:
            continue
        old_index = old_indices[0]
        first, second = pairs[0]
        if old_index in unmatched_old and first in unmatched_new and second in unmatched_new:
            unmatched_old.remove(old_index)
            unmatched_new.difference_update((first, second))
            consumed += 1

    old_pairs = _pair_index(old, unmatched_old)
    new_singles: dict[str, list[int]] = defaultdict(list)
    for index in sorted(unmatched_new):
        line = new.lines[index]
        if line.evidence.extraction_method == "native" and not line.review_only:
            new_singles[normalize(line.text)].append(index)
    for text, new_indices in new_singles.items():
        pairs = old_pairs.get(text, [])
        if len(new_indices) != 1 or len(pairs) != 1:
            continue
        new_index = new_indices[0]
        first, second = pairs[0]
        if new_index in unmatched_new and first in unmatched_old and second in unmatched_old:
            unmatched_new.remove(new_index)
            unmatched_old.difference_update((first, second))
            consumed += 1

    return consumed
