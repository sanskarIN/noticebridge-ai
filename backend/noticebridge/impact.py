"""Deterministic, source-linked impact summaries for verified field deltas.

These summaries describe only syntactic changes already confirmed by the
comparison engine. They never infer issuer authority, eligibility semantics,
or whether a revised upload legally supersedes an earlier notice.
"""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .models import Finding, ImpactKind, ImpactSummary, ValueChange


def _summary(
    finding: Finding,
    *,
    kind: ImpactKind,
    direction: str,
    magnitude: str | None,
    unit: str | None,
    summary: str,
    original_value: str,
    revised_value: str,
) -> ImpactSummary:
    if finding.original is None or finding.revised is None:
        raise ValueError("Impact summaries require paired evidence")
    return ImpactSummary(
        finding_id=finding.id,
        category=finding.category,
        kind=kind,
        direction=direction,
        magnitude=magnitude,
        unit=unit,
        summary_en=summary,
        original_value=original_value,
        revised_value=revised_value,
        original_filename=finding.original.filename,
        original_page=finding.original.page,
        revised_filename=finding.revised.filename,
        revised_page=finding.revised.page,
    )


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
    label = (
        "Examination date"
        if finding.category == "exam_date"
        else "Correction-window date"
        if finding.category == "correction_window"
        else "Deadline"
    )
    direction = "later" if days > 0 else "earlier"
    count = abs(days)
    return _summary(
        finding,
        kind="date",
        direction=direction,
        magnitude=str(count),
        unit="days",
        summary=f"{label} moved {count} day{'s' if count != 1 else ''} {direction}.",
        original_value=change.original.raw,
        revised_value=change.revised.raw,
    )


def _datetime_impact(
    finding: Finding,
    calendar: ValueChange,
    clock: ValueChange,
) -> ImpactSummary | None:
    old_date, new_date = calendar.original.canonical, calendar.revised.canonical
    old_time, new_time = clock.original.canonical, clock.revised.canonical
    if None in (old_date, new_date, old_time, new_time):
        return None
    try:
        old = datetime.fromisoformat(f"{old_date}T{old_time}")
        new = datetime.fromisoformat(f"{new_date}T{new_time}")
    except ValueError:
        return None
    seconds = int((new - old).total_seconds())
    if seconds == 0 or seconds % 60:
        return None
    minutes = seconds // 60
    direction = "later" if minutes > 0 else "earlier"
    magnitude = abs(minutes)
    label = (
        "Examination timestamp"
        if finding.category == "exam_date"
        else "Correction-window timestamp"
        if finding.category == "correction_window"
        else "Deadline timestamp"
    )
    return _summary(
        finding,
        kind="datetime",
        direction=direction,
        magnitude=str(magnitude),
        unit="minutes",
        summary=f"{label} moved {magnitude} minute{'s' if magnitude != 1 else ''} {direction}.",
        original_value=f"{calendar.original.raw} at {clock.original.raw}",
        revised_value=f"{calendar.revised.raw} at {clock.revised.raw}",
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
        kind="amount",
        direction=direction,
        magnitude=magnitude,
        unit="INR",
        summary=f"Fee {direction} by INR {magnitude}.",
        original_value=change.original.raw,
        revised_value=change.revised.raw,
    )


def _decimal_change(
    finding: Finding,
    change: ValueChange,
    *,
    label: str,
    unit: str,
) -> ImpactSummary | None:
    try:
        old = Decimal(change.original.canonical or "")
        new = Decimal(change.revised.canonical or "")
    except InvalidOperation:
        return None
    difference = new - old
    if difference == 0:
        return None
    direction = "increased" if difference > 0 else "decreased"
    magnitude = format(abs(difference).normalize(), "f")
    unit_label = "percentage point" if unit == "percentage_points" else "year"
    plural = "" if magnitude == "1" else "s"
    return _summary(
        finding,
        kind=change.kind,
        direction=direction,
        magnitude=magnitude,
        unit=unit,
        summary=(
            f"{label} {direction} by {magnitude} {unit_label}{plural}; "
            "verify how the criterion applies."
        ),
        original_value=change.original.raw,
        revised_value=change.revised.raw,
    )


def _qualification_impact(finding: Finding, change: ValueChange) -> ImpactSummary | None:
    old = change.original.canonical
    new = change.revised.canonical
    if old is None or new is None or old == new:
        return None
    return _summary(
        finding,
        kind="qualification",
        direction="changed",
        magnitude=None,
        unit=None,
        summary=(
            "Educational qualification changed; verify the exact qualification, "
            "specialization and equivalency requirements in both source notices."
        ),
        original_value=change.original.raw,
        revised_value=change.revised.raw,
    )


