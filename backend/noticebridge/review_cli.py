"""Private, offline independent-PDF review workflow.

All commands run locally.  The CLI does not send source material to the web or
model endpoints.  User-facing summaries contain counts and fingerprints, not
source PDF quotations, reviewer notes or other arbitrary JSON strings.

Commands:
  prepare         Replay saved comparison against both source PDFs and build
                  separate blinded review packet and coordinator mapping.
  form            Create a blank reviewer submission from a review packet.
  check           Validate a human review response against its packet.
  adjudication    Create an independently blank form for disputed cases.
  reconcile       Compare two independently submitted reviews, optionally with
                  an adjudicator response and private coordinator key.
  check-packet    Validate an imported review packet and optional private key.

Private JSON exports refuse to overwrite existing paths.  Distinct reviewer
pseudonyms and explicit self-attestation are not identity verification.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .review_packets import (
    blank_submission,
    build_packet,
    submission_summary,
    validate_coordinator_key,
    validate_packet,
    validate_submission,
)
from .review_reconcile import (
    adjudication_form,
    confusion_matrix,
    reconcile,
)
from .review_wire import (
    ReviewWireError,
    canonical_digest,
    private_read,
    private_write,
    private_write_bundle,
)


class ReviewCliError(ValueError):
    """Safe, quote-free CLI failure."""


def _packet_file(path: Path) -> dict:
    packet = private_read(path)
    return validate_packet(packet)


def _review_file(path: Path, packet: dict, *, complete: bool = True) -> dict:
    review = private_read(path)
    return validate_submission(review, packet, complete=complete)


def _load_verified_report(report: Path, original: Path, revised: Path):
    """Replay the exact source bytes before allowing a packet to be issued."""
    # Lazy import keeps other review commands dependency-light and permits
    # standalone unit testing of forms without a native PDF parser.
    try:
        from .extract import MAX_UPLOAD_BYTES, InvalidDocument
        from .isolation import ProcessingFailed, ProcessingTimedOut
        from .provenance import InvalidReportProvenance
        from .verify_report import (
            ReplayError,
            _load_report,
            _read_bounded,
            verify_saved_report,
        )
    except ImportError as exc:
        raise ReviewCliError("The installed NoticeBridge backend is incomplete") from exc
    try:
        loaded = _load_report(report)
        a = _read_bounded(original, MAX_UPLOAD_BYTES, "original PDF")
        b = _read_bounded(revised, MAX_UPLOAD_BYTES, "revised PDF")
        verify_saved_report(loaded, a, b)
        return loaded
    except (
        ReplayError,
        InvalidDocument,
        InvalidReportProvenance,
        ProcessingFailed,
        ProcessingTimedOut,
    ) as exc:
        raise ReviewCliError("The saved report could not be replay-verified from the PDFs") from exc


def prepare(
    report_path: Path,
    original_pdf: Path,
    revised_pdf: Path,
    packet_path: Path,
    coordinator_path: Path,
    *,
    batch_key: str = "v1",
    scope: str = "all_findings",
    max_cases: int = 4000,
) -> dict:
    report = _load_verified_report(report_path, original_pdf, revised_pdf)
    packet, key, summary = build_packet(
        report, batch_key=batch_key, scope=scope, max_cases=max_cases
    )
    private_write_bundle([(packet_path, packet), (coordinator_path, key)])
    return {
        "operation": "prepare",
        "packet_sha256": summary.packet_sha256,
        "case_count": summary.case_count,
        "paired_role_cases": summary.with_both_roles,
        "single_role_cases": summary.single_role,
        "ocr_source_references": summary.ocr_sources,
        "excluded_findings": summary.excluded,
        "truncated": summary.truncated,
        "authority_verified": False,
        "saved_report_replayed": True,
    }


def create_form(packet_path: Path, reviewer_id: str, output: Path) -> dict:
    packet = _packet_file(packet_path)
    form = blank_submission(packet, reviewer_id)
    private_write(output, form)
    return {
        "operation": "form",
        "cases": len(packet["cases"]),
        "packet_sha256": canonical_digest(packet),
        "independence_attested": False,
        "authority_verified": False,
    }


def check_submission(
    packet_path: Path, submission_path: Path, *, allow_incomplete: bool = False
) -> dict:
    packet = _packet_file(packet_path)
    form = _review_file(submission_path, packet, complete=not allow_incomplete)
    summary = submission_summary(form, packet)
    # Do not echo reviewer identifiers or free-text notes on shared terminals.
    return {
        "operation": "check",
        "cases": summary["case_count"],
        "answered": summary["answered"],
        "unanswered": summary["unanswered"],
        "independence_attested": summary["independence_attested"],
        "authority_verified": False,
    }


def check_packet(packet_path: Path, coordinator_path: Path | None = None) -> dict:
    packet = _packet_file(packet_path)
    if coordinator_path is not None:
        validate_coordinator_key(private_read(coordinator_path), packet)
    return {
        "operation": "check-packet",
        "cases": len(packet["cases"]),
        "coordinator_verified": coordinator_path is not None,
        "source_fingerprints": packet["source_fingerprints"],
        "packet_sha256": canonical_digest(packet),
        "authority_verified": False,
    }


def create_adjudication_form(
    packet_path: Path, first_path: Path, second_path: Path, reviewer_id: str, output: Path
) -> dict:
    packet = _packet_file(packet_path)
    first = _review_file(first_path, packet)
    second = _review_file(second_path, packet)
    form = adjudication_form(packet, first, second, reviewer_id)
    private_write(output, form)
    return {
        "operation": "adjudication",
        "disputed_or_uncertain_cases": form["unresolved_case_count"],
        "independence_attested": False,
        "authority_verified": False,
    }


def reconcile_files(
    packet_path: Path,
    first_path: Path,
    second_path: Path,
    output: Path,
    *,
    key_path: Path | None = None,
    adjudication_path: Path | None = None,
) -> dict:
    packet = _packet_file(packet_path)
    first = _review_file(first_path, packet)
    second = _review_file(second_path, packet)
    key = private_read(key_path) if key_path is not None else None
    adjudication = private_read(adjudication_path) if adjudication_path is not None else None
    result = reconcile(packet, first, second, coordinator_key=key, adjudication=adjudication)
    matrix = confusion_matrix(result)
    private_write(output, result)
    return {
        "operation": "reconcile",
        "case_count": result["case_count"],
        "unresolved_cases": result["unresolved_cases"],
        "adjudicated_cases": result["adjudicated_cases"],
        "exact_relation_agreements": result["agreement_metrics"]["exact_relation_agreements"],
        "exact_label_agreements": result["agreement_metrics"]["exact_label_agreements"],
        "machine_comparison_cases": matrix["included_cases"],
        "authority_verified": False,
        "release_approved": False,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    p = actions.add_parser("prepare", help="Verify source PDFs and create blinded packet/key")
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--original", type=Path, required=True)
    p.add_argument("--revised", type=Path, required=True)
    p.add_argument("--packet", type=Path, required=True)
    p.add_argument("--key", type=Path, required=True)
    p.add_argument("--batch", default="v1")
    p.add_argument("--scope", choices=("all_findings", "requires_review"), default="all_findings")
    p.add_argument("--max-cases", type=int, default=4000)
    p = actions.add_parser("form", help="Create an empty human reviewer form")
    p.add_argument("--packet", type=Path, required=True)
    p.add_argument("--reviewer", required=True)
    p.add_argument("--output", type=Path, required=True)
    p = actions.add_parser("check", help="Validate an existing human review")
    p.add_argument("--packet", type=Path, required=True)
    p.add_argument("--submission", type=Path, required=True)
    p.add_argument("--allow-incomplete", action="store_true")
    p = actions.add_parser("check-packet", help="Validate packet and optional key")
    p.add_argument("--packet", type=Path, required=True)
    p.add_argument("--key", type=Path)
    p = actions.add_parser("adjudication", help="Build a blank disagreement review")
    p.add_argument("--packet", type=Path, required=True)
    p.add_argument("--first", type=Path, required=True)
    p.add_argument("--second", type=Path, required=True)
    p.add_argument("--reviewer", required=True)
    p.add_argument("--output", type=Path, required=True)
    p = actions.add_parser("reconcile", help="Reconcile two independent review submissions")
    p.add_argument("--packet", type=Path, required=True)
    p.add_argument("--first", type=Path, required=True)
    p.add_argument("--second", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--key", type=Path)
    p.add_argument("--adjudication", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.action == "prepare":
            summary = prepare(
                args.report,
                args.original,
                args.revised,
                args.packet,
                args.key,
                batch_key=args.batch,
                scope=args.scope,
                max_cases=args.max_cases,
            )
        elif args.action == "form":
            summary = create_form(args.packet, args.reviewer, args.output)
        elif args.action == "check":
            summary = check_submission(
                args.packet, args.submission, allow_incomplete=args.allow_incomplete
            )
        elif args.action == "check-packet":
            summary = check_packet(args.packet, args.key)
        elif args.action == "adjudication":
            summary = create_adjudication_form(
                args.packet, args.first, args.second, args.reviewer, args.output
            )
        else:
            summary = reconcile_files(
                args.packet,
                args.first,
                args.second,
                args.output,
                key_path=args.key,
                adjudication_path=args.adjudication,
            )
    except (ReviewWireError, ReviewCliError) as exc:
        # All domain exceptions are carefully authored without PDF quotations.
        print(f"Review failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
