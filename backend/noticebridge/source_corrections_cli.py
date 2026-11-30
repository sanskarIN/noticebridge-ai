"""Offline human-source correction ledger with private no-overwrite output.

Examples:
  python -m noticebridge.source_corrections_cli init \
      --packet source-packet.json --output anomalies.json
  python -m noticebridge.source_corrections_cli flag \
      --packet source-packet.json --ledger anomalies.json \
      --case-id case-<24-hex> --reference-index 0 \
      --issue-kind ocr_transcription_uncertain --note 'Recheck source page' \
      --output anomalies-v2.json
  python -m noticebridge.source_corrections_cli verify \
      --packet source-packet.json --ledger anomalies-v2.json --summary-json

No PDFs are changed, no model is contacted, no issuer claims are authenticated,
and no files are replaced. Source quotations and private notes are never printed
by the CLI, even on failure. Inspect the exact PDF manually before closing.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .review_packets import validate_packet
from .review_wire import ReviewWireError, private_read, private_write
from .source_corrections import (
    ISSUE_KINDS,
    RESOLUTIONS,
    SourceCorrectionError,
    append_correction,
    empty_ledger,
    ledger_summary,
    replay_ledger,
)


class CorrectionCliError(ValueError):
    """Sanitized operator error; never includes private notes or PDF quotations."""


def _packet(path: Path) -> dict:
    try:
        return validate_packet(private_read(path))
    except (ReviewWireError, OSError, ValueError, RecursionError) as exc:
        raise CorrectionCliError("Blinded source packet cannot be verified") from exc


def _ledger(path: Path, packet: dict) -> dict:
    try:
        value = private_read(path, limit=32 * 1024 * 1024)
        replay_ledger(value, packet)
        return value
    except (ReviewWireError, SourceCorrectionError, OSError, ValueError) as exc:
        raise CorrectionCliError("Existing source anomaly ledger is invalid") from exc


def _write(path: Path, payload: dict) -> str:
    try:
        return private_write(path, payload, limit=32 * 1024 * 1024)
    except (ReviewWireError, OSError, ValueError) as exc:
        raise CorrectionCliError("Private source anomaly output could not be created") from exc


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--packet",
        type=Path,
        required=True,
        help="An independently stored blinded source packet JSON",
    )
    existing = argparse.ArgumentParser(add_help=False, parents=[common])
    existing.add_argument(
        "--ledger", type=Path, required=True, help="Previously saved source anomaly ledger JSON"
    )
    writing = argparse.ArgumentParser(add_help=False)
    writing.add_argument(
        "--output",
        type=Path,
        required=True,
        help="New JSON output path; existing file never overwritten",
    )

    commands.add_parser(
        "init", parents=[common, writing], help="Start a separate, source-bound empty anomaly log"
    )
    flag = commands.add_parser(
        "flag", parents=[existing, writing], help="Flag one exact quoted PDF source location"
    )
    flag.add_argument("--case-id", required=True)
    flag.add_argument("--reference-index", type=int, required=True)
    flag.add_argument("--issue-kind", choices=sorted(ISSUE_KINDS), required=True)
    flag.add_argument("--note", required=True)
    flag.add_argument("--expected-head", help="Optimistic concurrency digest of existing ledger")

    annotate = commands.add_parser(
        "note", parents=[existing, writing], help="Add private detail without changing the source"
    )
    annotate.add_argument("--issue-id", required=True)
    annotate.add_argument("--note", required=True)
    annotate.add_argument("--expected-head")

    close = commands.add_parser(
        "close", parents=[existing, writing], help="Close after an explicit manual inspection"
    )
    close.add_argument("--issue-id", required=True)
    close.add_argument("--resolution", choices=sorted(RESOLUTIONS), required=True)
    close.add_argument("--note", required=True)
    close.add_argument(
        "--source-manually-inspected",
        action="store_true",
        required=True,
        help="Explicitly attest local source page inspection",
    )
    close.add_argument("--expected-head")

    reopen = commands.add_parser(
        "reopen",
        parents=[existing, writing],
        help="Reopen a closed anomaly after discovering new evidence",
    )
    reopen.add_argument("--issue-id", required=True)
    reopen.add_argument("--note", required=True)
    reopen.add_argument("--expected-head")

    verify = commands.add_parser(
        "verify", parents=[existing], help="Verify the entire hash chain against original packet"
    )
    verify.add_argument("--summary-json", action="store_true")
    summary = commands.add_parser(
        "summary", parents=[existing], help="Print a quote-free local source anomaly summary"
    )
    summary.add_argument("--summary-json", action="store_true")
    return parser


def execute(args: argparse.Namespace) -> dict:
    packet = _packet(args.packet)
    if args.command == "init":
        record = empty_ledger(packet)
    else:
        record = _ledger(args.ledger, packet)
    if args.command in ("verify", "summary"):
        return ledger_summary(record, packet)
    if args.command == "flag":
        record = append_correction(
            record,
            packet,
            action="flag",
            case_id=args.case_id,
            reference_index=args.reference_index,
            issue_kind=args.issue_kind,
            note=args.note,
            expected_head=args.expected_head,
        )
    elif args.command == "note":
        record = append_correction(
            record,
            packet,
            action="note",
            correction_id=args.issue_id,
            note=args.note,
            expected_head=args.expected_head,
        )
    elif args.command == "close":
        record = append_correction(
            record,
            packet,
            action="close_after_manual_check",
            correction_id=args.issue_id,
            resolution=args.resolution,
            note=args.note,
            source_manually_inspected=args.source_manually_inspected,
            expected_head=args.expected_head,
        )
    elif args.command == "reopen":
        record = append_correction(
            record,
            packet,
            action="reopen",
            correction_id=args.issue_id,
            note=args.note,
            expected_head=args.expected_head,
        )
    digest = _write(args.output, record)
    result = ledger_summary(record, packet)
    result["saved_sha256"] = digest
    return result


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        summary = execute(args)
    except (
        CorrectionCliError,
        SourceCorrectionError,
        ReviewWireError,
        OSError,
        ValueError,
        TypeError,
        RecursionError,
    ):
        # Errors must not echo packet text, private notes, unbounded PDF data,
        # arbitrary filenames, traceback frames, or environment secrets.
        print(
            "Source anomaly operation could not be completed; verify the local inputs "
            "and choose an unused private output path.",
            file=sys.stderr,
        )
        return 1
    if getattr(args, "summary_json", False):
        print(json.dumps(summary, sort_keys=True, ensure_ascii=True))
    else:
        print(
            f"Source anomalies: {summary['anomaly_count']} | "
            f"open: {summary['open_anomalies']} | closed: {summary['closed_anomalies']} | "
            f"events: {summary['event_count']}"
        )
        print(
            "These entries are source inspection notes, not issuer authority or approved changes."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
