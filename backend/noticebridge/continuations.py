"""Conservatively join split native labels with one adjacent structured value."""

import re

from .classification import category_for
from .facts import (
    AMOUNT_TOKEN,
    CLOCK_ZONE,
    DATE_TOKEN,
    PERCENT_TOKEN,
    QUALIFICATION_TOKEN,
    amount_tokens,
    parse_clock,
    parse_date,
    percentage_tokens,
    qualification_tokens,
    single_clock_token,
)
from .models import Evidence, ExtractedLine

MAX_CONTINUATION_LINES = 512
JOINABLE_CATEGORIES = frozenset(
    {"deadline", "exam_date", "correction_window", "eligibility", "fee", "time"}
)
BARE_AGE = re.compile(r"(?P<age>\d{1,3})\s*(?:years?|yrs?)", re.IGNORECASE)
BARE_EXPERIENCE = re.compile(
    r"(?P<amount>\d{1,3})\s*(?P<unit>years?|yrs?|months?|mos?)", re.IGNORECASE
)


def _bare_age(text: str) -> bool:
    match = BARE_AGE.fullmatch(text.strip())
    return match is not None and int(match["age"]) <= 150


def _bare_experience(text: str) -> bool:
    match = BARE_EXPERIENCE.fullmatch(text.strip())
    if match is None:
        return False
    amount = int(match["amount"])
    months = amount * 12 if match["unit"].casefold().startswith(("year", "yr")) else amount
    return months <= 1200


def _bare_value(text: str, category: str, *, label_text: str) -> bool:
    value = text.strip()
    if category in {"deadline", "exam_date", "correction_window"}:
        return DATE_TOKEN.fullmatch(value) is not None and parse_date(value).canonical is not None
    if category == "fee":
        parsed = amount_tokens(value)
        return (
            AMOUNT_TOKEN.fullmatch(value) is not None
            and len(parsed) == 1
            and parsed[0].canonical is not None
        )
    if category == "eligibility":
        percentages = percentage_tokens(value)
        percentage = (
            PERCENT_TOKEN.fullmatch(value) is not None
            and len(percentages) == 1
            and percentages[0].canonical is not None
        )
        age = re.search(r"\bage\b", label_text, re.IGNORECASE) is not None and _bare_age(
            value
        )
        qualifications = qualification_tokens(value)
        qualification = (
            re.search(r"\b(?:qualification|degree)\b", label_text, re.IGNORECASE) is not None
            and QUALIFICATION_TOKEN.fullmatch(value) is not None
            and len(qualifications) == 1
            and qualifications[0].canonical is not None
        )
        experience = (
            re.search(r"\bexperience\b", label_text, re.IGNORECASE) is not None
            and _bare_experience(value)
        )
        return percentage or age or qualification or experience
    if category == "time":
        clock = single_clock_token(value)
        return bool(
            clock is not None
            and not value[: clock.start()].strip()
            and CLOCK_ZONE.fullmatch(value[clock.end() :]) is not None
            and parse_clock(clock).canonical is not None
        )
    return False


def _close_aligned(label: Evidence, value: Evidence) -> bool:
    if (
        label.document_id != value.document_id
        or label.filename != value.filename
        or label.page != value.page
        or label.extraction_method != value.extraction_method
        or label.page_rotation != value.page_rotation
    ):
        return False
    lx0, ly0, lx1, ly1 = label.bbox
    vx0, vy0, vx1, vy1 = value.bbox
    label_height = max(1.0, ly1 - ly0)
    value_height = max(1.0, vy1 - vy0)
    gap = vy0 - ly1
    max_gap = max(8.0, 0.75 * max(label_height, value_height))
    max_indent = max(16.0, 1.5 * max(label_height, value_height))
    return (
        -1.0 <= gap <= max_gap
        and abs(vx0 - lx0) <= max_indent
        and vx1 > vx0
        and lx1 > lx0
    )


def _joined(label: ExtractedLine, value: ExtractedLine) -> ExtractedLine:
    a, b = label.evidence, value.evidence
    evidence = Evidence(
        document_id=a.document_id,
        filename=a.filename,
        page=a.page,
        text=f"{label.text.rstrip()} {value.text.strip()}",
        bbox=(
            min(a.bbox[0], b.bbox[0]),
            min(a.bbox[1], b.bbox[1]),
            max(a.bbox[2], b.bbox[2]),
            max(a.bbox[3], b.bbox[3]),
        ),
        extraction_method=a.extraction_method,
        page_width=a.page_width,
        page_height=a.page_height,
        page_rotation=a.page_rotation,
    )
    return ExtractedLine(text=evidence.text, evidence=evidence)


def join_label_value_continuations(
    lines: list[ExtractedLine],
    *,
    max_quote_length: int,
) -> list[ExtractedLine]:
    """Join only an immediately adjacent native label and one complete bare value."""

    if not 2 <= len(lines) <= MAX_CONTINUATION_LINES:
        return lines
    output: list[ExtractedLine] = []
    index = 0
    while index < len(lines):
        label = lines[index]
        if index + 1 >= len(lines):
            output.append(label)
            break
        value = lines[index + 1]
        category = category_for(label.text)
        combined_length = len(label.text.rstrip()) + 1 + len(value.text.strip())
        if (
            label.evidence.extraction_method == "native"
            and value.evidence.extraction_method == "native"
            and not label.review_only
            and not value.review_only
            and label.text.rstrip().endswith(":")
            and category in JOINABLE_CATEGORIES
            and category_for(value.text) == "general"
            and _bare_value(value.text, category, label_text=label.text)
            and _close_aligned(label.evidence, value.evidence)
            and combined_length <= max_quote_length
        ):
            output.append(_joined(label, value))
            index += 2
            continue
        output.append(label)
        index += 1
    return output
