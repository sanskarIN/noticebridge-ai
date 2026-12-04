"""Local report-series stability audit; no cloud access or source quotations.

Examples:
  python -m noticebridge.run_stability_cli --report first.json --report second.json \
    --output private-stability.json
  python -m noticebridge.run_stability_cli --report first.json --report second.json \
    --report third.json --baseline-reviews checked.json \
    --output private-stability.json --summary-json --require-stable

The source reports must be complete validated engine reports from the exact
same PDF bytes. An output file is never replaced and the tool does not open
source PDFs, authenticate issuing organizations, or approve any release.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .comparison_drift_cli import DriftCliError, _report_input, _review_input
from .review_wire import ReviewWireError, private_write, safe_json_path
from .run_stability import MAX_RUNS, MIN_RUNS, StabilityError, compare_series, stability_summary

MAX_OUTPUT_BYTES = 32 * 1024 * 1024


class StabilityCliError(ValueError):
    """A safe terminal error without private paths or PDF quotations."""


def series_from_paths(
    paths: list[Path],
    output: Path,
    *,
    baseline_review: Path | None = None,
) -> dict:
    if not MIN_RUNS <= len(paths) <= MAX_RUNS:
        raise StabilityCliError("Provide between two and sixteen ordered comparison JSON files")
    try:
        safe_json_path(output)
    except ReviewWireError as exc:
        raise StabilityCliError("Select a new private JSON output path") from exc
    reports = []
    for index, path in enumerate(paths, start=1):
        try:
            reports.append(_report_input(path, f"Comparison run {index}"))
        except DriftCliError as exc:
            raise StabilityCliError(f"Comparison run {index} is not a valid saved report") from exc
    try:
        reviewed = _review_input(baseline_review) if baseline_review else None
        result = compare_series(reports, first_reviewed=reviewed)
    except (DriftCliError, StabilityError, ValueError, TypeError) as exc:
        raise StabilityCliError("Cannot reconcile the report series safely") from exc
    try:
        private_write(output, result, limit=MAX_OUTPUT_BYTES)
    except ReviewWireError as exc:
        raise StabilityCliError("Cannot write the private no-overwrite audit") from exc
    return stability_summary(result)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--report",
        action="append",
        type=Path,
        required=True,
        help="A saved engine comparison report; repeat in chronological order",
    )
    parser.add_argument(
        "--baseline-reviews",
        type=Path,
        help="Optional JSON selection of reviewed finding IDs from first report",
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="New private JSON output; never overwritten"
    )
    parser.add_argument(
        "--summary-json", action="store_true", help="Print only quote-free summary fields"
    )
    parser.add_argument(
        "--require-stable",
        action="store_true",
        help="Return exit code 2 if findings or review gates are unstable",
    )
    args = parser.parse_args(argv)
    try:
        summary = series_from_paths(args.report, args.output, baseline_review=args.baseline_reviews)
    except StabilityCliError as exc:
        print(f"Stability assessment failed: {exc}", file=sys.stderr)
        return 1
    if args.summary_json:
        print(json.dumps(summary, ensure_ascii=True, sort_keys=True))
    else:
        print(
            f"Saved private stability assessment: {summary['run_count']} runs; "
            f"{summary['unstable_evidence_count']} unstable evidence identities; "
            f"{summary['latest_review_tasks_pending']} pending review tasks."
        )
        print("No source document or issuer was authenticated by this report.")
    if args.require_stable and summary["human_review_required"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
