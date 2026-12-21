"""Attach only nearby source text that explicitly qualifies an application deadline."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .facts import date_tokens

if TYPE_CHECKING:
    from .models import Evidence

_APPLICATION_DEADLINE = re.compile(
    r"\s*(?P<topic>application|registration)\s+deadline\s*:", re.IGNORECASE
)
_EXPLICIT_CONDITION = re.compile(
    r"\s*(?:the\s+)?(?P<label>application|registration|original|revised)\s+deadline\s+"
    r"(?:(?:applies|takes effect|is effective|is valid)\s+only\s+if\s+\S"
    r"|is\s+(?:conditional\s+on|subject\s+to)\s+\S)",
    re.IGNORECASE,
)


def is_deadline_condition(anchor: Evidence, candidate: Evidence) -> bool:
    """Require explicit topic, native text, and a nearby line in the same column."""
    label = _APPLICATION_DEADLINE.match(anchor.text)
    clause = _EXPLICIT_CONDITION.match(candidate.text)
    if label is None or clause is None or len(candidate.text) > 300:
        return False
    scope = clause["label"].casefold()
    if scope in {"original", "revised"}:
        if scope != anchor.document_id:
            return False
    elif scope != label["topic"].casefold():
        return False
    dates = date_tokens(anchor.text)
    if len(dates) != 1 or dates[0].canonical is None:
        return False
    return (
        candidate.document_id == anchor.document_id
        and candidate.filename == anchor.filename
        and candidate.page == anchor.page
        and anchor.extraction_method == candidate.extraction_method == "native"
        and anchor.page_rotation == candidate.page_rotation == 0
        and abs(candidate.bbox[0] - anchor.bbox[0]) <= 24
        and 0 <= candidate.bbox[1] - anchor.bbox[3] <= 28
    )
