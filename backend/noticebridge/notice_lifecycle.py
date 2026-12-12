"""Evidence-first lifecycle event extraction for official notice text.

This module intentionally treats lifecycle events as *printed statements*, not as
issuer-authenticated facts.  It consumes already extracted, page-linked evidence
and emits deterministic records only when a bounded phrase family and a bounded
value parser agree.  Ambiguous dates, multiple competing values, OCR passages and
negated statements remain review-only.

The subsystem is deliberately independent from the primary comparison matcher so
that new event families can be evaluated without silently changing established
matching semantics.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Iterable, Literal, Sequence

from pydantic import BaseModel, Field

from .classification import normalize
from .extract import ExtractedDocument
from .facts import date_tokens, parse_clock, single_clock_token
from .models import Evidence, ParsedValue

LifecycleEventKind = Literal[
    "application_open",
    "application_close",
    "correction_open",
    "correction_close",
    "fee_payment_close",
    "admit_card_release",
    "exam",
    "answer_key_release",
    "answer_key_objection_close",
    "interview",
    "document_verification",
    "medical_exam",
    "result",
    "counselling",
    "joining",
    "training_start",
]

LifecycleStatus = Literal[
    "parsed",
    "ambiguous",
    "review_only",
    "negated",
]

LifecycleChangeKind = Literal[
    "added",
    "removed",
    "date_changed",
    "time_changed",
    "date_time_changed",
    "wording_changed",
    "same_value",
    "ambiguous",
]

RiskLevel = Literal["critical", "high", "medium", "low", "review"]

MAX_EVENTS_PER_DOCUMENT = 600
MAX_SUBJECT_LENGTH = 240
MAX_CONTEXT_LENGTH = 1200


@dataclass(frozen=True)
class EventPattern:
    kind: LifecycleEventKind
    phrases: tuple[str, ...]
    priority: int
    risk: RiskLevel
    date_required: bool = True
    time_allowed: bool = True


EVENT_PATTERNS: tuple[EventPattern, ...] = (
    EventPattern(
        "application_open",
        (
            "application opens",
            "applications open",
            "application start date",
            "online application starts",
            "online applications start",
            "registration opens",
            "registration starts",
            "commencement of application",
            "commencement of online application",
            "opening date for application",
            "opening date of application",
            "start date for application",
            "start date of registration",
        ),
        20,
        "medium",
    ),
    EventPattern(
        "application_close",
        (
            "application closes",
            "applications close",
            "application deadline",
            "last date to apply",
            "last date for application",
            "last date of application",
            "registration closes",
            "registration deadline",
            "closing date for application",
            "closing date of application",
            "final date for application",
            "last date for submission of application",
        ),
        5,
        "critical",
    ),
    EventPattern(
        "correction_open",
        (
            "correction window opens",
            "correction window starts",
            "correction period starts",
            "editing window opens",
            "edit window opens",
            "rectification window opens",
            "correction facility opens",
            "correction facility starts",
        ),
        15,
        "high",
    ),
    EventPattern(
        "correction_close",
        (
            "correction window closes",
            "correction window ends",
            "correction deadline",
            "last date for correction",
            "correction period ends",
            "editing window closes",
            "edit window closes",
            "rectification window closes",
            "correction facility closes",
        ),
        8,
        "high",
    ),
    EventPattern(
        "fee_payment_close",
        (
            "last date for fee payment",
            "fee payment deadline",
            "last date to pay fee",
            "payment deadline",
            "last date for payment",
            "fee submission deadline",
            "last date for payment of application fee",
        ),
        7,
        "critical",
    ),
    EventPattern(
        "admit_card_release",
        (
            "admit card release",
            "admit card available",
            "admit card download",
            "hall ticket release",
            "hall ticket available",
            "call letter release",
            "call letter available",
            "e-admit card",
            "admission certificate release",
        ),
        18,
        "medium",
    ),
    EventPattern(
        "exam",
        (
            "exam date",
            "examination date",
            "date of examination",
            "test date",
            "assessment date",
            "written examination",
            "computer based test",
            "computer-based test",
            "cbt date",
            "screening test date",
            "preliminary examination",
            "main examination",
        ),
        6,
        "critical",
    ),
    EventPattern(
        "answer_key_release",
        (
            "answer key release",
            "answer key available",
            "provisional answer key",
            "model answer key",
            "response sheet release",
            "response sheet available",
        ),
        24,
        "medium",
    ),
    EventPattern(
        "answer_key_objection_close",
        (
            "last date for answer key objection",
            "answer key objection deadline",
            "last date to challenge answer key",
            "objection window closes",
            "challenge window closes",
            "last date for objection",
        ),
        14,
        "high",
    ),
    EventPattern(
        "interview",
        (
            "interview date",
            "date of interview",
            "personal interview",
            "personality test",
            "viva voce",
            "viva-voce",
            "interview schedule",
        ),
        9,
        "high",
    ),
    EventPattern(
        "document_verification",
        (
            "document verification",
            "certificate verification",
            "verification of documents",
            "verification of certificates",
            "document scrutiny",
            "original document verification",
        ),
        10,
        "high",
    ),
    EventPattern(
        "medical_exam",
        (
            "medical examination",
            "medical exam date",
            "medical test date",
            "medical fitness test",
            "medical verification",
        ),
        16,
        "medium",
    ),
    EventPattern(
        "result",
        (
            "result date",
            "result declaration",
            "result announced",
            "result publication",
            "declaration of result",
            "final result",
            "merit list release",
            "selection list release",
        ),
        22,
        "medium",
    ),
    EventPattern(
        "counselling",
        (
            "counselling date",
            "counseling date",
            "counselling schedule",
            "counseling schedule",
            "seat allocation",
            "choice filling",
        ),
        17,
        "medium",
    ),
    EventPattern(
        "joining",
        (
            "joining date",
            "date of joining",
            "reporting for joining",
            "last date to join",
            "appointment joining",
        ),
        12,
        "high",
    ),
    EventPattern(
        "training_start",
        (
            "training starts",
            "training start date",
            "commencement of training",
            "training commences",
            "induction starts",
            "induction programme starts",
        ),
        28,
        "low",
    ),
)

_PATTERN_BY_KIND = {pattern.kind: pattern for pattern in EVENT_PATTERNS}

NEGATION = re.compile(
    r"\b(?:not\s+scheduled|not\s+announced|not\s+declared|not\s+released|"
    r"will\s+not\s+be\s+held|has\s+not\s+been\s+announced|to\s+be\s+announced)\b",
    re.IGNORECASE,
)

DATE_RANGE_HINT = re.compile(
    r"\b(?:between|from)\b.*\b(?:to|through|and)\b|\b(?:multiple|several)\s+dates\b",
    re.IGNORECASE,
)

SUBJECT_STOP = re.compile(
    r"\b(?:on|from|starting|starts|start|ending|ends|until|till|at|is|are|will|shall)\b",
    re.IGNORECASE,
)

SPACE = re.compile(r"\s+")


class LifecycleValue(BaseModel):
    raw: str
    canonical: str | None
    confidence: Literal["parsed", "ambiguous", "invalid"]


class LifecycleEvent(BaseModel):
    id: str
    kind: LifecycleEventKind
    risk: RiskLevel
    priority: int = Field(ge=0, le=100)
    subject: str
    evidence: Evidence
    date: LifecycleValue | None = None
    time: LifecycleValue | None = None
    status: LifecycleStatus
    review_reasons: list[str] = Field(default_factory=list)
    authority_verified: bool = False


class LifecycleChange(BaseModel):
    id: str
    kind: LifecycleEventKind
    risk: RiskLevel
    priority: int = Field(ge=0, le=100)
    change: LifecycleChangeKind
    original: LifecycleEvent | None = None
    revised: LifecycleEvent | None = None
    date_delta_days: int | None = None
    time_delta_minutes: int | None = None
    summary: str
    review_required: bool = True
    authority_verified: bool = False


class LifecycleReport(BaseModel):
    original_events: list[LifecycleEvent]
    revised_events: list[LifecycleEvent]
    changes: list[LifecycleChange]
    warnings: list[str]
    authority_verified: bool = False


def _contains_phrase(text: str, phrase: str) -> bool:
    """Match a phrase on normalized word boundaries without substring leakage."""
    value = normalize(text)
    token = normalize(phrase)
    start = 0
    while True:
        index = value.find(token, start)
        if index < 0:
            return False
        before = value[index - 1] if index else " "
        after_index = index + len(token)
        after = value[after_index] if after_index < len(value) else " "
        if not (before.isalnum() or before == "_") and not (after.isalnum() or after == "_"):
            return True
        start = index + 1


def _event_pattern(text: str) -> EventPattern | None:
    candidates: list[tuple[int, int, EventPattern]] = []
    for pattern in EVENT_PATTERNS:
        matched = [phrase for phrase in pattern.phrases if _contains_phrase(text, phrase)]
        if matched:
            # Specific phrase families such as "medical exam date" must outrank
            # their shorter generic substring family "exam date".  Priority is
            # used only after specificity, preserving operational risk ordering.
            longest = max(len(normalize(phrase)) for phrase in matched)
            candidates.append((-longest, pattern.priority, pattern))
    if not candidates:
        return None
    return min(candidates, key=lambda item: (item[0], item[1]))[2]


def _clean_subject(text: str, pattern: EventPattern) -> str:
    value = SPACE.sub(" ", text).strip()
    lower = normalize(value)
    phrase = next((p for p in pattern.phrases if _contains_phrase(value, p)), None)
    if phrase is None:
        return pattern.kind.replace("_", " ")
    index = lower.find(normalize(phrase))
    before = value[:index].strip(" :-–—|\t")
    after = value[index + len(phrase) :].strip(" :-–—|\t")
    candidates = []
    if before:
        candidates.append(before)
    if after:
        tail = SUBJECT_STOP.split(after, maxsplit=1)[0].strip(" :-–—|\t")
        if tail and not any(char.isdigit() for char in tail[:4]):
            candidates.append(tail)
    subject = " · ".join(candidates) or pattern.kind.replace("_", " ")
    subject = SPACE.sub(" ", subject)
    return subject[:MAX_SUBJECT_LENGTH]


def _single_value(values: Sequence[ParsedValue]) -> LifecycleValue | None:
    if not values:
        return None
    if len(values) != 1:
        return LifecycleValue(
            raw=" | ".join(value.raw for value in values[:4]),
            canonical=None,
            confidence="ambiguous",
        )
    value = values[0]
    return LifecycleValue(
        raw=value.raw,
        canonical=value.canonical,
        confidence=value.confidence,
    )


def _event_id(evidence: Evidence, kind: LifecycleEventKind, subject: str) -> str:
    digest = hashlib.sha256(
        f"{evidence.document_id}|{evidence.page}|{kind}|{subject}|{evidence.text}".encode("utf-8")
    ).hexdigest()[:20]
    return f"life-{digest}"


def _event_status(
    evidence: Evidence,
    date_value: LifecycleValue | None,
    time_value: LifecycleValue | None,
    text: str,
) -> tuple[LifecycleStatus, list[str]]:
    reasons: list[str] = []
    if NEGATION.search(text):
        reasons.append("The passage explicitly negates or defers the event statement.")
        return "negated", reasons
    if evidence.extraction_method == "ocr":
        reasons.append("OCR transcription must be checked against the source PDF page.")
    if DATE_RANGE_HINT.search(text):
        reasons.append("The passage may describe a range or multiple lifecycle dates.")
    for label, value in (("date", date_value), ("time", time_value)):
        if value is not None and value.confidence != "parsed":
            reasons.append(f"The {label} has no unique supported canonical interpretation.")
    if reasons:
        if any("no unique" in reason or "range" in reason for reason in reasons):
            return "ambiguous", reasons
        return "review_only", reasons
    if date_value is not None and date_value.confidence == "parsed":
        return "parsed", reasons
    if time_value is not None and time_value.confidence == "parsed":
        return "parsed", reasons
    reasons.append("No bounded date or time value was parsed from the lifecycle statement.")
    return "review_only", reasons


def extract_lifecycle_events(document: ExtractedDocument) -> list[LifecycleEvent]:
    """Extract page-linked lifecycle statements from one document.

    The function does not join unrelated lines or infer chronology.  Extraction is
    intentionally line-scoped because the PDF extractor already performs the
    repository's approved bounded continuation joins.
    """
    events: list[LifecycleEvent] = []
    for line in document.lines:
        pattern = _event_pattern(line.text)
        if pattern is None:
            continue
        dates = date_tokens(line.text)
        clock = single_clock_token(line.text) if pattern.time_allowed else None
        clocks = [parse_clock(clock)] if clock is not None else []
        date_value = _single_value(dates)
        time_value = _single_value(clocks)
        status, reasons = _event_status(
            line.evidence,
            date_value,
            time_value,
            line.text,
        )
        if pattern.date_required and date_value is None:
            reasons.append("The lifecycle family normally requires an explicit date.")
            if status == "parsed":
                status = "review_only"
        subject = _clean_subject(line.text, pattern)
        events.append(
            LifecycleEvent(
                id=_event_id(line.evidence, pattern.kind, subject),
                kind=pattern.kind,
                risk=pattern.risk,
                priority=pattern.priority,
                subject=subject,
                evidence=line.evidence,
                date=date_value,
                time=time_value,
                status=status,
                review_reasons=reasons,
            )
        )
        if len(events) >= MAX_EVENTS_PER_DOCUMENT:
            break
    return events


def _subject_key(event: LifecycleEvent) -> str:
    subject = normalize(event.subject)
    generic = event.kind.replace("_", " ")
    return "" if subject == generic else subject


def _date_delta(original: LifecycleEvent, revised: LifecycleEvent) -> int | None:
    if not original.date or not revised.date:
        return None
    if original.date.confidence != "parsed" or revised.date.confidence != "parsed":
        return None
    if original.date.canonical is None or revised.date.canonical is None:
        return None
    try:
        before = date.fromisoformat(original.date.canonical)
        after = date.fromisoformat(revised.date.canonical)
    except ValueError:
        return None
    return (after - before).days


def _clock_minutes(value: LifecycleValue | None) -> int | None:
    if value is None or value.confidence != "parsed" or value.canonical is None:
        return None
    match = re.fullmatch(r"(?P<hour>\d{2}):(?P<minute>\d{2})", value.canonical)
    if match is None:
        return None
    return int(match["hour"]) * 60 + int(match["minute"])


def _time_delta(original: LifecycleEvent, revised: LifecycleEvent) -> int | None:
    before = _clock_minutes(original.time)
    after = _clock_minutes(revised.time)
    if before is None or after is None:
        return None
    return after - before


def _pair_score(original: LifecycleEvent, revised: LifecycleEvent) -> tuple[int, int, int]:
    if original.kind != revised.kind:
        return (999, 999, 999)
    subject_a = _subject_key(original)
    subject_b = _subject_key(revised)
    subject_penalty = 0 if subject_a == subject_b else 1 if not subject_a or not subject_b else 3
    page_penalty = abs(original.evidence.page - revised.evidence.page)
    value_penalty = 0
    if original.date and revised.date:
        if original.date.canonical == revised.date.canonical:
            value_penalty -= 2
    return (subject_penalty, page_penalty, value_penalty)


def _pair_events(
    original: Sequence[LifecycleEvent],
    revised: Sequence[LifecycleEvent],
) -> tuple[list[tuple[LifecycleEvent, LifecycleEvent]], list[LifecycleEvent], list[LifecycleEvent]]:
    remaining = list(revised)
    pairs: list[tuple[LifecycleEvent, LifecycleEvent]] = []
    unmatched_original: list[LifecycleEvent] = []
    for first in original:
        candidates = [item for item in remaining if item.kind == first.kind]
        if not candidates:
            unmatched_original.append(first)
            continue
        ranked = sorted(candidates, key=lambda item: _pair_score(first, item))
        best = ranked[0]
        best_score = _pair_score(first, best)
        # A strongly conflicting non-generic subject must not be arbitrarily aligned.
        if best_score[0] >= 3:
            unmatched_original.append(first)
            continue
        pairs.append((first, best))
        remaining.remove(best)
    return pairs, unmatched_original, remaining


def _change_id(
    kind: LifecycleEventKind,
    original: LifecycleEvent | None,
    revised: LifecycleEvent | None,
) -> str:
    digest = hashlib.sha256(
        f"{kind}|{original.id if original else '-'}|{revised.id if revised else '-'}".encode(
            "utf-8"
        )
    ).hexdigest()[:20]
    return f"life-change-{digest}"


def _summary_for(
    kind: LifecycleEventKind,
    change: LifecycleChangeKind,
    original: LifecycleEvent | None,
    revised: LifecycleEvent | None,
    date_delta: int | None,
    time_delta: int | None,
) -> str:
    label = kind.replace("_", " ")
    if change == "added":
        return (
            f"A {label} statement appears only in the revised notice; "
            "verify applicability with the issuer."
        )
    if change == "removed":
        return (
            f"A {label} statement appears only in the original notice; do not infer cancellation."
        )
    if change == "ambiguous":
        return f"The matched {label} wording contains ambiguous or review-only values."
    if change == "same_value":
        return f"The matched {label} wording preserves the same supported structured value."
    if change == "date_changed" and date_delta is not None:
        direction = "later" if date_delta > 0 else "earlier"
        return f"The printed {label} date moved {abs(date_delta)} day(s) {direction}."
    if change == "time_changed" and time_delta is not None:
        direction = "later" if time_delta > 0 else "earlier"
        return (
            f"The printed {label} time moved {abs(time_delta)} minute(s) {direction} "
            "on the same parsed date."
        )
    if change == "date_time_changed":
        return f"Both the printed date and time changed for the matched {label} statement."
    return f"The matched {label} wording changed; inspect both quoted source passages."


def _classify_pair(
    original: LifecycleEvent,
    revised: LifecycleEvent,
) -> tuple[LifecycleChangeKind, int | None, int | None]:
    if original.status != "parsed" or revised.status != "parsed":
        return "ambiguous", None, None
    date_delta = _date_delta(original, revised)
    time_delta = _time_delta(original, revised)
    original_date = original.date.canonical if original.date else None
    revised_date = revised.date.canonical if revised.date else None
    original_time = original.time.canonical if original.time else None
    revised_time = revised.time.canonical if revised.time else None
    date_changed = original_date != revised_date
    time_changed = original_time != revised_time
    if date_changed and time_changed:
        return "date_time_changed", date_delta, time_delta
    if date_changed:
        return "date_changed", date_delta, time_delta
    if time_changed:
        return "time_changed", date_delta, time_delta
    if normalize(original.evidence.text) != normalize(revised.evidence.text):
        if original_date == revised_date and original_time == revised_time:
            return "same_value", date_delta, time_delta
        return "wording_changed", date_delta, time_delta
    return "same_value", date_delta, time_delta


def compare_lifecycle_events(
    original_events: Sequence[LifecycleEvent],
    revised_events: Sequence[LifecycleEvent],
) -> list[LifecycleChange]:
    pairs, removed, added = _pair_events(original_events, revised_events)
    changes: list[LifecycleChange] = []
    for first, second in pairs:
        change, date_delta, time_delta = _classify_pair(first, second)
        pattern = _PATTERN_BY_KIND[first.kind]
        changes.append(
            LifecycleChange(
                id=_change_id(first.kind, first, second),
                kind=first.kind,
                risk=pattern.risk,
                priority=pattern.priority,
                change=change,
                original=first,
                revised=second,
                date_delta_days=date_delta,
                time_delta_minutes=time_delta,
                summary=_summary_for(
                    first.kind,
                    change,
                    first,
                    second,
                    date_delta,
                    time_delta,
                ),
                review_required=change != "same_value",
            )
        )
    for event in removed:
        pattern = _PATTERN_BY_KIND[event.kind]
        changes.append(
            LifecycleChange(
                id=_change_id(event.kind, event, None),
                kind=event.kind,
                risk=pattern.risk,
                priority=pattern.priority,
                change="removed",
                original=event,
                summary=_summary_for(event.kind, "removed", event, None, None, None),
            )
        )
    for event in added:
        pattern = _PATTERN_BY_KIND[event.kind]
        changes.append(
            LifecycleChange(
                id=_change_id(event.kind, None, event),
                kind=event.kind,
                risk=pattern.risk,
                priority=pattern.priority,
                change="added",
                revised=event,
                summary=_summary_for(event.kind, "added", None, event, None, None),
            )
        )
    return sorted(changes, key=lambda item: (item.priority, item.kind, item.id))


def build_lifecycle_report(
    original: ExtractedDocument,
    revised: ExtractedDocument,
) -> LifecycleReport:
    first = extract_lifecycle_events(original)
    second = extract_lifecycle_events(revised)
    warnings = list(dict.fromkeys([*original.warnings, *revised.warnings]))
    if len(first) >= MAX_EVENTS_PER_DOCUMENT or len(second) >= MAX_EVENTS_PER_DOCUMENT:
        warnings.append("Lifecycle extraction reached the per-document event safety limit.")
    return LifecycleReport(
        original_events=first,
        revised_events=second,
        changes=compare_lifecycle_events(first, second),
        warnings=warnings,
    )


def lifecycle_counts(events: Iterable[LifecycleEvent]) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for event in events:
        counts[event.kind] += 1
    return dict(sorted(counts.items()))
