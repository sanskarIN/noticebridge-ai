"""Offline PDF quotation location proposals requiring explicit human inspection.

Example:
  python -m noticebridge.quote_candidates_cli comparison.json original.pdf \\
    revised.pdf --nearby-pages 1 --output private-locations.json

No PDF bytes, source quotations or local filesystem paths are emitted to the
console. Output is created privately and atomically without replacement.
Matching text geometry is a *suggestion*, never an automatic evidence repair.
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path

from .evidence_integrity_cli import AuditCliError, _read_comparison
from .quote_candidates import MAX_CANDIDATES_PER_REFERENCE, MAX_DISTANCE_PAGES, MAX_REFERENCES
from .quote_candidates_process import (
    LocationWorkerError,
    LocationWorkerTimedOut,
    run_location_review,
)
from .review_wire import ReviewWireError, private_write, safe_json_path

MAX_LOCAL_PDF_BYTES = 10 * 1024 * 1024


class LocationCliError(ValueError):
    """Operator-facing failure that omits source quotations and paths."""


def _pdf(path: Path, role: str) -> bytes:
    if path.suffix.lower() != ".pdf":
        raise LocationCliError(f"{role} source must be a PDF path")
    try:
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= MAX_LOCAL_PDF_BYTES:
            raise LocationCliError(f"{role} must be a bounded regular PDF")
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as source:
            after = os.fstat(source.fileno())
            if not stat.S_ISREG(after.st_mode):
                raise LocationCliError(f"{role} was replaced by a non-PDF source")
            if os.name == "posix" and (before.st_ino, before.st_dev) != (
                after.st_ino,
                after.st_dev,
            ):
                raise LocationCliError(f"{role} source was substituted while reading")
            raw = source.read(MAX_LOCAL_PDF_BYTES + 1)
    except LocationCliError:
        raise
    except OSError as exc:
        raise LocationCliError(f"{role} PDF source could not be safely imported") from exc
    if not 0 < len(raw) <= MAX_LOCAL_PDF_BYTES or not raw.lstrip().startswith(b"%PDF-"):
        raise LocationCliError(f"{role} PDF source is empty, oversized or invalid")
    return raw


def produce_locations(
    report_path: Path,
    original_path: Path,
    revised_path: Path,
    output_path: Path,
    *,
    nearby: int = 0,
    maximum: int = MAX_CANDIDATES_PER_REFERENCE,
    limit: int = MAX_REFERENCES,
) -> dict:
    """Run a bounded worker and save only human-review candidate metadata."""
    if type(nearby) is not int or not 0 <= nearby <= MAX_DISTANCE_PAGES:
        raise LocationCliError("Requested nearby-page window is invalid")
    if type(maximum) is not int or not 1 <= maximum <= MAX_CANDIDATES_PER_REFERENCE:
        raise LocationCliError("Candidate count must be 1 to 5")
    if type(limit) is not int or not 1 <= limit <= MAX_REFERENCES:
        raise LocationCliError("Reference budget is invalid")
    try:
        safe_json_path(output_path)
    except ReviewWireError as exc:
        raise LocationCliError("Choose a new private JSON output path") from exc
    try:
        report = _read_comparison(report_path)
    except AuditCliError as exc:
        raise LocationCliError("Comparison JSON could not be safely imported") from exc
    first = _pdf(original_path, "Original")
    second = _pdf(revised_path, "Revised")
    try:
        result = run_location_review(
            report, original=first, revised=second, nearby=nearby, maximum=maximum, limit=limit
        )
    except (LocationWorkerError, LocationWorkerTimedOut) as exc:
        raise LocationCliError("Isolated source PDF locator could not finish") from exc
    try:
        private_write(output_path, result, limit=4 * 1024 * 1024)
    except ReviewWireError as exc:
        raise LocationCliError("Private location review could not be saved") from exc
    return {
        "kind": "noticebridge-quote-location-summary",
        "source_fingerprints": result["source_fingerprints"],
        "reference_count": result["reference_count"],
        "candidate_count": result["candidate_count"],
        "status_counts": result["proposal_status_counts"],
        "skipped_by_budget": result["skipped_by_budget"],
        "truncated_source_pages": result["truncated_source_pages"],
        "issuer_authenticated": False,
        "source_evidence_replaced": False,
        "release_approved": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="Saved comparison evidence JSON")
    parser.add_argument("original", type=Path, help="Exact original source PDF")
    parser.add_argument("revised", type=Path, help="Exact revised source PDF")
    parser.add_argument(
        "--output", required=True, type=Path, help="New private JSON path; no overwrite"
    )
    parser.add_argument(
        "--nearby-pages", type=int, default=0, help="Look on up to two neighboring PDF pages"
    )
    parser.add_argument(
        "--max-candidates",
        type=int,
        default=MAX_CANDIDATES_PER_REFERENCE,
        help="Keep at most five native locations per source quote",
    )
    parser.add_argument(
        "--max-references",
        type=int,
        default=MAX_REFERENCES,
        help="Bound independently inspected source quotations",
    )
    parser.add_argument(
        "--summary-json",
        action="store_true",
        help="Print only quote-free source digests and counts",
    )
    parser.add_argument(
        "--require-no-manual",
        action="store_true",
        help="Return status 2 if unresolved candidate source review is present",
    )
    args = parser.parse_args(argv)
    try:
        result = produce_locations(
            args.report,
            args.original,
            args.revised,
            args.output,
            nearby=args.nearby_pages,
            maximum=args.max_candidates,
            limit=args.max_references,
        )
    except LocationCliError as exc:
        print(f"Source location review failed: {exc}", file=sys.stderr)
        return 1
    if args.summary_json:
        print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    else:
        print(
            f"Saved {result['candidate_count']} review-only PDF location candidate(s) "
            f"for {result['reference_count']} source quotation(s)."
        )
        print("Original evidence was not modified; publication authority is unverified.")
    if args.require_no_manual and (result["reference_count"] or result["skipped_by_budget"]):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
