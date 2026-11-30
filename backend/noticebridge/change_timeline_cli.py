"""Local review timeline export derived only from an existing evidence JSON report.

All generated events are unverified prompts for source review. Nothing in this
CLI schedules a calendar event, verifies an issuer, sends notifications, or
establishes personal eligibility or an official application deadline.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from .change_timeline import (
    MAX_TIMELINE_RECORDS,
    TimelineError,
    review_in_date_window,
    sort_review_events,
    timeline_from_report,
)
from .review_wire import ReviewWireError, private_write, safe_json_path


class TimelineCliError(ValueError):
    """Quote-free operational error that can safely be shown in a terminal."""


def _read_report(path: Path) -> Any:
    from .verify_report import _load_report

    try:
        return _load_report(path)
    except (OSError, ValueError) as exc:
        raise TimelineCliError("Cannot load or validate saved comparison report") from exc


def _read_replay_sources(original_path: Path, revised_path: Path) -> tuple[bytes, bytes]:
    from .extract import MAX_UPLOAD_BYTES
    from .verify_report import _read_bounded

    try:
        return (
            _read_bounded(original_path, MAX_UPLOAD_BYTES, "original PDF"),
            _read_bounded(revised_path, MAX_UPLOAD_BYTES, "revised PDF"),
        )
    except (ValueError, OSError) as exc:
        raise TimelineCliError("Cannot load bounded local PDF source files") from exc


def _replay(report: Any, *, original_path: Path | None, revised_path: Path | None) -> bool:
    if (original_path is None) != (revised_path is None):
        raise TimelineCliError("Supply both PDF files for source replay or neither")
    if original_path is None:
        return False
    from .verify_report import verify_saved_report

    original, revised = _read_replay_sources(original_path, revised_path)
    try:
        verify_saved_report(report, original, revised)
    except (ValueError, RuntimeError) as exc:
        raise TimelineCliError(
            "Source PDF replay could not reproduce the saved comparison"
        ) from exc
    return True


def export_timeline(
    report_path: Path,
    output_path: Path,
    *,
    include_same_value: bool = False,
    max_events: int = MAX_TIMELINE_RECORDS,
    first: str | None = None,
    last: str | None = None,
    original_path: Path | None = None,
    revised_path: Path | None = None,
) -> dict[str, Any]:
    """Project a report into an atomic private JSON review queue, never overwrite."""
    if (first is None) != (last is None):
        raise TimelineCliError("Both first and last review-window dates are required")
    try:
        safe_json_path(output_path)
    except ReviewWireError as exc:
        raise TimelineCliError("Choose an unused private .json destination") from exc
    report = _read_report(report_path)
    replay_checked = _replay(report, original_path=original_path, revised_path=revised_path)
    try:
        timeline = timeline_from_report(
            report,
            include_same_value=include_same_value,
            max_events=max_events,
        )
        if first is not None and last is not None:
            selected = review_in_date_window(timeline, first=first, last=last)
            # A date filter operates only on the current review queue. The
            # summary records both the full and selected counts separately.
            timeline["events"] = selected
            timeline["filter"] = {"kind": "revised_date", "first": first, "last": last}
        else:
            timeline["filter"] = None
        timeline["events"] = sort_review_events(timeline)
    except TimelineError as exc:
        raise TimelineCliError("Report cannot produce a safe source-bound review timeline") from exc
    timeline["comparison_sha256"] = hashlib.sha256(report_path.read_bytes()).hexdigest()
    timeline["replay_checked"] = replay_checked
    timeline["selected_event_count"] = len(timeline["events"])
    # The summary counts the unfiltered source report by design. If a date
    # window was used, distinguish total source candidates from selected rows.
    try:
        private_write(output_path, timeline, limit=32 * 1024 * 1024)
    except ReviewWireError as exc:
        raise TimelineCliError("Could not atomically save private review timeline") from exc
    return {
        "kind": "noticebridge-local-timeline-summary",
        "total_source_events": timeline["summary"]["total_events"],
        "selected_events": timeline["selected_event_count"],
        "omitted_by_budget": timeline["excluded_due_to_budget"],
        "original_sha256": timeline["summary"]["source_fingerprints"]["original"],
        "revised_sha256": timeline["summary"]["source_fingerprints"]["revised"],
        "replay_checked": replay_checked,
        "all_events_require_manual_review": True,
        "authority_verified": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="Existing private comparison report")
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="New private .json review timeline (no overwrite)",
    )
    parser.add_argument("--original", type=Path, help="Original PDF for optional replay")
    parser.add_argument("--revised", type=Path, help="Revised PDF for optional replay")
    parser.add_argument(
        "--include-same-values",
        action="store_true",
        help="Also include syntactically identical original/revised fields",
    )
    parser.add_argument(
        "--max-events",
        type=int,
        default=MAX_TIMELINE_RECORDS,
        help="Bound the number of emitted review events",
    )
    parser.add_argument("--first-date", help="Optional inclusive ISO revised-date filter")
    parser.add_argument("--last-date", help="Optional inclusive ISO revised-date filter")
    parser.add_argument(
        "--summary-json",
        action="store_true",
        help="Write only aggregate counters and PDF hashes to stdout",
    )
    arguments = parser.parse_args(argv)
    try:
        summary = export_timeline(
            arguments.report,
            arguments.output,
            include_same_value=arguments.include_same_values,
            max_events=arguments.max_events,
            first=arguments.first_date,
            last=arguments.last_date,
            original_path=arguments.original,
            revised_path=arguments.revised,
        )
    except TimelineCliError as exc:
        print(f"Timeline failed: {exc}", file=sys.stderr)
        return 1
    if arguments.summary_json:
        print(json.dumps(summary, sort_keys=True, separators=(",", ":")))
    else:
        print(
            f"Saved {summary['selected_events']} unverified source-linked review events "
            f"from {summary['total_source_events']} extracted field candidates"
        )
        print("No official deadlines, issuing authority or eligibility were verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
