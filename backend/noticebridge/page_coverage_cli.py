"""Private page-level inspection queue from a saved notice comparison report.

All input JSON stays local; output exports only page numbers, source role
fingerprints, finding IDs and aggregate flags, never PDF quotations.

Example:
    python -m noticebridge.page_coverage_cli comparison.json --output page-atlas.json

This is a triage aid, NOT a claim that all PDF text was extracted or all
source notices are official. Run `noticebridge.verify_report` separately to
replay-check the saved report against the original and revised PDFs.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .page_coverage import CoverageAtlasError, build_page_atlas
from .review_wire import ReviewWireError, private_write


class PageAtlasCliError(ValueError):
    """Bounded CLI failure with no imported PDF passages or local paths."""


def _report(path: Path):
    try:
        from .verify_report import _load_report

        return _load_report(path)
    except (OSError, ImportError, ValueError) as exc:
        raise PageAtlasCliError("Saved comparison cannot be loaded as a canonical report") from exc


def export_page_atlas(report_path: Path, output_path: Path, *, max_queue: int = 160) -> dict:
    report = _report(report_path)
    try:
        atlas = build_page_atlas(report, max_queue=max_queue)
        private_write(output_path, atlas, limit=32 * 1024 * 1024)
    except (CoverageAtlasError, ReviewWireError, OSError) as exc:
        raise PageAtlasCliError("Page coverage cannot be validated or saved privately") from exc
    return {
        "operation": "page-atlas",
        "total_pages": atlas["summary"]["pages"],
        "page_states": atlas["summary"]["page_states"],
        "pages_needing_attention": atlas["summary"]["pages_with_attention_signals"],
        "source_review_task_page_associations": atlas["summary"][
            "source_review_task_page_associations"
        ],
        "queue_pages": len(atlas["queue"]),
        "omitted_pages": atlas["summary"]["omitted_pages"],
        "issuer_identity_verified": False,
        "source_text_completeness_proven": False,
        "release_approved": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="Previously saved private comparison JSON")
    parser.add_argument(
        "--output", type=Path, required=True, help="New local private .json file, never overwritten"
    )
    parser.add_argument(
        "--max-queue",
        type=int,
        default=160,
        help="Number of highest-priority source pages to export",
    )
    parser.add_argument("--summary-json", action="store_true")
    args = parser.parse_args(argv)
    try:
        summary = export_page_atlas(args.report, args.output, max_queue=args.max_queue)
    except PageAtlasCliError as exc:
        print(f"Page coverage failed: {exc}", file=sys.stderr)
        return 1
    if args.summary_json:
        print(json.dumps(summary, sort_keys=True, separators=(",", ":")))
    else:
        print(
            f"Saved local review queue with {summary['queue_pages']} source pages "
            f"and {summary['pages_needing_attention']} attention signals"
        )
        print("No source authority, extracted text completeness or release approval verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
