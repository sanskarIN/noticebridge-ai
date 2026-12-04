"""Offline combined page-atlas and independent native-quote review.

Usage:
    python -m noticebridge.evidence_assurance_cli comparison.json original.pdf \
        revised.pdf --output private-assurance.json --summary-json

This command never uploads files, overwrites outputs, exposes PDF quotations in
terminal output, authenticates a notice, or approves a public release. Saved
comparison replay is optional but recommended for final acceptance checks.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .evidence_assurance import AssuranceError, export_assurance
from .evidence_integrity_cli import (
    AuditCliError,
    _read_comparison,
    _read_pdf,
    _replay_if_requested,
)
from .review_wire import ReviewWireError, safe_json_path


class AssuranceCliError(ValueError):
    """Controlled errors safe to print without source text or local paths."""


def create_assurance_file(
    report_path: Path,
    original_path: Path,
    revised_path: Path,
    output_path: Path,
    *,
    replay: bool = False,
    max_queue: int = 160,
    max_quotes: int = 1500,
) -> dict[str, Any]:
    """Validate inputs, run the native source audit and save an immutable report.

    The fingerprint check is performed inside the independent worker. Output
    may include finding IDs, source hashes and attention reasons, but never the
    quoted source paragraphs or paths from the import arguments.
    """
    if type(replay) is not bool:
        raise AssuranceCliError("Invalid replay setting")
    if type(max_queue) is not int or not 1 <= max_queue <= 160:
        raise AssuranceCliError("The page inspection queue must contain 1–160 pages")
    if type(max_quotes) is not int or not 1 <= max_quotes <= 1500:
        raise AssuranceCliError("The independent quote limit must be between 1 and 1500")
    try:
        safe_json_path(output_path)
    except ReviewWireError as exc:
        raise AssuranceCliError(
            "Choose a new private JSON output in an existing directory"
        ) from exc
    try:
        report = _read_comparison(report_path)
        original = _read_pdf(original_path, "original")
        revised = _read_pdf(revised_path, "revised")
        _replay_if_requested(report, original=original, revised=revised, replay=replay)
    except (AuditCliError, ImportError, OSError) as exc:
        raise AssuranceCliError("Cannot validate the saved comparison and source PDFs") from exc
    try:
        summary = export_assurance(
            report,
            original=original,
            revised=revised,
            output=output_path,
            max_queue=max_queue,
            max_quotes=max_quotes,
        )
    except (AssuranceError, OSError) as exc:
        raise AssuranceCliError("Independent PDF assurance could not be generated") from exc
    return {
        "operation": "independent-evidence-assurance",
        "source_fingerprints": summary["source_fingerprints"],
        "total_source_pages": summary["pages"],
        "independent_quote_checks": summary["independent_quote_checks"],
        "native_bbox_matches": summary["native_bbox_matches"],
        "manual_quote_reviews": summary["manual_quote_reviews"],
        "uninspected_by_budget": summary["uninspected_by_budget"],
        "no_source_quotes_exported": True,
        "deterministic_comparison_replayed": replay,
        "issuer_identity_verified": False,
        "release_approved": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="Saved NoticeBridge engine JSON")
    parser.add_argument("original", type=Path, help="Exact original local PDF")
    parser.add_argument("revised", type=Path, help="Exact revised local PDF")
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="New private .json path; existing files are never replaced",
    )
    parser.add_argument(
        "--replay",
        action="store_true",
        help="Recompute the original deterministic comparison first",
    )
    parser.add_argument(
        "--max-queue", type=int, default=160, help="Max pages in the sorted manual inspection queue"
    )
    parser.add_argument(
        "--max-quotes",
        type=int,
        default=1500,
        help="Max recorded quotes independently checked against PDFs",
    )
    parser.add_argument(
        "--summary-json",
        action="store_true",
        help="Print quote-free result counters and SHA-256 fingerprints",
    )
    parser.add_argument(
        "--require-no-manual",
        action="store_true",
        help="Exit status 2 when source quotations still need human review",
    )
    args = parser.parse_args(argv)
    try:
        summary = create_assurance_file(
            args.report,
            args.original,
            args.revised,
            args.output,
            replay=args.replay,
            max_queue=args.max_queue,
            max_quotes=args.max_quotes,
        )
    except AssuranceCliError as exc:
        print(f"Evidence assurance failed: {exc}", file=sys.stderr)
        return 1
    if args.summary_json:
        print(json.dumps(summary, sort_keys=True, separators=(",", ":")))
    else:
        print(
            f"Private assurance saved: {summary['total_source_pages']} source pages, "
            f"{summary['native_bbox_matches']} direct source matches, "
            f"{summary['manual_quote_reviews']} quote reviews required"
        )
        print("Source authority, text completeness and release approval remain unverified.")
    if args.require_no_manual and (
        summary["manual_quote_reviews"] or summary["uninspected_by_budget"]
    ):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
