"""Source-bound, non-authoritative timeline of changes in an evidence report.

This is a *review queue*, not a calendar of official obligations. Dates, clocks
and amounts in a source PDF may be ambiguous, outdated, superseded, scanned,
misparsed or unrelated to a user's eligibility. The function only projects
existing parsed ValueChange records with their actual source identifiers and
refuses to resolve conflicting/ambiguous interpretations by guessing.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from .review_wire import ReviewWireError, canonical_digest, sha256_field

MAX_TIMELINE_FINDINGS = 12000
MAX_TIMELINE_RECORDS = 24000
MAX_REVIEW_NOTES = 24
SOURCE_ROLES = ("original", "revised")
STATUS_OPTIONS = frozenset(
    {
        "confirmed_change",
        "possible_change",
        "contradiction",
        "missing_information",
    }
)
METHOD_OPTIONS = frozenset(
    {
        "deterministic",
        "explicit_amendment",
        "semantic_proposal",
    }
)
CHANGE_OUTCOMES = frozenset({"changed", "same_value", "uncertain"})
VALUE_KINDS = frozenset(
    {
        "date",
        "time",
        "amount",
        "percentage",
        "age",
        "count",
        "qualification",
        "experience",
        "modality",
    }
)
REVIEW_CATEGORIES = frozenset(
    {
        "deadline", "exam_date", "correction_window", "fee", "vacancy",
        "time", "eligibility", "instruction", "general",
    }
)
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$", re.ASCII)
CLOCK = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$", re.ASCII)
AMOUNT = re.compile(r"^INR (?:0|[1-9]\d*)\.\d{2}$", re.ASCII)
SOURCE_HASH = re.compile(r"^[a-f0-9]{64}$", re.ASCII)


class TimelineError(ValueError):
    """A report cannot support an unambiguous, source-linked timeline record."""


@dataclass(frozen=True)
class TimelineValue:
    value_kind: str
    original_raw: str
    revised_raw: str
    original_canonical: str | None
    revised_canonical: str | None
    outcome: str
    syntactically_parsed: bool


@dataclass(frozen=True)
class TimelineSource:
    role: str
    filename: str
    page: int
    extraction: str
    quote_sha256: str
    source_sha256: str


@dataclass(frozen=True)
class TimelineEvent:
    event_id: str
    finding_id: str
    category: str
    finding_status: str
    match_method: str
    event_type: str
    value: TimelineValue
    original_source: TimelineSource | None
    revised_source: TimelineSource | None
    calendar_day_delta: int | None
    review_priority: str
    review_reasons: tuple[str, ...]
    human_review_required: bool = True
    authority_verified: bool = False

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["review_reasons"] = list(self.review_reasons)
        return value


@dataclass(frozen=True)
class TimelineSummary:
    source_fingerprints: dict[str, str]
    total_events: int
    changed_dates: int
    changed_fees: int
    changed_times: int
    uncertain_events: int
    matched_text_only: int
    events_requiring_review: int
    review_priorities: dict[str, int]
    authority_verified: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _str(value: Any, *, label: str, limit: int = 5000) -> str:
    if type(value) is not str or not 0 < len(value) <= limit:
        raise TimelineError(f"Invalid {label}")
    return value


def _valid_canonical(kind: str, value: Any) -> bool:
    if value is None:
        return True
    if type(value) is not str or len(value) > 80:
        return False
    if kind == "date":
        if ISO_DATE.fullmatch(value) is None:
            return False
        try:
            return date.fromisoformat(value).isoformat() == value
        except ValueError:
            return False
    if kind == "time":
        return CLOCK.fullmatch(value) is not None
    if kind == "amount":
        if AMOUNT.fullmatch(value) is None:
            return False
        try:
            value_decimal = Decimal(value.removeprefix("INR "))
            return value_decimal.is_finite() and value_decimal >= 0
        except InvalidOperation:
            return False
    if kind == "percentage":
        try:
            value_decimal = Decimal(value)
            return value_decimal.is_finite() and 0 <= value_decimal <= 100
        except InvalidOperation:
            return False
    if kind == "age":
        return (
            value.isascii()
            and value.isdigit()
            and str(int(value)) == value
            and int(value) <= 150
        )
    if kind == "count":
        return (
            value.isascii()
            and value.isdigit()
            and str(int(value)) == value
            and int(value) <= 100_000_000
        )
    if kind == "experience":
        return (
            value.isascii()
            and value.isdigit()
            and str(int(value)) == value
            and int(value) <= 1200
        )
    if kind == "qualification":
        return value in {
            "secondary", "senior_secondary", "diploma", "bachelor", "master", "doctorate",
            "btech", "be", "bsc", "ba", "bcom", "bca", "llb", "mbbs",
            "mtech", "me", "msc", "ma", "mcom", "mba", "mca", "llm",
        }
    if kind == "modality":
        return value in {"required", "permitted", "optional", "prohibited"}
    return False


def _source(source: Any, role: str, manifest: dict[str, Any]) -> TimelineSource | None:
    if source is None:
        return None
    summary = manifest[role]
    if getattr(source, "document_id", None) != role:
        raise TimelineError("Finding evidence is attached to the incorrect PDF role")
    page = getattr(source, "page", None)
    if type(page) is not int or not 1 <= page <= summary.page_count:
        raise TimelineError("Timeline source page falls outside its document")
    filename = _str(getattr(source, "filename", None), label="PDF source filename", limit=200)
    if filename != summary.filename:
        raise TimelineError("Timeline source filename differs from registered PDF")
    extraction = getattr(source, "extraction_method", None)
    if extraction not in ("ocr", "native"):
        raise TimelineError("Timeline source has unknown extraction method")
    quote = _str(getattr(source, "text", None), label="source quotation")
    return TimelineSource(
        role=role,
        filename=filename,
        page=page,
        extraction=extraction,
        quote_sha256=hashlib.sha256(quote.encode("utf-8")).hexdigest(),
        source_sha256=summary.sha256,
    )


def _value_change(change: Any) -> TimelineValue:
    kind = getattr(change, "kind", None)
    outcome = getattr(change, "outcome", None)
    if kind not in VALUE_KINDS or outcome not in CHANGE_OUTCOMES:
        raise TimelineError("Timeline field delta has an unsupported kind or outcome")
    original = getattr(change, "original", None)
    revised = getattr(change, "revised", None)
    if original is None or revised is None:
        raise TimelineError("Timeline field delta lacks an old or revised value")
    old_raw = _str(getattr(original, "raw", None), label="original value text", limit=200)
    new_raw = _str(getattr(revised, "raw", None), label="revised value text", limit=200)
    old_value = getattr(original, "canonical", None)
    new_value = getattr(revised, "canonical", None)
    if not _valid_canonical(kind, old_value) or not _valid_canonical(kind, new_value):
        raise TimelineError("Timeline canonical value is not syntactically valid")
    first_confidence = getattr(original, "confidence", None)
    last_confidence = getattr(revised, "confidence", None)
    if first_confidence not in ("parsed", "ambiguous", "invalid") or last_confidence not in (
        "parsed",
        "ambiguous",
        "invalid",
    ):
        raise TimelineError("Timeline value confidence is invalid")
    syntactic = bool(
        first_confidence == last_confidence == "parsed"
        and old_value is not None
        and new_value is not None
    )
    if outcome == "changed" and (not syntactic or old_value == new_value):
        raise TimelineError("A claimed changed value is not uniquely parsed")
    if outcome == "same_value" and (not syntactic or old_value != new_value):
        raise TimelineError("A same-value claim disagrees with its parsed values")
    return TimelineValue(
        value_kind=kind,
        original_raw=old_raw,
        revised_raw=new_raw,
        original_canonical=old_value,
        revised_canonical=new_value,
        outcome=outcome,
        syntactically_parsed=syntactic,
    )


def _reasons(
    *, finding: Any, value: TimelineValue, old: TimelineSource | None, new: TimelineSource | None
) -> tuple[str, ...]:
    result = ["The PDF order and text comparison do not authenticate issuing authority."]
    if old is None or new is None:
        result.append("At least one source PDF passage is absent from this finding.")
    if finding.status == "contradiction":
        result.append("Conflicting source statements cannot be resolved by their position.")
    if finding.status == "missing_information":
        result.append("An unmatched statement does not prove that a requirement was canceled.")
    if finding.status == "possible_change":
        result.append("The comparison engine did not confirm a unique contextual match.")
    if finding.match_method == "semantic_proposal":
        result.append("Local model pairing is an unverified suggestion, not a finding of fact.")
    if finding.match_method == "explicit_amendment":
        result.append("An explicit amendment statement still needs independent source review.")
    if value.outcome == "uncertain":
        result.append("The printed value pairing is not proven or is syntactically ambiguous.")
    if not value.syntactically_parsed:
        result.append("One or both printed values could not be uniquely canonicalized.")
    if old is not None and old.extraction == "ocr" or new is not None and new.extraction == "ocr":
        result.append("Machine OCR text must be visually compared with the original PDF.")
    if value.value_kind == "time":
        result.append("The extracted clock does not establish a source time zone or date.")
    if value.value_kind == "amount":
        result.append("An amount change may apply to only one fee class or payment stage.")
    if value.value_kind == "date":
        result.append(
            "A calendar date does not establish applicability, scope or an exact cutoff time."
        )
    if value.value_kind in {"percentage", "age", "qualification", "experience"}:
        result.append(
            "A changed eligibility value does not establish whether the criterion "
            "is applicable, stricter, easier or equivalent."
        )
    if value.value_kind == "count":
        result.append(
            "A vacancy count change does not establish the applicable post, "
            "category or reservation scope."
        )
    if value.value_kind == "modality":
        result.append(
            "A changed modal word does not establish legal force or whether the "
            "instruction applies to this user."
        )
    return tuple(result[:MAX_REVIEW_NOTES])


def _priority(
    finding: Any, value: TimelineValue, sources: tuple[TimelineSource | None, ...]
) -> str:
    if finding.status == "contradiction" or not value.syntactically_parsed:
        return "critical_review"
    if any(source is not None and source.extraction == "ocr" for source in sources):
        return "critical_review"
    if value.outcome == "uncertain" or finding.match_method != "deterministic":
        return "high_review"
    if finding.status != "confirmed_change":
        return "high_review"
    if value.value_kind in {
        "date",
        "percentage",
        "age",
        "count",
        "qualification",
        "experience",
        "modality",
    }:
        return "high_review"
    return "standard_review"


def _day_delta(value: TimelineValue) -> int | None:
    if value.value_kind != "date" or not value.syntactically_parsed:
        return None
    a = date.fromisoformat(value.original_canonical)
    b = date.fromisoformat(value.revised_canonical)
    return (b - a).days


def _manifest(report: Any) -> dict[str, Any]:
    docs = getattr(report, "documents", None)
    if (
        type(docs) is not list
        or len(docs) != 2
        or [getattr(d, "id", None) for d in docs]
        != [
            "original",
            "revised",
        ]
    ):
        raise TimelineError("A source-bound timeline requires exactly two ordered PDFs")
    for doc in docs:
        try:
            sha256_field(getattr(doc, "sha256", None), label="PDF source fingerprint")
        except ReviewWireError as exc:
            raise TimelineError("Source PDF fingerprints are not valid") from exc
        if type(getattr(doc, "page_count", None)) is not int or not 1 <= doc.page_count <= 80:
            raise TimelineError("A PDF source has an invalid page count")
        _str(getattr(doc, "filename", None), label="PDF display filename", limit=200)
    return {doc.id: doc for doc in docs}


def _validate_finding(finding: Any) -> None:
    if (
        getattr(finding, "status", None) not in STATUS_OPTIONS
        or getattr(finding, "match_method", None) not in METHOD_OPTIONS
    ):
        raise TimelineError("The timeline finding contains an unknown review status")
    if getattr(finding, "category", None) not in REVIEW_CATEGORIES:
        raise TimelineError("The timeline finding contains an unknown category")
    _str(getattr(finding, "id", None), label="finding ID", limit=80)
    if getattr(finding, "authority_verified", False) is not False:
        raise TimelineError("A source timeline must not assert publisher authentication")


def _event(
    finding: Any, value: TimelineValue, manifest: dict[str, Any], index: int
) -> TimelineEvent:
    old = _source(getattr(finding, "original", None), "original", manifest)
    new = _source(getattr(finding, "revised", None), "revised", manifest)
    sources = old, new
    reasons = _reasons(finding=finding, value=value, old=old, new=new)
    event_type = {
        "date": "date_delta_review",
        "amount": "fee_delta_review",
        "time": "time_delta_review",
        "percentage": "eligibility_percentage_review",
        "age": "eligibility_age_review",
        "count": "vacancy_count_review",
        "qualification": "eligibility_qualification_review",
        "experience": "eligibility_experience_review",
        "modality": "instruction_modality_review",
    }[value.value_kind]
    if value.outcome == "same_value":
        event_type = "same_syntactic_value_review"
    if value.outcome == "uncertain":
        event_type = "uncertain_field_review"
    event_identity = {
        "finding_id": finding.id,
        "value_index": index,
        "kind": value.value_kind,
        "old": value.original_canonical,
        "new": value.revised_canonical,
        "sources": [asdict(s) if s else None for s in sources],
    }
    return TimelineEvent(
        event_id="timeline-" + canonical_digest(event_identity)[:24],
        finding_id=finding.id,
        category=finding.category,
        finding_status=finding.status,
        match_method=finding.match_method,
        event_type=event_type,
        value=value,
        original_source=old,
        revised_source=new,
        calendar_day_delta=_day_delta(value),
        review_priority=_priority(finding, value, sources),
        review_reasons=reasons,
    )


def timeline_from_report(
    report: Any, *, include_same_value: bool = False, max_events: int = MAX_TIMELINE_RECORDS
) -> dict[str, Any]:
    """Generate only source-linked, explicitly unverified review candidates."""
    if (
        type(include_same_value) is not bool
        or type(max_events) is not int
        or not (1 <= max_events <= MAX_TIMELINE_RECORDS)
    ):
        raise TimelineError("Invalid timeline option or review event budget")
    manifest = _manifest(report)
    findings = getattr(report, "findings", None)
    if type(findings) is not list or len(findings) > MAX_TIMELINE_FINDINGS:
        raise TimelineError("A comparison report exceeds the timeline finding budget")
    events: list[TimelineEvent] = []
    excluded = 0
    text_only = 0
    ids: set[str] = set()
    for finding in findings:
        _validate_finding(finding)
        if finding.id in ids:
            raise TimelineError("Duplicate finding IDs make timeline source links ambiguous")
        ids.add(finding.id)
        changes = getattr(finding, "field_changes", None)
        if type(changes) is not list or len(changes) > 16:
            raise TimelineError("Finding field delta list is missing or unbounded")
        if not changes:
            text_only += 1
        for index, change in enumerate(changes):
            value = _value_change(change)
            if value.outcome == "same_value" and not include_same_value:
                continue
            if len(events) == max_events:
                excluded += 1
                continue
            events.append(_event(finding, value, manifest, index))
    counts = Counter(event.value.value_kind for event in events if event.value.outcome == "changed")
    priorities = Counter(event.review_priority for event in events)
    summary = TimelineSummary(
        source_fingerprints={role: manifest[role].sha256 for role in SOURCE_ROLES},
        total_events=len(events),
        changed_dates=counts["date"],
        changed_fees=counts["amount"],
        changed_times=counts["time"],
        uncertain_events=sum(e.value.outcome == "uncertain" for e in events),
        matched_text_only=text_only,
        events_requiring_review=len(events),
        review_priorities={
            key: priorities[key]
            for key in (
                "critical_review",
                "high_review",
                "standard_review",
            )
        },
    )
    return {
        "schema_version": 1,
        "kind": "noticebridge-non-authoritative-review-timeline",
        "summary": summary.to_dict(),
        "events": [event.to_dict() for event in events],
        "excluded_due_to_budget": excluded,
        "authority_verified": False,
        "is_official_calendar": False,
        "can_determine_user_eligibility": False,
        "limitations": [
            "Every event is a manual review candidate, not an official deadline or obligation.",
            "Do not infer issuer authority, applicability, "
            "time zone or legal effect from PDF text.",
            "Absent or ambiguous evidence must not be treated as a cancellation or extension.",
        ],
    }


def review_in_date_window(
    timeline: dict[str, Any], *, first: str, last: str
) -> list[dict[str, Any]]:
    """Filter source review records; it never turns them into scheduled obligations."""
    if not _valid_canonical("date", first) or not _valid_canonical("date", last):
        raise TimelineError("Review window boundaries must be unambiguous ISO dates")
    if date.fromisoformat(first) > date.fromisoformat(last):
        raise TimelineError("Review window start must precede its end")
    if type(timeline) is not dict or timeline.get("kind") != (
        "noticebridge-non-authoritative-review-timeline"
    ):
        raise TimelineError("Unsupported review timeline format")
    result = []
    for event in timeline.get("events", []):
        if event.get("value", {}).get("value_kind") != "date":
            continue
        revised = event["value"].get("revised_canonical")
        if _valid_canonical("date", revised) and revised is not None and first <= revised <= last:
            result.append(event)
    return result


def sort_review_events(timeline: dict[str, Any]) -> list[dict[str, Any]]:
    """Review uncertainty first, then lexical source IDs for deterministic ordering."""
    priority = {"critical_review": 0, "high_review": 1, "standard_review": 2}
    if type(timeline) is not dict or type(timeline.get("events")) is not list:
        raise TimelineError("Invalid timeline for review ordering")
    return sorted(
        timeline["events"],
        key=lambda event: (
            priority.get(event["review_priority"], 9),
            event["finding_id"],
            event["event_id"],
        ),
    )
