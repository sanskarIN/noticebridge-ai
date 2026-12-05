"""Deterministic, source-linked impact summaries for verified field deltas.

These summaries describe only syntactic changes already confirmed by the
comparison engine. They never infer issuer authority, eligibility semantics,
or whether a revised upload legally supersedes an earlier notice.
"""

from datetime import date
from decimal import Decimal, InvalidOperation

from .models import Finding, ImpactSummary, ValueChange


def _date_impact(finding: Finding, change: ValueChange) -> ImpactSummary | None:
    old = change.original.canonical
    new = change.revised.canonical
    if old is None or new is None:
        return None
    try:
        days = (date.fromisoformat(new) - date.fromisoformat(old)).days
    except ValueError:
        return None
    if days == 0:
        return None
    label = "Examination date" if finding.category == "exam_date" else "Deadline"
    direction = "later" if days > 0 else "earlier"
    count = abs(days)
    summary = f"{label} moved {count} day{'s' if count != 1 else ''} {direction}."
    return _summary(
        finding,
        change,
        direction=direction,
        magnitude=str(count),
        unit="days",
        summary=summary,
    )


def _amount_impact(finding: Finding, change: ValueChange) -> ImpactSummary | None:
    old = change.original.canonical
    new = change.revised.canonical
    if old is None or new is None or not old.startswith("INR ") or not new.startswith("INR "):
        return None
    try:
        difference = Decimal(new[4:]) - Decimal(old[4:])
    except InvalidOperation:
        return None
    if difference == 0:
        return None
    direction = "increased" if difference > 0 else "decreased"
    magnitude = f"{abs(difference):.2f}"
    return _summary(
        finding,
        change,
        direction=direction,
        magnitude=magnitude,
        unit="INR",
        summary=f"Fee {direction} by INR {magnitude}.",
    )


def _clock_minutes(value: str) -> int | None:
    try:
        hour_text, minute_text = value.split(":", 1)
        hour, minute = int(hour_text), int(minute_text)
    except (ValueError, TypeError):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour * 60 + minute


def _time_impact(finding: Finding, change: ValueChange) -> ImpactSummary | None:
    old = _clock_minutes(change.original.canonical or "")
    new = _clock_minutes(change.revised.canonical or "")
    if old is None or new is None or old == new:
        return None
    difference = new - old
    label = (
        "Deadline time"
        if finding.category == "deadline"
        else "Examination time"
        if finding.category == "exam_date"
        else "Scheduled time"
    )
    # A clock-only move across midnight needs a date to establish direction.
    if abs(difference) > 12 * 60:
        return _summary(
            finding,
            change,
            direction="changed",
            magnitude=None,
            unit=None,
            summary=f"{label} changed; day-boundary direction was not inferred.",
        )
    direction = "later" if difference > 0 else "earlier"
    minutes = abs(difference)
    return _summary(
        finding,
        change,
        direction=direction,
        magnitude=str(minutes),
        unit="minutes",
        summary=f"{label} moved {minutes} minute{'s' if minutes != 1 else ''} {direction}.",
    )


def _summary(
    finding: Finding,
    change: ValueChange,
    *,
    direction: str,
    magnitude: str | None,
    unit: str | None,
    summary: str,
) -> ImpactSummary:
    if finding.original is None or finding.revised is None:
        raise ValueError("Impact summaries require paired evidence")
    return ImpactSummary(
        finding_id=finding.id,
        category=finding.category,
        kind=change.kind,
        direction=direction,
        magnitude=magnitude,
        unit=unit,
        summary_en=summary,
        original_value=change.original.raw,
        revised_value=change.revised.raw,
        original_filename=finding.original.filename,
        original_page=finding.original.page,
        revised_filename=finding.revised.filename,
        revised_page=finding.revised.page,
    )


def build_impact_summaries(findings: list[Finding]) -> list[ImpactSummary]:
    """Quantify only source-matched, native, unambiguous field changes."""
    summaries: list[ImpactSummary] = []
    for finding in findings:
        if finding.status != "confirmed_change" or finding.original is None or finding.revised is None:
            continue
        for change in finding.field_changes:
            if change.outcome != "changed":
                continue
            impact = None
            if change.kind == "date" and finding.category in {"deadline", "exam_date"}:
                impact = _date_impact(finding, change)
            elif change.kind == "amount" and finding.category == "fee":
                impact = _amount_impact(finding, change)
            elif change.kind == "time" and finding.category in {"deadline", "exam_date", "time"}:
                impact = _time_impact(finding, change)
            if impact is not None:
                summaries.append(impact)
    return summaries
