"""Private offline reinspection of a NoticeBridge report's quoted PDF passages.

Example:
    python -m noticebridge.evidence_integrity_cli \
        comparison.json original.pdf revised.pdf --output source-audit.json

No private source quotation or PDF text is emitted to stdout/stderr. The
report, even when every native quote is found, does not establish issuer
identity, legal validity, completeness, or current authority.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from .evidence_integrity import MAX_PDF_BYTES, MAX_QUOTE_REFERENCES
from .evidence_integrity_process import (
    QuoteWorkerError,
    QuoteWorkerTimedOut,
    run_quote_integrity_audit,
)
from .review_wire import ReviewWireError, private_write, safe_json_path

MAX_SOURCE_BYTES = MAX_PDF_BYTES


class AuditCliError(ValueError):
    """Sanitized, quote-free command-line failure."""


def _read_pdf(path: Path, role: str) -> bytes:
    if path.suffix.casefold() != ".pdf":
        raise AuditCliError(f"The {role} source must end with .pdf")
    try:
        with path.open("rb") as input_file:
            content = input_file.read(MAX_SOURCE_BYTES + 1)
    except OSError as exc:
        raise AuditCliError(f"Cannot read the {role} PDF file") from exc
    if not 0 < len(content) <= MAX_SOURCE_BYTES:
        raise AuditCliError(f"The {role} PDF must be nonempty and at most 10 MiB")
    if not content.lstrip().startswith(b"%PDF-"):
        raise AuditCliError(f"The {role} source does not contain PDF header bytes")
    return content


def _read_comparison(path: Path) -> Any:
    # Lazily import the application verifier so the quote worker can be unit
    # tested independently of the core comparison engine installation.
    from .verify_report import _load_report

    try:
        return _load_report(path)
    except (ValueError, OSError) as exc:
        raise AuditCliError("Saved comparison report is missing or invalid") from exc


def _replay_if_requested(report: Any, *, original: bytes, revised: bytes, replay: bool) -> None:
    if not replay:
        return
    from .verify_report import verify_saved_report

    try:
        verify_saved_report(report, original, revised)
    except (ValueError, RuntimeError) as exc:
        raise AuditCliError("Saved comparison did not reproduce from the supplied PDFs") from exc


def audit_saved_comparison(
    report_path: Path,
    original_path: Path,
    revised_path: Path,
    output_path: Path,
    *,
    replay: bool = False,
    limit: int = MAX_QUOTE_REFERENCES,
) -> dict[str, Any]:
    """Bounded source audit, no network, no export overwrite, no authority claim."""
    if type(limit) is not int or not 1 <= limit <= MAX_QUOTE_REFERENCES:
        raise AuditCliError("The source-audit quote limit is invalid")
    try:
        safe_json_path(output_path)
    except ReviewWireError as exc:
        raise AuditCliError("Choose a new .json output path in an existing folder") from exc
    report = _read_comparison(report_path)
    original = _read_pdf(original_path, "original")
    revised = _read_pdf(revised_path, "revised")
    _replay_if_requested(report, original=original, revised=revised, replay=replay)
    try:
        audit = run_quote_integrity_audit(report, original=original, revised=revised, limit=limit)
    except (QuoteWorkerError, QuoteWorkerTimedOut) as exc:
        raise AuditCliError("Isolated source quote audit could not validate these PDFs") from exc
    # The child has been strictly validated against exact request fingerprints
    # and every quote ID; never assume native matches authenticate an issuer.
    export = {
        "schema_version": 1,
        "kind": "noticebridge-private-source-audit-export",
        "comparison_sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
        "audit": audit,
        "replay_checked": replay,
        "authority_verified": False,
        "review_required": audit["manual_review_count"] > 0 or audit["skipped_count"] > 0,
        "limitations": [
            "Source text matching cannot verify that a notice was officially issued.",
            "A matching quote does not certify that it is complete, timely or applicable.",
            "OCR, images, truncated extractions and uncertain coordinates need manual inspection.",
        ],
    }
    try:
        private_write(output_path, export)
    except ReviewWireError as exc:
        raise AuditCliError("Cannot atomically save the private source-audit JSON") from exc
    return {
        "kind": "noticebridge-source-audit-summary",
        "original_sha256": audit["source_fingerprints"]["original"],
        "revised_sha256": audit["source_fingerprints"]["revised"],
        "reference_count": audit["reference_count"],
        "native_bbox_matches": audit["native_bbox_matches"],
        "manual_review_count": audit["manual_review_count"],
        "skipped_count": audit["skipped_count"],
        "review_required": export["review_required"],
        "replay_checked": replay,
        "authority_verified": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="Previously generated private evidence JSON")
    parser.add_argument("original", type=Path, help="Exact original PDF bytes")
    parser.add_argument("revised", type=Path, help="Exact revised PDF bytes")
    parser.add_argument(
        "--output",
        required=True,
        type=Path,
        help="New private .json result path; never overwrites existing files",
    )
    parser.add_argument(
        "--replay",
        action="store_true",
        help="First reproduce the original comparison deterministically",
    )
    parser.add_argument(
        "--max-quotes",
        type=int,
        default=MAX_QUOTE_REFERENCES,
        metavar="COUNT",
        help="Cap the number of independently checked quotations",
    )
    parser.add_argument(
        "--summary-json",
        action="store_true",
        help="Print only quote-free summary counters and hashes",
    )
    parser.add_argument(
        "--require-no-manual",
        action="store_true",
        help="Exit status 2 if any quote is uncertain, OCR or skipped",
    )
    arguments = parser.parse_args(argv)
    try:
        result = audit_saved_comparison(
            arguments.report,
            arguments.original,
            arguments.revised,
            arguments.output,
            replay=arguments.replay,
            limit=arguments.max_quotes,
        )
    except AuditCliError as exc:
        print(f"Source audit failed: {exc}", file=sys.stderr)
        return 1
    if arguments.summary_json:
        print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    else:
        print(
            f"Private source audit saved: {result['native_bbox_matches']} direct native "
            f"box matches / {result['reference_count']} references; "
            f"{result['manual_review_count']} manual reviews, "
            f"{result['skipped_count']} skipped"
        )
        print("This audit cannot authenticate a publisher or establish official authority.")
    if arguments.require_no_manual and result["review_required"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