def _experience_impact(finding: Finding, change: ValueChange) -> ImpactSummary | None:
    try:
        old = int(change.original.canonical or "")
        new = int(change.revised.canonical or "")
    except ValueError:
        return None
    difference = new - old
    if difference == 0:
        return None
    direction = "increased" if difference > 0 else "decreased"
    magnitude = str(abs(difference))
    noun = "month" if magnitude == "1" else "months"
    return _summary(
        finding,
        kind="experience",
        direction=direction,
        magnitude=magnitude,
        unit="months",
        summary=(
            f"Required experience {direction} by {magnitude} {noun}; "
            "verify the role, field and equivalency conditions in the source notice."
        ),
        original_value=change.original.raw,
        revised_value=change.revised.raw,
    )


def _count_impact(finding: Finding, change: ValueChange) -> ImpactSummary | None:
    try:
        old = int(change.original.canonical or "")
        new = int(change.revised.canonical or "")
    except ValueError:
        return None
    difference = new - old
    if difference == 0:
        return None
    direction = "increased" if difference > 0 else "decreased"
    magnitude = str(abs(difference))
    noun = "position" if magnitude == "1" else "positions"
    return _summary(
        finding,
        kind="count",
        direction=direction,
        magnitude=magnitude,
        unit="positions",
        summary=(
            f"Vacancy count {direction} by {magnitude} {noun}; "
            "verify the applicable post and category in the source notice."
        ),
        original_value=change.original.raw,
        revised_value=change.revised.raw,
    )


def _modality_impact(finding: Finding, change: ValueChange) -> ImpactSummary | None:
    old = change.original.canonical
    new = change.revised.canonical
    if old is None or new is None or old == new:
        return None
    return _summary(
        finding,
        kind="modality",
        direction="changed",
        magnitude=None,
        unit=None,
        summary=(
            f"Instruction modality changed from {old} to {new}; "
            "verify the instruction before acting."
        ),
        original_value=change.original.raw,
        revised_value=change.revised.raw,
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
        else "Correction-window time"
        if finding.category == "correction_window"
        else "Scheduled time"
    )
    # A clock-only move across midnight needs a calendar date to establish
    # direction. Combined date+time changes are handled by _datetime_impact.
    if abs(difference) > 12 * 60:
        return _summary(
            finding,
            kind="time",
            direction="changed",
            magnitude=None,
            unit=None,
            summary=f"{label} changed; day-boundary direction was not inferred.",
            original_value=change.original.raw,
            revised_value=change.revised.raw,
        )
    direction = "later" if difference > 0 else "earlier"
    minutes = abs(difference)
    return _summary(
        finding,
        kind="time",
        direction=direction,
        magnitude=str(minutes),
        unit="minutes",
        summary=f"{label} moved {minutes} minute{'s' if minutes != 1 else ''} {direction}.",
        original_value=change.original.raw,
        revised_value=change.revised.raw,
    )


def build_impact_summaries(findings: list[Finding]) -> list[ImpactSummary]:
    """Quantify only source-matched, native, unambiguous field changes."""
    summaries: list[ImpactSummary] = []
    for finding in findings:
        if (
            finding.status != "confirmed_change"
            or finding.original is None
            or finding.revised is None
        ):
            continue
        changed = [change for change in finding.field_changes if change.outcome == "changed"]
        consumed: set[int] = set()

        if finding.category in {"deadline", "exam_date", "correction_window"}:
            calendar = next((change for change in changed if change.kind == "date"), None)
            clock = next((change for change in changed if change.kind == "time"), None)
            if calendar is not None and clock is not None:
                combined = _datetime_impact(finding, calendar, clock)
                if combined is not None:
                    summaries.append(combined)
                    consumed.update({id(calendar), id(clock)})

        for change in changed:
            if id(change) in consumed:
                continue
            impact = None
            if change.kind == "date" and finding.category in {
                "deadline",
                "exam_date",
                "correction_window",
            }:
                impact = _date_impact(finding, change)
            elif change.kind == "amount" and finding.category == "fee":
                impact = _amount_impact(finding, change)
            elif change.kind == "percentage" and finding.category == "eligibility":
                impact = _decimal_change(
                    finding,
                    change,
                    label="Eligibility percentage",
                    unit="percentage_points",
                )
            elif change.kind == "age" and finding.category == "eligibility":
                impact = _decimal_change(
                    finding,
                    change,
                    label="Eligibility age value",
                    unit="years",
                )
            elif change.kind == "qualification" and finding.category == "eligibility":
                impact = _qualification_impact(finding, change)
            elif change.kind == "experience" and finding.category == "eligibility":
                impact = _experience_impact(finding, change)
            elif change.kind == "count" and finding.category == "vacancy":
                impact = _count_impact(finding, change)
            elif change.kind == "modality" and finding.category == "instruction":
                impact = _modality_impact(finding, change)
            elif change.kind == "time" and finding.category in {
                "deadline",
                "exam_date",
                "correction_window",
                "time",
            }:
                impact = _time_impact(finding, change)
            if impact is not None:
                summaries.append(impact)
    return summaries
