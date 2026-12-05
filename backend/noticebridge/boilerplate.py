"""Conservative suppression of unchanged repeated PDF page chrome.

A notice may repeat the same organization header or footer on every page.
When pagination changes, one document can have extra copies that would
otherwise appear as unmatched findings. This module consumes only text that:
- is identical in both documents,
- repeats on multiple pages in both,
- appears near the same page margin,
- is native text, unrotated, generic, and contains no recognized fact value.

Changed headers, category-bearing statements, OCR text and body text remain
visible to the ordinary comparison pipeline.
"""

from collections import defaultdict

from .classification import category_for, normalize
from .extract import ExtractedDocument
from .facts import (
    AGE_TOKEN,
    AMOUNT_TOKEN,
    CLOCK_TOKEN,
    DATE_TOKEN,
    MODALITY_TOKEN,
    PERCENT_TOKEN,
)
from .models import ExtractedLine

TOP_MARGIN_RATIO = 0.14
BOTTOM_MARGIN_RATIO = 0.86
MIN_PAGES_EACH = 2
MIN_PAGES_ONE_SIDE = 3
MAX_BOILERPLATE_LENGTH = 240


def _margin(line: ExtractedLine) -> str | None:
    evidence = line.evidence
    if (
        evidence.extraction_method != "native"
        or evidence.page_rotation != 0
        or line.review_only
        or not line.text.strip()
        or len(line.text) > MAX_BOILERPLATE_LENGTH
        or category_for(line.text) != "general"
        or DATE_TOKEN.search(line.text)
        or AMOUNT_TOKEN.search(line.text)
        or CLOCK_TOKEN.search(line.text)
        or PERCENT_TOKEN.search(line.text)
        or AGE_TOKEN.search(line.text)
        or MODALITY_TOKEN.search(line.text)
    ):
        return None
    _, y0, _, y1 = evidence.bbox
    if y0 <= evidence.page_height * TOP_MARGIN_RATIO:
        return "top"
    if y1 >= evidence.page_height * BOTTOM_MARGIN_RATIO:
        return "bottom"
    return None


def _repeated(document: ExtractedDocument) -> dict[tuple[str, str], list[int]]:
    groups: dict[tuple[str, str], list[int]] = defaultdict(list)
    for index, line in enumerate(document.lines):
        margin = _margin(line)
        if margin is not None:
            groups[(margin, normalize(line.text))].append(index)
    return {
        key: indices
        for key, indices in groups.items()
        if len({document.lines[index].evidence.page for index in indices}) >= MIN_PAGES_EACH
    }


def consume_repeated_margin_boilerplate(
    old: ExtractedDocument,
    new: ExtractedDocument,
    unmatched_old: set[int],
    unmatched_new: set[int],
) -> int:
    """Consume only surplus unchanged repeated margin text.

    Ordinary exact-text matching has already paired as many copies as possible.
    This pass removes only leftover copies of a repeated header/footer proven
    to exist on multiple pages in both PDFs.
    """
    old_groups = _repeated(old)
    new_groups = _repeated(new)
    consumed = 0

    for key in old_groups.keys() & new_groups.keys():
        old_indices = old_groups[key]
        new_indices = new_groups[key]
        old_pages = {old.lines[index].evidence.page for index in old_indices}
        new_pages = {new.lines[index].evidence.page for index in new_indices}
        if max(len(old_pages), len(new_pages)) < MIN_PAGES_ONE_SIDE:
            continue
        for index in old_indices:
            if index in unmatched_old:
                unmatched_old.remove(index)
                consumed += 1
        for index in new_indices:
            if index in unmatched_new:
                unmatched_new.remove(index)
                consumed += 1
    return consumed
