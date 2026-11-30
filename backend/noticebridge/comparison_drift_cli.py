"""Offline comparison drift between two private NoticeBridge JSON reports.

Run:
    python -m noticebridge.comparison_drift_cli before.json after.json \
        --output drift.json --baseline-reviews before-review.json

The output is a new private JSON file and never overwrites an existing path.
The CLI does not print PDF quotations, filenames, review comments or source
passages. It does not authenticate notice issuers or replace replay verification.
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path

from .comparison_drift import DriftError, analyze_drift, drift_summary
from .review_wire import ReviewWireError, private_write, safe_json_path, strict_json

MAX_REPORT = 64 * 1024 * 1024
MAX_REVIEW = 512 * 1024
MAX_DRIFT = 32 * 1024 * 1024


class DriftCliError(ValueError):
    """Error message deliberately omits source text and filesystem paths."""


def _safe_read(path: Path, limit: int, label: str) -> bytes:
    if path.suffix.casefold() != ".json":
        raise DriftCliError(f"{label} must use the .json extension")
    try:
        previous = path.lstat()
        if not stat.S_ISREG(previous.st_mode) or not 0 < previous.st_size <= limit:
            raise DriftCliError(f"{label} must be a bounded regular JSON file")
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not 0 < opened.st_size <= limit:
                raise DriftCliError(f"{label} changed during opening")
            if os.name == "posix" and (previous.st_dev, previous.st_ino) != (
                opened.st_dev,
                opened.st_ino,
            ):
                raise DriftCliError(f"{label} file was replaced during opening")
            payload = stream.read(limit + 1)
    except DriftCliError:
        raise
    except OSError as exc:
        raise DriftCliError(f"{label} could not be read securely") from exc
    if not 0 < len(payload) <= limit:
        raise DriftCliError(f"{label} exceeds the safety limit")
    return payload


def _report_input(path: Path, label: str) -> dict:
    """Require the full backend when installed; standalone tests use strict JSON.

    `_load_report` enforces the engine schema for installed NoticeBridge
    checkouts. Missing modules in a partial development tree must not be
    silently treated as a verified report in the command-line path.
    """
    payload = _safe_read(path, MAX_REPORT, label)
    try:
        from .verify_report import _load_report
    except ImportError as exc:
        raise DriftCliError("The complete NoticeBridge comparison backend is required") from exc
    try:
        verified = _load_report(path)
    except (ValueError, OSError, TypeError) as exc:
        raise DriftCliError(f"{label} is not an accepted engine report") from exc
    # Replay loader accepts only the complete canonical engine representation.
    if not payload:
        raise DriftCliError(f"{label} is empty")
    return verified.model_dump(mode="json")


def _review_input(path: Path) -> list[str]:
    raw = _safe_read(path, MAX_REVIEW, "Prior review selection")
    try:
        data = strict_json(raw, limit=MAX_REVIEW)
    except ReviewWireError as exc:
        raise DriftCliError("Prior review selection is malformed") from exc
    if type(data) is list:
        return data
    if type(data) is dict and data.keys() == {"review"}:
        return data["review"]
    raise DriftCliError("Prior review selection must be an ID array or review object")


def compare_files(
    before: Path, after: Path, output: Path, *, prior_review: Path | None = None
) -> dict:
    try:
        safe_json_path(output)
    except ReviewWireError as exc:
        raise DriftCliError("Choose a new private output filename") from exc
    try:
        first = _report_input(before, "Baseline report")
        second = _report_input(after, "Candidate report")
    except DriftCliError:
        raise
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        raise DriftCliError("One comparison report could not be decoded") from exc
    selection = _review_input(prior_review) if prior_review is not None else None
    try:
        result = analyze_drift(first, second, reviewed_baseline=selection)
    except DriftError as exc:
        raise DriftCliError("Comparison drift cannot be verified safely") from exc
    try:
        private_write(output, result, limit=MAX_DRIFT)
    except ReviewWireError as exc:
        raise DriftCliError("Unable to publish private no-overwrite drift report") from exc
    return drift_summary(result)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path, help="Earlier saved comparison JSON")
    parser.add_argument("candidate", type=Path, help="Later saved comparison JSON")
    parser.add_argument(
        "--baseline-reviews", type=Path, help="Private JSON array of marked reviewed finding IDs"
    )
    parser.add_argument(
        "--output", required=True, type=Path, help="New private .json path; never overwritten"
    )
    parser.add_argument(
        "--summary-json", action="store_true", help="Print machine-readable quote-free summary"
    )
    parser.add_argument(
        "--require-no-drift",
        action="store_true",
        help="Exit 2 if any source, conclusion, or coverage drift exists",
    )
    args = parser.parse_args(argv)
    try:
        summary = compare_files(
            args.baseline, args.candidate, args.output, prior_review=args.baseline_reviews
        )
    except DriftCliError as exc:
        print(f"Drift audit failed: {exc}", file=sys.stderr)
        return 1
    if args.summary_json:
        print(json.dumps(summary, ensure_ascii=True, sort_keys=True))
    else:
        changed = sum(
            summary["counts"][kind]
            for kind in (
                "new_evidence",
                "removed_evidence",
                "ambiguous_duplicate_evidence",
                "changed_machine_conclusion",
            )
        )
        print(
            f"Saved private comparison drift: {changed} review-only difference(s), "
            f"{summary['candidate_review_tasks_pending']} candidate task(s) pending."
        )
        print("This does not establish an official issuer or confirm an amendment.")
    if args.require_no_drift and summary["human_review_required"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
